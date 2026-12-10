/* My Notes: create / edit / delete / search notes, tags, links to miqaats and to personal
 * events, shown newest first by date. Stored on the device only. Miqaats to link come from
 * the public catalogue, downloaded once and searched here (what you type isn't sent). */
(function () {
  "use strict";

  var M = window.MMMy, C = window.MMCal, el = M.el;
  var page = M.$("[data-notes-page]");
  if (!page) return;

  var store, notes = [], events = [], catalog = null, editing = null, tagFilter = null;
  var linkedMiqaats = [], linkedEvents = [];
  var dialog = M.$("[data-note-dialog]"), form = M.$("[data-note-form]");
  function f(n) { return form.elements[n]; }

  function tagsOf(raw) {
    return String(raw || "").split(",").map(function (t) { return t.trim().toLowerCase().replace(/^#/, ""); })
      .filter(function (t, i, all) { return t && t.length <= 30 && all.indexOf(t) === i; }).slice(0, 12);
  }
  function excerpt(body, q) {
    body = String(body || "").replace(/\s+/g, " ").trim();
    if (q) {
      var i = body.toLowerCase().indexOf(q);
      if (i > 60) return "…" + body.slice(i - 40, i + 160) + (body.length > i + 160 ? "…" : "");
    }
    return body.length > 200 ? body.slice(0, 200) + "…" : body;
  }
  function noteDate(n) { var d = n.note_date || String(n.created_at || "").slice(0, 10); return C.valid(d) ? d : C.todayIn(); }

  function load() {
    return Promise.all([store.list("personal_notes"), store.list("personal_events")]).then(function (r) {
      notes = r[0]; events = r[1]; render();
    });
  }

  function matches(n, q) {
    if (tagFilter && (n.tags || []).indexOf(tagFilter) < 0) return false;
    if (!q) return true;
    var hay = [n.title, n.body, (n.tags || []).join(" "), (n.miqaats || []).map(function (m) { return m.title; }).join(" "),
      n.hijri_label].join(" ").toLowerCase();
    return q.split(/\s+/).every(function (w) { return hay.indexOf(w) >= 0; });
  }

  function render() {
    var q = (M.$("[data-note-search]").value || "").trim().toLowerCase();
    var tags = {};
    notes.forEach(function (n) { (n.tags || []).forEach(function (t) { tags[t] = (tags[t] || 0) + 1; }); });
    var chips = M.$("[data-tag-filter]");
    chips.innerHTML = "";
    if (Object.keys(tags).length) {
      chips.appendChild(el("button", { type: "button", class: "chip" + (!tagFilter ? " active" : ""), text: "All", onclick: function () { tagFilter = null; render(); } }));
      Object.keys(tags).sort().forEach(function (t) {
        chips.appendChild(el("button", { type: "button", class: "chip" + (tagFilter === t ? " active" : ""), text: "#" + t + " (" + tags[t] + ")",
          onclick: function () { tagFilter = tagFilter === t ? null : t; render(); } }));
      });
    }
    var box = M.$("[data-note-list]");
    box.innerHTML = "";
    var rows = notes.filter(function (n) { return matches(n, q); })
      .sort(function (a, b) { var x = noteDate(a), y = noteDate(b); return x === y ? (a.created_at < b.created_at ? 1 : -1) : (x < y ? 1 : -1); });
    if (!rows.length) {
      box.appendChild(el("div", { class: "my-empty" }, notes.length ? [el("p", { text: "No notes match." })] : [
        el("p", { text: "No notes yet." }),
        el("p", { class: "muted small", text: "Ideas: Ashara Reflections, Ramadan Reflections, Waaz Notes, Personal Duas, Family Memories, Important Religious Commitments." }),
        el("button", { type: "button", class: "btn", text: "+ Write your first note", onclick: function () { openEditor(null); } }),
      ]));
      return;
    }
    var month = null, ul = null;
    rows.forEach(function (n) {
      var d = noteDate(n), key = d.slice(0, 7);
      if (key !== month) {
        month = key;
        var p = C.valid(d) ? C.parts(d) : C.parts(C.todayIn());
        box.appendChild(el("h2", { class: "my-month", text: C.MONTHS[p.m - 1] + " " + p.y }));
        ul = el("ul", { class: "my-notes" });
        box.appendChild(ul);
      }
      ul.appendChild(el("li", { class: "card my-note", tabindex: "0", "data-note-id": n.id, onclick: function () { openEditor(n); },
        onkeydown: function (e) { if (e.key === "Enter") openEditor(n); } }, [
        el("b", { text: n.title || "(untitled)" }),
        el("span", { class: "muted small", text: C.nice(d, { long: true }) + (n.hijri_label ? " · " + n.hijri_label : "") }),
        el("p", { text: excerpt(n.body, q) }),
        el("div", { class: "chips small" }, (n.tags || []).map(function (t) { return el("span", { class: "chip static", text: "#" + t }); })
          .concat((n.miqaats || []).map(function (m) { return el("span", { class: "chip static miqaat", text: "🕌 " + m.title }); }))
          .concat((n.event_ids || []).map(function (id) {
            var ev = events.filter(function (e) { return e.id === id; })[0];
            return ev ? el("span", { class: "chip static", text: "📅 " + ev.title }) : null;
          }).filter(Boolean))),
      ]));
    });
  }

  // ------------------------------------------------------------------ linking

  function loadCatalog() {
    if (catalog) return Promise.resolve(catalog);
    return fetch("/api/v1/miqaats").then(function (r) { return r.ok ? r.json() : []; }).then(function (list) {
      catalog = list.map(function (m) {
        var h = m.hijri_dates && m.hijri_dates[0];
        return { title: m.title, slug: (m.page_url || "").split("/").pop(), when: h ? h.day + " " + h.month_name : "" };
      });
      return catalog;
    }).catch(function () { return []; });
  }

  function renderLinks() {
    var box = M.$("[data-linked-miqaats]");
    box.innerHTML = "";
    linkedMiqaats.forEach(function (m, i) {
      box.appendChild(el("span", { class: "chip static miqaat" }, ["🕌 " + m.title + " ",
        el("button", { type: "button", class: "chip-x", "aria-label": "Remove " + m.title, text: "×", onclick: function () { linkedMiqaats.splice(i, 1); renderLinks(); } })]));
    });
    var evBox = M.$("[data-linked-events]");
    evBox.innerHTML = "";
    linkedEvents.forEach(function (id, i) {
      var ev = events.filter(function (e) { return e.id === id; })[0];
      if (!ev) return;
      evBox.appendChild(el("span", { class: "chip static" }, ["📅 " + ev.title + " ",
        el("button", { type: "button", class: "chip-x", "aria-label": "Remove " + ev.title, text: "×", onclick: function () { linkedEvents.splice(i, 1); renderLinks(); } })]));
    });
    var pick = M.$("[data-event-pick]");
    pick.innerHTML = "";
    pick.appendChild(el("option", { value: "", text: events.length ? "+ Link one of my events…" : "(no personal events yet)" }));
    events.filter(function (e) { return linkedEvents.indexOf(e.id) < 0; }).forEach(function (e) {
      pick.appendChild(el("option", { value: e.id, text: e.title }));
    });
  }

  M.$("[data-event-pick]").addEventListener("change", function (e) {
    if (e.target.value) { linkedEvents.push(e.target.value); renderLinks(); }
  });

  M.$("[data-miqaat-search]").addEventListener("input", function (e) {
    var q = e.target.value.trim().toLowerCase(), out = M.$("[data-miqaat-results]");
    out.innerHTML = "";
    if (q.length < 2) return;
    loadCatalog().then(function (list) {
      out.innerHTML = "";
      list.filter(function (m) { return m.title.toLowerCase().indexOf(q) >= 0; }).slice(0, 8).forEach(function (m) {
        out.appendChild(el("li", {}, [el("button", { type: "button", text: m.title + (m.when ? " (" + m.when + ")" : ""), onclick: function () {
          if (!linkedMiqaats.some(function (x) { return x.title === m.title; })) linkedMiqaats.push({ title: m.title, slug: m.slug });
          e.target.value = ""; out.innerHTML = ""; renderLinks();
        } })]));
      });
      if (!out.children.length) out.appendChild(el("li", { class: "muted small", text: list.length ? "No miqaat matches." : "Couldn't load miqaats (offline?)." }));
    });
  });

  // ------------------------------------------------------------------ editor

  function openEditor(n) {
    editing = n || null;
    form.reset();
    M.$("[data-note-error]").hidden = true;
    M.$("[data-note-heading]").textContent = n ? "Edit note" : "New note";
    M.$("[data-note-delete]").hidden = !n;
    f("title").value = n ? n.title || "" : "";
    f("body").value = n ? n.body || "" : "";
    f("note_date").value = n ? noteDate(n) : C.todayIn();
    f("tags").value = n ? (n.tags || []).join(", ") : "";
    linkedMiqaats = n ? (n.miqaats || []).slice() : [];
    linkedEvents = n ? (n.event_ids || []).slice() : [];
    renderLinks();
    dialog.showModal();
    (n ? f("body") : f("title")).focus();
  }

  form.addEventListener("submit", function (e) {
    if (e.submitter && e.submitter.value === "cancel") return;
    e.preventDefault();
    var date = C.valid(f("note_date").value) ? f("note_date").value : C.todayIn();
    var rec = { title: f("title").value.trim(), body: f("body").value, tags: tagsOf(f("tags").value), note_date: date,
      hijri_label: C.misriLabel(date), miqaats: linkedMiqaats, event_ids: linkedEvents };
    if (!rec.title && !rec.body.trim()) {
      var b = M.$("[data-note-error]"); b.textContent = "Write a title or some text first."; b.hidden = false; return;
    }
    if (!rec.title) rec.title = rec.body.trim().split("\n")[0].slice(0, 60);
    (editing ? store.update("personal_notes", editing.id, rec) : store.create("personal_notes", rec)).then(function () {
      dialog.close();
      M.flash("Note saved on this device.");
      M.changed();
      return load();
    }).catch(M.fail);
  });

  M.$("[data-note-delete]").addEventListener("click", function () {
    if (!editing) return;
    var n = editing;
    store.remove("personal_notes", n.id).then(function () {
      dialog.close();
      M.changed();
      load();
      M.flash("Deleted “" + (n.title || "note") + "”.");
      M.$("[data-my-flash]").appendChild(el("button", { type: "button", class: "btn ghost small", text: "Undo", onclick: function () {
        store.restore("personal_notes", n.id).then(function () { M.flash("Restored."); M.changed(); load(); }).catch(M.fail);
      } }));
    }).catch(M.fail);
  });

  M.$("[data-new-note]").addEventListener("click", function () { openEditor(null); });
  M.$("[data-note-search]").addEventListener("input", render);
  document.addEventListener("mm:remote-changes", load);

  M.ready().then(function (s) { store = s; return load(); }).then(function () {
    var m = /note=([0-9a-f-]{36})/.exec(location.hash);
    if (m) { var n = notes.filter(function (x) { return x.id === m[1]; })[0]; if (n) openEditor(n); }
  }).catch(M.fail);

  window.__myNotes = { openEditor: openEditor, reload: load };
})();
