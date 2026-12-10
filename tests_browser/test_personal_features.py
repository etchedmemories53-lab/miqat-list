"""Browser tests for the personal features: recurring events (Gregorian + Misri), the Amal
reminder engine (incl. every five-Tuesday Sadaqa case), notes, the assistant's tool
authorization and confirmation flow, encryption, pairing, sync conflicts, revocation and
notification scheduling. Runs real Chromium against the running app - see
test_personal_store.py for the command.
"""

import json
import os
import re

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

BASE = os.environ.get("BASE_URL", "http://localhost:8081")
MARKER = "secret-marker-5d1e"


def open_page(browser, path="/my/"):
    c = browser.new_context()
    pg = c.new_page()
    pg.goto(BASE + path)
    pg.wait_for_function("window.MMCal && window.MMCal.haveTable() && window.MMMy")
    pg.evaluate("window.MMMy.ready()")
    return c, pg


@pytest.fixture()
def page(browser):
    c, pg = open_page(browser)
    yield pg
    c.close()


def js(page, body, arg=None):
    """Async snippet with S = store, C = MMCal, R = MMReminders, A = MMAssistant (if loaded), Y = MMSync."""
    return page.evaluate("async (arg) => { const S = MMPersonal.store(); const C = MMCal; const R = MMReminders;"
                         " const A = window.MMAssistant; const Y = window.MMSync; " + body + " }", arg)


# A hand-made Misri table for the Sadaqa cases (real Gregorian weekdays, chosen months).
def months(*rows):
    return {"version": "test", "months": [{"hijri_year": 1500, "month": i, "name": n, "start": s, "end": e,
                                           "days": (int(e[-2:]) - int(s[-2:])) % 31 + 1 if s[:7] == e[:7] else None}
                                          for i, (n, s, e) in enumerate(rows)]}


def set_table(page, rows):
    page.evaluate("t => MMCal.setTable(t)", months(*rows))


SADAQA = "{rule_type: 'five_tuesday_sadaqa', title: 'Sadaqa Reminder', message: 'This Misri month has five Tuesdays. Remember your Sadaqa.', enabled: true, time: '09:00', tz: arg.tz || 'UTC', id: 'r1'}"


def sadaqa_dates(page, a, b, tz="UTC"):
    return js(page, f"const r = {SADAQA}; return R.reminderItems([r], Date.parse(arg.a + 'T00:00:00Z'), Date.parse(arg.b + 'T23:59:59Z')).map(i => i.date);",
              {"a": a, "b": b, "tz": tz})


# ---------------------------------------------------------------- five-Tuesday Sadaqa

def test_sadaqa_four_tuesdays_no_reminders(page):
    set_table(page, [("Four", "2026-03-04", "2026-04-01")])  # Wed..Wed, 29 days: Tuesdays 10,17,24,31 = 4
    assert js(page, "return R.fiveTuesdayMonths('2026-03-01', '2026-04-30').map(m => [m.tuesdays.length, m.qualifies]);") == [[4, False]]
    assert sadaqa_dates(page, "2026-03-01", "2026-04-30") == []


def test_sadaqa_five_tuesdays_all_five_and_first_day_tuesday(page):
    set_table(page, [("Five", "2026-03-03", "2026-03-31")])  # starts AND ends on a Tuesday (29 days)
    assert sadaqa_dates(page, "2026-03-01", "2026-04-30") == ["2026-03-03", "2026-03-10", "2026-03-17", "2026-03-24", "2026-03-31"]


def test_sadaqa_last_day_tuesday(page):
    set_table(page, [("EndsTue", "2026-03-02", "2026-03-31")])  # Mon..Tue, 30 days
    got = sadaqa_dates(page, "2026-03-01", "2026-04-30")
    assert len(got) == 5 and got[-1] == "2026-03-31"


