/* Mumineen Miqats - personal data, stored ONLY on this device (IndexedDB via Dexie).
 *
 * Nothing in this file talks to the server. Personal events, notes, reminders and
 * chats never leave the browser unless a later, opt-in feature (encrypted sync,
 * user-initiated AI questions) explicitly sends a specific piece.
 *
 * Every record has: id (UUID), created_at, updated_at, deleted_at (soft delete), version.
 *
 * Schema changes: append a new entry to SCHEMA (never edit an old one). Give it the
 * full `stores` definition and, if existing records need changing, an `upgrade(tx)`.
 * Dexie runs each missing step in order when the page opens the database.
 *
 * Exposes MMPersonal on window (pages) or self (the service worker).
 */
(function (global) {
  "use strict";

  var DB_NAME = "mumineen-miqats-personal";
  var BACKUP_FORMAT = "mumineen-miqats-personal-backup";
  var MAX_BACKUP_BYTES = 25 * 1024 * 1024;
  var MAX_RECORD_CHARS = 1024 * 1024;  // one record (e.g. a long note) - keeps the device store sane

  // Tables people's data lives in (sync_queue is internal bookkeeping, never backed up or exported).
  var DATA_TABLES = ["personal_events", "personal_notes", "reminders", "chat_sessions", "chat_messages", "user_preferences"];
  var META = ["id", "created_at", "updated_at", "deleted_at", "version"];

  // Indexes only - any other field can be stored without being listed. Booleans and
  // nulls can't be indexed in IndexedDB, so "enabled" / "deleted_at" are filtered in JS.
  var SCHEMA = [
    {
      version: 1,
      stores: {
        personal_events: "id, category, calendar_type, updated_at",
        personal_notes: "id, *tags, updated_at",
        reminders: "id, rule_type, updated_at",
        chat_sessions: "id, updated_at",
        chat_messages: "id, session_id, created_at",
        user_preferences: "id, updated_at",          // id = the preference key
        sync_queue: "++seq, table, record_id",      // filled only while cloud sync is turned on
      },
    },
    {
      // v2: device-only bookkeeping (never backed up, exported or synced):
      //  calendar_cache   - the public Misri month table and sponsor suggestions, for offline use
      //  notification_log - one row per reminder shown, so nothing is notified twice
      //  sync_meta        - sync credentials/key ("state") and each record's server revision ("rev:<id>")
      version: 2,
      stores: {
        calendar_cache: "id",
        notification_log: "id, sent_at",
        sync_meta: "id",
      },
    },
  ];
  var SCHEMA_VERSION = SCHEMA[SCHEMA.length - 1].version;

  // ------------------------------------------------------------------ errors

  function PersonalStoreError(code, message, cause) {
    var e = new Error(message);
    e.name = "PersonalStoreError";
    e.code = code;
    e.cause = cause;
    return e;
  }

  /** Turn browser / Dexie failures into a code + a sentence a person can act on. */
  function friendly(err) {
    if (err && err.name === "PersonalStoreError") return err;
    var name = (err && (err.name || (err.inner && err.inner.name))) || "";
    var inner = (err && err.inner && err.inner.name) || "";
    if (name === "QuotaExceededError" || inner === "QuotaExceededError") {
      return PersonalStoreError("quota", "Your device is out of storage space for this site. Free up space or delete old notes, then try again.", err);
    }
    if (name === "MissingAPIError" || name === "InvalidAccessError" || name === "SecurityError" ||
        (name === "UnknownError" && /not allowed|disabled/i.test(String(err.message)))) {
      return PersonalStoreError("unavailable", "This browser isn't letting the site save data (private browsing or blocked storage). Open it in a normal window to keep your personal data.", err);
    }
    if (name === "VersionError" || inner === "VersionError") {
      return PersonalStoreError("version", "Your data was saved by a newer version of this app. Reload the page to update.", err);
    }
    if (name === "DatabaseClosedError" || name === "OpenFailedError" || name === "InvalidStateError") {
      return PersonalStoreError("closed", "Couldn't open your personal data. Close other Mumineen Miqats tabs and reload.", err);
    }
    return PersonalStoreError("unknown", "Something went wrong saving your data: " + ((err && err.message) || err), err);
  }

  // ------------------------------------------------------------------ helpers

  function now() { return new Date().toISOString(); }

  function uuid() {
    var c = global.crypto;
    if (c && typeof c.randomUUID === "function") return c.randomUUID();
    var b = new Uint8Array(16);
    c.getRandomValues(b);
    b[6] = (b[6] & 0x0f) | 0x40;  // version 4
    b[8] = (b[8] & 0x3f) | 0x80;  // variant
    var h = Array.prototype.map.call(b, function (x) { return (x + 0x100).toString(16).slice(1); }).join("");
    return h.slice(0, 8) + "-" + h.slice(8, 12) + "-" + h.slice(12, 16) + "-" + h.slice(16, 20) + "-" + h.slice(20);
  }

  var UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

  function checkTable(table) {
    if (DATA_TABLES.indexOf(table) < 0) throw PersonalStoreError("table", "Unknown table: " + table);
  }

  /** The tables a write touches (its own table, plus what the sync queue check reads/writes), without repeats. */
  function txTables(db, table) {
    var names = [table, "user_preferences", "sync_queue"].filter(function (n, i, a) { return a.indexOf(n) === i; });
    return names.map(function (n) { return db.table(n); });
  }

  /** Plain JSON data only (no functions, dates become ISO strings), and not huge. */
  function cleanFields(fields) {
    var json;
    try { json = JSON.stringify(fields || {}); } catch (e) { throw PersonalStoreError("invalid", "That can't be saved (not plain data)."); }
    if (json.length > MAX_RECORD_CHARS) throw PersonalStoreError("too_large", "That's too large to save in one item (1 MB max).");
    var data = JSON.parse(json);
    if (!data || typeof data !== "object" || Array.isArray(data)) throw PersonalStoreError("invalid", "Expected an object.");
    META.forEach(function (k) { delete data[k]; });  // metadata is managed here, never by callers
    return data;
  }

  // ------------------------------------------------------------------ store

  function openStore(name, schema) {
    if (typeof global.Dexie !== "function") throw PersonalStoreError("unavailable", "Storage library didn't load. Check your connection and reload.");
    if (!global.indexedDB) throw PersonalStoreError("unavailable", "This browser doesn't support saving data on the device.");
    var db = new global.Dexie(name || DB_NAME);
    (schema || SCHEMA).forEach(function (step) {
      var v = db.version(step.version).stores(step.stores);
      if (step.upgrade) v.upgrade(step.upgrade);
    });
    return db;
  }

  function Store(db) { this.db = db; }

  Store.prototype.ready = function () {
    var db = this.db;
    return db.open().then(function () { return db; }, function (e) { throw friendly(e); });
  };

  Store.prototype._run = function (fn) {
    var self = this;
    return this.ready().then(function () { return fn(self.db); }).catch(function (e) { throw friendly(e); });
  };

  Store.prototype._queue = function (db, table, id, op) {
    // Cloud sync is opt-in and arrives in a later phase; until it's on, nothing is queued.
    return db.user_preferences.get("sync_enabled").then(function (p) {
      if (!p || p.value !== true || p.deleted_at) return null;
      return db.sync_queue.add({ table: table, record_id: id, op: op, queued_at: now() });
    });
  };

  /** New record; returns it (with id and metadata). */
  /** opts.id: a fixed id (UUID form) for records every device must share, e.g. the built-in reminders. */
  Store.prototype.create = function (table, fields, opts) {
    checkTable(table);
    if (table === "user_preferences") throw PersonalStoreError("table", "Use setPref() for preferences.");
    var fixed = opts && opts.id;
    if (fixed && !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(fixed)) throw PersonalStoreError("invalid", "Bad record id.");
    var self = this, data = cleanFields(fields), t = now();
    var rec = Object.assign(data, { id: fixed || uuid(), created_at: t, updated_at: t, deleted_at: null, version: 1 });
    return this._run(function (db) {
      return db.transaction("rw", txTables(db, table), function () {
        return db.table(table).add(rec).then(function () { return self._queue(db, table, rec.id, "put"); });
      }).then(function () { return rec; });
    });
  };

  /** One record, or null. Soft-deleted ones only with {includeDeleted: true}. */
  Store.prototype.get = function (table, id, opts) {
    checkTable(table);
    return this._run(function (db) {
      return db.table(table).get(id).then(function (r) {
        if (!r || (r.deleted_at && !(opts && opts.includeDeleted))) return null;
        return r;
      });
    });
  };

  /** All records in a table, newest change first. */
  Store.prototype.list = function (table, opts) {
    checkTable(table);
    opts = opts || {};
    return this._run(function (db) {
      return db.table(table).toArray().then(function (rows) {
        return rows
          .filter(function (r) { return opts.onlyDeleted ? !!r.deleted_at : (opts.includeDeleted || !r.deleted_at); })
          .sort(function (a, b) { return a.updated_at < b.updated_at ? 1 : a.updated_at > b.updated_at ? -1 : 0; });
      });
    });
  };

  /** Change some fields; bumps version + updated_at. */
  Store.prototype.update = function (table, id, patch) {
    checkTable(table);
    var self = this, changes = cleanFields(patch);
    return this._run(function (db) {
      return db.transaction("rw", txTables(db, table), function () {
        return db.table(table).get(id).then(function (r) {
          if (!r || r.deleted_at) throw PersonalStoreError("not_found", "That item no longer exists.");
          var next = Object.assign({}, r, changes, { updated_at: now(), version: (r.version || 0) + 1 });
          if (JSON.stringify(next).length > MAX_RECORD_CHARS) throw PersonalStoreError("too_large", "That's too large to save in one item (1 MB max).");
          return db.table(table).put(next).then(function () { return self._queue(db, table, id, "put"); }).then(function () { return next; });
        });
      });
    });
  };

  function setDeleted(store, table, id, deletedAt) {
    checkTable(table);
    return store._run(function (db) {
      return db.transaction("rw", txTables(db, table), function () {
        return db.table(table).get(id).then(function (r) {
          if (!r) throw PersonalStoreError("not_found", "That item no longer exists.");
          var next = Object.assign({}, r, { deleted_at: deletedAt, updated_at: now(), version: (r.version || 0) + 1 });
          return db.table(table).put(next).then(function () { return store._queue(db, table, id, "put"); }).then(function () { return next; });
        });
      });
    });
  }

  /** Soft delete: hidden everywhere, kept so it can be restored (and, later, so the delete can sync). */
  Store.prototype.remove = function (table, id) { return setDeleted(this, table, id, now()); };
  Store.prototype.restore = function (table, id) { return setDeleted(this, table, id, null); };

  /** Permanently drop soft-deleted records older than `days` (default 30). Returns how many. */
  Store.prototype.purgeDeleted = function (days) {
    var cutoff = new Date(Date.now() - (days == null ? 30 : days) * 86400000).toISOString();
    return this._run(function (db) {
      var total = 0;
      return Promise.all(DATA_TABLES.map(function (t) {
        return db.table(t).filter(function (r) { return !!r.deleted_at && r.deleted_at < cutoff; }).primaryKeys()
          .then(function (ids) { total += ids.length; return db.table(t).bulkDelete(ids); });
      })).then(function () { return total; });
    });
  };

  // ------------------------------------------------------------------ preferences (id = key)

  Store.prototype.getPref = function (key, fallback) {
    return this._run(function (db) {
      return db.user_preferences.get(String(key)).then(function (p) { return p && !p.deleted_at ? p.value : fallback; });
    });
  };

  Store.prototype.setPref = function (key, value) {
    key = String(key);
    var self = this, v = cleanFields({ value: value }).value, t = now();
    return this._run(function (db) {
      return db.transaction("rw", db.user_preferences, db.sync_queue, function () {
        return db.user_preferences.get(key).then(function (p) {
          var rec = p ? Object.assign({}, p, { value: v, updated_at: t, deleted_at: null, version: (p.version || 0) + 1 })
                      : { id: key, value: v, created_at: t, updated_at: t, deleted_at: null, version: 1 };
          return db.user_preferences.put(rec).then(function () { return self._queue(db, "user_preferences", key, "put"); });
        });
      });
    });
  };

  // ------------------------------------------------------------------ overview

  /** {table: {active, deleted}} */
  Store.prototype.counts = function () {
    return this._run(function (db) {
      var out = {};
      return Promise.all(DATA_TABLES.map(function (t) {
        return db.table(t).toArray().then(function (rows) {
          var deleted = rows.filter(function (r) { return !!r.deleted_at; }).length;
          out[t] = { active: rows.length - deleted, deleted: deleted };
        });
      })).then(function () { return out; });
    });
  };

  // ------------------------------------------------------------------ backup / restore

  /** Everything (including soft-deleted items, so a restore is exact). Not encrypted. */
  Store.prototype.exportBackup = function () {
    return this._run(function (db) {
      var tables = {};
      return Promise.all(DATA_TABLES.map(function (t) {
        return db.table(t).toArray().then(function (rows) { tables[t] = rows; });
      })).then(function () {
        return { format: BACKUP_FORMAT, schema_version: SCHEMA_VERSION, exported_at: now(), tables: tables };
      });
    });
  };

  /** Throws a PersonalStoreError("invalid_backup") explaining what's wrong. */
  function validateBackup(b) {
    function bad(msg) { throw PersonalStoreError("invalid_backup", "This isn't a valid Mumineen Miqats backup: " + msg); }
    if (!b || typeof b !== "object" || b.format !== BACKUP_FORMAT) bad("unknown file format.");
    if (typeof b.schema_version !== "number" || b.schema_version < 1) bad("missing version.");
    if (b.schema_version > SCHEMA_VERSION) bad("it was made by a newer version of the app - reload this page to update first.");
    if (!b.tables || typeof b.tables !== "object") bad("no data.");
    Object.keys(b.tables).forEach(function (t) {
      if (DATA_TABLES.indexOf(t) < 0) bad("unexpected section \"" + t + "\".");
      if (!Array.isArray(b.tables[t])) bad("section \"" + t + "\" isn't a list.");
      b.tables[t].forEach(function (r, i) {
        var where = t + " #" + (i + 1);
        if (!r || typeof r !== "object" || Array.isArray(r)) bad(where + " isn't an item.");
        var idOk = t === "user_preferences" ? (typeof r.id === "string" && r.id.length > 0 && r.id.length <= 100) : UUID_RE.test(String(r.id));
        if (!idOk) bad(where + " has a bad id.");
        if (typeof r.version !== "number" || r.version < 1) bad(where + " has a bad version.");
        if (typeof r.created_at !== "string" || typeof r.updated_at !== "string" || isNaN(Date.parse(r.updated_at))) bad(where + " has bad dates.");
        if (r.deleted_at != null && (typeof r.deleted_at !== "string" || isNaN(Date.parse(r.deleted_at)))) bad(where + " has a bad delete date.");
        if (JSON.stringify(r).length > MAX_RECORD_CHARS) bad(where + " is too large.");
      });
    });
    return true;
  }

  /** Newer copy of the same record wins: higher version, then later updated_at. */
  function newer(a, b) {
    if (a.version !== b.version) return a.version > b.version;
    return a.updated_at > b.updated_at;
  }

  /**
   * Bring a backup in. mode "merge" (default): keep what's here, add what's missing, and
   * take the backup's copy only where it's newer. mode "replace": this device ends up
   * exactly like the backup. Returns {added, updated, kept}.
   */
  Store.prototype.importBackup = function (backup, opts) {
    var mode = (opts && opts.mode) === "replace" ? "replace" : "merge";
    validateBackup(backup);
    var stats = { added: 0, updated: 0, kept: 0 };
    return this._run(function (db) {
      var tables = DATA_TABLES.map(function (t) { return db.table(t); });
      return db.transaction("rw", tables, function () {
        return Promise.all(DATA_TABLES.map(function (t) {
          var incoming = (backup.tables[t] || []).map(function (r) { return Object.assign({}, r, { deleted_at: r.deleted_at || null }); });
          var table = db.table(t);
          if (mode === "replace") {
            return table.clear().then(function () { stats.added += incoming.length; return table.bulkPut(incoming); });
          }
          return table.bulkGet(incoming.map(function (r) { return r.id; })).then(function (existing) {
            var puts = [];
            incoming.forEach(function (r, i) {
              var cur = existing[i];
              if (!cur) { stats.added++; puts.push(r); }
              else if (newer(r, cur)) { stats.updated++; puts.push(r); }
              else stats.kept++;
            });
            return table.bulkPut(puts);
          });
        }));
      }).then(function () { return stats; });
    });
  };

  /** Read + validate + import a backup File chosen by the person. */
  Store.prototype.importBackupFile = function (file, opts) {
    var self = this;
    if (!file) return Promise.reject(PersonalStoreError("invalid_backup", "Choose a backup file first."));
    if (file.size > MAX_BACKUP_BYTES) return Promise.reject(PersonalStoreError("invalid_backup", "That file is too large to be a backup (25 MB max)."));
    return file.text().then(function (text) {
      var data;
      try { data = JSON.parse(text); } catch (e) { throw PersonalStoreError("invalid_backup", "This isn't a valid Mumineen Miqats backup: the file isn't JSON."); }
      return self.importBackup(data, opts);
    });
  };

  // ------------------------------------------------------------------ clear + storage

  // ------------------------------------------------------------------ device-only tables

  var LOCAL_TABLES = ["calendar_cache", "notification_log", "sync_meta"];

  Store.prototype.getLocal = function (table, id) {
    if (LOCAL_TABLES.indexOf(table) < 0) throw PersonalStoreError("table", "Unknown table: " + table);
    return this._run(function (db) { return db.table(table).get(id).then(function (r) { return r || null; }); });
  };

  Store.prototype.putLocal = function (table, rec) {
    if (LOCAL_TABLES.indexOf(table) < 0) throw PersonalStoreError("table", "Unknown table: " + table);
    return this._run(function (db) { return db.table(table).put(rec); });
  };

  Store.prototype.deleteLocal = function (table, id) {
    if (LOCAL_TABLES.indexOf(table) < 0) throw PersonalStoreError("table", "Unknown table: " + table);
    return this._run(function (db) { return db.table(table).delete(id); });
  };

  /** Records "id -> true" in notification_log unless already there. Resolves true only the first time. */
  Store.prototype.claimNotification = function (key, info) {
    return this._run(function (db) {
      return db.transaction("rw", db.notification_log, function () {
        return db.notification_log.get(key).then(function (r) {
          if (r) return false;
          return db.notification_log.put(Object.assign({ id: key, sent_at: now() }, info || {})).then(function () { return true; });
        });
      });
    });
  };

  /** Change fields WITHOUT a new version or a sync entry - for device-only details such as
   *  a reminder's last-notified time, which would otherwise ping-pong between devices. */
  Store.prototype.touch = function (table, id, patch) {
    checkTable(table);
    var changes = cleanFields(patch);
    return this._run(function (db) {
      return db.table(table).get(id).then(function (r) {
        if (!r) return null;
        var next = Object.assign({}, r, changes);
        return db.table(table).put(next).then(function () { return next; });
      });
    });
  };

  /** A record that came from sync: stored as-is (metadata included), not queued again. */
  Store.prototype.applyRemote = function (table, rec) {
    checkTable(table);
    if (!rec || typeof rec !== "object" || !rec.id) return Promise.reject(PersonalStoreError("invalid", "Bad synced record."));
    return this._run(function (db) { return db.table(table).put(Object.assign({}, rec, { deleted_at: rec.deleted_at || null })); });
  };

  /** Raw record including soft-deleted ones and metadata (for sync). */
  Store.prototype.raw = function (table, id) {
    checkTable(table);
    return this._run(function (db) { return db.table(table).get(id).then(function (r) { return r || null; }); });
  };

  /** Pending sync entries, oldest first. */
  Store.prototype.pendingSync = function () {
    return this._run(function (db) { return db.sync_queue.orderBy("seq").toArray(); });
  };

  Store.prototype.clearSyncQueue = function (upToSeq) {
    return this._run(function (db) { return db.sync_queue.where("seq").belowOrEqual(upToSeq).delete(); });
  };

  /** Queue every record (used when sync is first turned on, so existing data uploads). */
  Store.prototype.queueAll = function () {
    return this._run(function (db) {
      var t = now();
      return db.transaction("rw", DATA_TABLES.map(function (n) { return db.table(n); }).concat([db.sync_queue]), function () {
        return Promise.all(DATA_TABLES.map(function (name) {
          return db.table(name).toCollection().primaryKeys().then(function (ids) {
            return db.sync_queue.bulkAdd(ids.map(function (id) { return { table: name, record_id: id, op: "put", queued_at: t }; }));
          });
        }));
      });
    });
  };

  /** Delete the whole personal database on this device, then start empty. */
  Store.prototype.clearAll = function () {
    var db = this.db;
    return db.delete().then(function () { return db.open(); }).then(function () { return true; }, function (e) { throw friendly(e); });
  };

  /** {usage, quota, persisted} in bytes; nulls where the browser doesn't say. */
  function storageInfo() {
    var s = global.navigator && global.navigator.storage;
    if (!s || !s.estimate) return Promise.resolve({ usage: null, quota: null, persisted: null });
    return Promise.all([s.estimate(), s.persisted ? s.persisted() : Promise.resolve(null)]).then(function (r) {
      return { usage: r[0].usage == null ? null : r[0].usage, quota: r[0].quota == null ? null : r[0].quota, persisted: r[1] };
    }, function () { return { usage: null, quota: null, persisted: null }; });
  }

  /** Ask the browser not to clear this site's data when space runs low. Resolves true/false. */
  function requestPersistence() {
    var s = global.navigator && global.navigator.storage;
    if (!s || !s.persist) return Promise.resolve(false);
    return s.persist().catch(function () { return false; });
  }

  // ------------------------------------------------------------------ public

  var defaultStore = null;

  global.MMPersonal = {
    DB_NAME: DB_NAME,
    SCHEMA: SCHEMA,
    SCHEMA_VERSION: SCHEMA_VERSION,
    DATA_TABLES: DATA_TABLES.slice(),
    LOCAL_TABLES: LOCAL_TABLES.slice(),
    BACKUP_FORMAT: BACKUP_FORMAT,
    /** The store for this device's personal data (opened lazily). */
    store: function () {
      if (!defaultStore) defaultStore = new Store(openStore(DB_NAME, SCHEMA));
      return defaultStore;
    },
    /** For tests and migrations: a store on another database name / schema. */
    openStore: function (name, schema) { return new Store(openStore(name, schema)); },
    uuid: uuid,
    validateBackup: validateBackup,
    storageInfo: storageInfo,
    requestPersistence: requestPersistence,
    friendly: friendly,
  };
})(typeof window !== "undefined" ? window : self);
