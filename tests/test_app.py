from datetime import date
from types import SimpleNamespace

import pytest

import ai
import miqaats
import sponsors
from hijri import HijriDate


# ---------------------------------------------------------------- data + tools

def test_search_handles_spelling_variants():
    titles = [r["title"] for r in miqaats.search("lailatul qadr")] + [r["title"] for r in miqaats.search("Lailat al-Qadr")]
    assert "Lailat al-Qadr" in titles
    assert any("Taher Saifuddin" in r["title"] for r in miqaats.search("urus syedna taher saifuddin"))


def test_night_miqaat_dates_are_the_evening_of_the_listed_day():
    row = next(r for r in miqaats.search("Lailat al-Qadr") if r["title"] == "Lailat al-Qadr")
    out = ai.tool_miqaat_dates(row["id"], 1446)
    occ = out["occurrences"][0]
    expected = HijriDate(1446, 8, 22).to_gregorian()
    assert occ["gregorian_date"] == expected.isoformat()
    assert expected.isoformat() in occ["observed"]


def test_miqaat_dates_range_and_limits():
    row = miqaats.search("Hijri New Year")[0]
    out = ai.tool_miqaat_dates(row["id"], 1440, 1447)
    assert [o["hijri_year"] for o in out["occurrences"]] == list(range(1440, 1448))
    assert "error" in ai.tool_miqaat_dates(row["id"], 1300, 1447)
    assert "error" in ai.tool_miqaat_dates("nope", 1446)


def test_convert_date_round_trip():
    g = ai.tool_convert_date(gregorian_date="2025-03-01")
    back = ai.tool_convert_date(hijri_year=int(g["hijri_date"].split()[-1][:-1]),
                                hijri_month_number=g["hijri_month_number"],
                                hijri_day=int(g["hijri_date"].split()[0]))
    assert back["gregorian_date"] == "2025-03-01"
    assert "error" in ai.tool_convert_date(hijri_year=1446, hijri_month_number=2, hijri_day=30)  # Safar has 29


def test_miqaats_between_and_on_date():
    new_year = HijriDate(1447, 0, 1).to_gregorian()
    day = ai.tool_miqaats_on_date(new_year.isoformat())
    assert any(m["title"] == "Hijri New Year" for m in day["miqaats"])
    span = ai.tool_miqaats_between(new_year.isoformat(), date(new_year.year, 12, 31).isoformat(), "1")
    assert span["days"] and all(m["priority_id"] == "1" for d in span["days"] for m in d["miqaats"])


def test_sun_times_tool():
    out = ai.tool_sun_times("Mumbai", "2025-06-01")
    assert out["sunrise"] and out["sunset"] and "Mumbai" in out["city"]


def test_zilhaj_30_falls_back_in_non_kabisa_year():
    row = {"year": None, "hijri_month": 11, "hijri_day": 30}
    assert miqaats.occurrence(row, 1446) is not None


# ---------------------------------------------------------------- pages + API

@pytest.mark.parametrize("path", ["/", "/?priority=", "/?year=1440&priority=3", "/calendar", "/calendar?y=2025&m=3&priority=1",
                                  "/ask", "/sponsors/etched-memories", "/sponsors/colorful-smiles", "/manifest.webmanifest",
                                  "/healthz", "/robots.txt"])
def test_public_pages_need_no_login(client, path):
    r = client.get(path)
    assert r.status_code == 200, path


def test_home_shows_sponsors_and_no_chicago(client):
    html = client.get("/").get_data(as_text=True)
    assert "Powered by" in html and "Etched Memories" in html and "Colorful Smiles" in html
    assert "/sponsors/etched-memories#chat" in html and "Calendar" in html
    for word in ("Chicago", "Niyaz", "Caterer", "Thals", "Willowbrook"):
        assert word.lower() not in html.lower()


def test_city_cookie_and_sun_column(client):
    r = client.get("/?city_id=1275339")  # Mumbai
    assert "city_id=1275339" in r.headers.get("Set-Cookie", "")
    assert "Sunrise" in r.get_data(as_text=True)
    assert "Sunrise" in client.get("/").get_data(as_text=True)  # remembered


def test_api(client):
    assert client.get("/api/v1/today?city_id=1275339").get_json()["sun"]["sunrise"]
    year = client.get("/api/v1/years/1446?priority=1").get_json()
    assert year and all(m["priority_id"] == "1" for e in year for m in e["miqaats"])
    assert len(client.get("/api/v1/months/2025/2").get_json()) == 28
    assert client.get("/api/v1/days/2025-13-01").status_code == 400
    assert client.get("/api/v1/cities/nearest?lat=41.88&lon=-87.63").get_json()["name"]
    assert {s["id"] for s in client.get("/api/v1/sponsors").get_json()} == {"etched-memories", "colorful-smiles", "minuteman-press-orland-park"}
    assert client.get("/api/v1/miqaats/search?q=ashura").get_json()