def test_sadaqa_month_crossing_gregorian_months(page):
    set_table(page, [("Crossing", "2026-01-20", "2026-02-18")])  # Tue Jan 20 .. Wed Feb 18 (30 days)
    assert sadaqa_dates(page, "2026-01-01", "2026-02-28") == ["2026-01-20", "2026-01-27", "2026-02-03", "2026-02-10", "2026-02-17"]
    # Gregorian January 2026 alone has 4 Tuesdays from the 6th - the Gregorian month is NOT what counts
    assert js(page, "return R.fiveTuesdayMonths('2026-01-01', '2026-02-28').length;") == 1


def test_sadaqa_never_only_the_fifth(page):
    set_table(page, [("Five", "2026-03-03", "2026-03-31")])
    got = sadaqa_dates(page, "2026-03-25", "2026-04-30")  # window that only contains the 5th Tuesday
    assert got == ["2026-03-31"]  # the 5th still fires as part of the set...
    assert sadaqa_dates(page, "2026-03-01", "2026-03-24") == ["2026-03-03", "2026-03-10", "2026-03-17", "2026-03-24"]  # ...and so did 1-4


def test_sadaqa_recalculates_after_a_calendar_correction(page):
    set_table(page, [("Five", "2026-03-03", "2026-03-31")])
    before = sadaqa_dates(page, "2026-03-01", "2026-04-30")
    set_table(page, [("Five", "2026-03-04", "2026-04-01")])  # month moved one day: now 4 Tuesdays
    assert len(before) == 5 and sadaqa_dates(page, "2026-03-01", "2026-04-30") == []


def test_sadaqa_uses_the_reminders_time_zone(page):
    set_table(page, [("Five", "2026-03-03", "2026-03-31")])
    at = lambda tz: js(page, f"const r = {SADAQA}; return R.reminderItems([r], Date.parse('2026-03-02T00:00:00Z'), Date.parse('2026-03-04T00:00:00Z')).map(i => new Date(i.at).toISOString());", {"tz": tz})
    assert at("Asia/Kolkata") == ["2026-03-03T03:30:00.000Z"]
    assert at("America/Chicago") == ["2026-03-03T15:00:00.000Z"]


def test_duplicate_notifications_are_prevented(page):
    set_table(page, [("Five", "2026-03-03", "2026-03-31")])
    shown = js(page, f"""
      const r = await S.create('reminders', {SADAQA.replace("id: 'r1'", "built_in: false")});
      const now = Date.parse('2026-03-10T09:30:00Z');
      const first = await R.notifyDue(S, () => {{}}, now);
      const again = await R.notifyDue(S, () => {{}}, now + 60000);
      return [first.map(i => i.date), again.length, (await S.get('reminders', r.id)).last_notified_at !== undefined];""", {"tz": "UTC"})
    assert shown == [["2026-03-10"], 0, True]


# ---------------------------------------------------------------- recurring events

def test_gregorian_recurrences(page):
    got = js(page, """
      const o = (ev, a, b) => C.occurrences(Object.assign({calendar_type: 'gregorian'}, ev), a, b);
      return {
        leap: o({date: '2024-02-29', recurrence: {freq: 'yearly'}}, '2025-01-01', '2028-12-31'),
        monthEnd: o({date: '2026-01-31', recurrence: {freq: 'monthly'}}, '2026-01-01', '2026-04-30'),
        weekly: o({date: '2026-03-02', recurrence: {freq: 'weekly'}}, '2026-03-01', '2026-03-20'),
        custom: o({date: '2026-03-01', recurrence: {freq: 'custom', interval: 10, unit: 'day', until: '2026-03-25'}}, '2026-03-01', '2026-12-31'),
        once: o({date: '2026-05-05', recurrence: {freq: 'none'}}, '2026-01-01', '2026-12-31'),
        next: C.nextOccurrence({calendar_type: 'gregorian', date: '2001-03-15', recurrence: {freq: 'yearly'}}, '2026-03-16'),
      };""")
    assert got["leap"] == ["2025-02-28", "2026-02-28", "2027-02-28", "2028-02-29"]
    assert got["monthEnd"] == ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"]
    assert got["weekly"] == ["2026-03-02", "2026-03-09", "2026-03-16"]
    assert got["custom"] == ["2026-03-01", "2026-03-11", "2026-03-21"]
    assert got["once"] == ["2026-05-05"]
    assert got["next"] == "2027-03-15"


