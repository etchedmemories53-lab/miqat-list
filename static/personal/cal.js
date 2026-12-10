/* Dates for the personal features: Gregorian date maths, Misri (Hijri) conversion,
 * recurring events, and time zones. Works in pages and in the service worker.
 *
 * Misri dates are NOT calculated here. They come from this app's own calendar (the
 * same one every official miqaat uses) as a table of month start/end dates from
 * /api/v1/misri/months, kept on the device for offline use (calendar_cache table).
 * If that table changes (a correction), its version changes and everything that
 * depends on it is recalculated on the next load.
 *
 * Dates are "YYYY-MM-DD" strings (no time zone); times are "HH:MM" in an IANA zone.
 * Exposes MMCal.
 */
(function (global) {
  "use strict";

  var DAY = 86400000;
  var MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  var WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  var MISRI_NAMES = ["Moharram al-Haraam", "Safar al-Muzaffar", "Rabi al-Awwal", "Rabi al-Aakhar", "Jumada al-Ula", "Jumada al-Ukhra",
    "Rajab al-Asab", "Shabaan al-Karim", "Ramadaan al-Moazzam", "Shawwal al-Mukarram", "Zilqadah al-Haraam", "Zilhaj al-Haraam"];
  var ISO_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
  var TABLE_MAX_AGE = 7 * DAY;

  // ------------------------------------------------------------------ plain dates

  function valid(iso) {
    var m = ISO_RE.exec(String(iso || ""));
    if (!m) return false;
    var d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
    return d.getUTCFullYear() === +m[1] && d.getUTCMonth() === +m[2] - 1 && d.getUTCDate() === +m[3];
  }
  function toNum(iso) { var m = ISO_RE.exec(iso); return Date.UTC(+m[1], +m[2] - 1, +m[3]); }
  function fromNum(n) { return new Date(n).toISOString().slice(0, 10); }
  function parts(iso) { var m = ISO_RE.exec(iso); return { y: +m[1], m: +m[2], d: +m[3] }; }
  function make(y, m, d) { return fromNum(Date.UTC(y, m - 1, d)); }
  function addDays(iso, n) { return fromNum(toNum(iso) + n * DAY); }
  function diffDays(a, b) { return Math.round((toNum(b) - toNum(a)) / DAY); }  // b - a
  function weekday(iso) { return new Date(toNum(iso)).getUTCDay(); }  // 0 = Sunday
  function daysInMonth(y, m) { return new Date(Date.UTC(y, m, 0)).getUTCDate(); }
  function addMonths(iso, n, keepDay) {
    var p = parts(iso), total = p.y * 12 + (p.m - 1) + n;
    var y = Math.floor(total / 12), m = total % 12 + 1;
    return make(y, m, Math.min(keepDay || p.d, daysInMonth(y, m)));
  }
  function nice(iso, opts) {
    var p = parts(iso), w = WEEKDAYS[weekday(iso)];
    var s = MONTHS[p.m - 1].slice(0, 3) + " " + p.d + ", " + p.y;
    return (opts && opts.long ? w + ", " : w.slice(0, 3) + ", ") + s;
  }

  // ------------------------------------------------------------------ time zones (Intl, no library)

  function deviceZone() {
    try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch (e) { return "UTC"; }
  }
  function zoneOk(tz) {
    try { new Intl.DateTimeFormat("en-US", { timeZone: tz }); return true; } catch (e) { return false; }
  }
  var fmtCache = {};
  function fmt(tz) {
    if (!fmtCache[tz]) {
      fmtCache[tz] = new Intl.DateTimeFormat("en-US", { timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit",
        day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
    }
    return fmtCache[tz];
  }
  /** Wall-clock parts of an instant in a zone. */
  function wall(ms, tz) {
    var o = {};
    fmt(tz).formatToParts(new Date(ms)).forEach(function (p) { o[p.type] = p.value; });
    return { y: +o.year, m: +o.month, d: +o.day, h: +o.hour % 24, mi: +o.minute, s: +o.second };
  }
  function offset(ms, tz) {  // zone time minus UTC, in ms
    var w = wall(ms, tz);
    return Date.UTC(w.y, w.m - 1, w.d, w.h, w.mi, w.s) - Math.floor(ms / 1000) * 1000;
  }
  /** Instant (ms) for a wall-clock date + "HH:MM" in a zone. Times skipped by a DST jump move forward. */
  function zonedToUtc(iso, time, tz) {
    var p = parts(iso), t = String(time || "09:00").split(":");
    var guess = Date.UTC(p.y, p.m - 1, p.d, +t[0] || 0, +t[1] || 0);
    var first = guess - offset(guess, tz);
    var second = guess - offset(first, tz);
    return second;
  }
  /** Today's date in a zone. */
  function todayIn(tz, nowMs) {
    var w = wall(nowMs == null ? Date.now() : nowMs, tz || deviceZone());
    return make(w.y, w.m, w.d);
  }

  // ------------------------------------------------------------------ Misri table

  var table = null;  // {version, from, to, months:[{hijri_year, month, name, start, end, days}], fetched_at}

  function setTable(t) {
    if (!t || !Array.isArray(t.months) || !t.months.length) throw new Error("Bad Misri table.");
    table = { version: t.version, from: t.from, to: t.to, fetched_at: t.fetched_at || new Date().toISOString(),
      months: t.months.slice().sort(function (a, b) { return a.start < b.start ? -1 : 1; }) };
    return table;
  }

  /** Loads the table: device copy first, refreshed from the server when old or missing.
   *  Resolves {version, changed} - changed=true when the server's data differs from the copy. */
  function load(store, opts) {
    opts = opts || {};
    var cached = null;
    var p = store ? store.getLocal("calendar_cache", "misri").catch(function () { return null; }) : Promise.resolve(null);
    return p.then(function (c) {
      cached = c;
      if (c) setTable(c);
      var fresh = c && Date.now() - Date.parse(c.fetched_at) < TABLE_MAX_AGE;
      if (fresh && !opts.force) return { version: c.version, changed: false };
      if (typeof fetch !== "function") return { version: c ? c.version : null, changed: false };
      return fetch((opts.base || "") + "/api/v1/misri/months").then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      }).then(function (t) {
        t.fetched_at = new Date().toISOString();
        setTable(t);
        var rec = Object.assign({ id: "misri" }, t);
        return (store ? store.putLocal("calendar_cache", rec) : Promise.resolve()).then(function () {
          return { version: t.version, changed: !!(cached && cached.version !== t.version) };
        });
      }).catch(function (e) {
        if (cached) return { version: cached.version, changed: false, offline: true };
        throw new Error("Misri dates need an internet connection the first time. Connect and reload.");
      });
    });
  }

  function haveTable() { return !!table; }
  function months() { return table ? table.months : []; }

  function monthFor(iso) {
    var ms = months(), lo = 0, hi = ms.length - 1;
    while (lo <= hi) {
      var mid = (lo + hi) >> 1, m = ms[mid];
      if (iso < m.start) hi = mid - 1; else if (iso > m.end) lo = mid + 1; else return m;
    }
    return null;
  }

  /** {year, month (0-11), day, name} or null when outside the table. */
  function toMisri(iso) {
    var m = monthFor(iso);
    if (!m) return null;
    return { year: m.hijri_year, month: m.month, day: diffDays(m.start, iso) + 1, name: m.name };
  }

  function findMonth(year, month) {
    var ms = months();
    for (var i = 0; i < ms.length; i++) if (ms[i].hijri_year === year && ms[i].month === month) return ms[i];
    return null;
  }

  /** Gregorian date of a Misri date; a day past the month's end (30 in a 29-day month) uses its last day. */
  function fromMisri(year, month, day) {
    var m = findMonth(year, month);
    if (!m) return null;
    return addDays(m.start, Math.min(Math.max(1, day), m.days) - 1);
  }

  function misriLabel(iso) {
    var h = toMisri(iso);
    return h ? h.day + " " + h.name + " " + h.year + "H" : "";
  }

  // ------------------------------------------------------------------ recurring events
  // event: {calendar_type: "gregorian"|"misri", date: first Gregorian date,
  //         misri: {year, month, day} (misri events), recurrence: {freq, interval, until}}
  // freq: none | yearly | monthly | weekly | daily | custom (custom = every `interval` of `unit`)

  function rule(ev) {
    var r = ev.recurrence || {};
    var freq = r.freq || "none", unit = r.unit, interval = Math.max(1, Math.min(1000, +r.interval || 1));
    if (freq === "yearly") unit = "year";
    else if (freq === "monthly") unit = "month";
    else if (freq === "weekly") unit = "week";
    else if (freq === "daily") unit = "day";
    else if (freq === "custom") unit = ["day", "week", "month", "year"].indexOf(unit) >= 0 ? unit : "day";
    else { unit = null; }
    return { unit: unit, interval: interval, until: valid(r.until) ? r.until : null };
  }

  function misriStart(ev) {
    if (ev.misri && ev.misri.year) return ev.misri;
    var h = valid(ev.date) ? toMisri(ev.date) : null;
    return h ? { year: h.year, month: h.month, day: h.day } : null;
  }

  /** The n-th occurrence (n = 0 is the first) - null if it can't be worked out. */
  function nth(ev, n, r, ms) {
    if (n === 0) return ev.calendar_type === "misri" && ms ? fromMisri(ms.year, ms.month, ms.day) || ev.date : ev.date;
    var k = n * r.interval;
    if (r.unit === "day") return addDays(ev.date, k);
    if (r.unit === "week") return addDays(ev.date, 7 * k);
    if (ev.calendar_type === "misri") {
      if (!ms) return null;
      var total = ms.year * 12 + ms.month + (r.unit === "year" ? 12 * k : k);
      return fromMisri(Math.floor(total / 12), total % 12, ms.day);
    }
    var p = parts(ev.date);
    if (r.unit === "month") return addMonths(ev.date, k, p.d);
    // yearly: 29 Feb falls on 28 Feb in other years
    var y = p.y + k;
    return make(y, p.m, Math.min(p.d, daysInMonth(y, p.m)));
  }

  /** Every occurrence date in [fromIso, toIso], oldest first (max `limit`, default 500). */
  function occurrences(ev, fromIso, toIso, limit) {
    limit = limit || 500;
    if (!ev || !valid(ev.date)) return [];
    var r = rule(ev), ms = ev.calendar_type === "misri" ? misriStart(ev) : null, out = [];
    if (!r.unit) {
      var only = nth(ev, 0, r, ms);
      return only && only >= fromIso && only <= toIso ? [only] : [];
    }
    // skip ahead cheaply for day/week rules
    var start = 0;
    if ((r.unit === "day" || r.unit === "week") && fromIso > ev.date) {
      var step = r.interval * (r.unit === "week" ? 7 : 1);
      start = Math.max(0, Math.floor(diffDays(ev.date, fromIso) / step) - 1);
    } else if (r.unit === "year" && fromIso > ev.date) {
      start = Math.max(0, Math.floor(diffDays(ev.date, fromIso) / (366 * r.interval)) - 1);
    } else if (r.unit === "month" && fromIso > ev.date) {
      start = Math.max(0, Math.floor(diffDays(ev.date, fromIso) / (31 * r.interval)) - 1);
    }
    var firstYear = months().length ? months()[0].hijri_year : 0;
    for (var n = start, guard = 0; guard < 5000 && out.length < limit; n++, guard++) {
      var d = nth(ev, n, r, ms);
      if (d === null) {
        // a Misri date outside the loaded table: skip the ones before it, stop after it
        if (!ms) break;
        var total = ms.year * 12 + ms.month + (r.unit === "year" ? 12 : 1) * n * r.interval;
        if (Math.floor(total / 12) < firstYear) continue;
        break;
      }
      if (d > toIso || (r.until && d > r.until)) break;
      if (d >= fromIso && out.indexOf(d) < 0) out.push(d);
    }
    return out;
  }

  /** Next occurrence on/after fromIso (within ~5 years), or null. */
  function nextOccurrence(ev, fromIso) {
    var found = occurrences(ev, fromIso, addDays(fromIso, 366 * 5), 1);
    return found[0] || null;
  }

  function describeRecurrence(ev) {
    var r = rule(ev), misri = ev.calendar_type === "misri";
    if (!r.unit) return "One time";
    var names = { day: "day", week: "week", month: misri ? "Misri month" : "month", year: misri ? "Misri year" : "year" };
    if (r.interval === 1) return "Every " + names[r.unit] + (r.until ? " until " + nice(r.until) : "");
    return "Every " + r.interval + " " + names[r.unit] + "s" + (r.until ? " until " + nice(r.until) : "");
  }

  global.MMCal = {
    MONTHS: MONTHS, WEEKDAYS: WEEKDAYS, MISRI_NAMES: MISRI_NAMES,
    valid: valid, parts: parts, make: make, addDays: addDays, addMonths: addMonths, diffDays: diffDays,
    weekday: weekday, daysInMonth: daysInMonth, nice: nice,
    deviceZone: deviceZone, zoneOk: zoneOk, zonedToUtc: zonedToUtc, todayIn: todayIn, wall: wall,
    load: load, setTable: setTable, haveTable: haveTable, months: months, version: function () { return table && table.version; },
    toMisri: toMisri, fromMisri: fromMisri, misriLabel: misriLabel, findMonth: findMonth,
    occurrences: occurrences, nextOccurrence: nextOccurrence, describeRecurrence: describeRecurrence, rule: rule,
  };
})(typeof window !== "undefined" ? window : self);