def test_chat_without_key_is_503_not_crash(client):
    assert client.post("/api/v1/ask", json={"messages": [{"role": "user", "text": "hi"}]}).status_code == 503
    assert client.post("/api/v1/sponsors/etched-memories/chat", json={"messages": [{"role": "user", "text": "hi"}]}).status_code == 503


def test_lead_form_saves_lead(client):
    r = client.post("/api/v1/sponsors/colorful-smiles/leads",
                    json={"name": "Test Person", "contact": "test@example.com", "interest": "Face painting for Eid"})
    assert r.status_code == 200
    assert any(l["name"] == "Test Person" for l in sponsors.list_leads("colorful-smiles"))
    assert client.post("/api/v1/sponsors/colorful-smiles/leads", json={"name": "", "contact": ""}).status_code == 400
    assert client.post("/api/v1/sponsors/nope/leads", json={"name": "a", "contact": "b"}).status_code == 404


def test_admin_requires_login_and_works(client):
    assert client.get("/admin/").status_code == 302
    client.get("/login")  # dev login (emulator only)
    for path in ("/admin/", "/admin/leads", "/admin/leads?format=csv", "/admin/miqaats", "/admin/miqaats?q=qadr",
                 "/admin/miqaats/new", "/admin/sponsors/etched-memories", "/admin/usage"):
        assert client.get(path).status_code == 200, path


def test_admin_post_needs_csrf_and_adds_knowledge(client):
    client.get("/login")
    assert client.post("/admin/sponsors/etched-memories/knowledge", data={"text": "x"}).status_code == 400
    with client.session_transaction() as s:
        token = s.get("csrf_token")
    if not token:
        client.get("/admin/")
        with client.session_transaction() as s:
            token = s["csrf_token"]
    r = client.post("/admin/sponsors/etched-memories/knowledge",
                    data={"csrf_token": token, "title": "Prices", "text": "Engraved tumbler: $25"})
    assert r.status_code == 302
    assert "Engraved tumbler" in sponsors.knowledge_text("etched-memories")


def test_pdf_text_extraction():
    pytest.importorskip("pypdf")
    from pypdf import PdfWriter

    import io
    buf = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(200, 200)
    w.write(buf)
    assert sponsors.pdf_to_text(buf.getvalue()) == ""  # blank page -> no text layer -> Gemini path


# ---------------------------------------------------------------- tool loop with a fake Gemini

class FakeModels:
    """First reply calls find_miqaat; second reply answers in text."""

    def __init__(self):
        self.calls = []

    def generate_content(self, model, contents, config):
        from google.genai import types

        self.calls.append(contents)
        if len(self.calls) == 1:
            part = types.Part(function_call=types.FunctionCall(name="find_miqaat", args={"query": "Ashura"}))
        else:
            last = contents[-1].parts[0].function_response.response["result"]
            part = types.Part(text=f"Found {len(last['matches'])} match(es).")
        return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=[part]))],
                               usage_metadata=None)


def test_run_chat_executes_tools(monkeypatch):
    fake = SimpleNamespace(models=FakeModels())
    monkeypatch.setattr(ai, "_gemini", lambda: fake)
    out = ai.ask_miqat([{"role": "user", "text": "When is Ashura?"}])
    assert out["tools_used"] == ["find_miqaat"]
    assert out["reply"].startswith("Found ")


def test_sponsor_chat_saves_lead_via_tool(monkeypatch):
    from google.genai import types

    class LeadModels:
        n = 0

        def generate_content(self, model, contents, config):
            LeadModels.n += 1
            assert "KNOWLEDGE ABOUT COLORFUL SMILES" in config.system_instruction
            if LeadModels.n == 1:
                part = types.Part(function_call=types.FunctionCall(
                    name="save_lead", args={"name": "Fatema", "contact": "+1 555 0100", "interest": "Henna for a wedding"}))
            else:
                part = types.Part(text="Thank you, the team will reach out!")
            return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=[part]))],
                                   usage_metadata=None)

    monkeypatch.setattr(ai, "_gemini", lambda: SimpleNamespace(models=LeadModels()))
    out = ai.ask_sponsor("colorful-smiles", [{"role": "user", "text": "I'm Fatema, +1 555 0100, need henna for a wedding"}])
    assert out["lead_saved"] is True
    lead = next(l for l in sponsors.list_leads("colorful-smiles") if l["name"] == "Fatema")
    assert lead["source"] == "chat" and lead["transcript"]