def test_misri_recurrence_keeps_the_misri_date(page):
    # 14 Rajab, yearly: each occurrence must be 14 Rajab per the app's own calendar (checked against the server)
    dates = js(page, """
      const g = C.fromMisri(1447, 6, 14);
      return C.occurrences({calendar_type: 'misri', date: g, misri: {year: 1447, month: 6, day: 14}, recurrence: {freq: 'yearly'}},
                           g, C.addDays(g, 365 * 3));""")
    assert len(dates) == 4
    for iso in dates:
        h = page.evaluate("d => fetch('/api/v1/days/' + d).then(r => r.json())", iso)["hijri_date"]
        assert (h["day"], h["month"]) == (14, 6), (iso, h)
    # monthly on the 30th falls back to the 29th in 29-day months
    monthly = js(page, """
      const g = C.fromMisri(1448, 0, 30);
      return C.occurrences({calendar_type: 'misri', date: g, misri: {year: 1448, month: 0, day: 30}, recurrence: {freq: 'monthly'}}, g, C.addDays(g, 70))
        .map(d => C.toMisri(d).day);""")
    assert monthly[0] == 30 and monthly[1] in (29, 30) and len(monthly) == 3


def test_event_reminders_schedule_days_before(page):
    got = js(page, """
      const ev = {id: 'e1', title: 'Anniversary', calendar_type: 'gregorian', date: '2026-03-15', recurrence: {freq: 'yearly'},
                  reminder: {enabled: true, days_before: [0, 2], time: '08:00'}};
      const items = R.eventItems([ev], Date.parse('2026-03-01T00:00:00Z'), Date.parse('2026-03-20T00:00:00Z'), 'UTC');
      const wakes = R.wakeTimes([], [ev], Date.parse('2026-03-01T00:00:00Z'), 30);
      return {items: items.map(i => [i.date, i.title, new Date(i.at).toISOString()]), wakes: wakes.map(w => new Date(w * 1000).toISOString())};""")
    assert got["items"] == [["2026-03-13", "Anniversary in 2 days", "2026-03-13T08:00:00.000Z"],
                            ["2026-03-15", "Anniversary today", "2026-03-15T08:00:00.000Z"]]
    assert got["wakes"] == ["2026-03-13T08:00:00.000Z", "2026-03-15T08:00:00.000Z"]  # times only - no text


def test_built_in_reminders_exist_and_start_off(page):
    rows = js(page, "return (await S.list('reminders')).map(r => [r.rule_type, r.enabled]).sort();")
    assert rows == [["five_tuesday_sadaqa", False], ["friday_nails", False]]


# ---------------------------------------------------------------- UI: calendar, notes, reminders

def test_calendar_add_edit_delete_and_days_remaining(browser):
    c, pg = open_page(browser, "/my/calendar")
    pg.click("[data-add-event]")
    pg.fill("[data-event-form] [name=title]", "Fatema birthday")
    pg.select_option("[data-event-form] [name=category]", "birthday")
    nxt = pg.evaluate("MMCal.addDays(MMCal.todayIn(), 5)")
    pg.fill("[data-event-form] [name=date]", nxt)
    pg.click("[data-save]")
    pg.wait_for_selector("[data-upcoming] .my-item >> text=Fatema birthday")
    assert "in 5 days" in pg.locator("[data-upcoming] .my-item", has_text="Fatema birthday").first.inner_text()
    # edit -> Misri date
    pg.locator("[data-upcoming] .my-item", has_text="Fatema birthday").first.click()
    pg.check("[data-event-form] input[name=calendar_type][value=misri]")
    pg.select_option("[data-event-form] [name=misri_day]", "14")
    pg.select_option("[data-event-form] [name=misri_month]", "6")
    pg.click("[data-save]")
    pg.wait_for_function("document.querySelector('[data-event-dialog]').open === false")
    ev = js(pg, "return (await S.list('personal_events'))[0];")
    assert ev["calendar_type"] == "misri" and ev["misri"]["day"] == 14 and ev["misri"]["month"] == 6 and ev["version"] == 2
    # search
    pg.click("[data-view=all]")
    pg.fill("[data-search]", "fatema")
    assert pg.locator("[data-all] .my-item").count() == 1
    pg.fill("[data-search]", "nobody")
    assert pg.locator("[data-all] .my-item").count() == 0
    # delete + undo
    pg.fill("[data-search]", "")
    pg.locator("[data-all] .my-item").first.click()
    pg.click("[data-delete]")
    pg.wait_for_selector("[data-my-flash] >> text=Undo")
    assert js(pg, "return (await S.list('personal_events')).length;") == 0
    pg.click("[data-my-flash] >> text=Undo")
    pg.wait_for_function("MMPersonal.store().list('personal_events').then(r => r.length === 1)")
    c.close()


