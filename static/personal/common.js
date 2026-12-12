/* Shared start-up for every /my/ page (MMMy): opens the device store, loads the Misri
 * month table, adds the built-in Amal reminders, registers the offline/notification
 * worker, shows the status line (on this device / synced / pending), checks reminders
 * every minute while a page is open, and syncs in the background when sync is on.
 * Also the push-notification client (MMPush). */
(function () {
  "use strict";

  var store, readyP, syncTimer = null;

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $all(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }
  function el(tag, attrs, children) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") n.textContent = attrs[k];
      else if (k === "class") n.className = attrs[k];
      else if (k.indexOf("on") === 0 && typeof attrs[k] === "function") n.addEventListener(k.slice(2), attrs[k]);
      else if (attrs[k] === true) n.setAttribute(k, "");
      else if (attrs[k] !== false && attrs[k] != null) n.setAttribute(k, attrs[k]);
    });
    (children || []).forEach(function (c) { if (c != null) n.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return n;
  }

  function flash(msg, isError) {
    var box = $("[data-my-flash]");
    if (!box) { if (isError) alert(msg); return; }
    box.textContent = msg;
    box.className = "flash" + (isError ? " error" : "");
    box.hidden = false;
    clearTimeout(flash._t);
    if (!isError) flash._t = setTimeout(function () { box.hidden = true; }, 5000);
  }
  function fail(e) {
    var err = window.MMPersonal ? window.MMPersonal.friendly(e) : e;
    flash((err && err.message) || String(err), true);
  }

  function ago(iso) {
    if (!iso) return "never";
    var s = Math.round((Date.now() - Date.parse(iso)) / 1000);
    if (s < 60) return "just now";
    if (s < 3600) return Math.round(s / 60) + " min ago";
    if (s < 86400) return Math.round(s / 3600) + " h ago";
    return new Date(iso).toLocaleDateString();
  }

  // ------------------------------------------------------------------ status line

  function renderStatus() {
    var box = $("[data-my-status]");
    if (!box || !window.MMSync) return Promise.resolve();
    return window.MMSync.status().then(function (s) {
      box.innerHTML = "";
      if (!s.enabled) {
        box.appendChild(el("span", { class: "my-pill ok", text: "🔒 On this device only" }));
      } else {
        box.appendChild(el("span", { class: "my-pill ok", text: "☁️ Encrypted sync on" }));
        box.appendChild(el("span", { class: "muted small", text: "Last synced " + ago(s.last_sync_at) +
          (s.pending ? " · " + s.pending + " change" + (s.pending === 1 ? "" : "s") + " waiting" : "") }));
        if (s.last_error) box.appendChild(el("span", { class: "my-pill warn", text: s.last_error }));
      }
      if (s.last_off && s.last_off.reason) box.appendChild(el("span", { class: "my-pill warn", text: s.last_off.reason }));
    }).catch(function () {});
  }

  // ------------------------------------------------------------------ sync + push wake-ups after changes

  function scheduleSync(delay) {
    clearTimeout(syncTimer);
    syncTimer = setTimeout(function () {
      if (!window.MMSync || !navigator.onLine) return renderStatus();
      window.MMSync.syncNow().then(function (st) {
        if (st && st.pulled) {
          // Reminders changed on another device: send this device's new wake-up times too.
          MMPush.refreshWakes().catch(function () {});
          document.dispatchEvent(new CustomEvent("mm:remote-changes", { detail: st }));
        }
      }).catch(function () {}).then(renderStatus);
    }, delay == null ? 2500 : delay);
  }

  /** Pages call this after saving anything. */
  function changed() {
    scheduleSync();
    MMPush.refreshWakes().catch(function () {});
    checkReminders();
  }

  // ------------------------------------------------------------------ reminders while a page is open

  function showNotification(it) {
    var url = it.kind === "event" ? "/my/calendar#event=" + it.ref_id : "/my/reminders";
    var banner = $("[data-due]");
    if (banner) {
      banner.hidden = false;
      banner.appendChild(el("div", { class: "due-item" }, [el("b", { text: "🔔 " + it.title }), " ", el("span", { text: it.body })]));
    }
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    return navigator.serviceWorker && navigator.serviceWorker.getRegistration("/my/").then(function (reg) {
      if (reg) return reg.showNotification(it.title, { body: it.body, tag: it.key, icon: "/static/icon-192.png", data: { url: url } });
      try { new Notification(it.title, { body: it.body, tag: it.key }); } catch (e) {}
    });
  }

  function checkReminders() {
    if (!store || !window.MMReminders || !window.MMCal.haveTable()) return Promise.resolve([]);
    return window.MMReminders.notifyDue(store, showNotification).catch(function () { return []; });
  }

  // ------------------------------------------------------------------ push (MMPush)

  function b64urlToBytes(s) {
    var pad = "=".repeat((4 - (s.length % 4)) % 4), raw = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
    var out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }

  var MMPush = {
    supported: function () { return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window; },
    config: function () { return fetch("/api/v1/push/config").then(function (r) { return r.json(); }); },
    state: function () { return store.getLocal("sync_meta", "push"); },
    wakes: function () {
      return Promise.all([store.list("reminders"), store.list("personal_events")]).then(function (r) {
        return window.MMReminders.wakeTimes(r[0], r[1], Date.now(), 30);
      });
    },
    /** topics: {reminders, miqaat, announcements} */
    enable: function (topics) {
      if (!MMPush.supported()) return Promise.reject(new Error("This browser can't receive notifications. On iPhone, add the site to your Home Screen first (Share → Add to Home Screen), then open it from there."));
      return MMPush.config().then(function (cfg) {
        if (!cfg.enabled) throw new Error("Notifications from the server aren't switched on yet. Reminders still show while a My page is open.");
        return Notification.requestPermission().then(function (perm) {
          if (perm !== "granted") throw new Error("Notifications are blocked for this site. Allow them in your browser's site settings, then try again.");
          return navigator.serviceWorker.ready;
        }).then(function () {
          return navigator.serviceWorker.getRegistration("/my/");
        }).then(function (reg) {
          if (!reg) throw new Error("Reload the page and try again.");
          return reg.pushManager.getSubscription().then(function (s) {
            return s || reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64urlToBytes(cfg.public_key) });
          });
        }).then(function (sub) {
          return (topics.reminders ? MMPush.wakes() : Promise.resolve([])).then(function (wakes) {
            return fetch("/api/v1/push/subscriptions", {
              method: "POST", headers: { "Content-Type": "application/json" }, credentials: "omit",
              body: JSON.stringify({ subscription: sub.toJSON(), tz: window.MMCal.deviceZone(), wakes: wakes,
                topics: { miqaat: !!topics.miqaat, announcements: !!topics.announcements } }),
            });
          });
        }).then(function (r) {
          return r.json().then(function (d) { if (!r.ok) throw new Error(d.error || "Couldn't turn on notifications."); return d; });
        }).then(function (d) {
          return store.putLocal("sync_meta", { id: "push", sid: d.id, token: d.token, topics: topics, at: new Date().toISOString() });
        });
      });
    },
    update: function (topics) {
      return MMPush.state().then(function (st) {
        if (!st) return MMPush.enable(topics);
        return (topics.reminders ? MMPush.wakes() : Promise.resolve([])).then(function (wakes) {
          return fetch("/api/v1/push/subscriptions/" + st.sid, {
            method: "PUT", headers: { "Content-Type": "application/json" }, credentials: "omit",
            body: JSON.stringify({ token: st.token, tz: window.MMCal.deviceZone(), wakes: wakes,
              topics: { miqaat: !!topics.miqaat, announcements: !!topics.announcements } }),
          }).then(function (r) {
            if (r.status === 404) { return store.deleteLocal("sync_meta", "push").then(function () { return MMPush.enable(topics); }); }
            return store.putLocal("sync_meta", Object.assign(st, { topics: topics }));
          });
        });
      });
    },
    /** Send the next reminder TIMES (no text) so the device is woken while the app is closed. */
    refreshWakes: function () {
      if (!store) return Promise.resolve();
      return MMPush.state().then(function (st) {
        if (!st || !st.topics || !st.topics.reminders) return;
        return MMPush.wakes().then(function (wakes) {
          return fetch("/api/v1/push/subscriptions/" + st.sid, {
            method: "PUT", headers: { "Content-Type": "application/json" }, credentials: "omit",
            body: JSON.stringify({ token: st.token, tz: window.MMCal.deviceZone(), wakes: wakes }),
          });
        });
      });
    },
    disable: function () {
      return MMPush.state().then(function (st) {
        var p = st ? fetch("/api/v1/push/subscriptions/" + st.sid, { method: "DELETE", headers: { "Content-Type": "application/json" },
          credentials: "omit", body: JSON.stringify({ token: st.token }) }).catch(function () {}) : Promise.resolve();
        return p.then(function () { return store.deleteLocal("sync_meta", "push"); }).then(function () {
          return navigator.serviceWorker && navigator.serviceWorker.getRegistration("/my/");
        }).then(function (reg) {
          return reg && reg.pushManager.getSubscription().then(function (s) { return s && s.unsubscribe(); });
        });
      });
    },
  };

  // ------------------------------------------------------------------ start

  function ready() {
    if (readyP) return readyP;
    readyP = new Promise(function (resolve, reject) {
      try { store = window.MMPersonal.store(); } catch (e) { reject(e); return; }
      resolve(store.ready());
    }).then(function () {
      return window.MMCal.load(store).then(function (r) {
        if (r && r.changed) {  // the calendar was corrected: recompute every reminder's next time
          return store.list("reminders").then(function (rems) { return window.MMReminders.refreshNext(store, rems, Date.now()); })
            .then(function () { flash("Misri calendar dates were updated - reminders were recalculated."); });
        }
      }, function (e) { flash(e.message, true); });
    }).then(function () {
      return window.MMReminders.ensureBuiltIns(store).catch(function () {});
    }).then(function () { return store; });
    readyP.catch(fail);
    return readyP;
  }

  window.MMMy = { ready: ready, el: el, $: $, $all: $all, flash: flash, fail: fail, ago: ago, changed: changed,
    renderStatus: renderStatus, checkReminders: checkReminders, scheduleSync: scheduleSync };
  window.MMPush = MMPush;

  document.addEventListener("DOMContentLoaded", function () {
    ready().then(function () {
      renderStatus();
      checkReminders();
      setInterval(checkReminders, 60000);
      scheduleSync(500);
      setInterval(function () { scheduleSync(0); }, 5 * 60000);
      window.addEventListener("online", function () { scheduleSync(0); });
      MMPush.refreshWakes().catch(function () {});
    }).catch(function () {});
    var root = document.querySelector("[data-sw]");
    if (root && "serviceWorker" in navigator) {
      navigator.serviceWorker.register(root.dataset.sw, { scope: "/my/" }).catch(function () { /* optional */ });
    }
  });
})();