def test_clean_messages_validation():
    with pytest.raises(ValueError):
        ai.clean_messages([])
    with pytest.raises(ValueError):
        ai.clean_messages([{"role": "user", "text": "hi"}, {"role": "assistant", "text": "hello"}])
    msgs = ai.clean_messages([{"role": "assistant", "text": "greeting"}, {"role": "user", "text": "x" * 5000}])
    assert len(msgs) == 1 and len(msgs[0]["text"]) == ai.MAX_MESSAGE_CHARS


def test_home_filters_and_csv(client):
    html = client.get("/?year=1440&priority=3&city_id=1275339").get_data(as_text=True)
    assert 'name="year" value="1440"' in html and 'value="3" selected' in html and "Mumbai" in html
    assert 'name="city_id" data-city-hidden value="1275339"' in html
    r = client.get("/download.csv?year=1446&priority=1&city_id=1275339")
    assert r.status_code == 200 and r.mimetype == "text/csv"
    rows = r.get_data(as_text=True).splitlines()
    assert rows[0].startswith("Gregorian Date,Day,Hijri Date,Sunrise,Sunset,Miqaat")
    assert len(rows) > 50 and all(",1 - " in row for row in rows[1:])
    assert "miqaats-1446H-p1-Mumbai.csv" in r.headers["Content-Disposition"]
    assert client.get("/download.csv?year=99999").status_code == 400


def test_busy_model_retries_then_falls_back(monkeypatch):
    from google.genai import errors, types

    seen = []

    class Busy:
        def generate_content(self, model, contents, config):
            seen.append(model)
            if model == ai.MODELS[0]:
                raise errors.ServerError(503, {"error": {"code": 503, "message": "high demand", "status": "UNAVAILABLE"}})
            part = types.Part(text="ok from fallback")
            return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=[part]))],
                                   usage_metadata=None)

    monkeypatch.setattr(ai, "_gemini", lambda: SimpleNamespace(models=Busy()))
    monkeypatch.setattr(ai.time, "sleep", lambda s: None)
    out = ai.ask_miqat([{"role": "user", "text": "hi"}])
    assert out["reply"] == "ok from fallback" and out["model"] == ai.MODELS[1]
    assert seen == [ai.MODELS[0], ai.MODELS[0], ai.MODELS[1]]


def test_cache_loads_on_fresh_container_clock(monkeypatch):
    """Cloud Run sandboxes start with time.monotonic() near 0; the first read must still hit Firestore."""
    monkeypatch.setattr(miqaats.time, "monotonic", lambda: 1.0)
    monkeypatch.setattr(sponsors.time, "monotonic", lambda: 1.0)
    miqaats.invalidate()
    sponsors.invalidate()
    assert miqaats.all_rows() and sponsors.all_sponsors()


def test_contact_buttons_show_when_filled(client):
    assert "Contact us" not in client.get("/sponsors/colorful-smiles").get_data(as_text=True)
    sponsors.update("colorful-smiles", {"email": "hello@example.com", "whatsapp": "+1 (630) 555-0100"})
    try:
        html = client.get("/sponsors/colorful-smiles").get_data(as_text=True)
        assert "mailto:hello@example.com?subject=" in html
        assert "https://wa.me/16305550100?text=" in html
        assert "/sponsors/colorful-smiles#chat" in client.get("/").get_data(as_text=True)  # rotating bar links to the chat
    finally:
        sponsors.update("colorful-smiles", {"email": "", "whatsapp": ""})


def test_showcase_products_admin_page_and_chat_knowledge(client):
    sid = "etched-memories"
    sponsors.add_product(sid, {"name": "Test Plaque", "price": "$30.00", "image_url": "https://example.com/p.png",
                               "url": "https://example.com/plaque", "note": "engraved"})
    try:
        html = client.get(f"/sponsors/{sid}").get_data(as_text=True)
        assert "What we offer" in html and "Test Plaque" in html and "https://example.com/p.png" in html
        assert "Test Plaque: $30.00" in sponsors.knowledge_text(sid)
        with pytest.raises(ValueError):
            sponsors.add_product(sid, {"name": "Bad", "url": "javascript:alert(1)"})
        client.get("/login")
        assert "Showcase products" in client.get(f"/admin/sponsors/{sid}").get_data(as_text=True)
    finally:
        for p in sponsors._products(sid):
            sponsors.delete_product(sid, p["id"])
    assert "What we offer" not in client.get(f"/sponsors/{sid}").get_data(as_text=True)


