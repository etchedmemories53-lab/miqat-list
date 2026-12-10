/* Settings & Sync: encrypted sync on/off, connected devices, QR pairing (both sides),
 * notifications, and the Ask My Planner AI switch. */
(function () {
  "use strict";

  var M = window.MMMy, S = window.MMSync, el = M.el;
  var page = M.$("[data-settings-page]");
  if (!page) return;
  var store;

  function msg(sel, text, isError) {
    var b = M.$(sel);
    b.textContent = text;
    b.className = "flash" + (isError ? " error" : "");
    b.hidden = !text;
  }

  // ------------------------------------------------------------------ sync status + devices

  function render() {
    return S.status().then(function (s) {
      M.$("[data-sync-off]").hidden = s.enabled;
      M.$("[data-sync-on]").hidden = !s.enabled;
      M.renderStatus();
      if (!s.enabled) return;
      M.$("[data-sync-device]").textContent = s.device_name || "This device";
      M.$("[data-sync-last]").textContent = s.last_sync_at ? new Date(s.last_sync_at).toLocaleString() + " (" + M.ago(s.last_sync_at) + ")" : "not yet";
      M.$("[data-sync-pending]").textContent = String(s.pending);
      M.$("[data-sync-conflicts]").textContent = String(s.conflicts);
      return renderDevices();
    });
  }

  function renderDevices() {
    var ul = M.$("[data-devices]");
    return S.devices().then(function (res) {
      ul.innerHTML = "";
      res.devices.forEach(function (d) {
        ul.appendChild(el("li", { class: "my-item" }, [
          el("span", { class: "my-item-icon", text: d.this_device ? "📱" : "💻" }),
          el("span", { class: "my-item-main" }, [
            el("b", { text: d.name + (d.this_device ? " (this device)" : "") }),
            el("span", { class: "muted small", text: "Connected " + new Date(d.created_at).toLocaleDateString() + " · last active " + M.ago(d.last_seen) }),
          ]),
          d.this_device ? null : el("button", { type: "button", class: "btn ghost small", text: "Disconnect", onclick: function () {
            if (!confirm("Disconnect “" + d.name + "”? It stops syncing right away. (Data already on it stays there until it's deleted on that device.)")) return;
            S.revoke(d.id).then(function () { M.flash("Disconnected " + d.name + "."); renderDevices(); }).catch(M.fail);
          } }),
        ]));
      });
    }).catch(function (e) { ul.innerHTML = ""; ul.appendChild(el("li", { class: "muted", text: e.message })); });
  }

  M.$("[data-sync-enable]").addEventListener("click", function (e) {
    e.target.disabled = true;
    S.enable().then(function (st) { M.flash("Sync is on. " + (st && st.pushed ? st.pushed + " items uploaded, encrypted." : "")); return render(); })
      .catch(M.fail).then(function () { e.target.disabled = false; });
  });
  M.$("[data-sync-now]").addEventListener("click", function () {
    S.syncNow().then(function (st) { M.flash("Synced: " + st.pushed + " up, " + st.pulled + " down."); return render(); }).catch(function (e) { M.fail(e); render(); });
  });
  M.$("[data-sync-off-btn]").addEventListener("click", function () {
    if (!confirm("Stop syncing on this device? Your data stays on this device; other devices keep syncing.")) return;
    S.disable(false).then(function () { M.flash("Sync is off on this device."); return render(); }).catch(M.fail);
  });
  M.$("[data-sync-delete]").addEventListener("click", function () {
    if (!confirm("Delete the encrypted cloud copy and disconnect ALL devices? Data on each device stays there.")) return;
    S.disable(true).then(function () { M.flash("The cloud copy was deleted and sync is off."); return render(); }).catch(M.fail);
  });

  // ------------------------------------------------------------------ pairing: this device adds another

  var pairDialog = M.$("[data-pair-dialog]"), pairing = null, pairTimer = null, tick = null;

  function stopPairing() {
    clearInterval(pairTimer); clearInterval(tick); pairTimer = tick = null;
  }

  function showStep(step) { M.$all("[data-pair-step]").forEach(function (s) { s.hidden = s.dataset.pairStep !== step; }); }

  function drawQr(text) {
    var box = M.$("[data-qr]");
    box.innerHTML = "";
    if (typeof window.qrcode !== "function") { box.textContent = text; return; }
    var qr = window.qrcode(0, "M");
    qr.addData(text);
    qr.make();
    box.innerHTML = qr.createSvgTag({ cellSize: 5, margin: 2, scalable: true, alt: "QR code to pair a device" });
  }

  M.$("[data-pair-start]").addEventListener("click", function () {
    msg("[data-pair-msg]", "");
    showStep("code");
    S.startPairing().then(function (p) {
      pairing = p;
      M.$("[data-pair-code]").textContent = p.code;
      drawQr(location.origin + "/my/settings#pair=" + p.code);
      pairDialog.showModal();
      var end = Date.parse(p.expires_at);
      tick = setInterval(function () {
        var left = Math.max(0, Math.round((end - Date.now()) / 1000));
        M.$("[data-pair-expiry]").textContent = Math.floor(left / 60) + ":" + ("0" + (left % 60)).slice(-2);
        if (!left) { stopPairing(); msg("[data-pair-msg]", "This code expired. Close and make a new one.", true); }
      }, 1000);
      pairTimer = setInterval(function () {
        S.pairingStatus(p.pairing_id).then(function (st) {
          if (st.status !== "joined") return;
          clearInterval(pairTimer);
          pairing.pub = st.pub;
          M.$("[data-joiner-name]").textContent = st.device_name || "A device";
          return S.fingerprint(st.pub).then(function (fp) { M.$("[data-joiner-fp]").textContent = fp; showStep("approve"); });
        }).catch(function (e) { stopPairing(); msg("[data-pair-msg]", e.message, true); });
      }, 2000);
    }).catch(M.fail);
  });

  M.$("[data-pair-approve]").addEventListener("click", function (e) {
    e.target.disabled = true;
    S.approve(pairing.pairing_id, pairing.pub).then(function () {
      stopPairing();
      showStep("none");
      msg("[data-pair-msg]", "Connected! The new device is downloading your data now.");
      renderDevices();
    }).catch(function (err) { msg("[data-pair-msg]", err.message, true); }).then(function () { e.target.disabled = false; });
  });
  M.$("[data-pair-reject]").addEventListener("click", function () {
    stopPairing();
    if (pairing) S.cancelPairing(pairing.pairing_id);
    showStep("none");
    msg("[data-pair-msg]", "Not connected. The code can't be used again.");
  });
  M.$("[data-pair-close]").addEventListener("click", function () {
    stopPairing();
    if (pairing && !M.$("[data-pair-step=approve]").hidden) S.cancelPairing(pairing.pairing_id);
    pairDialog.close();
  });

  // ------------------------------------------------------------------ pairing: this device joins

  var joinDialog = M.$("[data-join-dialog]"), joinForm = M.$("[data-join-form]"), joinTimer = null;

  function openJoin(code) {
    msg("[data-join-msg]", "");
    joinForm.hidden = false;
    M.$("[data-join-wait]").hidden = true;
    joinForm.elements.code.value = code || "";
    joinForm.elements.device_name.value = S.deviceName();
    joinDialog.showModal();
  }
  M.$("[data-sync-join-open]").addEventListener("click", function () { openJoin(""); });
  M.$("[data-join-close]").addEventListener("click", function () { clearInterval(joinTimer); S.cancelJoin(); joinDialog.close(); });

  joinForm.addEventListener("submit", function (e) {
    e.preventDefault();
    var btn = joinForm.querySelector("button");
    btn.disabled = true;
    S.status().then(function (st) {
      if (st.enabled) throw new Error("This device is already syncing. Stop syncing on it first.");
      return S.join(joinForm.elements.code.value, joinForm.elements.device_name.value.trim());
    }).then(function (r) {
      joinForm.hidden = true;
      M.$("[data-join-wait]").hidden = false;
      M.$("[data-join-fp]").textContent = r.fingerprint;
      joinTimer = setInterval(function () {
        S.checkJoin().then(function (state) {
          if (state !== "done") return;
          clearInterval(joinTimer);
          M.$("[data-join-wait]").hidden = true;
          msg("[data-join-msg]", "Connected! Your data has been downloaded and will stay in sync.");
          history.replaceState(null, "", location.pathname);
          render();
        }).catch(function (err) { clearInterval(joinTimer); M.$("[data-join-wait]").hidden = true; joinForm.hidden = false; msg("[data-join-msg]", err.message, true); });
      }, 2000);
    }).catch(function (err) { msg("[data-join-msg]", err.message, true); }).then(function () { btn.disabled = false; });
  });

  // ------------------------------------------------------------------ notifications

  var pushAvailable = page.dataset.pushAvailable === "1";
  function topics() {
    var t = {};
    M.$all("[data-topic]").forEach(function (c) { t[c.dataset.topic] = c.checked; });
    return t;
  }
  function renderPush() {
    var line = M.$("[data-perm-line]");
    var perm = "Notification" in window ? Notification.permission : "unsupported";
    return window.MMPush.state().then(function (st) {
      if (st && st.topics) M.$all("[data-topic]").forEach(function (c) { c.checked = !!st.topics[c.dataset.topic]; });
      M.$("[data-push-enable]").textContent = st ? "Save notification choices" : "Turn on notifications";
      M.$("[data-push-disable]").hidden = !st;
      line.textContent = perm === "unsupported" ? "This browser can't show notifications." :
        !pushAvailable ? "Permission: " + perm + ". Notifications when the app is closed aren't switched on for this site yet - reminders show while a My page is open." :
        st ? "✅ On for this device." + (perm !== "granted" ? " (but the browser permission is " + perm + ")" : "") :
        perm === "denied" ? "🚫 Blocked in this browser's site settings." : "Off on this device.";
      M.$("[data-push-enable]").disabled = !pushAvailable || perm === "unsupported";
    });
  }
  M.$("[data-push-enable]").addEventListener("click", function () {
    window.MMPush.update(topics()).then(function () { M.flash("Notification settings saved."); return renderPush(); })
      .catch(function (e) { M.flash(e.message, true); renderPush(); });
  });
  M.$("[data-push-disable]").addEventListener("click", function () {
    window.MMPush.disable().then(function () { M.flash("Notifications are off on this device."); return renderPush(); }).catch(M.fail);
  });

  // ------------------------------------------------------------------ AI switch

  var aiToggle = M.$("[data-ai-toggle]");
  if (aiToggle) {
    aiToggle.addEventListener("change", function () {
      if (aiToggle.checked && !confirm("Turn on AI for Ask My Planner?\n\nWhen you ask a question, the question and the few items that match it are sent to Google Gemini to write the answer. Mumineen Miqats doesn't store them, but under the terms of Google's free Gemini service Google may use them to improve its products and people at Google may review them.")) {
        aiToggle.checked = false; return;
      }
      store.setPref("ai_personal", aiToggle.checked).then(function () { M.flash(aiToggle.checked ? "AI is on for Ask My Planner." : "AI is off - everything stays on this device."); M.changed(); }).catch(M.fail);
    });
  }

  M.ready().then(function (s) {
    store = s;
    if (aiToggle) s.getPref("ai_personal", false).then(function (v) { aiToggle.checked = v === true; });
    return Promise.all([render(), renderPush()]);
  }).then(function () {
    var m = /pair=([A-Za-z0-9-]{8,9})/.exec(location.hash);
    if (m) openJoin(m[1].toUpperCase());
  }).catch(M.fail);
  document.addEventListener("mm:remote-changes", function () { render(); });
})();
