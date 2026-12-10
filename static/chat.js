/* Chat UI shared by "Ask about Miqat" and each sponsor's "Ask us anything".
   The conversation lives in sessionStorage and is sent with every message
   (the server keeps no chat state) - the same contract the mobile apps use:
   POST {messages: [{role: "user"|"assistant", text}], city_id?} -> {reply, lead_saved?}. */
(function () {
  "use strict";

  var root = document.querySelector("[data-chat]");
  if (root) initChat(root);
  initLeadForm();

  function initChat(root) {
    var log = root.querySelector("[data-log]");
    var form = root.querySelector("[data-form]");
    var box = form.querySelector("textarea");
    var send = form.querySelector("button");
    var suggestions = root.querySelector("[data-suggestions]");
    var storeKey = "chat:" + root.dataset.store;
    var history = [];
    var busy = false;

    try { history = JSON.parse(sessionStorage.getItem(storeKey) || "[]"); } catch (e) { history = []; }
    history.forEach(function (m) { bubble(m.role, m.text); });
    if (history.length && suggestions) suggestions.hidden = true;

    function save() {
      try { sessionStorage.setItem(storeKey, JSON.stringify(history.slice(-16))); } catch (e) {}
    }

    // Escape everything, then allow only **bold** and "- " / "* " bullets.
    function lite(text) {
      var esc = text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
      esc = esc.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
      return esc.replace(/^\s*[-*]\s+/gm, "• ");
    }

    function bubble(role, text) {
      var div = document.createElement("div");
      div.className = "msg " + role;
      if (role === "assistant") div.innerHTML = lite(text); else div.textContent = text;
      log.appendChild(div);
      div.scrollIntoView({ block: "nearest", behavior: "smooth" });
      return div;
    }

    // A Sponsored card under the answer, picked by the server from the topic (never by the AI).
    // The same card isn't repeated on back-to-back answers.
    var lastCard = null;
    function showSuggestion(sug) {
      if (!sug || !window.MMPlugins || sug.suggestion_id === lastCard) return;
      var node = window.MMPlugins.card(sug);
      if (!node) return;
      lastCard = sug.suggestion_id;
      log.appendChild(node);
      node.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }

    function ask(text) {
      text = text.trim();
      if (!text || busy) return;
      busy = true;
      send.disabled = true;
      if (suggestions) suggestions.hidden = true;
      history.push({ role: "user", text: text });
      save();
      bubble("user", text);
      box.value = "";
      var typing = bubble("assistant typing", "…");

      fetch(root.dataset.endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: history, city_id: root.dataset.cityId || null })
      })
        .then(function (r) { return r.json().then(function (body) { return { ok: r.ok, body: body }; }); })
        .then(function (res) {
          typing.remove();
          if (!res.ok) {
            history.pop();
            save();
            bubble("error", res.body.error || "Something went wrong. Please try again.");
            box.value = text;
            return;
          }
          history.push({ role: "assistant", text: res.body.reply });
          save();
          bubble("assistant", res.body.reply);
          showSuggestion(res.body.suggestion);
        })
        .catch(function () {
          typing.remove();
          history.pop();
          save();
          bubble("error", "Couldn't reach the server. Check your connection and try again.");
          box.value = text;
        })
        .finally(function () { busy = false; send.disabled = false; box.focus(); });
    }

    form.addEventListener("submit", function (e) { e.preventDefault(); ask(box.value); });
    box.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(box.value); }
    });
    if (suggestions) {
      suggestions.addEventListener("click", function (e) {
        if (e.target.tagName === "BUTTON") ask(e.target.textContent);
      });
    }
    var reset = root.querySelector("[data-reset]");
    if (reset) {
      reset.addEventListener("click", function (e) {
        e.preventDefault();
        history = [];
        save();
        Array.prototype.slice.call(log.children, 1).forEach(function (n) { n.remove(); });
        if (suggestions) suggestions.hidden = false;
      });
    }
    window.__chatHistory = function () { return history; };
  }

  function initLeadForm() {
    var dialog = document.getElementById("lead-dialog");
    var opener = document.querySelector("[data-open-lead]");
    if (!dialog || !opener) return;
    var form = document.getElementById("lead-form");
    var status = form.querySelector("[data-lead-status]");

    opener.addEventListener("click", function () { status.textContent = ""; dialog.showModal(); });
    form.querySelector("[data-close-lead]").addEventListener("click", function () { dialog.close(); });

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var f = form.elements; // not form.name - that's the form's own name attribute
      var data = {
        name: f["name"].value, contact: f["contact"].value, interest: f["interest"].value,
        website: f["website"].value,
        messages: window.__chatHistory ? window.__chatHistory() : []
      };
      status.textContent = "Sending…";
      fetch(form.dataset.endpoint, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data)
      })
        .then(function (r) { return r.json().then(function (b) { return { ok: r.ok, body: b }; }); })
        .then(function (res) {
          if (!res.ok) { status.textContent = res.body.error || "Couldn't send. Please try again."; return; }
          status.textContent = "Thank you! We'll be in touch soon.";
          form.reset();
          setTimeout(function () { dialog.close(); }, 1500);
        })
        .catch(function () { status.textContent = "Couldn't send. Check your connection."; });
    });
  }
})();