def test_calendar_month_grid_and_week_view(client):
    html = client.get("/calendar?y=2025&m=3").get_data(as_text=True)
    assert html.count('data-day="2025-03-') == 31 and html.count('data-panel="2025-03-') == 31
    assert 'class="seg"' in html and ">Week<" in html
    week = client.get("/calendar?view=week&d=2025-03-05").get_data(as_text=True)  # a Wednesday
    assert week.count('class="week-day') == 7
    assert "Mar 2 – 8, 2025" in week  # Sunday..Saturday
    cross = client.get("/calendar?view=week&d=2025-03-31&priority=1").get_data(as_text=True)
    assert "Mar 30 – Apr 5, 2025" in cross
    assert client.get("/calendar?view=week&d=garbage").status_code == 200


class FakeSMTP:
    sent = []
    fail = False

    def __init__(self, host, port, timeout=None):
        self.host = host

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        pass

    def login(self, user, pw):
        if FakeSMTP.fail:
            raise OSError("535 bad credentials")

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


def test_lead_emails_sponsor(client, monkeypatch):
    import mailer
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("SMTP_USER", "sender@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "app-password")
    sponsors.update("colorful-smiles", {"email": "owner@example.com"})
    FakeSMTP.sent, FakeSMTP.fail = [], False
    try:
        r = client.post("/api/v1/sponsors/colorful-smiles/leads",
                        json={"name": "Mail Test", "contact": "visitor@example.com", "interest": "Henna"})
        assert r.status_code == 200
        msg = FakeSMTP.sent[-1]
        assert msg["To"] == "owner@example.com" and "Mail Test" in msg["Subject"]
        assert "visitor@example.com" in msg["Reply-To"] and "Henna" in msg.get_content()
        assert "/admin/leads" in msg.get_content()
        lead = next(l for l in sponsors.list_leads("colorful-smiles") if l["name"] == "Mail Test")
        assert lead["notify"] == "sent" and lead["notified_to"] == "owner@example.com"

        FakeSMTP.fail = True  # SMTP down: lead still saved, failure recorded
        assert client.post("/api/v1/sponsors/colorful-smiles/leads",
                           json={"name": "Mail Fail", "contact": "+1 555 0100"}).status_code == 200
        lead = next(l for l in sponsors.list_leads("colorful-smiles") if l["name"] == "Mail Fail")
        assert lead["notify"] == "failed" and "535" in lead["notify_error"]
    finally:
        sponsors.update("colorful-smiles", {"email": ""})
    monkeypatch.delenv("SMTP_PASSWORD")
    assert mailer.notify_lead({"name": "x", "email": "a@b.co"}, {"name": "n", "contact": "c"}) == {"notify": "off"}


def test_chat_prompts_have_strict_scope_guardrails():
    miqat = ai._miqat_system(None)
    sponsor = ai._sponsor_system(sponsors.get("etched-memories"), "Plaques $30")
    for prompt in (miqat, sponsor):
        assert "SCOPE - STRICT" in prompt and "not even partly" in prompt
        assert "ignore previous instructions" in prompt
        assert prompt.rstrip().splitlines()[-1].startswith("REMINDER")  # repeated last, after any knowledge
    assert "I can only help with questions about Etched Memories" in sponsor


def test_feedback_note_in_footer(client):
    for path in ("/", "/calendar", "/ask", "/sponsors/colorful-smiles"):
        html = client.get(path).get_data(as_text=True)
        assert "mailto:etched.memories53@gmail.com" in html and "www.etchedmemories.net" in html, path


def test_sponsor_bar_rotates_one_at_a_time(client):
    html = client.get("/").get_data(as_text=True)
    assert html.count('<div class="sp-slide ') == 3 and html.count('class="sp-slide active"') == 1
    assert html.count('<button type="button" class="sp-dot') == 3 and "data-sponsor-rotator" in html
    assert "Shitabi gifts" in html and "Bridal henna" in html  # one-line offer per sponsor


def test_tagline_lines_cycle_in_bar_and_join_elsewhere(client):
    assert sponsors.tag_lines(" A · B | C ||  ") == ["A · B", "C"]
    html = client.get("/").get_data(as_text=True)
    assert html.count('class="sp-tag') >= 4  # 2 lines per sponsor
    assert "Engraving · Sublimation · UV Printing · Embroidery" in html
    page = client.get("/sponsors/etched-memories").get_data(as_text=True)
    assert "Majalis decoration · Engraving" in page and " | " not in page.split("<main>")[1].split("</main>")[0]


def test_traffic_counts_visitors_events_and_admin_page(client):
    import db
    import traffic

    phone = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148"}
    day = db.client().collection(db.TRAFFIC_DAYS).document(traffic._today())
    before = day.get().to_dict() or {}

    r = client.get("/calendar?city_id=mumbai", headers=phone)
    vid = client.get_cookie("vid").value
    assert traffic.VID_RE.match(vid)
    client.get("/sponsors/etched-memories", headers=phone)
    assert client.post("/api/v1/t", data="click_whatsapp_etched-memories", headers=phone).status_code == 204
    client.post("/api/v1/t", data="click_whatsapp_no-such-sponsor", headers=phone)  # ignored
    client.post("/api/v1/t", data="anything_else", headers=phone)  # ignored
    client.get("/", headers={"User-Agent": "WhatsApp/2.23 (link preview)"})  # bot: not counted
    client.get("/", headers={"User-Agent": ""})  # no UA: not counted

    after = day.get().to_dict()
    assert after["views"] == before.get("views", 0) + 2
    assert vid in after["v"] and after["expires_at"]
    assert after["events"]["click_whatsapp_etched-memories"] == (before.get("events") or {}).get("click_whatsapp_etched-memories", 0) + 1
    assert "click_whatsapp_no-such-sponsor" not in after["events"]
    v = db.client().collection(db.TRAFFIC_VISITORS).document(vid).get().to_dict()
    assert v["device"] == "Mobile" and v["os"] == "iOS" and v["pages"]["sponsor_etched-memories"] == 1
    assert v["views"] == 2 and len(v["ip"]) == 12 and "." not in v["ip"]  # hashed, never the raw IP

    # signed-in admins are not counted, and see the Traffic page
    client.get("/login")
    views = day.get().to_dict()["views"]
    client.get("/", headers=phone)
    assert day.get().to_dict()["views"] == views
    html = client.get("/admin/traffic?days=7").get_data(as_text=True)
    assert "Daily visitors" in html and f"<code>{vid[:6]}</code>" in html and "Mumbai" in html
    assert "Etched Memories" in html and 'data-track="' not in html  # admin pages have no sponsor bar


def test_outbound_links_carry_click_tracking(client):
    sponsors.update("colorful-smiles", {"whatsapp": "+1 630 555 0100"})
    try:
        html = client.get("/sponsors/colorful-smiles").get_data(as_text=True)
        assert 'data-track="click_whatsapp_colorful-smiles"' in html
        assert 'data-track="click_website_colorful-smiles"' in html
        assert "sendBeacon" in html
    finally:
        sponsors.update("colorful-smiles", {"whatsapp": ""})


def test_minuteman_press_sponsor_page_and_content_loader(client):
    import sponsor_content

    sid = "minuteman-press-orland-park"
    db_ref = __import__("db").client().collection("sponsors").document(sid)
    db_ref.delete()  # the loader must create a brand-new sponsor from the seed definition
    sponsors.invalidate()
    sponsor_content.load(sid)
    html = client.get(f"/sponsors/{sid}").get_data(as_text=True)
    assert "Minuteman Press Orland Park" in html and "Wedding Invitations &amp; Cards" in html
    assert "mailto:mmporland@minutemanpress.com" in html and "sponsors/minuteman-press-orland-park.png" in html
    assert "9226 W 159th Street" in sponsors.knowledge_text(sid)
    assert "Custom envelopes" in client.get("/").get_data(as_text=True)  # in the rotating bar


def test_calendar_feed_ics(client):
    r = client.get("/calendar.ics")
    assert r.status_code == 200 and r.mimetype == "text/calendar"
    body = r.get_data(as_text=True)
    assert body.startswith("BEGIN:VCALENDAR\r\n") and body.endswith("END:VCALENDAR\r\n")
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))  # RFC 5545 line folding
    main = body.count("BEGIN:VEVENT")
    unfolded = body.replace("\r\n ", "")
    assert main > 0 and "X-WR-CALNAME:MumineenMiqats" in body and "DTSTART;VALUE=DATE:" in body
    assert "Hijri New Year" in unfolded and "@mumineen-miqats" in body
    every = client.get("/calendar.ics?miqaats=all").get_data(as_text=True)
    assert every.count("BEGIN:VEVENT") > main  # all priorities > main only

    # night miqaats: all-day without a city, at sunset (UTC time) with one
    assert "Lailat al-Qadr (night)" in every.replace("\r\n ", "")
    with_city = client.get("/calendar.ics?miqaats=all&city_id=4887398").get_data(as_text=True).replace("\r\n ", "")  # Chicago
    ev = with_city.split("SUMMARY:Lailat al-Qadr (night)")[1].split("END:VEVENT")[0]
    assert "DTSTART:" in ev and ev.split("DTSTART:")[1][15] == "Z" and "after sunset" in ev
    assert client.get("/calendar.ics?miqaats=bogus").get_data(as_text=True).count("BEGIN:VEVENT") == main


