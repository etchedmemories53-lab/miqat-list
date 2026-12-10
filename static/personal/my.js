/* "My data" page: what's saved on this device, backup / restore, delete everything.
 * Uses window.MMPersonal (db.js). Nothing here sends personal data anywhere. */
(function () {
  "use strict";

  var root = document.querySelector("[data-my]");
  if (!root) return;

  var LABELS = {
    personal_events: "My calendar events",
    personal_notes: "My notes",
    reminders: "Amal reminders",
    chat_sessions: "Ask My Planner chats",
    chat_messages: "Chat messages",
    user_preferences: "Settings",
  };

  var errBox = root.querySelector("[data-error]");
  var okBox = root.querySelector("[data-ok]");

  function showError(e) {
    var err = window.MMPersonal ? window.MMPersonal.friendly(e) : e;
    errBox.textContent = (err && err.message) || String(err);
    errBox.hidden = false;
    okBox.hidden = true;
  }
  function showOk(msg) {
    okBox.textContent = msg;
    okBox.hidden = false;
    errBox.hidden = true;
  }
  function set(sel, text) { var el = root.querySelector(sel); if (el) el.textContent = text; }

  function bytes(n) {
    if (n == null) return "unknown";
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + " MB";
    return (n / 1024 / 1024 / 1024).toFixed(1) + " GB";
  }

  var store;
  try {
    store = window.MMPersonal.store();
  } catch (e) {
    set("[data-state]", "Not available");
    showError(e);
    root.querySelectorAll("button, input").forEach(function (b) { b.disabled = true; });
    return;
  }

  function refresh() {
    return store.ready().then(function () {
      set("[data-state]", "On this device only");
      root.querySelector("[data-state]").classList.add("ok");
      return Promise.all([store.counts(), window.MMPersonal.storageInfo()]);
    }).then(function (r) {
      var counts = r[0], info = r[1];
      var body = root.querySelector("[data-counts] tbody");
      body.innerHTML = "";
      Object.keys(LABELS).forEach(function (t) {
        var c = counts[t] || { active: 0, deleted: 0 };
        var tr = document.createElement("tr");
        var a = document.createElement("td"); a.textContent = LABELS[t];
        var b = document.createElement("td"); b.textContent = c.active + (c.deleted ? "  (+" + c.deleted + " deleted)" : "");
        b.dataset.count = t;
        tr.appendChild(a); tr.appendChild(b); body.appendChild(tr);
      });
      if (window.MMSync) window.MMSync.status().then(function (st) {
        set("[data-sync-state]", st.enabled ? "On (encrypted) · last synced " + (st.last_sync_at ? new Date(st.last_sync_at).toLocaleString() : "not yet") : "Off");
      }).catch(function () {});
      set("[data-usage]", info.usage == null ? "unknown" : bytes(info.usage) + (info.quota ? " of " + bytes(info.quota) + " available" : ""));
      var persistBtn = root.querySelector("[data-persist]");
      if (info.persisted === true) { set("[data-persisted]", "Yes"); persistBtn.hidden = true; }
      else if (info.persisted === false) { set("[data-persisted]", "Not yet"); persistBtn.hidden = false; }
      else { set("[data-persisted]", "Not supported by this browser"); persistBtn.hidden = true; }
    }).catch(function (e) {
      set("[data-state]", "Not available");
      showError(e);
    });
  }

  root.querySelector("[data-persist]").addEventListener("click", function () {
    window.MMPersonal.requestPersistence().then(function (ok) {
      if (ok) showOk("Done - your browser will keep this data even when space runs low.");
      else showError(new Error("Your browser decided not to protect the data right now. It usually agrees after you use the site more, or after you add it to your home screen."));
      refresh();
    });
  });

  root.querySelector("[data-backup]").addEventListener("click", function () {
    store.exportBackup().then(function (backup) {
      var blob = new Blob([JSON.stringify(backup, null, 2)], { type: "application/json" });
      var a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "mumineen-miqats-backup-" + new Date().toISOString().slice(0, 10) + ".json";
      document.body.appendChild(a);
      a.click();
      setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
      showOk("Backup downloaded. Keep the file somewhere private - it isn't encrypted.");
    }).catch(showError);
  });

  root.querySelector("[data-restore]").addEventListener("submit", function (e) {
    e.preventDefault();
    var form = e.target;
    var file = form.querySelector("input[type=file]").files[0];
    var mode = (form.querySelector("input[name=mode]:checked") || {}).value || "merge";
    if (mode === "replace" && !window.confirm("Replace everything on this device with the backup? Anything not in the backup will be removed.")) return;
    store.importBackupFile(file, { mode: mode }).then(function (s) {
      showOk("Restored: " + s.added + " added, " + s.updated + " updated" + (s.kept ? ", " + s.kept + " already up to date" : "") + ".");
      form.reset();
      refresh();
    }).catch(showError);
  });

  root.querySelector("[data-clear]").addEventListener("click", function () {
    if (!window.confirm("Delete ALL your personal events, notes, reminders and chats on this device? This can't be undone. Download a backup first if you might need them.")) return;
    store.clearAll().then(function () {
      showOk("All personal data on this device was deleted.");
      refresh();
    }).catch(showError);
  });

  refresh();
  document.addEventListener("mm:remote-changes", refresh);
  // (the offline worker is registered by common.js)
})();
