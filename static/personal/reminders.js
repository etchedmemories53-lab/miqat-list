/* Amal reminders - a small rule engine. Works in pages and in the service worker.
 *
 * A reminder is one record in the `reminders` table:
 *   {rule_type, title, message, enabled, time: "HH:MM", tz: "" (= this device's zone) | IANA zone,
 *    calendar_type, params: {...}, last_notified_at, next_occurrence}
 * Each rule type knows which DATES it fires on; the engine turns dates + time + zone into
 * instants. Adding a reminder type = adding one entry to RULES - nothing else changes.
 *
 * Five-Tuesday Sadaqa: uses the actual Misri months from this app's calendar (MMCal), not
 * Gregorian months. A Misri month with exactly five Tuesdays gets a reminder on ALL five;
 * a month with four gets none.
 *
 * Personal events with reminder settings ({reminder: {enabled, days_before: [n...], time}})
 * produce reminders too, without separate records.
 *
 * Duplicate prevention: every notification has a key (reminder id + date); the
 * notification_log table records it the first time, so the page, other tabs and the
 * service worker never show the same one twice.
 * Exposes MMReminders.
 */
(function (global) {
  "use strict";

  var C = function () { return global.MMCal; };
  var TUESDAY = 2, FRIDAY = 5;
  var CATCH_UP_MS = 6 * 3600 * 1000;  // a reminder missed while the app was closed still shows for 6 hours

  function weekdayDates(fromIso, toIso, wd) {
    var cal = C(), out = [], d = fromIso, shift = (wd - cal.weekday(fromIso) + 7) % 7;
    for (d = cal.addDays(fromIso, shift); d <= toIso; d = cal.addDays(d, 7)) out.push(d);
    return out;
  }

  /** Misri months overlapping [fromIso, toIso], each with its Tuesdays and whether it qualifies (exactly 5). */
  function fiveTuesdayMonths(fromIso, toIso) {
    return C().months().filter(function (m) { return m.end >= fromIso && m.start <= toIso; }).map(function (m) {
      var tuesdays = weekdayDates(m.start, m.end, TUESDAY);
      return { hijri_year: m.hijri_year, month: m.month, name: m.name, start: m.start, end: m.end, days: m.days,
        tuesdays: tuesdays, qualifies: tuesdays.length === 5 };
    });
  }

  var RULES = {
    friday_nails: {
      label: "Friday nail cutting",
      calendar_type: "gregorian",
      recurrence: "Every Friday",
      defaults: { title: "Friday nail cutting", message: "It's Friday - a reminder for nail cutting.", time: "09:00" },
      dates: function (r, a, b) { return weekdayDates(a, b, FRIDAY); },
    },
    five_tuesday_sadaqa: {
      label: "Sadaqa - five Tuesdays in a Misri month",
      calendar_type: "misri",
      recurrence: "All five Tuesdays of every Misri month that has five Tuesdays",
      defaults: { title: "Sadaqa Reminder", message: "This Misri month has five Tuesdays. Remember your Sadaqa.", time: "09:00" },
      dates: function (r, a, b) {
        var out = [];
        fiveTuesdayMonths(a, b).forEach(function (m) {
          if (!m.qualifies) return;
          m.tuesdays.forEach(function (t, i) { if (t >= a && t <= b) out.push({ date: t, note: "Tuesday " + (i + 1) + " of 5 in " + m.name + " " + m.hijri_year + "H" }); });
        });
        return out;
      },
    },
    weekly: {
      label: "Every week",
      calendar_type: "gregorian",
      recurrence: function (r) { return "Every " + C().WEEKDAYS[+((r.params || {}).weekday) || 0]; },
      defaults: { title: "Weekly Amal", message: "", time: "09:00" },
      dates: function (r, a, b) { return weekdayDates(a, b, Math.max(0, Math.min(6, +((r.params || {}).weekday) || 0))); },
    },
    daily: {
      label: "Every day",
      calendar_type: "gregorian",
      recurrence: "Every day",
      defaults: { title: "Daily Amal", message: "", time: "09:00" },
      dates: function (r, a, b) { var out = []; for (var d = a; d <= b; d = C().addDays(d, 1)) out.push(d); return out; },
    },
    misri_monthly: {
      label: "A day of every Misri month",
      calendar_type: "misri",
      recurrence: function (r) { return "Day " + (+((r.params || {}).misri_day) || 1) + " of every Misri month"; },
      defaults: { title: "Monthly Amal", message: "", time: "09:00" },
      dates: function (r, a, b) {
        var day = Math.max(1, Math.min(30, +((r.params || {}).misri_day) || 1)), out = [];
        C().months().forEach(function (m) {
          if (day > m.days) return;  // the 30th only in 30-day months
          var d = C().addDays(m.start, day - 1);
          if (d >= a && d <= b) out.push(d);
        });
        return out;
      },
    },
  };

  var BUILT_IN = ["friday_nails", "five_tuesday_sadaqa"];
  // Fixed ids, the same on every device, so syncing two devices merges their built-in
  // reminders instead of ending up with two of each.
  var BUILT_IN_IDS = { friday_nails: "00000000-0000-4000-8000-000000000001", five_tuesday_sadaqa: "00000000-0000-4000-8000-000000000002" };

  function zoneOf(r) { var tz = r.tz; return tz && C().zoneOk(tz) ? tz : C().deviceZone(); }
  function timeOf(x) { return /^([01]\d|2[0-3]):[0-5]\d$/.test(String(x || "")) ? x : "09:00"; }
  function recurrenceText(r) {
    var rule = RULES[r.rule_type];
    if (!rule) return "";
    return typeof rule.recurrence === "function" ? rule.recurrence(r) : rule.recurrence;
  }

  /** Notification items from reminder records in [fromMs, toMs]. */
  function reminderItems(rems, fromMs, toMs) {
    var cal = C(), out = [];
    (rems || []).forEach(function (r) {
      var rule = RULES[r.rule_type];
      if (!rule || !r.enabled || r.deleted_at) return;
      var tz = zoneOf(r), time = timeOf(r.time);
      var a = cal.addDays(cal.todayIn(tz, fromMs), -1), b = cal.addDays(cal.todayIn(tz, toMs), 1);
      rule.dates(r, a, b).forEach(function (x) {
        var date = typeof x === "string" ? x : x.date;
        var at = cal.zonedToUtc(date, time, tz);
        if (at < fromMs || at > toMs) return;
        out.push({ key: r.id + "|" + date, kind: "reminder", ref_id: r.id, rule_type: r.rule_type, date: date, at: at, tz: tz,
          title: r.title || rule.defaults.title, body: (r.message || rule.defaults.message || "") + (x.note ? " (" + x.note + ")" : "") });
      });
    });
    return out;
  }

  /** Notification items from personal events' reminder settings in [fromMs, toMs]. */
  function eventItems(events, fromMs, toMs, tz) {
    var cal = C(), out = [];
    tz = tz || cal.deviceZone();
    var a = cal.todayIn(tz, fromMs), b = cal.addDays(cal.todayIn(tz, toMs), 1);
    (events || []).forEach(function (ev) {
      var rem = ev.reminder || {};
      if (ev.deleted_at || !rem.enabled) return;
      var before = (Array.isArray(rem.days_before) ? rem.days_before : [rem.days_before || 0])
        .map(function (n) { return Math.max(0, Math.min(60, +n || 0)); })
        .filter(function (n, i, all) { return all.indexOf(n) === i; });
      var maxBefore = Math.max.apply(null, before.concat([0]));
      cal.occurrences(ev, cal.addDays(a, -1), cal.addDays(b, maxBefore)).forEach(function (occ) {
        before.forEach(function (n) {
          var day = cal.addDays(occ, -n), at = cal.zonedToUtc(day, timeOf(rem.time), tz);
          if (at < fromMs || at > toMs) return;
          var when = n === 0 ? "today" : n === 1 ? "tomorrow" : "in " + n + " days";
          out.push({ key: "ev|" + ev.id + "|" + occ + "|" + n, kind: "event", ref_id: ev.id, date: day, occurrence: occ, at: at, tz: tz,
            title: ev.title + " " + when, body: cal.nice(occ, { long: true }) + (ev.calendar_type === "misri" ? " · " + cal.misriLabel(occ) : "") });
        });
      });
    });
    return out.sort(function (x, y) { return x.at - y.at; });
  }

  function items(rems, events, fromMs, toMs) {
    return reminderItems(rems, fromMs, toMs).concat(eventItems(events, fromMs, toMs))
      .sort(function (x, y) { return x.at - y.at; });
  }

  /** Next time this reminder fires after nowMs (looks ahead up to ~13 months). */
  function nextFor(r, nowMs) {
    var found = reminderItems([Object.assign({}, r, { enabled: true })], nowMs + 1, nowMs + 400 * 86400000);
    found.sort(function (x, y) { return x.at - y.at; });
    return found[0] || null;
  }

  /** Items that should show now: due in the last CATCH_UP_MS and not shown before. */
  function due(rems, events, nowMs, catchUpMs) {
    return items(rems, events, nowMs - (catchUpMs == null ? CATCH_UP_MS : catchUpMs), nowMs);
  }

  /** The reminder records to create the first time (both off until the person turns them on). */
  function builtInDefaults() {
    return BUILT_IN.map(function (t) {
      var d = RULES[t].defaults;
      return { rule_type: t, title: d.title, message: d.message, enabled: false, time: d.time, tz: "",
        calendar_type: RULES[t].calendar_type, recurrence: recurrenceText({ rule_type: t }), params: {}, built_in: true };
    });
  }

  function ensureBuiltIns(store) {
    return store.list("reminders", { includeDeleted: true }).then(function (rows) {
      var have = {};
      rows.forEach(function (r) { have[r.rule_type] = true; });
      var missing = builtInDefaults().filter(function (d) { return !have[d.rule_type]; });
      // earlier wording of a default message, replaced only if the person never changed it
      var OLD = { "It's Friday - a reminder for nail cutting (Sunnat).": "It's Friday - a reminder for nail cutting." };
      var fixes = rows.filter(function (x) { return x.built_in && OLD[x.message]; })
        .map(function (x) { return store.update("reminders", x.id, { message: OLD[x.message] }); });
      return Promise.all(fixes.concat(missing.map(function (d) { return store.create("reminders", d, { id: BUILT_IN_IDS[d.rule_type] }); })));
    });
  }

  /** Show what's due (once each) and record next/last times. show(item) shows one notification. */
  function notifyDue(store, show, nowMs) {
    nowMs = nowMs == null ? Date.now() : nowMs;
    return Promise.all([store.list("reminders"), store.list("personal_events")]).then(function (r) {
      var rems = r[0], list = due(rems, r[1], nowMs), shown = [];
      return list.reduce(function (p, it) {
        return p.then(function () {
          return store.claimNotification(it.key, { at: it.at, ref_id: it.ref_id }).then(function (first) {
            if (!first) return;
            shown.push(it);
            return Promise.resolve(show(it)).catch(function () {}).then(function () {
              if (it.kind === "reminder") return store.touch("reminders", it.ref_id, { last_notified_at: new Date(nowMs).toISOString() });
            });
          });
        });
      }, Promise.resolve()).then(function () { return refreshNext(store, rems, nowMs); }).then(function () { return shown; });
    });
  }

  /** Store each reminder's next occurrence (device-only field, not synced). */
  function refreshNext(store, rems, nowMs) {
    return Promise.all((rems || []).map(function (r) {
      var n = r.enabled ? nextFor(r, nowMs) : null, iso = n ? new Date(n.at).toISOString() : null;
      if (r.next_occurrence === iso) return null;
      return store.touch("reminders", r.id, { next_occurrence: iso });
    }));
  }

  /** Upcoming notification instants (ms) for the push wake-up list - times only, no text. */
  function wakeTimes(rems, events, nowMs, days) {
    var seen = {};
    return items(rems, events, nowMs + 60000, nowMs + (days || 30) * 86400000)
      .map(function (it) { return Math.floor(it.at / 60000) * 60; })
      .filter(function (s) { if (seen[s]) return false; seen[s] = true; return true; })
      .slice(0, 60);
  }

  global.MMReminders = {
    RULES: RULES, BUILT_IN: BUILT_IN, BUILT_IN_IDS: BUILT_IN_IDS, CATCH_UP_MS: CATCH_UP_MS,
    fiveTuesdayMonths: fiveTuesdayMonths, reminderItems: reminderItems, eventItems: eventItems, items: items,
    nextFor: nextFor, due: due, notifyDue: notifyDue, refreshNext: refreshNext, wakeTimes: wakeTimes,
    builtInDefaults: builtInDefaults, ensureBuiltIns: ensureBuiltIns, recurrenceText: recurrenceText, timeOf: timeOf,
  };
})(typeof window !== "undefined" ? window : self);