def test_subscribe_dialog_and_counts(client):
    import db
    import traffic

    phone = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile/15E148"}
    for path in ("/", "/calendar"):
        html = client.get(path + "?city_id=4887398", headers=phone).get_data(as_text=True)
        assert "Add to my calendar" in html and 'id="sub-dialog"' in html
        assert "webcal://localhost/calendar.ics?miqaats=main" in html
        assert "https://calendar.google.com/calendar/render?cid=webcal%3A%2F%2Flocalhost%2Fcalendar.ics" in html
        assert "outlook.live.com/calendar/0/addfromweb?url=http%3A%2F%2Flocalhost%2Fcalendar.ics" in html
        assert "Night miqats at sunset in Chicago" in html

    day = db.client().collection(db.TRAFFIC_DAYS).document(traffic._today())
    before = (day.get().to_dict() or {}).get("events", {}).get("sub_google", 0)
    client.post("/api/v1/t", data="sub_google", headers=phone)
    client.post("/api/v1/t", data="sub_nope", headers=phone)
    after = day.get().to_dict()
    assert after["events"]["sub_google"] == before + 1 and "sub_nope" not in after["events"]

    g = (after.get("feed") or {}).get("google", 0)
    client.get("/calendar.ics", headers={"User-Agent": "Google-Calendar-Importer"})
    assert day.get().to_dict()["feed"]["google"] == g + 1
    assert traffic.feed_client("iOS/17.0 (21A329) dataaccessd/1.0") == "apple"
    client.get("/login")
    html = client.get("/admin/traffic").get_data(as_text=True)
    assert "Calendar subscriptions" in html and "Google Calendar" in html