def test_notes_create_search_tags_and_links(browser):
    c, pg = open_page(browser, "/my/notes")
    pg.click("[data-new-note]")
    pg.fill("[data-note-form] [name=title]", "Ashara Reflections 1448H")
    pg.fill("[data-note-form] [name=body]", "The waaz on the 7th night about patience.")
    pg.fill("[data-note-form] [name=tags]", "Ashara, waaz")
    pg.fill("[data-miqaat-search]", "ashura")
    pg.locator("[data-miqaat-results] button").first.click()
    pg.click("[data-note-form] button[value=save]")
    pg.wait_for_selector(".my-note >> text=Ashara Reflections 1448H")
    n = js(pg, "return (await S.list('personal_notes'))[0];")
    assert n["tags"] == ["ashara", "waaz"] and n["miqaats"] and n["hijri_label"].endswith("H")
    pg.click("[data-new-note]")
    pg.fill("[data-note-form] [name=title]", "Personal duas")
    pg.fill("[data-note-form] [name=body]", "Dua for parents")
    pg.click("[data-note-form] button[value=save]")
    pg.wait_for_selector(".my-note >> text=Personal duas")
    pg.fill("[data-note-search]", "patience")
    assert pg.locator(".my-note").count() == 1
    pg.fill("[data-note-search]", "")
    pg.click("[data-tag-filter] >> text=#waaz (1)")
    assert pg.locator(".my-note").count() == 1
    c.close()


def test_reminders_page_toggle_time_and_qualifying_months(browser):
    c, pg = open_page(browser, "/my/reminders")
    pg.wait_for_selector("[data-rem=friday_nails]")
    pg.check("[data-rem=friday_nails] [data-enable]")
    pg.wait_for_selector("[data-rem=friday_nails].on")
    pg.fill("[data-rem=friday_nails] [data-time]", "20:00")
    pg.locator("[data-rem=friday_nails] [data-time]").dispatch_event("change")
    pg.wait_for_function("MMPersonal.store().list('reminders').then(r => r.some(x => x.rule_type === 'friday_nails' && x.time === '20:00' && x.enabled))")
    assert "Next:" in pg.locator("[data-rem=friday_nails] .rem-meta").inner_text()
    rows = pg.locator("[data-sadaqa-table] tbody tr").count()
    assert 12 <= rows <= 14
    assert pg.locator("[data-sadaqa-table] tbody tr.is-next").count() >= 1  # some Misri months qualify in any year
    c.close()


# ---------------------------------------------------------------- Ask My Planner

def test_assistant_tools_are_whitelisted(browser):
    c, pg = open_page(browser, "/my/ask")
    got = js(pg, """
      const out = await A.runTools({tools: [{name: 'drop_everything'}, {name: 'get_reminders'}]}, {events: [], notes: [], reminders: []});
      return [out.results[0].result, A.cleanPlan({kind: 'lookup', tools: [{name: 'eval'}, {name: 'search_personal_notes', query: 'x'}]}).tools.map(t => t.name),
              A.prepareAction({type: 'run_sql', sql: 'x'}, {events: [], notes: [], reminders: []}).error];""")
    assert got[0] == {"error": "not allowed"}
    assert got[1] == ["search_personal_notes"]
    assert "can't" in got[2]
    c.close()


