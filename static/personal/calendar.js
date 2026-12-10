/* My Calendar: personal events (Gregorian or Misri), upcoming list with days remaining,
 * month view, search, add / edit / delete. Events are stored on the device only. */
(function () {
  "use strict";

  var M = window.MMMy, C = window.MMCal, el = M.el;
  var page = M.$("[data-cal-page]");
  if (!page) return;

  var CATS = {
    birthday: ["🎂", "Birthday"], anniversary: ["💍", "Wedding anniversary"], waras: ["🕯️", "Waras"],
    family: ["👪", "Family event"], religious: ["🤲", "Personal religious occasion"], custom: ["⭐", "Custom event"],
  };
  var store, events = [], miqaatsUpcoming = [], monthMiqaats = {};
  var today = C.todayIn();
  var cursor = C.parts(today);
  var view = "upcoming", editing = null, catFilter = null;

  var dialog = M.$("[data-event-dialog]"), form = M.$("[data-event-form]");

  function cat(ev) { return CATS[ev.category] || CATS.custom; }
  function until(iso) {
    var n = C.diffDays(today, iso);
    return n === 0 ? "Today" : n === 1 ? "Tomorrow" : n < 0 ? Math.abs(n) + " days ago" : "in " + n + " days";
  }
  function dateLine(ev, iso) {
    var s = C.nice(iso, { long: true });
    var h = C.misriLabel(iso);
    return ev.calendar_type === "misri" ? h + " · " + s : s + (h ? " · " + h : "");
  }

  // ------------------------------------------------------------------ loading

  function load() {
    return store.list("personal_events").then(function (rows) { events = rows; render(); });
  }

  function loadMiqaats() {
    return fetch("/api/v1/miqaats/upcoming?count=12&priority=1").then(function (r) { return r.ok ? r.json() : []; })
      .then(function (list) { miqaatsUpcoming = list; if (view === "upcoming") renderUpcoming(); }).catch(function () {});
  }

  function loadMonthMiqaats(y, m) {
    var key = y + "-" + m;
    if (monthMiqaats[key]) return Promise.resolve(monthMiqaats[key]);
    return fetch("/api/v1/months/" + y + "/" + m + "?priority=1").then(function (r) { return r.ok ? r.json() : []; })
      .then(function (days) {
        var map = {};
        days.forEach(function (d) { if (d.miqaats && d.miqaats.length) map[d.gregorian_date] = d.miqaats; });
        monthMiqaats[key] = map;
        return map;
      }).catch(function () { return {}; });
  }

  // ------------------------------------------------------------------ views

  function render() {
    M.$all("[data-view]").forEach(function (b) { b.setAttribute("aria-selected", String(b.dataset.view === view)); });
    M.$all("[data-panel]").forEach(function (p) { p.hidden = p.dataset.panel !== view; });
    if (view === "upcoming") renderUpcoming();
    else if (view === "month") renderMonth();
    else renderAll();
  }

  function eventItem(ev, iso) {
    var c = cat(ev);
    return el("li", { class: "my-item", tabindex: "0", "data-event-id": ev.id, onclick: function () { openEditor(ev); },
      onkeydown: function (e) { if (e.key === "Enter") openEditor(ev); } }, [
      el("span", { class: "my-item-icon", "aria-hidden": "true", text: c[0] }),
      el("span", { class: "my-item-main" }, [
        el("b", { text: ev.title }),
        el("span", { class: "muted small", text: iso ? dateLine(ev, iso) : "No upcoming date" }),
        el("span", { class: "muted small", text: c[1] + " · " + C.describeRecurrence(ev) + (ev.reminder && ev.reminder.enabled ? " · 🔔" : "") }),
      ]),
      iso ? el("span", { class: "my-item-when", text: until(iso) }) : null,
    ]);
  }

  function renderUpcoming() {
    var list = M.$("[data-upcoming]"), end = C.addDays(today, 365), rows = [];
    events.forEach(function (ev) {
      C.occurrences(ev, today, end, 60).forEach(function (iso) { rows.push({ date: iso, ev: ev }); });
    });
    miqaatsUpcoming.forEach(function (d) { rows.push({ date: d.gregorian_date, miqaat: d }); });
    rows.sort(function (a, b) { return a.date < b.date ? -1 : a.date > b.date ? 1 : (a.ev ? -1 : 1); });
    list.innerHTML = "";
    if (!events.length) {
      list.appendChild(el("li", { class: "my-empty" }, [
        el("p", { text: "No personal events yet." }),
        el("p", { class: "muted small", text: "Add birthdays, anniversaries, waras or family events - with a Gregorian or a Misri date - and see how many days are left." }),
        el("button", { type: "button", class: "btn", text: "+ Add your first event", onclick: function () { openEditor(null); } }),
      ]));
    }
    rows.slice(0, 120).forEach(function (r) {
      if (r.ev) { list.appendChild(eventItem(r.ev, r.date)); return; }
      var m = r.miqaat;
      list.appendChild(el("li", { class: "my-item official" }, [
        el("span", { class: "my-item-icon", "aria-hidden": "true", text: "🕌" }),
        el("span", { class: "my-item-main" }, [
          el("b", { text: m.miqaats.map(function (x) { return x.title; }).join(" · ") }),
          el("span", { class: "muted small", text: C.nice(m.gregorian_date, { long: true }) + " · " + m.hijri_date.day + " " + m.hijri_date.month_name + " " + m.hijri_date.year + "H · Miqaat" }),
        ]),
        el("span", { class: "my-item-when", text: until(m.gregorian_date) }),
      ]));
    });
  }

  function renderMonth() {
    var y = cursor.y, m = cursor.m, first = C.make(y, m, 1), last = C.make(y, m, C.daysInMonth(y, m));
    M.$("[data-month-title]").textContent = C.MONTHS[m - 1] + " " + y;
    var h1 = C.toMisri(first), h2 = C.toMisri(last);
    M.$("[data-month-misri]").textContent = h1 && h2 ? " " + C.MISRI_NAMES[h1.month].split(" ")[0] + (h1.month !== h2.month ? " – " + C.MISRI_NAMES[h2.month].split(" ")[0] : "") + " " + h2.year + "H" : "";
    var byDay = {};
    events.forEach(function (ev) {
      C.occurrences(ev, first, last, 40).forEach(function (iso) { (byDay[iso] = byDay[iso] || []).push(ev); });
    });
    var grid = M.$("[data-grid]");
    grid.innerHTML = "";
    C.WEEKDAYS.forEach(function (w) { grid.appendChild(el("div", { class: "my-grid-head", text: w.slice(0, 3) })); });
    for (var i = 0; i < C.weekday(first); i++) grid.appendChild(el("div", { class: "my-cell empty" }));
    loadMonthMiqaats(y, m).then(function (miq) {
      M.$all(".my-cell[data-date]", grid).forEach(function (cell) {
        if (miq[cell.dataset.date]) { cell.classList.add("has-miqaat"); cell.title = miq[cell.dataset.date].map(function (x) { return x.title; }).join(", "); }
      });
      showDay(selectedDay && selectedDay.slice(0, 7) === first.slice(0, 7) ? selectedDay : (today.slice(0, 7) === first.slice(0, 7) ? today : first), miq, byDay);
    });
    for (var d = first; d <= last; d = C.addDays(d, 1)) {
      var h = C.toMisri(d), evs = byDay[d] || [];
      var cell = el("button", { type: "button", class: "my-cell" + (d === today ? " today" : "") + (evs.length ? " has-events" : ""), "data-date": d,
        "aria-label": C.nice(d, { long: true }) + (evs.length ? ", " + evs.length + " event" + (evs.length > 1 ? "s" : "") : "") }, [
        el("span", { class: "g", text: String(C.parts(d).d) }),
        h ? el("span", { class: "h", text: String(h.day) }) : null,
        evs.length ? el("span", { class: "dots", text: evs.slice(0, 3).map(function (e) { return cat(e)[0]; }).join("") }) : null,
      ]);
      cell.addEventListener("click", (function (iso) { return function () {
        loadMonthMiqaats(y, m).then(function (miq) { showDay(iso, miq, byDay); });
      }; })(d));
      grid.appendChild(cell);
    }
  }

  var selectedDay = null;
  function showDay(iso, miq, byDay) {
    selectedDay = iso;
    M.$all(".my-cell.selected").forEach(function (c) { c.classList.remove("selected"); });
    var cell = M.$('.my-cell[data-date="' + iso + '"]');
    if (cell) cell.classList.add("selected");
    var box = M.$("[data-day-detail]");
    box.innerHTML = "";
    box.appendChild(el("h3", { text: C.nice(iso, { long: true }) + (C.misriLabel(iso) ? " · " + C.misriLabel(iso) : "") }));
    var ul = el("ul", { class: "my-list" });
    (miq[iso] || []).forEach(function (x) { ul.appendChild(el("li", { class: "my-item official" }, [el("span", { class: "my-item-icon", text: "🕌" }), el("b", { text: x.title })])); });
    (byDay[iso] || []).forEach(function (ev) { ul.appendChild(eventItem(ev, iso)); });
    if (!ul.children.length) ul.appendChild(el("li", { class: "muted small", text: "Nothing on this day." }));
    box.appendChild(ul);
    box.appendChild(el("button", { type: "button", class: "btn ghost small", text: "+ Add an event on this day", onclick: function () { openEditor(null, iso); } }));
  }

  function renderAll() {
    var q = (M.$("[data-search]").value || "").trim().toLowerCase();
    var chips = M.$("[data-cat-filter]");
    chips.innerHTML = "";
    [[null, "All"]].concat(Object.keys(CATS).map(function (k) { return [k, CATS[k][0] + " " + CATS[k][1]]; })).forEach(function (c) {
      chips.appendChild(el("button", { type: "button", class: "chip" + (catFilter === c[0] ? " active" : ""), text: c[1],
        onclick: function () { catFilter = c[0]; renderAll(); } }));
    });
    var list = M.$("[data-all]");
    list.innerHTML = "";
    var rows = events.filter(function (ev) {
      if (catFilter && ev.category !== catFilter) return false;
      if (!q) return true;
      return [ev.title, ev.description, ev.notes].join(" ").toLowerCase().indexOf(q) >= 0;
    }).map(function (ev) { return { ev: ev, next: C.nextOccurrence(ev, today) }; });
    rows.sort(function (a, b) { return (a.next || "9999") < (b.next || "9999") ? -1 : 1; });
    rows.forEach(function (r) { list.appendChild(eventItem(r.ev, r.next)); });
    if (!rows.length) list.appendChild(el("li", { class: "muted", text: events.length ? "No events match." : "No events yet." }));
  }

  // ------------------------------------------------------------------ editor

  function f(name) { return form.elements[name]; }
  function radio(name) { var r = form.querySelector("input[name=" + name + "]:checked"); return r ? r.value : null; }
  function setRadio(name, v) { form.querySelectorAll("input[name=" + name + "]").forEach(function (r) { r.checked = r.value === v; }); }

  function syncFields() {
    var misri = radio("calendar_type") === "misri";
    M.$("[data-greg-fields]").hidden = misri;
    M.$("[data-misri-fields]").hidden = !misri;
    f("date").required = !misri;
    f("misri_year").required = misri;
    M.$("[data-custom-rec]").hidden = f("freq").value !== "custom";
    M.$("[data-remind-opts]").hidden = !f("remind").checked;
    if (misri) {
      var g = C.fromMisri(+f("misri_year").value, +f("misri_month").value, +f("misri_day").value);
      M.$("[data-misri-preview]").textContent = g ? "That is " + C.nice(g, { long: true }) + "." : (C.haveTable() ? "That year is outside the loaded calendar." : "Misri dates need an internet connection the first time.");
    }
  }

  function openEditor(ev, presetDate) {
    editing = ev || null;
    form.reset();
    M.$("[data-form-error]").hidden = true;
    M.$("[data-ev-heading]").textContent = ev ? "Edit event" : "Add event";
    M.$("[data-delete]").hidden = !ev;
    var h = C.toMisri(presetDate || today);
    f("misri_year").value = h ? h.year : "";
    if (h) { f("misri_month").value = String(h.month); f("misri_day").value = String(h.day); }
    f("date").value = presetDate || "";
    if (ev) {
      f("title").value = ev.title || "";
      f("category").value = ev.category || "custom";
      setRadio("calendar_type", ev.calendar_type === "misri" ? "misri" : "gregorian");
      f("date").value = ev.date || "";
      if (ev.misri) { f("misri_year").value = ev.misri.year; f("misri_month").value = String(ev.misri.month); f("misri_day").value = String(ev.misri.day); }
      var r = ev.recurrence || {};
      f("freq").value = r.freq || "none";
      f("interval").value = r.interval || 2;
      f("unit").value = r.unit || "day";
      f("until").value = r.until || "";
      var rem = ev.reminder || {};
      f("remind").checked = !!rem.enabled;
      var before = (rem.days_before || [0]).map(String);
      form.querySelectorAll("input[name=before]").forEach(function (b) { b.checked = before.indexOf(b.value) >= 0; });
      f("remind_time").value = rem.time || "09:00";
      f("description").value = ev.description || "";
      f("notes").value = ev.notes || "";
    }
    syncFields();
    dialog.showModal();
    f("title").focus();
  }

  function collect() {
    var misri = radio("calendar_type") === "misri";
    var rec = {
      title: f("title").value.trim(),
      category: f("category").value,
      calendar_type: misri ? "misri" : "gregorian",
      description: f("description").value.trim(),
      notes: f("notes").value.trim(),
      recurrence: { freq: f("freq").value, interval: f("freq").value === "custom" ? Math.max(1, +f("interval").value || 1) : 1,
        unit: f("freq").value === "custom" ? f("unit").value : null, until: f("until").value || null },
      reminder: { enabled: f("remind").checked, time: f("remind_time").value || "09:00",
        days_before: Array.prototype.filter.call(form.querySelectorAll("input[name=before]"), function (b) { return b.checked; }).map(function (b) { return +b.value; }) },
    };
    if (!rec.title) throw new Error("Give the event a title.");
    if (rec.reminder.enabled && !rec.reminder.days_before.length) rec.reminder.days_before = [0];
    if (misri) {
      var y = +f("misri_year").value, m = +f("misri_month").value, d = +f("misri_day").value;
      if (!C.haveTable()) throw new Error("Misri dates need an internet connection the first time - connect and try again.");
      var g = C.fromMisri(y, m, d);
      if (!g) throw new Error("That Misri year is outside the calendar range.");
      rec.misri = { year: y, month: m, day: d };
      rec.date = g;
    } else {
      if (!C.valid(f("date").value)) throw new Error("Pick a date.");
      rec.date = f("date").value;
      rec.misri = null;
    }
    if (rec.recurrence.until && rec.recurrence.until < rec.date) throw new Error("'Until' is before the event's date.");
    return rec;
  }

  form.addEventListener("submit", function (e) {
    if (e.submitter && e.submitter.value === "cancel") return;
    e.preventDefault();
    var rec;
    try { rec = collect(); } catch (err) {
      var box = M.$("[data-form-error]"); box.textContent = err.message; box.hidden = false; return;
    }
    (editing ? store.update("personal_events", editing.id, rec) : store.create("personal_events", rec)).then(function (saved) {
      dialog.close();
      M.flash(editing ? "Saved." : "Added “" + saved.title + "”.");
      M.changed();
      return load();
    }).catch(M.fail);
  });

  M.$("[data-delete]").addEventListener("click", function () {
    if (!editing) return;
    var ev = editing;
    store.remove("personal_events", ev.id).then(function () {
      dialog.close();
      M.changed();
      load();
      var box = M.$("[data-my-flash]");
      M.flash("Deleted “" + ev.title + "”.");
      box.appendChild(el("button", { type: "button", class: "btn ghost small", text: "Undo", onclick: function () {
        store.restore("personal_events", ev.id).then(function () { M.flash("Restored."); M.changed(); load(); }).catch(M.fail);
      } }));
    }).catch(M.fail);
  });

  ["calendar_type", "freq", "remind", "misri_year", "misri_month", "misri_day"].forEach(function (n) {
    form.querySelectorAll("[name=" + n + "]").forEach(function (x) { x.addEventListener("change", syncFields); x.addEventListener("input", syncFields); });
  });
  M.$("[data-greg-to-misri]").addEventListener("change", function (e) {
    var h = C.toMisri(e.target.value);
    if (!h) return;
    f("misri_year").value = h.year; f("misri_month").value = String(h.month); f("misri_day").value = String(h.day);
    syncFields();
  });

  // ------------------------------------------------------------------ wiring

  M.$("[data-add-event]").addEventListener("click", function () { openEditor(null); });
  M.$all("[data-view]").forEach(function (b) { b.addEventListener("click", function () { view = b.dataset.view; render(); }); });
  M.$("[data-prev]").addEventListener("click", function () { cursor = cursor.m === 1 ? { y: cursor.y - 1, m: 12 } : { y: cursor.y, m: cursor.m - 1 }; renderMonth(); });
  M.$("[data-next]").addEventListener("click", function () { cursor = cursor.m === 12 ? { y: cursor.y + 1, m: 1 } : { y: cursor.y, m: cursor.m + 1 }; renderMonth(); });
  M.$("[data-today]").addEventListener("click", function () { cursor = C.parts(today); selectedDay = today; renderMonth(); });
  M.$("[data-search]").addEventListener("input", renderAll);
  document.addEventListener("mm:remote-changes", load);

  M.ready().then(function (s) {
    store = s;
    return load();
  }).then(function () {
    loadMiqaats();
    var m = /event=([0-9a-f-]{36})/.exec(location.hash);
    if (m) { var ev = events.filter(function (x) { return x.id === m[1]; })[0]; if (ev) openEditor(ev); }
  }).catch(M.fail);

  window.__myCalendar = { openEditor: openEditor, reload: load };
})();