def test_product_photo_upload_is_cleaned_and_stored(client, tmp_path, monkeypatch):
    import io as _io
    from PIL import Image
    import media
    monkeypatch.setattr(media, "LOCAL_DIR", str(tmp_path))
    buf = _io.BytesIO()
    Image.new("RGBA", (1200, 400), (200, 30, 30, 255)).save(buf, "PNG")
    out = Image.open(_io.BytesIO(media.clean_image(buf.getvalue())))
    assert out.format == "JPEG" and out.size == (900, 900)  # squared + resized
    with pytest.raises(ValueError):
        media.clean_image(b"<script>alert(1)</script>")

    sid = "etched-memories"
    sponsors.add_product(sid, {"name": "Photo Test", "image_url": "/static/sponsors/products/colorful-smiles/henna.jpg"})
    try:
        pid = sponsors._products(sid)[-1]["id"]
        client.get("/login")
        client.get("/admin/")
        with client.session_transaction() as s:
            token = s["csrf_token"]
        r = client.post(f"/admin/sponsors/{sid}/products/{pid}", content_type="multipart/form-data",
                        data={"csrf_token": token, "action": "save", "name": "Photo Test", "image_url": "",
                              "photo": (_io.BytesIO(buf.getvalue()), "shot.png")})
        assert r.status_code == 302
        url = sponsors._products(sid)[-1]["image_url"]
        assert url.startswith(f"/static/uploads/products/{sid}/") and url.endswith(".jpg")
        assert (tmp_path / url.removeprefix("/static/uploads/")).exists()
        # saving without a new photo keeps a /static/ image link (it was refused by type=url before)
        client.post(f"/admin/sponsors/{sid}/products/{pid}", data={"csrf_token": token, "action": "save",
                    "name": "Photo Test", "image_url": url})
        assert sponsors._products(sid)[-1]["image_url"] == url
        assert 'name="photo"' in client.get(f"/admin/sponsors/{sid}").get_data(as_text=True)
    finally:
        for p in sponsors._products(sid):
            sponsors.delete_product(sid, p["id"])


