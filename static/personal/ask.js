/* Ask My Planner - the chat page. The thinking is in assistant.js (MMAssistant).
 * AI is OFF until the person turns it on in Settings; with it off everything is worked
 * out on this device and nothing about the question or the data is sent anywhere. */
(function () {
  "use strict";

  var M = window.MMMy, A = window.MMAssistant, el = M.el;
  var page = M.$("[data-ask-page]");
  if (!page) return;

  var store, session = null, history = [], busy = false, lastCard = null;
  var log = M.$("[data-ask-log]"), form = M.$("[data-ask-form]"), box = form.querySelector("textarea");
  var sendBtn = form.querySelector("button"), sugg = M.$("[data-ask-suggestions]");
  var aiAvailable = page.dataset.aiAvailable === "1";

  function lite(text) {
    var esc = String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    esc = esc.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
    return esc.replace(/^\s*[-*]\s+/gm, "• ");
  }

  function bubble(role, text, refs) {
    var div = el("div", { class: "msg " + role });
    if (role === "assistant") div.innerHTML = lite(text); else div.textContent = text;
    log.appendChild(div);
    if (refs && refs.length) {
      var links = el("div", { class: "ask-refs" }, [el("span", { class: "muted small", text: "From your data: " })]);
      refs.forEach(function (r) {
        var href = r.type === "event" ? "/my/calendar#event=" + r.id : r.type === "note" ? "/my/notes#note=" + r.id : "/my/reminders";
        links.appendChild(el("a", { class: "chip", href: href, text: "[" + r.n + "] " + (r.type === "event" ? "📅 " : r.type === "note" ? "📝 " : "🔔 ") + (r.title || "item") }));
      });
      log.appendChild(links);
    }
    div.scrollIntoView({ block: "nearest", behavior: "smooth" });
    return div;
  }

  function aiOn() { return store.getPref("ai_personal", false).then(function (v) { return v === true && aiAvailable; }); }

  function renderMode() {
    return store.getPref("ai_personal", false).then(function (v) {
      var p = M.$("[data-ai-mode-text]");
      p.innerHTML = "";
      if (v === true && aiAvailable) {
        p.appendChild(document.createTextNode("✨ AI is on: your question - and only the few items that match it - are sent to Google Gemini to write the answer. Nothing is stored by us. "));
      } else {
        p.appendChild(document.createTextNode("🔒 On-device mode: answers are worked out on this device and nothing about your question or data is sent anywhere" +
          (aiAvailable ? ". Turn on AI for more natural answers and summaries. " : ". ")));
      }
      if (aiAvailable) p.appendChild(el("a", { href: "/my/settings#ai", text: v === true ? "Change" : "AI settings" }));
    });
  }

  // ------------------------------------------------------------------ chat storage (device only)

  function ensureSession(firstQuestion) {
    if (session) return Promise.resolve(session);
    return store.create("chat_sessions", { title: firstQuestion.slice(0, 80) }).then(function (s) { session = s; return s; });
  }
  function remember(role, text, refs) {
    history.push({ role: role, text: text });
    return store.create("chat_messages", { session_id: session.id, role: role, text: text, refs: refs || [] }).catch(function () {});
  }
  function loadLast() {
    return store.list("chat_sessions").then(function (rows) {
      if (!rows.length) return;
      session = rows[0];
      return store.db.chat_messages.where("session_id").equals(session.id).toArray().then(function (msgs) {
        msgs.filter(function (m) { return !m.deleted_at; }).sort(function (a, b) { return a.created_at < b.created_at ? -1 : 1; }).forEach(function (m) {
          history.push({ role: m.role, text: m.text });
          bubble(m.role === "user" ? "user" : "assistant", m.text, m.refs);
        });
        if (msgs.length) sugg.hidden = true;
      });
    });
  }

  // ------------------------------------------------------------------ one question

  function deviceData() {
    return Promise.all([store.list("personal_events"), store.list("personal_notes"), store.list("reminders")]).then(function (r) {
      return { events: r[0], notes: r[1], reminders: r[2] };
    });
  }

  function post(url, body) {
    return fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "omit", body: JSON.stringify(body) })
      .then(function (r) { return r.json().then(function (d) { if (!r.ok) { var e = new Error(d.error || "AI unavailable"); e.code = d.code; throw e; } return d; }); });
  }

  function getPlan(q, ai) {
    if (!ai) return Promise.resolve({ plan: A.localPlan(q), via: "device" });
    return post("/api/v1/my/plan", { question: q, history: history.slice(-4) }).then(function (p) {
      return { plan: A.cleanPlan(p), via: "ai" };
    }).catch(function (e) {
      return { plan: A.localPlan(q), via: "device", note: e.message };
    });
  }

  function refList(out, used) {
    return out.refs.map(function (r, i) { return { n: i + 1, type: r.type, id: r.id, title: r.title }; })
      .filter(function (r) { return !used || used.indexOf(r.n) >= 0; });
  }

  function answerLookup(q, plan, ai, data) {
    return A.runTools(plan, data).then(function (out) {
      var local = A.localAnswer(q, out);
      if (!ai || !local.found) return { reply: local.reply, refs: refList(out) };
      return post("/api/v1/my/answer", { question: q, results: out.results }).then(function (res) {
        return { reply: res.reply, refs: refList(out, res.refs && res.refs.length ? res.refs : null) };
      }).catch(function () { return { reply: local.reply, refs: refList(out) }; });
    });
  }

  function confirmCard(prep, q) {
    var card = el("div", { class: "card confirm-card", role: "group", "aria-label": "Confirm change" });
    card.appendChild(el("b", { text: prep.title }));
    card.appendChild(el("p", { text: prep.summary }));
    var chosen = null;
    if (prep.candidates && prep.candidates.length > 1) {
      card.appendChild(el("p", { class: "small muted", text: "Which one?" }));
      prep.candidates.forEach(function (c, i) {
        card.appendChild(el("label", { class: "pick" }, [el("input", { type: "radio", name: "pick-" + log.children.length, value: c.id, checked: i === 0,
          onchange: function (e) { chosen = e.target.value; } }), " " + c.label]));
      });
      chosen = prep.candidates[0].id;
    } else if (prep.candidates && prep.candidates.length === 1) {
      card.appendChild(el("p", { class: "small", text: "Event: " + prep.candidates[0].label }));
      chosen = prep.candidates[0].id;
    }
    var yes = el("button", { type: "button", class: "btn", text: "Confirm" });
    var no = el("button", { type: "button", class: "btn ghost", text: "Cancel" });
    card.appendChild(el("div", { class: "dialog-actions" }, [yes, no]));
    yes.addEventListener("click", function () {
      yes.disabled = no.disabled = true;
      prep.apply(store, chosen).then(function () {
        card.classList.add("done");
        var msg = "Done - saved on this device.";
        bubble("assistant", msg);
        remember("assistant", msg);
        M.changed();
      }).catch(function (e) { yes.disabled = no.disabled = false; M.fail(e); });
    });
    no.addEventListener("click", function () {
      card.classList.add("done");
      yes.disabled = no.disabled = true;
      bubble("assistant", "OK, nothing was changed.");
      remember("assistant", "OK, nothing was changed.");
    });
    log.appendChild(card);
    card.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  function showSponsor(text) {
    if (!window.MMPlugins) return;
    window.MMPlugins.match(text).then(function (s) {  // matched here, on the device
      if (!s || s.suggestion_id === lastCard) return;
      var node = window.MMPlugins.card(s);
      if (!node) return;
      lastCard = s.suggestion_id;
      log.appendChild(node);
      window.MMPlugins.shown(s);
    });
  }

  function ask(q) {
    q = String(q || "").trim();
    if (!q || busy) return;
    busy = true; sendBtn.disabled = true; sugg.hidden = true;
    bubble("user", q);
    box.value = "";
    var typing = bubble("assistant typing", "…");
    var ai = false;
    ensureSession(q).then(function () { return remember("user", q); }).then(aiOn).then(function (on) {
      ai = on;
      return Promise.all([getPlan(q, ai), deviceData()]);
    }).then(function (r) {
      var plan = r[0].plan, data = r[1];
      if (plan.kind === "action") {
        typing.remove();
        var prep = A.prepareAction(plan.action, data);
        if (prep.error) { bubble("assistant", prep.error); remember("assistant", prep.error); return; }
        confirmCard(prep, q);
        return;
      }
      if (plan.kind === "other") {
        typing.remove();
        var reply = plan.reply || "I can help with your events, notes and Amal reminders, and the miqaat calendar.";
        bubble("assistant", reply); remember("assistant", reply);
        return;
      }
      if (plan.kind === "official" && !plan.tools.length) {
        plan = A.localPlan(q);  // official look-ups run here too; the question isn't sent anywhere else
        if (plan.kind !== "lookup") plan = { kind: "lookup", tools: [{ name: "search_miqaats", query: q }] };
      }
      return answerLookup(q, plan, ai, data).then(function (ans) {
        typing.remove();
        bubble("assistant", ans.reply, ans.refs);
        remember("assistant", ans.reply, ans.refs);
        showSponsor(q + "\n" + ans.reply);
      });
    }).catch(function (e) {
      typing.remove();
      bubble("error", (e && e.message) || "Something went wrong.");
    }).then(function () { busy = false; sendBtn.disabled = false; box.focus(); });
  }

  form.addEventListener("submit", function (e) { e.preventDefault(); ask(box.value); });
  box.addEventListener("keydown", function (e) { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(box.value); } });
  sugg.addEventListener("click", function (e) { if (e.target.tagName === "BUTTON") ask(e.target.textContent); });
  M.$("[data-ask-reset]").addEventListener("click", function (e) {
    e.preventDefault();
    session = null; history = []; lastCard = null;
    Array.prototype.slice.call(log.children, 1).forEach(function (n) { n.remove(); });
    sugg.hidden = false;
  });

  M.ready().then(function (s) { store = s; return renderMode(); }).then(loadLast).catch(M.fail);
  window.__myAsk = { ask: ask };
})();
