/* Ask My Planner - the engine (MMAssistant). The page (ask.js) only draws the chat.
 *
 * Flow for one question:
 *   1. PLAN which look-ups to run: on the device (localPlan, keyword rules) or - only if
 *      the person turned AI on - by asking the server, which sees just the question.
 *   2. RUN the look-ups here, on this device's data (TOOLS). Only a fixed set exists;
 *      the plan can't run anything else, and nothing can touch the database directly.
 *   3. ANSWER: written here from the results, or - AI on - by sending ONLY the matching
 *      items (never the whole database) to be phrased. Every item has a ref number so
 *      the answer links back to the record.
 * Actions (add an event, change a reminder...) are validated against a strict list of
 * fields and shown for confirmation; nothing is saved until the person confirms.
 */
(function (global) {
  "use strict";

  var C = function () { return global.MMCal; };
  var R = function () { return global.MMReminders; };

  var CATEGORIES = ["birthday", "anniversary", "waras", "family", "religious", "custom"];
  var CAT_LABEL = { birthday: "Birthday", anniversary: "Wedding anniversary", waras: "Waras", family: "Family event",
    religious: "Personal religious occasion", custom: "Custom event" };
  var STOP = ("a an the my me i is are was were what when where which who how many much do does did have has had any about " +
    "of to in on for at by with this that these those next last year years month months week day days until till show list " +
    "find tell give please all our your write wrote written note notes there it be will can could would should event events " +
    "upcoming coming up and or from summarise summarize get").split(" ");
  var MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
  var MISRI_WORDS = [["moharram", "muharram"], ["safar"], ["rabi al-awwal", "rabi ul awwal", "rabi i", "rabi 1"], ["rabi al-aakhar", "rabi ul akhar", "rabi ii", "rabi 2"],
    ["jumada al-ula", "jamadil awwal", "jumada i"], ["jumada al-ukhra", "jamadil akhar", "jumada ii"], ["rajab"], ["shabaan", "shaban", "sha'ban"],
    ["ramadaan", "ramadan", "ramzan"], ["shawwal"], ["zilqadah", "dhul qadah", "zul qadah"], ["zilhaj", "zilhajj", "dhul hijjah", "zul hijja"]];

  function words(q) {
    return String(q || "").toLowerCase().replace(/[^a-z0-9؀-ۿ\s'-]/g, " ").split(/\s+/)
      .map(function (w) { return w.replace(/['’]s$/, "").replace(/^'+|'+$/g, ""); })
      .filter(function (w) { return w.length > 1 && STOP.indexOf(w) < 0; });
  }
  function todayIso() { return C().todayIn(); }
  function monthRange(offset) {
    var t = C().parts(todayIso()), first = C().addMonths(C().make(t.y, t.m, 1), offset, 1);
    var p = C().parts(first);
    return [first, C().make(p.y, p.m, C().daysInMonth(p.y, p.m))];
  }
  function yearRange(offset) { var y = C().parts(todayIso()).y + offset; return [C().make(y, 1, 1), C().make(y, 12, 31)]; }

  function catFrom(text) {
    var t = text.toLowerCase();
    if (/anniversar|nikah|wedding|marriage/.test(t)) return "anniversary";
    if (/birthday|b'?day|salgirah|born/.test(t)) return "birthday";
    if (/waras|death|passed away|wafat/.test(t)) return "waras";
    if (/family|cousin|aunt|uncle|reunion/.test(t)) return "family";
    if (/niyaz|majlis|ziyarat|religious|sabaq|misaq/.test(t)) return "religious";
    return null;
  }

  function parseTime(text) {
    var m = /(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?/i.exec(text);
    if (!m) return null;
    var h = +m[1], mi = +(m[2] || 0), ap = (m[3] || "").toLowerCase();
    if (ap.indexOf("p") === 0 && h < 12) h += 12;
    if (ap.indexOf("a") === 0 && h === 12) h = 0;
    if (h > 23 || mi > 59) return null;
    return ("0" + h).slice(-2) + ":" + ("0" + mi).slice(-2);
  }

  /** {month, day, year?} from "March 15", "15 March", "15th of March 2026", "2026-03-15". */
  function parseGregorian(text) {
    var t = text.toLowerCase(), m = /(\d{4})-(\d{2})-(\d{2})/.exec(t);
    if (m) return { year: +m[1], month: +m[2], day: +m[3] };
    var mon = "(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\\.?";
    m = new RegExp(mon + "\\s+(\\d{1,2})(?:st|nd|rd|th)?(?:,?\\s+(\\d{4}))?").exec(t);
    if (m) return { month: MONTHS.indexOf(m[1]) + 1, day: +m[2], year: m[3] ? +m[3] : null };
    m = new RegExp("(\\d{1,2})(?:st|nd|rd|th)?\\s+(?:of\\s+)?" + mon + "(?:,?\\s+(\\d{4}))?").exec(t);
    if (m) return { month: MONTHS.indexOf(m[2]) + 1, day: +m[1], year: m[3] ? +m[3] : null };
    return null;
  }

  function parseMisri(text) {
    var t = text.toLowerCase();
    for (var i = 0; i < MISRI_WORDS.length; i++) {
      for (var j = 0; j < MISRI_WORDS[i].length; j++) {
        var w = MISRI_WORDS[i][j].replace(/[-']/g, "[-' ]?");
        var m = new RegExp("(\\d{1,2})(?:st|nd|rd|th)?\\s+(?:of\\s+)?" + w + "(?:\\s+(\\d{4})\\s*h?)?").exec(t);
        if (m) return { misri_month_number: i + 1, misri_day: +m[1], misri_year: m[2] ? +m[2] : null };
      }
    }
    return null;
  }

  var NUMBERS = { one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, ten: 10, fourteen: 14 };
  function parseCount(text) {
    var m = /(\d{1,2}|one|two|three|four|five|six|seven|ten|fourteen)\s+(day|week)s?/i.exec(text);
    if (!m) return null;
    var n = NUMBERS[m[1].toLowerCase()] || +m[1];
    return m[2].toLowerCase() === "week" ? n * 7 : n;
  }

  // ------------------------------------------------------------------ 1. local plan (keyword rules)

  function localPlan(question) {
    var q = String(question || "").trim(), t = q.toLowerCase();
    var mine = /\b(my|i|me|mine|our)\b/.test(t);

    // actions
    if (/^(change|set|move|update)\b.*\b(friday|nail|sadaqa|sadqa)\b.*\breminder|reminder\b.*\bto\b.*\d/.test(t) && /\d/.test(t)) {
      var rt = /sadaqa|sadqa|tuesday/.test(t) ? "five_tuesday_sadaqa" : "friday_nails";
      var time = parseTime(t.split(/\bto\b/).pop());
      if (time) return { kind: "action", tools: [], action: { type: "update_reminder", rule_type: rt, time: time } };
    }
    if (/^(turn|switch)\s+(on|off)\b/.test(t) && /(friday|nail|sadaqa|sadqa)/.test(t)) {
      return { kind: "action", tools: [], action: { type: "update_reminder", rule_type: /sadaqa|sadqa/.test(t) ? "five_tuesday_sadaqa" : "friday_nails",
        enabled: /\bon\b/.test(t.split(/\s+/)[1]) } };
    }
    var remind = /remind me\s+(.+?)\s+before\s+(?:my\s+|our\s+)?(.+)$/i.exec(q);
    if (remind) {
      var n = parseCount(remind[1]);
      if (n == null && /day before|a day/.test(remind[1].toLowerCase())) n = 1;
      return { kind: "action", tools: [], action: { type: "set_event_reminder", target_query: remind[2].replace(/[?.!]+$/, ""), days_before: n == null ? 1 : n } };
    }
    if (/^(add|save|create|put|remember|note)\b/.test(t) && !/\bnote\b.*:/.test(t)) {
      var g = parseGregorian(t), h = g ? null : parseMisri(t);
      if (g || h) {
        var title = q.replace(/^(add|save|create|put|remember)\s+/i, "").replace(/\b(on|for)\b.*$/i, "").replace(/^(my|our)\s+/i, "").trim();
        var a = { type: "add_event", title: title ? title.charAt(0).toUpperCase() + title.slice(1) : "", category: catFrom(t) || "custom",
          recurrence: /every year|each year|yearly|annual/.test(t) || /birthday|anniversar/.test(t) ? "yearly" : /every month|monthly/.test(t) ? "monthly" : "none" };
        if (g) { a.calendar_type = "gregorian"; if (g.year) a.date = C().make(g.year, g.month, g.day); else { a.month = g.month; a.day = g.day; } }
        else { a.calendar_type = "misri"; a.misri_month_number = h.misri_month_number; a.misri_day = h.misri_day; if (h.misri_year) a.misri_year = h.misri_year; }
        return { kind: "action", tools: [], action: a };
      }
    }

    // reminders
    if (/remind|sadaqa|sadqa|nail|amal/.test(t)) {
      return { kind: "lookup", tools: [{ name: "get_reminders", rule_type: /sadaqa|sadqa/.test(t) ? "five_tuesday_sadaqa" : /nail|friday/.test(t) ? "friday_nails" : undefined }] };
    }
    // notes
    if (/\b(note|notes|wrote|write|written|journal|reflection|reflections|commitment|commitments|dua|duas|waaz)\b/.test(t)) {
      var tool = { name: "search_personal_notes", query: words(q).filter(function (w) { return !/^(notes?|wrote|written|journal|summari[sz]e)$/.test(w); }).join(" ") };
      if (/commitment/.test(t)) tool.query = "commitment";
      if (/last year/.test(t)) { var ly = yearRange(-1); tool.from_date = ly[0]; tool.to_date = ly[1]; }
      if (/this year/.test(t)) { var ty = yearRange(0); tool.from_date = ty[0]; tool.to_date = ty[1]; }
      return { kind: "lookup", tools: [tool] };
    }
    // personal events
    var cat = catFrom(t);
    if (/this month|next month/.test(t) && (mine || /event/.test(t))) {
      var r = monthRange(/next month/.test(t) ? 1 : 0);
      return { kind: "lookup", tools: [{ name: "get_upcoming_events", from_date: r[0], to_date: r[1], category: cat || undefined }] };
    }
    if (mine && (cat || /event|occasion|anniversar|birthday|coming up|upcoming|days until|how long/.test(t))) {
      var who = words(q).filter(function (w) { return !/^(birthdays?|anniversar(y|ies)|wedding|family|events?)$/.test(w); }).join(" ");
      if (/\bnext\b/.test(t) && cat && !who) return { kind: "lookup", tools: [{ name: "get_upcoming_events", category: cat, days: 400 }] };
      return { kind: "lookup", tools: [{ name: "search_personal_events", query: who || undefined, category: cat || undefined }] };
    }
    // official
    if (/miqaat|miqat|urs|urus|wiladat|shahadat|milad|ashura|eid|lailat|hijri|misri|ramadan|moharram|muharram/.test(t)) {
      if (/next month/.test(t)) { var nm = monthRange(1); return { kind: "lookup", tools: [{ name: "miqaats_between", from_date: nm[0], to_date: nm[1] }] }; }
      if (/this month/.test(t)) { var tm = monthRange(0); return { kind: "lookup", tools: [{ name: "miqaats_between", from_date: C().todayIn(), to_date: tm[1] }] }; }
      if (/\bnext\b/.test(t) && !/next (year|month)/.test(t) && /miqaat|miqat/.test(t)) return { kind: "lookup", tools: [{ name: "miqaats_between", from_date: C().todayIn(), to_date: C().addDays(C().todayIn(), 60) }] };
      return { kind: "lookup", tools: [{ name: "search_miqaats", query: words(q).join(" ") }] };
    }
    if (/days (until|till|to)|how many days/.test(t)) {
      var gd = parseGregorian(t);
      if (gd) return { kind: "lookup", tools: [{ name: "calculate_days_remaining", date: C().make(gd.year || C().parts(todayIso()).y, gd.month, gd.day) }] };
    }
    var w = words(q);
    if (!w.length) return { kind: "other", tools: [], reply: "Ask me about your events, notes or reminders - for example “When is my next anniversary?”" };
    return { kind: "lookup", tools: [{ name: "search_personal_events", query: w.join(" ") }, { name: "search_personal_notes", query: w.join(" ") }] };
  }

  // ------------------------------------------------------------------ 2. tools (run on this device)

  function textMatch(hay, query) {
    var ws = words(query);
    if (!ws.length) return true;
    hay = String(hay || "").toLowerCase();
    return ws.some(function (w) { return hay.indexOf(w) >= 0 || (w.length > 4 && hay.indexOf(w.slice(0, -1)) >= 0); });
  }
  function score(hay, query) {
    hay = String(hay || "").toLowerCase();
    return words(query).reduce(function (s, w) { return s + (hay.indexOf(w) >= 0 ? 1 : 0); }, 0);
  }

  function eventView(ev, iso, ctx) {
    var today = todayIso();
    var out = { ref: ctx.ref({ type: "event", id: ev.id, title: ev.title }), title: ev.title, category: CAT_LABEL[ev.category] || ev.category,
      calendar: ev.calendar_type === "misri" ? "Misri" : "Gregorian", repeats: C().describeRecurrence(ev) };
    if (iso) {
      out.date = C().nice(iso, { long: true });
      out.iso_date = iso;
      out.misri_date = C().misriLabel(iso) || undefined;
      out.days_remaining = C().diffDays(today, iso);
    } else out.date = "no upcoming date";
    if (ev.description) out.description = String(ev.description).slice(0, 300);
    if (ev.reminder && ev.reminder.enabled) out.reminder = (ev.reminder.days_before || [0]).join(", ") + " day(s) before at " + (ev.reminder.time || "09:00");
    return out;
  }

  var TOOLS = {
    search_personal_events: function (a, data, ctx) {
      var from = C().valid(a.from_date) ? a.from_date : null, to = C().valid(a.to_date) ? a.to_date : null, today = todayIso();
      var rows = data.events.filter(function (ev) {
        if (a.category && CATEGORIES.indexOf(a.category) >= 0 && ev.category !== a.category) return false;
        return textMatch([ev.title, ev.description, ev.notes, CAT_LABEL[ev.category]].join(" "), a.query);
      });
      if (a.query) rows.sort(function (x, y) { return score(y.title, a.query) - score(x.title, a.query); });
      var items = rows.slice(0, 15).map(function (ev) {
        var iso = from || to ? C().occurrences(ev, from || today, to || C().addDays(today, 3650), 1)[0] : C().nextOccurrence(ev, today);
        return eventView(ev, iso, ctx);
      }).sort(function (x, y) { return (x.iso_date || "9") < (y.iso_date || "9") ? -1 : 1; });
      return { events: items, total_matches: rows.length };
    },
    get_upcoming_events: function (a, data, ctx) {
      var today = todayIso();
      var from = C().valid(a.from_date) ? a.from_date : today;
      var to = C().valid(a.to_date) ? a.to_date : C().addDays(from, Math.max(1, Math.min(800, +a.days || 60)));
      var rows = [];
      data.events.forEach(function (ev) {
        if (a.category && CATEGORIES.indexOf(a.category) >= 0 && ev.category !== a.category) return;
        C().occurrences(ev, from, to, 20).forEach(function (iso) { rows.push({ ev: ev, iso: iso }); });
      });
      rows.sort(function (x, y) { return x.iso < y.iso ? -1 : 1; });
      return { from: C().nice(from), to: C().nice(to), events: rows.slice(0, 25).map(function (r) { return eventView(r.ev, r.iso, ctx); }) };
    },
    search_personal_notes: function (a, data, ctx) {
      var from = C().valid(a.from_date) ? a.from_date : null, to = C().valid(a.to_date) ? a.to_date : null;
      var rows = data.notes.filter(function (n) {
        var d = n.note_date || String(n.created_at).slice(0, 10);
        if (from && d < from) return false;
        if (to && d > to) return false;
        var hay = [n.title, n.body, (n.tags || []).join(" "), (n.miqaats || []).map(function (m) { return m.title; }).join(" "), n.hijri_label].join(" ");
        return textMatch(hay, a.query);
      });
      rows.sort(function (x, y) { return score([y.title, (y.tags || []).join(" ")].join(" "), a.query) - score([x.title, (x.tags || []).join(" ")].join(" "), a.query) ||
        ((y.note_date || "") > (x.note_date || "") ? 1 : -1); });
      return { notes: rows.slice(0, 6).map(function (n) {
        var body = String(n.body || "").replace(/\s+/g, " ").trim();
        return { ref: ctx.ref({ type: "note", id: n.id, title: n.title }), title: n.title, date: n.note_date ? C().nice(n.note_date) : undefined,
          misri_date: n.hijri_label || undefined, tags: n.tags && n.tags.length ? n.tags : undefined,
          miqaats: n.miqaats && n.miqaats.length ? n.miqaats.map(function (m) { return m.title; }) : undefined,
          excerpt: body.length > 600 ? body.slice(0, 600) + "…" : body };
      }), total_matches: rows.length };
    },
    get_note_details: function (a, data, ctx) {
      var n = data.notes.filter(function (x) { return x.id === a.note_id; })[0];
      if (!n) return { error: "No such note." };
      return { note: { ref: ctx.ref({ type: "note", id: n.id, title: n.title }), title: n.title, date: n.note_date, text: String(n.body || "").slice(0, 3000) } };
    },
    get_reminders: function (a, data, ctx) {
      var now = Date.now();
      var list = data.reminders.filter(function (r) { return !a.rule_type || r.rule_type === a.rule_type; }).map(function (r) {
        var next = r.enabled ? R().nextFor(r, now) : null;
        return { ref: ctx.ref({ type: "reminder", id: r.id, title: r.title }), title: r.title, on: !!r.enabled, time: R().timeOf(r.time),
          repeats: R().recurrenceText(r), next: next ? new Date(next.at).toLocaleString(undefined, { weekday: "long", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : undefined,
          next_detail: next && r.rule_type === "five_tuesday_sadaqa" ? next.body.replace(/^.*\(|\)$/g, "") : undefined };
      });
      var out = { reminders: list };
      if (!a.rule_type || a.rule_type === "five_tuesday_sadaqa") {
        var today = todayIso();
        out.sadaqa_rule = "A Sadaqa reminder comes on ALL five Tuesdays of a Misri month that has five Tuesdays (counted on the Misri month, not the Gregorian one), and none in months with four.";
        out.qualifying_misri_months = R().fiveTuesdayMonths(today, C().addDays(today, 365)).filter(function (m) { return m.qualifies; }).slice(0, 4)
          .map(function (m) { return m.name + " " + m.hijri_year + "H: " + m.tuesdays.map(function (x) { return C().nice(x); }).join(", "); });
      }
      return out;
    },
    calculate_days_remaining: function (a) {
      if (!C().valid(a.date)) return { error: "Give a date as YYYY-MM-DD." };
      return { date: C().nice(a.date, { long: true }), days_remaining: C().diffDays(todayIso(), a.date), misri_date: C().misriLabel(a.date) || undefined };
    },
    get_date_conversion: function (a) {
      if (C().valid(a.date)) return { gregorian: C().nice(a.date, { long: true }), misri: C().misriLabel(a.date) || "outside the loaded calendar" };
      if (a.hijri_year && a.hijri_month_number && a.hijri_day) {
        var g = C().fromMisri(+a.hijri_year, +a.hijri_month_number - 1, +a.hijri_day);
        return g ? { gregorian: C().nice(g, { long: true }), misri: C().misriLabel(g) } : { error: "Outside the loaded calendar." };
      }
      return { error: "Give a date." };
    },
    search_miqaats: function (a) {
      var q = String(a.query || "").slice(0, 80);
      if (!q) return { miqaats: [] };
      return fetch("/api/v1/miqaats/search?q=" + encodeURIComponent(q)).then(function (r) { return r.ok ? r.json() : []; }).then(function (rows) {
        var h = C().toMisri(todayIso());
        return { miqaats: rows.slice(0, 6).map(function (m) {
          var year = h ? h.year : null, g = year ? C().fromMisri(year, m.hijri_month_number - 1, m.hijri_day) : null;
          if (g && g < todayIso()) g = C().fromMisri(year + 1, m.hijri_month_number - 1, m.hijri_day);
          return { title: m.title, misri_date: m.hijri_date, next: g ? C().nice(g, { long: true }) + (m.phase === "night" ? " (the night, after sunset)" : "") : undefined,
            days_remaining: g ? C().diffDays(todayIso(), g) : undefined, priority: m.priority_name };
        }) };
      }).catch(function () { return { error: "Couldn't reach the miqaat calendar (offline?)." }; });
    },
    miqaats_between: function (a) {
      var from = C().valid(a.from_date) ? a.from_date : todayIso(), to = C().valid(a.to_date) ? a.to_date : C().addDays(from, 30);
      if (C().diffDays(from, to) > 100) to = C().addDays(from, 100);
      var months = [], p = C().parts(from), end = C().parts(to);
      for (var y = p.y, m = p.m; y * 12 + m <= end.y * 12 + end.m; m === 12 ? (y++, m = 1) : m++) months.push([y, m]);
      return Promise.all(months.map(function (ym) {
        return fetch("/api/v1/months/" + ym[0] + "/" + ym[1] + "?priority=1").then(function (r) { return r.ok ? r.json() : []; });
      })).then(function (all) {
        var days = [].concat.apply([], all).filter(function (d) { return d.miqaats.length && d.gregorian_date >= from && d.gregorian_date <= to; });
        return { from: C().nice(from), to: C().nice(to), miqaats: days.map(function (d) {
          return { date: C().nice(d.gregorian_date, { long: true }), misri_date: d.hijri_date.day + " " + d.hijri_date.month_name + " " + d.hijri_date.year + "H",
            titles: d.miqaats.map(function (x) { return x.title + (x.phase === "night" ? " (night)" : ""); }), days_remaining: C().diffDays(todayIso(), d.gregorian_date) };
        }) };
      }).catch(function () { return { error: "Couldn't reach the miqaat calendar (offline?)." }; });
    },
  };

  /** Runs a plan's look-ups. Unknown tools are refused - nothing else can run. */
  function runTools(plan, data) {
    var refs = [];
    var ctx = { ref: function (x) {
      for (var i = 0; i < refs.length; i++) if (refs[i].id === x.id) return i + 1;
      refs.push(x); return refs.length;
    } };
    return Promise.all((plan.tools || []).slice(0, 4).map(function (t) {
      var fn = TOOLS[t.name];
      if (!fn) return { tool: t.name, result: { error: "not allowed" } };
      return Promise.resolve(fn(t, data, ctx)).then(function (res) { return { tool: t.name, result: res }; });
    })).then(function (results) { return { results: results, refs: refs }; });
  }

  // ------------------------------------------------------------------ 3. answer written on the device

  function daysText(n) { return n === 0 ? "today" : n === 1 ? "tomorrow" : n < 0 ? Math.abs(n) + " days ago" : "in " + n + " days"; }

  function localAnswer(question, out) {
    var lines = [], any = false;
    out.results.forEach(function (r) {
      var x = r.result || {};
      if (x.error) { lines.push(x.error); return; }
      if (x.events) {
        if (!x.events.length) { lines.push("I didn't find any matching events in My Calendar."); return; }
        any = true;
        lines.push(r.tool === "get_upcoming_events" ? "Your events from " + x.from + " to " + x.to + ":" : "From My Calendar:");
        x.events.forEach(function (e) {
          lines.push("- **" + e.title + "** - " + e.date + (e.days_remaining != null ? " (" + daysText(e.days_remaining) + ")" : "") + (e.misri_date && e.calendar === "Misri" ? " · " + e.misri_date : "") + " [" + e.ref + "]");
        });
      }
      if (x.notes) {
        if (!x.notes.length) { lines.push("I didn't find any matching notes."); return; }
        any = true;
        lines.push("From My Notes" + (x.total_matches > x.notes.length ? " (" + x.notes.length + " of " + x.total_matches + ")" : "") + ":");
        x.notes.forEach(function (n) { lines.push("- **" + n.title + "**" + (n.date ? " (" + n.date + ")" : "") + ": " + n.excerpt.slice(0, 160) + (n.excerpt.length > 160 ? "…" : "") + " [" + n.ref + "]"); });
      }
      if (x.note) { any = true; lines.push("**" + x.note.title + "** [" + x.note.ref + "]\n" + x.note.text); }
      if (x.reminders) {
        any = true;
        if (!x.reminders.length) lines.push("You have no reminders of that kind yet.");
        x.reminders.forEach(function (m) {
          lines.push("- **" + m.title + "** - " + (m.on ? "on, " + m.time + " · " + m.repeats + (m.next ? " · next: " + m.next : "") + (m.next_detail ? " (" + m.next_detail + ")" : "") : "off") + " [" + m.ref + "]");
        });
        if (x.sadaqa_rule) lines.push(x.sadaqa_rule);
        if (x.qualifying_misri_months && x.qualifying_misri_months.length) lines.push("Coming five-Tuesday months: " + x.qualifying_misri_months.join("; ") + ".");
      }
      if (x.miqaats) {
        if (!x.miqaats.length) { lines.push("No main miqaats in that period."); return; }
        any = true;
        x.miqaats.forEach(function (m) {
          lines.push("- **" + (m.titles ? m.titles.join(", ") : m.title) + "** - " + (m.date || m.next || m.misri_date) + (m.days_remaining != null ? " (" + daysText(m.days_remaining) + ")" : "") + (m.misri_date && (m.date || m.next) ? " · " + m.misri_date : ""));
        });
      }
      if (x.days_remaining != null && x.date) { any = true; lines.push(x.date + " is " + daysText(x.days_remaining) + (x.misri_date ? " (" + x.misri_date + ")" : "") + "."); }
      if (x.gregorian && x.misri) { any = true; lines.push(x.gregorian + " = " + x.misri + "."); }
    });
    if (!lines.length) lines.push("I couldn't find anything for that on this device.");
    return { reply: lines.join("\n"), refs: out.refs.map(function (_r, i) { return i + 1; }), found: any };
  }

  // ------------------------------------------------------------------ actions (validated, then confirmed)

  var A_FIELDS = ["type", "target_query", "title", "category", "description", "calendar_type", "date", "month", "day", "misri_month_number",
    "misri_day", "misri_year", "recurrence", "days_before", "time", "rule_type", "enabled", "note_body", "tags"];
  var ACTIONS = ["add_event", "update_event", "delete_event", "set_event_reminder", "update_reminder", "add_note"];

  function findEvents(query, events, category) {
    var ws = words(query);
    var rows = events.filter(function (ev) {
      if (category && ev.category !== category) return false;
      var hay = [ev.title, ev.description, ev.notes, CAT_LABEL[ev.category]].join(" ").toLowerCase();
      return ws.length ? ws.every(function (w) { return hay.indexOf(w) >= 0 || (w.length > 4 && hay.indexOf(w.replace(/s$/, "").replace(/'s$/, "")) >= 0); }) : false;
    });
    if (!rows.length && ws.length) rows = events.filter(function (ev) { return score([ev.title, CAT_LABEL[ev.category]].join(" "), query) > 0; });
    return rows;
  }

  function eventFields(a, base) {
    var rec = {}, errors = [];
    if (a.title != null) rec.title = String(a.title).trim().slice(0, 120);
    if (a.category != null) { if (CATEGORIES.indexOf(a.category) < 0) errors.push("Unknown category."); else rec.category = a.category; }
    if (a.description != null) rec.description = String(a.description).slice(0, 2000);
    var misri = a.calendar_type === "misri" || (a.misri_month_number && a.misri_day);
    if (misri) {
      var mm = +a.misri_month_number - 1, md = +a.misri_day, h = C().toMisri(todayIso()), my = +a.misri_year || (h && h.year);
      if (!(mm >= 0 && mm <= 11 && md >= 1 && md <= 30)) errors.push("That Misri date doesn't exist.");
      else {
        var g = C().fromMisri(my, mm, md);
        if (!g) errors.push("Misri dates need the calendar loaded (connect once).");
        else { rec.calendar_type = "misri"; rec.misri = { year: my, month: mm, day: md }; rec.date = g; }
      }
    } else if (a.date != null || (a.month && a.day)) {
      var iso = C().valid(a.date) ? a.date : null;
      if (!iso && a.month && a.day) {
        var y = C().parts(todayIso()).y;
        if (+a.month >= 1 && +a.month <= 12 && +a.day >= 1 && +a.day <= C().daysInMonth(y, +a.month)) iso = C().make(y, +a.month, +a.day);
      }
      if (!iso) errors.push("That date doesn't exist.");
      else { rec.calendar_type = "gregorian"; rec.misri = null; rec.date = iso; }
    }
    if (a.recurrence != null) {
      if (["none", "yearly", "monthly", "weekly", "daily"].indexOf(a.recurrence) < 0) errors.push("Unknown repeat.");
      else rec.recurrence = { freq: a.recurrence, interval: 1, unit: null, until: (base && base.recurrence && base.recurrence.until) || null };
    }
    if (a.days_before != null || a.time != null) {
      var cur = (base && base.reminder) || {};
      var n = a.days_before != null ? Math.round(+a.days_before) : null;
      if (n != null && !(n >= 0 && n <= 60)) errors.push("Reminders can be 0 to 60 days before.");
      var time = a.time != null ? (/^([01]\d|2[0-3]):[0-5]\d$/.test(a.time) ? a.time : null) : (cur.time || "09:00");
      if (a.time != null && !time) errors.push("Times look like 20:00.");
      rec.reminder = { enabled: true, time: time || "09:00", days_before: n != null ? [n] : (cur.days_before || [0]) };
    }
    return { rec: rec, errors: errors };
  }

  function describeEvent(rec) {
    var parts = [];
    if (rec.title) parts.push("“" + rec.title + "”");
    if (rec.category) parts.push(CAT_LABEL[rec.category]);
    if (rec.date) parts.push(rec.calendar_type === "misri" ? C().misriLabel(rec.date).replace(/ \d+H$/, "") + " (Misri) - next " + C().nice(C().nextOccurrence(Object.assign({ recurrence: rec.recurrence || { freq: "none" } }, rec), todayIso()) || rec.date)
      : C().nice(rec.date, { long: true }));
    if (rec.recurrence) parts.push(C().describeRecurrence(rec));
    if (rec.reminder) parts.push("🔔 " + rec.reminder.days_before.map(function (n) { return n === 0 ? "on the day" : n + " day" + (n > 1 ? "s" : "") + " before"; }).join(", ") + " at " + rec.reminder.time);
    return parts.join(" · ");
  }

  /** Turns a proposed action into {summary, candidates?, apply(store, chosenId?)} or {error}. */
  function prepareAction(raw, data) {
    if (!raw || ACTIONS.indexOf(raw.type) < 0) return { error: "I can't do that kind of change." };
    var a = {};
    Object.keys(raw).forEach(function (k) { if (A_FIELDS.indexOf(k) >= 0) a[k] = raw[k]; });

    if (a.type === "add_event") {
      var f = eventFields(a, null);
      if (!f.rec.date) f.errors.push("Which date? Try “on March 15” or “on 14 Rajab”.");
      if (!f.rec.title) f.rec.title = a.category ? "My " + CAT_LABEL[a.category].toLowerCase() : "";
      if (!f.rec.title) f.errors.push("What should the event be called?");
      if (f.errors.length) return { error: f.errors.join(" ") };
      var rec = Object.assign({ category: "custom", description: "", notes: "", recurrence: { freq: "none", interval: 1, unit: null, until: null },
        reminder: { enabled: false, time: "09:00", days_before: [0] } }, f.rec);
      return { title: "Add this event to My Calendar?", summary: describeEvent(rec), apply: function (store) { return store.create("personal_events", rec); } };
    }

    if (a.type === "add_note") {
      var title = String(a.title || "").trim().slice(0, 160), body = String(a.note_body || "").slice(0, 20000);
      if (!title && !body) return { error: "What should the note say?" };
      var tags = (Array.isArray(a.tags) ? a.tags : []).map(function (t) { return String(t).toLowerCase().trim().slice(0, 30); }).filter(Boolean).slice(0, 12);
      var today = todayIso();
      var note = { title: title || body.slice(0, 60), body: body, tags: tags, note_date: today, hijri_label: C().misriLabel(today), miqaats: [], event_ids: [] };
      return { title: "Save this note?", summary: "“" + note.title + "”" + (tags.length ? " · #" + tags.join(" #") : ""), apply: function (store) { return store.create("personal_notes", note); } };
    }

    if (a.type === "update_reminder") {
      var rem = data.reminders.filter(function (r) { return r.rule_type === a.rule_type; })[0];
      if (!rem) return { error: "I couldn't find that reminder." };
      var patch = {};
      if (a.time != null) { if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(a.time)) return { error: "Times look like 20:00." }; patch.time = a.time; }
      if (typeof a.enabled === "boolean") patch.enabled = a.enabled;
      if (a.time != null && a.enabled == null) patch.enabled = true;
      if (!Object.keys(patch).length) return { error: "What should change - the time, or on/off?" };
      return { title: "Change this reminder?", summary: "“" + rem.title + "”: " + (patch.time ? "time " + R().timeOf(rem.time) + " → " + patch.time : "") +
        (patch.enabled != null && patch.enabled !== !!rem.enabled ? (patch.time ? ", " : "") + (patch.enabled ? "switch on" : "switch off") : ""),
        apply: function (store) { return store.update("reminders", rem.id, patch); } };
    }

    // the rest change an existing event, found on this device
    var cands = findEvents(a.target_query || "", data.events, a.category && a.type !== "update_event" ? a.category : null);
    if (!cands.length) return { error: "I couldn't find an event matching “" + (a.target_query || "") + "” in My Calendar." };
    var base = { candidates: cands.slice(0, 6).map(function (ev) { return { id: ev.id, label: ev.title + " - " + (C().nextOccurrence(ev, todayIso()) ? C().nice(C().nextOccurrence(ev, todayIso())) : "past") }; }) };
    function pick(id) { return data.events.filter(function (e) { return e.id === id; })[0] || cands[0]; }

    if (a.type === "delete_event") {
      return Object.assign(base, { title: "Delete this event?", summary: "It can be restored from Undo right after.",
        apply: function (store, id) { return store.remove("personal_events", pick(id).id); } });
    }
    if (a.type === "set_event_reminder") {
      var n = Math.round(+(a.days_before == null ? 1 : a.days_before));
      if (!(n >= 0 && n <= 60)) return { error: "Reminders can be 0 to 60 days before." };
      var time = a.time && /^([01]\d|2[0-3]):[0-5]\d$/.test(a.time) ? a.time : null;
      return Object.assign(base, { title: "Add this reminder?", summary: "🔔 " + (n === 0 ? "On the day" : n + " day" + (n > 1 ? "s" : "") + " before") + (time ? " at " + time : ""),
        apply: function (store, id) {
          var ev = pick(id), cur = ev.reminder || {};
          var days = (cur.enabled ? (cur.days_before || []) : []).concat([n]).filter(function (x, i, all) { return all.indexOf(x) === i; }).sort(function (x, y) { return x - y; });
          return store.update("personal_events", ev.id, { reminder: { enabled: true, time: time || cur.time || "09:00", days_before: days } });
        } });
    }
    if (a.type === "update_event") {
      var probe = eventFields(Object.assign({}, a, { title: a.title }), cands[0]);
      if (probe.errors.length) return { error: probe.errors.join(" ") };
      if (!Object.keys(probe.rec).length) return { error: "What should change?" };
      return Object.assign(base, { title: "Change this event?", summary: describeEvent(probe.rec),
        apply: function (store, id) { var ev = pick(id); return store.update("personal_events", ev.id, eventFields(a, ev).rec); } });
    }
    return { error: "I can't do that." };
  }

  /** Same checks as the server: only known kinds, tools and action fields survive. */
  function cleanPlan(p) {
    p = p && typeof p === "object" ? p : {};
    var kind = ["lookup", "action", "official", "other"].indexOf(p.kind) >= 0 ? p.kind : "other";
    var tools = (Array.isArray(p.tools) ? p.tools : []).filter(function (t) { return t && TOOLS[t.name]; }).slice(0, 4);
    return { kind: kind, tools: tools, action: p.action && ACTIONS.indexOf(p.action.type) >= 0 ? p.action : null, reply: String(p.reply || "").slice(0, 400) };
  }

  global.MMAssistant = {
    localPlan: localPlan, cleanPlan: cleanPlan, runTools: runTools, localAnswer: localAnswer, prepareAction: prepareAction,
    TOOLS: Object.keys(TOOLS), ACTIONS: ACTIONS, parseGregorian: parseGregorian, parseMisri: parseMisri, parseTime: parseTime,
  };
})(typeof window !== "undefined" ? window : self);