def test_local_assistant_answers_without_sending_personal_data(browser):
    c, pg = open_page(browser, "/my/ask")
    sent = []
    c.on("request", lambda r: sent.append((r.method, r.url, r.post_data or "")))
    js(pg, "await S.create('personal_events', {title: arg + ' anniversary', category: 'anniversary', calendar_type: 'gregorian',"
           " date: C.addDays(C.todayIn(), 3), recurrence: {freq: 'yearly'}});"
           "await S.create('personal_notes', {title: 'Ashara notes', body: arg + ' patience and sabr', tags: ['ashara'], note_date: C.todayIn()});", MARKER)
    pg.evaluate("window.__myAsk.ask('When is my next anniversary?')")
    pg.wait_for_selector(".msg.assistant >> text=in 3 days")
    assert pg.locator(".ask-refs a").first.get_attribute("href").startswith("/my/calendar#event=")
    pg.wait_for_selector(".plugin-card")  # an anniversary -> a Sponsored card, matched on the device
    pg.evaluate("window.__myAsk.ask('What did I write about Ashara?')")
    pg.wait_for_selector(".msg.assistant >> text=Ashara notes")
    leaks = [s for s in sent if MARKER in s[1] or MARKER in s[2]]
    assert not leaks, leaks
    assert not [s for s in sent if s[0] == "POST" and "/api/v1/t" not in s[1]], sent  # only the anonymous card counter
    c.close()


def test_assistant_proposes_and_saves_only_after_confirm(browser):
    c, pg = open_page(browser, "/my/ask")
    pg.evaluate("window.__myAsk.ask('Add my wedding anniversary on March 15 every year')")
    pg.wait_for_selector(".confirm-card")
    card = pg.locator(".confirm-card").last.inner_text()
    assert "Wedding anniversary" in card and "Mar 15" in card and "Every year" in card
    assert js(pg, "return (await S.list('personal_events')).length;") == 0  # nothing saved yet
    pg.locator(".confirm-card").last.locator("text=Confirm").click()
    pg.wait_for_selector(".msg.assistant >> text=Done")
    ev = js(pg, "return (await S.list('personal_events'))[0];")
    assert ev["category"] == "anniversary" and ev["date"].endswith("-03-15") and ev["recurrence"]["freq"] == "yearly"
    # change a reminder: proposed, cancelled -> unchanged
    pg.evaluate("window.__myAsk.ask('Change my Friday reminder to 8 PM')")
    pg.wait_for_selector(".confirm-card >> nth=1")
    pg.locator(".confirm-card").last.locator("text=Cancel").click()
    pg.wait_for_selector(".msg.assistant >> text=nothing was changed")
    assert js(pg, "return (await S.list('reminders')).find(r => r.rule_type === 'friday_nails').time;") == "09:00"
    # remind me before an event -> picks the event, confirmed
    pg.evaluate("window.__myAsk.ask('Remind me two days before my wedding anniversary')")
    pg.wait_for_selector(".confirm-card >> nth=2")
    pg.locator(".confirm-card").last.locator("text=Confirm").click()
    pg.wait_for_function("MMPersonal.store().list('personal_events').then(r => r[0].reminder.enabled && r[0].reminder.days_before.includes(2))")
    c.close()


# ---------------------------------------------------------------- encryption, pairing, sync

def test_encryption_round_trip_and_tamper_detection(page):
    got = js(page, """
      const k = Y._newKey(), id = MMPersonal.uuid();
      const e = await Y._encrypt(k, id, {t: 'personal_notes', r: {title: 'secret'}});
      const back = await Y._decrypt(k, id, e.iv, e.ct);
      const fails = async (fn) => { try { await fn(); return false; } catch (x) { return true; } };
      return [back.r.title, e.ct.includes('secret'),
              await fails(() => Y._decrypt(Y._newKey(), id, e.iv, e.ct)),
              await fails(() => Y._decrypt(k, MMPersonal.uuid(), e.iv, e.ct)),
              (await Y._syncId('user_preferences', 'name')).length === 36];""")
    assert got == ["secret", False, True, True, True]


