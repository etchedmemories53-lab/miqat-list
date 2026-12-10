/* Optional encrypted sync between a person's own devices (MMSync).
 *
 * - Every record is encrypted HERE with AES-256-GCM (the browser's built-in WebCrypto - a
 *   vetted implementation) before upload. The server stores only {id, iv, ct}: it can't read
 *   the content or even tell a note from an event. Preference ids are hashed too.
 * - The key is made on the first device and lives only on the person's devices (sync_meta,
 *   never backed up or synced). It is never stored as plain text: each device has its own
 *   NON-EXTRACTABLE "device key" (a WebCrypto key the browser lets us use but never read),
 *   and the sync key and this device's sync pass are stored sealed with it. In use, the sync
 *   key is a non-extractable CryptoKey in memory. Only approving a new device unseals the raw
 *   bytes, briefly, to seal them again for that device - with an ECDH (P-256) shared secret
 *   that only the two devices can derive.
 * - Conflicts: each upload says which server revision it was based on. If the server has
 *   a newer one, the newer EDIT wins (higher version, then later updated_at) and the
 *   other copy is replaced; the count is shown in Settings.
 * - Offline: changes wait in sync_queue and go up on the next sync.
 */
(function (global) {
  "use strict";

  var P = function () { return global.MMPersonal; };
  var API = "/api/v1/sync";
  var STATE = "state";
  var LOCAL_PREFS = ["sync_enabled", "ai_personal", "push_reminders", "push_miqaat", "push_announcements", "notifications_local"];
  var running = null;

  // ------------------------------------------------------------------ bytes

  function b64(buf) {
    var bytes = new Uint8Array(buf), s = "";
    for (var i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
    return btoa(s);
  }
  function unb64(str) {
    var s = atob(String(str).replace(/-/g, "+").replace(/_/g, "/")), out = new Uint8Array(s.length);
    for (var i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
    return out;
  }
  var enc = new TextEncoder(), dec = new TextDecoder();
  var subtle = global.crypto && global.crypto.subtle;

  function randomBytes(n) { var b = new Uint8Array(n); global.crypto.getRandomValues(b); return b; }

  // ------------------------------------------------------------------ record encryption

  function importKey(key) {  // a CryptoKey already, or raw bytes as base64 (tests, pairing)
    if (typeof key !== "string") return Promise.resolve(key);
    return subtle.importKey("raw", unb64(key), { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
  }
  function newKey() { return b64(randomBytes(32)); }

  /** {iv, ct} for one record; the record id is bound in as additional data. */
  function encrypt(keyB64, syncId, payload) {
    var iv = randomBytes(12);
    return importKey(keyB64).then(function (k) {
      return subtle.encrypt({ name: "AES-GCM", iv: iv, additionalData: enc.encode(syncId) }, k, enc.encode(JSON.stringify(payload)));
    }).then(function (ct) { return { iv: b64(iv), ct: b64(ct) }; });
  }
  function decrypt(keyB64, syncId, iv, ct) {
    return importKey(keyB64).then(function (k) {
      return subtle.decrypt({ name: "AES-GCM", iv: unb64(iv), additionalData: enc.encode(syncId) }, k, unb64(ct));
    }).then(function (pt) { return JSON.parse(dec.decode(pt)); });
  }

  /** Records keep their own UUID; preferences (id = a key name) get a hashed UUID-shaped id. */
  function syncId(table, id) {
    if (table !== "user_preferences") return Promise.resolve(id);
    return subtle.digest("SHA-256", enc.encode("pref:" + id)).then(function (h) {
      var x = Array.prototype.map.call(new Uint8Array(h).slice(0, 16), function (v) { return (v + 0x100).toString(16).slice(1); }).join("");
      return x.slice(0, 8) + "-" + x.slice(8, 12) + "-" + x.slice(12, 16) + "-" + x.slice(16, 20) + "-" + x.slice(20, 32);
    });
  }

  function newer(a, b) {  // is a a newer edit than b?
    if ((a.version || 0) !== (b.version || 0)) return (a.version || 0) > (b.version || 0);
    return String(a.updated_at || "") > String(b.updated_at || "");
  }

  // ------------------------------------------------------------------ state

  function store() { return P().store(); }

  // ------------------------------------------------------------------ sealed key storage

  var DEVICE_KEY = "device_key";
  var memo = null;  // {sealed_ct, key: non-extractable CryptoKey, token} - unsealed once per page

  /** This device's own non-extractable AES-GCM key, made on first use. */
  var deviceKeyP = null;  // one in-flight lookup, so two first uses can't make two different keys
  function deviceKey() {
    if (!deviceKeyP) {
      deviceKeyP = store().getLocal("sync_meta", DEVICE_KEY).then(function (rec) {
        if (rec && rec.key) return rec.key;
        return subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]).then(function (k) {
          return store().putLocal("sync_meta", { id: DEVICE_KEY, key: k, created_at: new Date().toISOString() }).then(function () { return k; });
        });
      });
      deviceKeyP.catch(function () { deviceKeyP = null; });
    }
    return deviceKeyP;
  }
  function seal(secrets) {
    var iv = randomBytes(12);
    return deviceKey().then(function (dk) {
      return subtle.encrypt({ name: "AES-GCM", iv: iv, additionalData: enc.encode("mm-sync-state") }, dk, enc.encode(JSON.stringify(secrets)));
    }).then(function (ct) { return { iv: b64(iv), ct: b64(ct) }; });
  }
  function unseal(sealed) {
    return deviceKey().then(function (dk) {
      return subtle.decrypt({ name: "AES-GCM", iv: unb64(sealed.iv), additionalData: enc.encode("mm-sync-state") }, dk, unb64(sealed.ct));
    }).then(function (pt) { return JSON.parse(dec.decode(pt)); });
  }

  /** The stored record as is: no secrets in it (except an old-format one, sealed on next read). */
  function rawState() { return store().getLocal("sync_meta", STATE); }

  /** Write state; key and token are sealed, never stored as plain text. */
  function putState(s) {
    var rec = Object.assign({ id: STATE }, s), secrets = { key: rec.key, token: rec.token };
    delete rec.key; delete rec.token;
    memo = null;
    return seal(secrets).then(function (sealed) { rec.sealed = sealed; return store().putLocal("sync_meta", rec); });
  }

  /** State for use: token as text, key as a non-extractable CryptoKey. */
  function getState() {
    return rawState().then(function (rec) {
      if (!rec) return null;
      if (rec.key || rec.token) return putState(rec).then(getState);  // older format: seal it now
      if (!rec.sealed) return null;
      var ready = memo && memo.sealed_ct === rec.sealed.ct ? Promise.resolve(memo) :
        unseal(rec.sealed).then(function (x) {
          return importKey(x.key).then(function (k) { memo = { sealed_ct: rec.sealed.ct, key: k, token: x.token }; return memo; });
        });
      return ready.then(function (m) {
        var out = Object.assign({}, rec, { key: m.key, token: m.token });
        delete out.sealed;
        return out;
      });
    });
  }

  /** The raw sync key (base64) - only to seal it for a device being approved. */
  function rawKey() {
    return rawState().then(function (rec) {
      if (!rec || !rec.sealed) throw SyncFailure("Turn on sync first.", "off");
      return unseal(rec.sealed).then(function (x) { return x.key; });
    });
  }

  function patchState(patch) {
    return rawState().then(function (s) { return s ? store().putLocal("sync_meta", Object.assign(s, patch)) : null; });
  }

  function SyncFailure(message, code, status) { var e = new Error(message); e.code = code; e.status = status; return e; }

  function call(method, path, body, state) {
    var headers = { "Content-Type": "application/json" };
    if (state) headers.Authorization = "Device " + state.profile_id + "." + state.device_id + "." + state.token;
    return fetch(path.indexOf("/api/") === 0 ? path : API + path, {
      method: method, headers: headers, body: body ? JSON.stringify(body) : undefined, credentials: "omit", cache: "no-store",
    }).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (data) {
        if (!r.ok) throw SyncFailure(data.error || ("Sync failed (" + r.status + ")"), data.code || "http", r.status);
        return data;
      });
    }, function () {
      if (typeof navigator !== "undefined" && navigator.onLine === false) {
        throw SyncFailure("You're offline - changes will sync when you're back online.", "offline", 0);
      }
      throw SyncFailure("Can't reach Mumineen Miqats right now - please try again in a moment.", "unreachable", 0);
    });
  }

  function onRevoked(e) {
    if (e && e.status === 401) {
      return turnOffLocally("This device was disconnected from sync" + (e.code === "revoked" ? " on another device." : ".")).then(function () { throw e; });
    }
    throw e;
  }

  function turnOffLocally(reason) {
    return store().setPref("sync_enabled", false).then(function () {
      return rawState();
    }).then(function (s) {
      memo = null; deviceKeyP = null;
      return Promise.all([store().deleteLocal("sync_meta", STATE), store().deleteLocal("sync_meta", DEVICE_KEY)]).then(function () {
        return store().putLocal("sync_meta", { id: "last_off", reason: reason || null, at: new Date().toISOString(),
          device_name: s && s.device_name });
      });
    }).then(function () {
      return store().pendingSync().then(function (q) { return q.length ? store().clearSyncQueue(q[q.length - 1].seq) : null; });
    });
  }

  // ------------------------------------------------------------------ push + pull

  function pushChanges(state, stats) {
    return store().pendingSync().then(function (queue) {
      if (!queue.length) return;
      var maxSeq = queue[queue.length - 1].seq, latest = {};
      queue.forEach(function (q) { latest[q.table + "\u0000" + q.record_id] = q; });
      var items = Object.keys(latest).map(function (k) { return latest[k]; })
        .filter(function (q) { return !(q.table === "user_preferences" && LOCAL_PREFS.indexOf(q.record_id) >= 0); });
      var chunks = [];
      for (var i = 0; i < items.length; i += 50) chunks.push(items.slice(i, i + 50));
      return chunks.reduce(function (p, chunk) {
        return p.then(function () { return pushChunk(state, chunk, stats, 0); });
      }, Promise.resolve()).then(function () { return store().clearSyncQueue(maxSeq); });
    });
  }

  function prepare(state, q) {
    return Promise.all([store().raw(q.table, q.record_id), syncId(q.table, q.record_id)]).then(function (r) {
      var rec = r[0], sid = r[1];
      if (!rec) return null;
      return store().getLocal("sync_meta", "rev:" + sid).then(function (rv) {
        return encrypt(state.key, sid, { t: q.table, r: rec }).then(function (e) {
          return { id: sid, base_rev: rv ? rv.rev : 0, iv: e.iv, ct: e.ct, _q: q, _rec: rec };
        });
      });
    });
  }

  function pushChunk(state, chunk, stats, attempt) {
    return Promise.all(chunk.map(function (q) { return prepare(state, q); })).then(function (prepared) {
      prepared = prepared.filter(Boolean);
      if (!prepared.length) return;
      var body = prepared.map(function (x) { return { id: x.id, base_rev: x.base_rev, iv: x.iv, ct: x.ct }; });
      return call("POST", "/push", { records: body }, state).then(function (res) {
        var retry = [];
        return Promise.all(res.results.map(function (r, i) {
          var mine = prepared[i];
          if (!r.conflict) { stats.pushed++; return store().putLocal("sync_meta", { id: "rev:" + r.id, rev: r.rev }); }
          stats.conflicts++;
          if (!r.ct) { retry.push(mine._q); return store().putLocal("sync_meta", { id: "rev:" + r.id, rev: r.rev }); }
          return decrypt(state.key, r.id, r.iv, r.ct).then(function (theirs) {
            return store().putLocal("sync_meta", { id: "rev:" + r.id, rev: r.rev }).then(function () {
              if (newer(mine._rec, theirs.r)) { retry.push(mine._q); return null; }  // our edit is newer: send it again
              return store().applyRemote(theirs.t, theirs.r);                          // theirs is newer: keep theirs
            });
          });
        })).then(function () {
          if (retry.length && attempt < 3) return pushChunk(state, retry, stats, attempt + 1);
        });
      });
    });
  }

  function pull(state, stats) {
    function page(since) {
      return call("GET", "/pull?since=" + since, null, state).then(function (res) {
        return res.records.reduce(function (p, rec) {
          return p.then(function () {
            return decrypt(state.key, rec.id, rec.iv, rec.ct).then(function (x) {
              if (P().DATA_TABLES.indexOf(x.t) < 0 || !x.r || !x.r.id) return;
              if (x.t === "user_preferences" && LOCAL_PREFS.indexOf(x.r.id) >= 0) return;
              return store().raw(x.t, x.r.id).then(function (mine) {
                if (!mine || newer(x.r, mine)) { stats.pulled++; return store().applyRemote(x.t, x.r); }
              });
            }, function () { stats.unreadable++; }).then(function () {
              return store().putLocal("sync_meta", { id: "rev:" + rec.id, rev: rec.rev });
            });
          });
        }, Promise.resolve()).then(function () {
          return patchState({ last_rev: res.rev }).then(function () { return res.more ? page(res.rev) : null; });
        });
      });
    }
    return page(state.last_rev || 0);
  }

  /** One full sync: upload local changes, then download others'. Resolves stats. */
  function syncNow() {
    if (running) return running;
    running = getState().then(function (state) {
      if (!state) return { enabled: false };
      var stats = { pushed: 0, pulled: 0, conflicts: 0, unreadable: 0 };
      return pushChanges(state, stats).then(function () { return pull(state, stats); }).then(function () {
        return patchState({ last_sync_at: new Date().toISOString(), last_error: null,
          conflicts: (state.conflicts || 0) + stats.conflicts }).then(function () { return stats; });
      }).catch(function (e) {
        return patchState({ last_error: e.message, last_error_at: new Date().toISOString() }).then(function () { return onRevoked(e); });
      });
    });
    var done = function () { running = null; };
    running.then(done, done);
    return running;
  }

  // ------------------------------------------------------------------ turn on / off

  function deviceName() {
    var ua = (global.navigator && navigator.userAgent) || "";
    var os = /iPhone/.test(ua) ? "iPhone" : /iPad/.test(ua) ? "iPad" : /Android/.test(ua) ? "Android" : /Mac OS X/.test(ua) ? "Mac"
      : /Windows/.test(ua) ? "Windows" : /Linux/.test(ua) ? "Linux" : "Device";
    var br = /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Firefox\//.test(ua) ? "Firefox" : /Safari\//.test(ua) ? "Safari" : "Browser";
    return os + " · " + br;
  }

  function start(credentials, name) {
    return putState({ profile_id: credentials.profile_id, device_id: credentials.device_id, token: credentials.token,
      key: credentials.key, device_name: name, last_rev: 0, conflicts: 0, created_at: new Date().toISOString() })
      .then(function () { return store().deleteLocal("sync_meta", "last_off"); })
      .then(function () { return store().setPref("sync_enabled", true); })
      .then(function () { return store().queueAll(); })
      .then(function () { return syncNow(); });
  }

  /** First device: make a new anonymous sync profile + key, then upload everything. */
  function enable(name) {
    name = name || deviceName();
    if (!subtle) return Promise.reject(SyncFailure("This browser can't encrypt data (it needs a secure https connection).", "crypto"));
    return call("POST", "/profiles", { device_name: name }).then(function (c) {
      return start({ profile_id: c.profile_id, device_id: c.device_id, token: c.token, key: newKey() }, name);
    });
  }

  /** Stop syncing on this device. everywhere=true also deletes the cloud copy for ALL devices. */
  function disable(everywhere) {
    return getState().then(function (state) {
      if (!state) return turnOffLocally();
      var req = everywhere ? call("DELETE", "/profiles/me", null, state) : call("DELETE", "/devices/" + state.device_id, null, state);
      return req.catch(function (e) { if (e.code !== "offline" && e.code !== "unreachable" && e.status !== 401) throw e; }).then(function () { return turnOffLocally(); });
    });
  }

  function status() {
    return Promise.all([rawState(), store().pendingSync(), store().getLocal("sync_meta", "last_off")]).then(function (r) {
      var s = r[0];
      return { enabled: !!s, device_name: s && s.device_name, last_sync_at: s && s.last_sync_at, last_error: s && s.last_error,
        conflicts: (s && s.conflicts) || 0, pending: s ? r[1].length : 0, last_off: r[2] };
    });
  }

  function devices() {
    return getState().then(function (s) { return s ? call("GET", "/devices", null, s).catch(onRevoked) : { devices: [] }; });
  }
  function revoke(deviceId) {
    return getState().then(function (s) { return call("DELETE", "/devices/" + encodeURIComponent(deviceId), null, s); });
  }

  // ------------------------------------------------------------------ pairing (ECDH P-256 -> HKDF -> AES-GCM key wrap)

  var ECDH = { name: "ECDH", namedCurve: "P-256" };

  function wrapKey(myPrivate, theirPubB64, pairingId) {
    return subtle.importKey("raw", unb64(theirPubB64), ECDH, false, []).then(function (pub) {
      return subtle.deriveBits({ name: "ECDH", public: pub }, myPrivate, 256);
    }).then(function (bits) {
      return subtle.importKey("raw", bits, "HKDF", false, ["deriveKey"]);
    }).then(function (hk) {
      return subtle.deriveKey({ name: "HKDF", hash: "SHA-256", salt: enc.encode(pairingId), info: enc.encode("mumineen-miqats-pair-v1") },
        hk, { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
    });
  }

  /** 6 digits both screens show, so a person can check they are pairing the right device. */
  function fingerprint(pubB64) {
    return subtle.digest("SHA-256", unb64(pubB64)).then(function (h) {
      var v = new DataView(h).getUint32(0) % 1000000;
      var s = ("000000" + v).slice(-6);
      return s.slice(0, 3) + " " + s.slice(3);
    });
  }

  // Device A (already syncing)
  function startPairing() { return getState().then(function (s) { return call("POST", "/pairings", {}, s); }); }
  function pairingStatus(id) { return getState().then(function (s) { return call("GET", "/pairings/" + id, null, s); }); }
  function cancelPairing(id) { return getState().then(function (s) { return call("DELETE", "/pairings/" + id, null, s).catch(function () {}); }); }
  function approve(id, joinerPub) {
    var mine;
    return Promise.all([getState(), subtle.generateKey(ECDH, false, ["deriveBits"])]).then(function (r) {
      var state = r[0];
      mine = r[1];
      return wrapKey(mine.privateKey, joinerPub, id).then(function (k) {
        var iv = randomBytes(12);
        return rawKey().then(function (raw) { return subtle.encrypt({ name: "AES-GCM", iv: iv }, k, unb64(raw)); }).then(function (wrapped) {
          return subtle.exportKey("raw", mine.publicKey).then(function (pub) {
            return call("POST", "/pairings/" + id + "/approve", { wrapped_key: b64(wrapped), wrap_iv: b64(iv), approver_pub: b64(pub) }, state);
          });
        });
      });
    });
  }

  // Device B (joining)
  var joining = null;  // {pairing_id, join_secret, keys, name}
  function join(code, name) {
    name = name || deviceName();
    if (!subtle) return Promise.reject(SyncFailure("This browser can't encrypt data (it needs a secure https connection).", "crypto"));
    return subtle.generateKey(ECDH, false, ["deriveBits"]).then(function (keys) {
      return subtle.exportKey("raw", keys.publicKey).then(function (pub) {
        var pubB64 = b64(pub);
        return call("POST", "/pair/join", { code: code, device_name: name, pub: pubB64 }).then(function (res) {
          joining = { pairing_id: res.pairing_id, join_secret: res.join_secret, keys: keys, name: name, expires_at: res.expires_at };
          return fingerprint(pubB64).then(function (fp) { return { fingerprint: fp, expires_at: res.expires_at }; });
        });
      });
    });
  }
  /** Resolves "waiting" until device A approves, then finishes pairing and syncs. */
  function checkJoin() {
    if (!joining) return Promise.reject(SyncFailure("Start pairing again.", "no_pairing"));
    var j = joining;
    return call("POST", "/pair/claim", { pairing_id: j.pairing_id, join_secret: j.join_secret }).then(function (res) {
      if (res.status !== "approved") return "waiting";
      return wrapKey(j.keys.privateKey, res.approver_pub, j.pairing_id).then(function (k) {
        return subtle.decrypt({ name: "AES-GCM", iv: unb64(res.wrap_iv) }, k, unb64(res.wrapped_key));
      }).then(function (raw) {
        joining = null;
        return start({ profile_id: res.profile_id, device_id: res.device_id, token: res.token, key: b64(raw) }, j.name);
      }).then(function () { return "done"; });
    }, function (e) { if (e.status === 410 || e.status === 403 || e.status === 404) joining = null; throw e; });
  }
  function cancelJoin() { joining = null; }

  global.MMSync = {
    enable: enable, disable: disable, syncNow: syncNow, status: status, devices: devices, revoke: revoke,
    startPairing: startPairing, pairingStatus: pairingStatus, cancelPairing: cancelPairing, approve: approve,
    join: join, checkJoin: checkJoin, cancelJoin: cancelJoin, fingerprint: fingerprint, deviceName: deviceName,
    // exposed for tests
    _encrypt: encrypt, _decrypt: decrypt, _newKey: newKey, _syncId: syncId, _newer: newer, _state: getState, LOCAL_PREFS: LOCAL_PREFS,
  };
})(typeof window !== "undefined" ? window : self);