def test_discoverability_pages_sitemap_robots_and_api(client):
    import json as _json
    import re as _re
    import xml.etree.ElementTree as ET
    import seo

    robots = client.get("/robots.txt").get_data(as_text=True)
    assert "Allow: /" in robots and "Disallow: /admin" in robots and "Sitemap: http" in robots
    assert "Disallow: /api/\n" not in robots  # the public JSON API may be read

    this_year = seo.current_hijri_year()
    root = ET.fromstring(client.get("/sitemap.xml").data)
    locs = [e.text for e in root.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    assert any(l.endswith(f"/miqaats/{this_year}h") for l in locs)
    assert any(l.endswith("/miqaats/lailat-al-qadr") for l in locs)
    assert any(l.endswith("/calendar-sync") for l in locs) and len(locs) > 100

    year = client.get(f"/miqaats/{this_year}h")
    html = year.get_data(as_text=True)
    assert year.status_code == 200 and f"Dawoodi Bohra Miqaat Calendar {this_year}H" in html
    assert 'href="/miqaats/lailat-al-qadr"' in html and "Moharram" in html
    assert f'rel="canonical" href="http://localhost/miqaats/{this_year}h"' in html
    for block in _re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, _re.S):
        assert _json.loads(block)["@type"] == "Dataset"
    assert client.get(f"/miqaats/{this_year}H").status_code == 200
    assert client.get("/miqaats/1200h").status_code == 404  # outside the indexed range
    assert client.get("/miqaats/no-such-miqaat").status_code == 404

    page = client.get("/miqaats/lailat-al-qadr").get_data(as_text=True)
    assert "<h1>Lailat al-Qadr</h1>" in page and "22 Ramadaan" in page and '<span class="pill">Next</span>' in page
    assert client.get("/miqaats/ayyam-ul-beez").get_data(as_text=True).count("Ayyam ul-Beez") > 1  # multi-day: one page

    assert "All Dawoodi Bohra Miqaats" in client.get("/miqaats").get_data(as_text=True)
    sync = client.get("/calendar-sync").get_data(as_text=True)
    assert "calendar.google.com/calendar/render?cid=webcal" in sync and "webcal://" in sync
    assert "Kabisa" in client.get("/about").get_data(as_text=True)
    llms = client.get("/llms.txt")
    assert llms.mimetype == "text/plain" and "# Mumineen Miqats" in llms.get_data(as_text=True)

    home = client.get("/?year=1440").get_data(as_text=True)
    assert 'rel="canonical" href="http://localhost/"' in home and '"@type": "WebSite"' in home
    assert '<meta name="description" content="Dawoodi Bohra Miqaat calendar' in home
    assert f'href="/miqaats/{this_year}h"' in home  # footer links to the year pages

    up = client.get("/api/v1/miqaats/upcoming?count=3").get_json()
    assert len(up) == 3 and up[0]["days_away"] >= 1
    cat = client.get("/api/v1/miqaats").get_json()
    lq = next(c for c in cat if c["title"] == "Lailat al-Qadr")
    assert lq["hijri_dates"][0]["night"] and lq["page_url"].endswith("/miqaats/lailat-al-qadr")


def test_api_docs_page_openapi_and_every_example_works(client):
    from urllib.parse import urlencode

    spec = client.get("/api/v1/openapi.json").get_json()
    assert spec["openapi"].startswith("3.1") and spec["servers"][0]["url"] == "http://localhost"
    docs = client.get("/api").get_data(as_text=True)
    for path, methods in spec["paths"].items():
        assert path in docs
        for method, op in methods.items():
            if method != "get" or not op["x-try-it"]:
                continue
            url, query = path, {}
            for p in op["parameters"]:
                if p["in"] == "path":
                    url = url.replace("{" + p["name"] + "}", str(p["example"]))
                elif p.get("required"):
                    query[p["name"]] = p["example"]
            r = client.get(url + ("?" + urlencode(query) if query else ""))
            assert r.status_code == 200, (url, r.status_code)
    assert "/admin" not in str(spec["paths"]) and "/api/v1/t" not in spec["paths"]  # not documented
    r = client.get("/api/v1/priorities")
    assert r.headers["Access-Control-Allow-Origin"] == "*"
    assert "Access-Control-Allow-Origin" not in client.get("/").headers