def pair_devices(browser):
    ca, a = open_page(browser, "/my/settings")
    cb, b = open_page(browser, "/my/settings")
    js(a, "await S.create('personal_notes', {title: 'From A', body: arg}); await Y.enable('Device A');", MARKER)
    p = js(a, "return await Y.startPairing();")
    fp_b = js(b, "return (await Y.join(arg, 'Device B')).fingerprint;", p["code"])
    st = js(a, "return await Y.pairingStatus(arg);", p["pairing_id"])
    assert st["status"] == "joined"
    assert js(a, "return await Y.fingerprint(arg);", st["pub"]) == fp_b  # both screens show the same number
    js(a, "await Y.approve(arg.id, arg.pub);", {"id": p["pairing_id"], "pub": st["pub"]})
    assert js(b, "return await Y.checkJoin();") == "done"
    for pg in (a, b):  # stop the pages' background syncs so the test decides when each device syncs
        pg.evaluate("() => { const top = setTimeout(() => {}, 0); for (let i = 0; i <= top; i++) { clearTimeout(i); clearInterval(i); } }")
    js(b, "await Y.syncNow();")
    js(a, "await Y.syncNow();")
    return ca, a, cb, b


def test_pairing_sync_conflict_and_revocation(browser):
    sent = []
    ca, a, cb, b = pair_devices(browser)
    cb.on("request", lambda r: sent.append(r.post_data or ""))
    assert js(b, "return (await S.list('personal_notes')).map(n => n.title);") == ["From A"]
    for pg in (a, b):  # built-in reminders merge across devices instead of doubling up
        assert sorted(js(pg, "return (await S.list('reminders')).map(r => r.rule_type);")) == ["five_tuesday_sadaqa", "friday_nails"]
    # incremental: a new note on B reaches A
    js(b, "await S.create('personal_notes', {title: 'From B'}); await Y.syncNow();")
    js(a, "await Y.syncNow();")
    assert sorted(js(a, "return (await S.list('personal_notes')).map(n => n.title);")) == ["From A", "From B"]
    # conflict: both edit the same note before seeing each other's edit; the newer edit wins on both devices
    nid = js(a, "return (await S.list('personal_notes')).find(n => n.title === 'From A').id;")
    js(b, "await S.update('personal_notes', arg, {body: 'edit on B'}); await S.update('personal_notes', arg, {body: 'edit on B, again'});", nid)
    js(a, "await S.update('personal_notes', arg, {body: 'edit on A'}); await Y.syncNow();", nid)
    stats = js(b, "return await Y.syncNow();")
    assert stats["conflicts"] >= 1
    js(a, "await Y.syncNow();")
    assert js(a, "return (await S.get('personal_notes', arg)).body;", nid) == "edit on B, again"  # B's version 3 beats A's version 2
    assert js(b, "return (await S.get('personal_notes', arg)).body;", nid) == "edit on B, again"
    assert not [s for s in sent if MARKER in s or "edit on B" in s]  # only ciphertext went up
    # revocation: A disconnects B; B is told and stops syncing
    devices = js(a, "return (await Y.devices()).devices;")
    bid = [d["id"] for d in devices if d["name"] == "Device B"][0]
    js(a, "await Y.revoke(arg);", bid)
    err = js(b, "try { await Y.syncNow(); return 'synced'; } catch (e) { return e.status; }")
    assert err == 401
    st = js(b, "return await Y.status();")
    assert st["enabled"] is False and "disconnected" in st["last_off"]["reason"]
    assert js(b, "return (await S.list('personal_notes')).length;") == 2  # its data stays on the device
    ca.close(); cb.close()


