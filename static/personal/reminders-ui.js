/* Amal Reminders page: switch reminders on/off, set time / message / time zone, add custom
 * ones, see the qualifying five-Tuesday Misri months and what's coming up. */
(function () {
  "use strict";

  var M = window.MMMy, C = window.MMCal, R = window.MMReminders, el = M.el;
  var page = M.$("[data-rem-page]");
  if (!page) return;

  var store, rems = [], events = [];
  var ZONES = ["", "Asia/Kolkata", "Asia/Karachi", "Asia/Dubai", "Asia/Riyadh", "Africa/Cairo", "Africa/Nairobi", "Africa/Dar_es_Salaam",
    "Europe/London", "America/New_York", "America/Chicago", "America/Los_Angeles", "America/Toronto", "Australia/Sydney", "Asia/Singapore"];

  function whenText(ms, tz) {
    var d = new Date(ms);
    try {
      return d.toLocaleString(undefined, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: tz || undefined });
    } catch (e) { return d.toLocaleString(); }
  }

  function save(r, patch) {
    return store.update("reminders", r.id, patch).then(function () {
      M.changed();
      return load();
    }).catch(M.fail);
  }

  function card(r) {
    var rule = R.RULES[r.rule_type] || { label: r.rule_type };
    var next = r.enabled ? R.nextFor(r, Date.now()) : null;
    var zones = ZONES.indexOf(r.tz || "") >= 0 ? ZONES : ZONES.concat([r.tz]);
    var box = el("div", { class: "card rem-card" + (r.enabled ? " on" : ""), "data-rem": r.rule_type, "data-rem-id": r.id }, [
      el("div", { class: "rem-top" }, [
        el("label", { class: "switch" }, [
          el("input", { type: "checkbox", "data-enable": true, checked: !!r.enabled, onchange: function (e) { save(r, { enabled: e.target.checked }); } }),
          el("span", { class: "rem-title" }, [el("b", { text: r.title || rule.label }), el("span", { class: "muted small", text: R.recurrenceText(r) })]),
        ]),
        r.built_in ? null : el("button", { type: "button", class: "btn ghost small", text: "Delete", onclick: function () {
          if (confirm("Delete this reminder?")) store.remove("reminders", r.id).then(function () { M.changed(); load(); }).catch(M.fail);
        } }),
      ]),
      el("div", { class: "row rem-fields" }, [
        el("label", {}, ["Time ", el("input", { type: "time", value: R.timeOf(r.time), "data-time": true,
          onchange: function (e) { if (e.target.value) save(r, { time: e.target.value }); } })]),
        el("label", {}, ["Time zone ", el("select", { "data-zone": true, onchange: function (e) { save(r, { tz: e.target.value }); } },
          zones.map(function (z) { return el("option", { value: z, selected: (r.tz || "") === z, text: z ? z.replace(/_/g, " ") : "This device (" + C.deviceZone().replace(/_/g, " ") + ")" }); }))]),
      ]),
      el("label", {}, ["Message ", el("input", { value: r.message || "", maxlength: "200", placeholder: (rule.defaults || {}).message || "",
        onchange: function (e) { save(r, { message: e.target.value.trim() }); } })]),
      el("p", { class: "small muted rem-meta" }, [
        r.enabled ? (next ? "Next: " + whenText(next.at, next.tz) + (next.body && r.rule_type === "five_tuesday_sadaqa" ? " - " + next.body.replace(/^.*\(|\)$/g, "") : "") : "No upcoming date found.") : "Off",
        r.last_notified_at ? " · Last reminder: " + new Date(r.last_notified_at).toLocaleString() : "",
      ]),
    ]);
    if (r.rule_type === "five_tuesday_sadaqa") {
      box.appendChild(el("p", { class: "small muted", text: "Why: when a Misri month has five Tuesdays, Sadaqa is remembered on each of them. You get a reminder on all five Tuesdays of those months - never just the fifth - and none in four-Tuesday months." }));
    }
    return box;
  }

  function renderSadaqa() {
    var body = M.$("[data-sadaqa-table] tbody");
    body.innerHTML = "";
    if (!C.haveTable()) { body.appendChild(el("tr", {}, [el("td", { colspan: "3", class: "muted", text: "Connect to the internet once to load the Misri calendar." })])); return; }
    var today = C.todayIn();
    R.fiveTuesdayMonths(today, C.addDays(today, 365)).forEach(function (m) {
      body.appendChild(el("tr", { class: m.qualifies ? "is-next" : "" }, [
        el("td", {}, [el("b", { text: m.name + " " + m.hijri_year + "H" })]),
        el("td", { class: "small", text: C.nice(m.start) + " – " + C.nice(m.end) }),
        el("td", { class: "small" }, m.qualifies
          ? [el("b", { text: "✓ 5 Tuesdays: " }), m.tuesdays.map(function (t) { return C.parts(t).d + " " + C.MONTHS[C.parts(t).m - 1].slice(0, 3); }).join(", ")]
          : [m.tuesdays.length + " Tuesdays - no Sadaqa reminders"]),
      ]));
    });
  }

  function renderComing() {
    var ul = M.$("[data-coming]");
    ul.innerHTML = "";
    var list = R.items(rems, events, Date.now(), Date.now() + 14 * 86400000);
    list.slice(0, 40).forEach(function (it) {
      ul.appendChild(el("li", { class: "my-item" }, [
        el("span", { class: "my-item-icon", text: it.kind === "event" ? "📅" : "🔔" }),
        el("span", { class: "my-item-main" }, [el("b", { text: it.title }), el("span", { class: "muted small", text: it.body })]),
        el("span", { class: "my-item-when", text: whenText(it.at, it.tz) }),
      ]));
    });
    if (!list.length) ul.appendChild(el("li", { class: "muted", text: "Nothing in the next 14 days. Switch on a reminder above, or add reminders to your events in My Calendar." }));
  }

  function renderPermission() {
    var p = M.$("[data-notif-state]");
    if (!("Notification" in window)) { p.textContent = "This browser can't show notifications. Reminders show on these pages while they're open."; return; }
    var perm = Notification.permission;
    p.textContent = perm === "granted" ? "✅ Notifications are allowed on this device." :
      perm === "denied" ? "🚫 Notifications are blocked for this site - change it in your browser's site settings." :
      "Notifications aren't switched on yet.";
    if (perm === "default") {
      p.appendChild(document.createTextNode(" "));
      p.appendChild(el("button", { type: "button", class: "btn small", text: "Allow notifications", onclick: function () {
        Notification.requestPermission().then(renderPermission);
      } }));
    }
  }

  function load() {
    return Promise.all([store.list("reminders"), store.list("personal_events")]).then(function (r) {
      rems = r[0].sort(function (a, b) { return (b.built_in ? 1 : 0) - (a.built_in ? 1 : 0) || (a.created_at < b.created_at ? -1 : 1); });
      events = r[1];
      var box = M.$("[data-rem-list]");
      box.innerHTML = "";
      rems.forEach(function (x) { box.appendChild(card(x)); });
      renderSadaqa();
      renderComing();
    });
  }

  var addForm = M.$("[data-add-rem]");
  function syncParams() {
    var t = addForm.elements.rule_type.value;
    M.$all("[data-param]", addForm).forEach(function (l) { l.hidden = l.dataset.param !== (t === "weekly" ? "weekday" : t === "misri_monthly" ? "misri_day" : ""); });
  }
  addForm.elements.rule_type.addEventListener("change", syncParams);
  addForm.addEventListener("submit", function (e) {
    e.preventDefault();
    var x = addForm.elements, t = x.rule_type.value;
    var params = t === "weekly" ? { weekday: +x.weekday.value } : t === "misri_monthly" ? { misri_day: Math.max(1, Math.min(30, +x.misri_day.value || 1)) } : {};
    var rec = { rule_type: t, title: x.title.value.trim(), message: x.message.value.trim(), enabled: true, time: x.time.value || "09:00",
      tz: "", calendar_type: R.RULES[t].calendar_type, params: params, built_in: false };
    rec.recurrence = R.recurrenceText(rec);
    if (!rec.title) return;
    store.create("reminders", rec).then(function () { addForm.reset(); syncParams(); M.flash("Reminder added."); M.changed(); return load(); }).catch(M.fail);
  });

  M.$("[data-tz]").textContent = C.deviceZone().replace(/_/g, " ");
  document.addEventListener("mm:remote-changes", function () { load(); });
  syncParams();
  renderPermission();
  M.ready().then(function (s) { store = s; return load(); }).catch(M.fail);
})();