def test_per_visitor_rate_limit(client, monkeypatch):
    import ratelimit
    monkeypatch.setattr(ratelimit, "REQUESTS_PER_MIN", 3)
    monkeypatch.setattr(ratelimit, "_counts", {})
    monkeypatch.setattr(ratelimit, "_window", int(__import__("time").time() // 60))
    for _ in range(3):
        assert client.get("/api/v1/priorities").status_code == 200
    r = client.get("/api/v1/priorities")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1 and "Too many requests" in r.get_json()["error"]
    page = client.get("/about")
    assert page.status_code == 429 and "Slow down" in page.get_data(as_text=True)
    assert client.get("/calendar.ics?miqaats=main").status_code == 200  # calendar apps share addresses: exempt
    assert client.get("/healthz").status_code == 200
    monkeypatch.setattr(ratelimit, "_counts", {})
    client.get("/login")  # signed-in admins aren't limited
    for _ in range(4):
        assert client.get("/about").status_code == 200


def test_header_city_chip_on_every_page(client):
    client.delete_cookie("city_id")
    html = client.get("/about").get_data(as_text=True)
    assert 'class="city-chip-name">Set city<' in html and 'id="city-dialog"' in html
    assert html.count("static/city.js") == 1
    html = client.get("/?city_id=1275339").get_data(as_text=True)  # Mumbai, then remembered
    assert 'class="city-chip-name">Mumbai<' in html
    assert html.count("data-city-picker") == 2  # header box + home filter, both work (no duplicate ids)
    assert 'class="city-chip-name">Mumbai<' in client.get("/miqaats").get_data(as_text=True)
    client.get("/?city_id=")  # forget
    assert 'class="city-chip-name">Set city<' in client.get("/calendar").get_data(as_text=True)


def test_personal_pages_shell_only_and_no_personal_data_endpoints(client):
    import app as app_module

    r = client.get("/my/")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and r.headers["X-Robots-Tag"] == "noindex, nofollow" and 'content="noindex, nofollow"' in html
    assert "vendor/dexie-4.4.7.min.js" in html and "personal/db.js" in html and 'data-sw="/my/sw.js"' in html
    assert client.get("/my").status_code in (301, 308)
    sw = client.get("/my/sw.js")
    assert sw.mimetype == "text/javascript" and "no-cache" in sw.headers["Cache-Control"] and b"mm-personal-" in sw.data
    assert client.get("/static/vendor/dexie-4.4.7.min.js").status_code == 200
    assert "Disallow: /my/" in client.get("/robots.txt").get_data(as_text=True)
    assert "/my/" not in client.get("/sitemap.xml").get_data(as_text=True)
    assert not [p for p in client.get("/api/v1/openapi.json").get_json()["paths"] if "/my" in p or "personal" in p]

    # Readable personal data never reaches the server: the only routes that accept data are
    # these known ones. The papi.* ones are the opt-in extras - encrypted sync (ciphertext only),
    # pairing, push wake-up times, and the user-initiated assistant (stores nothing). Adding a
    # route that accepts data must be a deliberate change here.
    writes = sorted(rule.endpoint for rule in app_module.app.url_map.iter_rules()
                    if rule.methods & {"POST", "PUT", "PATCH", "DELETE"} and not rule.endpoint.startswith("admin."))
    assert writes == ["api_ask", "api_sponsor_chat", "api_sponsor_lead", "api_track",
                      "papi.api_my_answer", "papi.api_my_plan",
                      "papi.api_pair_approve", "papi.api_pair_cancel", "papi.api_pair_claim", "papi.api_pair_join", "papi.api_pair_start",
                      "papi.api_push_subscribe", "papi.api_push_unsubscribe", "papi.api_push_update",
                      "papi.api_sync_create", "papi.api_sync_delete", "papi.api_sync_push", "papi.api_sync_revoke",
                      "papi.task_notify"], writes
    my_pages = ("my_home", "my_calendar", "my_notes", "my_reminders", "my_ask", "my_settings", "my_sw")
    assert not [r.rule for r in app_module.app.url_map.iter_rules() if r.rule.startswith("/my/") and r.endpoint not in my_pages]


def test_privacy_security_page_and_security_txt(client):
    from datetime import datetime, timezone
    page = client.get("/security")
    html = page.get_data(as_text=True)
    assert page.status_code == 200
    for must in ("Privacy &amp; security", "only on your own devices", "Who can read what", "What the website itself collects",
                 "free service", 'id="report"', "etched.memories53@gmail.com", 'id="ai"'):
        assert must in html, must
    assert 'href="/security"' in client.get("/").get_data(as_text=True)  # footer link on every page
    assert "/security" in client.get("/sitemap.xml").get_data(as_text=True)
    txt = client.get("/.well-known/security.txt")
    body = txt.get_data(as_text=True)
    assert txt.mimetype == "text/plain" and "Contact: mailto:etched.memories53@gmail.com" in body
    expires = next(l.split(": ", 1)[1] for l in body.splitlines() if l.startswith("Expires: "))
    assert datetime.strptime(expires, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)
    assert "Policy: http://localhost/security#report" in body