def test_settings_page_pairing_ui(browser):
    ca, a = open_page(browser, "/my/settings")
    js(a, "await Y.enable('Desk');")
    a.reload()
    a.wait_for_selector("[data-sync-on]:not([hidden])")
    a.click("[data-pair-start]")
    a.wait_for_selector("[data-qr] svg")
    code = a.locator("[data-pair-code]").inner_text()
    assert re.match(r"^[A-Z2-9]{4}-[A-Z2-9]{4}$", code)
    assert a.locator("[data-pair-expiry]").inner_text().startswith(("9:", "10:"))
    cb, b = open_page(browser, "/my/settings#pair=" + code)  # what scanning the QR opens
    b.wait_for_selector("[data-join-dialog][open]")
    assert b.input_value("[data-join-form] [name=code]") == code
    b.click("[data-join-form] button[type=submit]")
    b.wait_for_selector("[data-join-wait]:not([hidden])")
    a.wait_for_selector("[data-pair-step=approve]:not([hidden])", timeout=10000)
    assert a.locator("[data-joiner-fp]").inner_text() == b.locator("[data-join-fp]").inner_text()
    a.click("[data-pair-approve]")
    b.wait_for_selector("[data-join-msg] >> text=Connected", timeout=10000)
    ca.close(); cb.close()


def test_personal_pages_work_offline(browser):
    c, pg = open_page(browser, "/my/calendar")
    pg.evaluate("navigator.serviceWorker.ready.then(() => true)")
    pg.reload()
    pg.wait_for_function("navigator.serviceWorker.controller !== null")
    for path in ("/my/notes", "/my/reminders", "/my/ask", "/my/settings"):
        pg.goto(BASE + path)  # visit once online so each page is cached
        pg.wait_for_function("window.MMCal && MMCal.haveTable()")
    c.set_offline(True)
    pg.goto(BASE + "/my/reminders")
    pg.wait_for_function("window.MMCal && MMCal.haveTable()")  # the Misri table came from the device copy
    pg.wait_for_selector("[data-rem=friday_nails]")
    pg.goto(BASE + "/my/ask")
    pg.wait_for_function("window.__myAsk")
    pg.evaluate("window.__myAsk.ask('What reminders do I have?')")
    pg.wait_for_selector(".msg.assistant >> text=Friday nail cutting")
    c.set_offline(False)
    c.close()


def test_sync_key_and_pass_are_never_stored_as_text(browser):
    c, pg = open_page(browser, "/my/settings")
    got = js(pg, """
      await Y.enable('Desk');
      const rec = await S.getLocal('sync_meta', 'state'), dk = await S.getLocal('sync_meta', 'device_key');
      const st = await Y.status();
      return {fields: Object.keys(rec).sort(), sealed: !!(rec.sealed && rec.sealed.ct), dkType: dk.key.constructor.name,
              dkExtractable: dk.key.extractable, enabled: st.enabled};""")
    assert "key" not in got["fields"] and "token" not in got["fields"] and got["sealed"]
    assert got["dkType"] == "CryptoKey" and got["dkExtractable"] is False and got["enabled"] is True
    # the browser refuses to hand out the device key's bytes
    assert js(pg, "const dk = await S.getLocal('sync_meta', 'device_key'); try { await crypto.subtle.exportKey('raw', dk.key); return 'exported'; } catch (e) { return e.name; }") == "InvalidAccessError"
    # sync still works with the sealed state, and an older plain-text state is sealed on first read
    assert js(pg, "return (await Y.syncNow()).enabled !== false;")
    js(pg, """const rec = await S.getLocal('sync_meta', 'state'); delete rec.sealed;
              await S.putLocal('sync_meta', Object.assign(rec, {key: Y._newKey(), token: 'old-token'}));""")
    fields = js(pg, "const s = await Y._state(); return [s.token, Object.keys(await S.getLocal('sync_meta', 'state')).sort()];")
    assert fields[0] == 'old-token'  # still usable after sealing
    fields = fields[1]
    assert "key" not in fields and "token" not in fields and "sealed" in fields
    # turning sync off forgets both the sealed state and the device key
    js(pg, "await Y.disable();")
    assert js(pg, "return [await S.getLocal('sync_meta', 'state'), await S.getLocal('sync_meta', 'device_key')];") == [None, None]
    c.close()
