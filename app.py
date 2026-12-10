"""MumineenMiqats - public miqaat calendar with sunrise/sunset, a miqat Q&A
assistant, and the app's sponsors (Etched Memories, Colorful Smiles).

Public pages need no sign-in. /admin (admin_views.py) needs a Google sign-in
from an ALLOWED_EMAILS account.

Every page is a thin view over the same data the /api/v1 endpoints return, so
the planned Android/iOS apps can use the API directly with no backend changes.
"""

from __future__ import annotations

import calendar as pycal
import logging
import os
from datetime import date, datetime, timedelta, timezone

from flask import Flask, Response, abort, jsonify, make_response, render_template, request, send_from_directory, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

import admin_views
import ai
import apidocs
import auth
import cities
import miqaats
import personal_api
import plugins
import push
import ratelimit
import seo
import sponsors
import sun
import traffic
from hijri import MONTH_NAMES, MONTH_NAMES_SHORT, HijriDate, days_in_month

logging.basicConfig(level=logging.INFO)

APP_NAME = "MumineenMiqats"
CITY_COOKIE = "city_id"

app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]
app.config.update(
    SESSION_COOKIE_SECURE=not os.environ.get("FIRESTORE_EMULATOR_HOST"),
    SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=25 * 1024 * 1024,  # PDF uploads
)
# Cloud Run terminates TLS and forwards plain HTTP with X-Forwarded-* headers.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

auth.init_app(app)
app.register_blueprint(admin_views.bp)
app.register_blueprint(personal_api.bp)


@app.template_filter("wa_link")
def wa_link(number: str | None, sponsor_name: str = "") -> str:
    """WhatsApp click-to-chat link: wa.me wants digits only (country code, no +)."""
    digits = "".join(ch for ch in str(number or "") if ch.isdigit())
    if not digits:
        return ""
    from urllib.parse import quote
    text = f"Salaam {sponsor_name}, I found you on {APP_NAME}." if sponsor_name else ""
    return f"https://wa.me/{digits}" + (f"?text={quote(text)}" if text else "")


@app.template_filter("nice_date")
def nice_date(iso: str) -> str:
    """'2026-06-15' -> 'Mon, Jun 15, 2026'."""
    d = date.fromisoformat(iso)
    return f"{d.strftime('%a, %b')} {d.day}, {d.year}"


@app.template_filter("mailto_link")
def mailto_link(email: str | None, sponsor_name: str = "") -> str:
    if not email:
        return ""
    from urllib.parse import quote
    return f"mailto:{email}?subject={quote(f'Enquiry via {APP_NAME}')}"


@app.context_processor
def inject_globals():
    return {
        "app_name": APP_NAME,
        "current_user": auth.current_user(),
        "sponsors_list": [sponsors.public_view(s) for s in sponsors.all_sponsors()],
        "chat_enabled": ai.enabled(),
        "footer_hijri_year": seo.current_hijri_year(),
        "header_city": _city(),  # shown in the header chip (from ?city_id= or the remembered cookie)
        # Google Search Console "HTML tag" verification code (just the content="..." value)
        "google_site_verification": os.environ.get("GOOGLE_SITE_VERIFICATION", "").strip(),
    }


@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if request.method == "GET" and (request.path.startswith("/api/v1/") or request.path == "/calendar.ics") \
            and not request.path.startswith(PRIVATE_API_PREFIXES):
        # read-only public data: other sites and apps may call it from the browser (no cookies involved)
        resp.headers.setdefault("Access-Control-Allow-Origin", "*")
    return resp


# Personal-feature APIs: never readable from other sites.
PRIVATE_API_PREFIXES = ("/api/v1/my/", "/api/v1/sync/", "/api/v1/push/")

# Not counted against the per-visitor limit: static files, the health check, and the
# calendar feed (Google/Outlook fetch every subscriber's feed from a few shared addresses).
RATE_LIMIT_EXEMPT = ("static", "healthz", "calendar_feed", "papi.task_notify")


@app.before_request
def limit_requests():
    if request.endpoint in RATE_LIMIT_EXEMPT or (auth.current_user() or {}).get("is_admin"):
        return None
    wait = ratelimit.hit(ratelimit.client_ip(request))
    if not wait:
        return None
    headers = {"Retry-After": str(wait)}
    if request.path.startswith("/api/"):
        return jsonify({"error": f"Too many requests - please wait {wait} seconds."}), 429, headers
    return render_template("message.html", title="Slow down a little",
                           message=f"Too many requests from your connection. Please try again in {wait} seconds."), 429, headers


@app.after_request
def count_page_view(resp):
    if request.endpoint in traffic.PAGE_ENDPOINTS:
        city = cities.get_city(request.args.get(CITY_COOKIE) or request.cookies.get(CITY_COOKIE))
        return traffic.record_page(resp, (city or {}).get("name"))
    return resp


# ---------------------------------------------------------------- shared payloads

def _hijri_payload(h: HijriDate) -> dict:
    return {"year": h.year, "month": h.month, "month_number": h.month + 1, "month_name": h.month_name,
            "month_name_short": h.month_name_short, "day": h.day}


def _sun(city: dict | None, d: date) -> dict | None:
    return sun.sun_times(city["latitude"], city["longitude"], city["timezone"], d) if city else None


def _day_payload(d: date, priority: str | None, city: dict | None) -> dict:
    h = HijriDate.from_gregorian(d)
    payload = {
        "gregorian_date": d.isoformat(),
        "day_name": d.strftime("%A"),
        "hijri_date": _hijri_payload(h),
        "miqaats": miqaats.for_hijri_date(h, priority),
    }
    if city:
        payload["sun"] = _sun(city, d)
    return payload


def _year_payload(hijri_year: int, priority: str | None, city: dict | None) -> list[dict]:
    """One entry per Gregorian day in the Hijri year that has matching miqaats."""
    index = miqaats.year_index(hijri_year, priority)
    d = HijriDate(hijri_year, 0, 1).to_gregorian()
    end = HijriDate(hijri_year, 11, days_in_month(hijri_year, 11)).to_gregorian()
    out = []
    while d <= end:
        h = HijriDate.from_gregorian(d)
        found = index.get((h.month, h.day))
        if found:
            entry = {"gregorian_date": d.isoformat(), "day_name": d.strftime("%A"),
                     "hijri_date": _hijri_payload(h), "miqaats": found}
            if city:
                entry["sun"] = _sun(city, d)
            out.append(entry)
        d += timedelta(days=1)
    return out


def _month_payload(year: int, month: int, priority: str | None, city: dict | None) -> list[dict]:
    """Every day of a Gregorian month (calendar grid), with its Hijri date and miqaats."""
    out = []
    for n in range(1, pycal.monthrange(year, month)[1] + 1):
        d = date(year, month, n)
        out.append(_day_payload(d, priority, city))
    return out


def _parse_priority(raw: str | None) -> str | None:
    return raw if raw in ("1", "2", "3") else None


def _city() -> dict | None:
    """City from ?city_id= (and remember it), else the visitor's cookie."""
    raw = request.args.get(CITY_COOKIE)
    if raw is not None:
        return cities.get_city(raw)
    return cities.get_city(request.cookies.get(CITY_COOKIE))


def _remember_city(resp):
    raw = request.args.get(CITY_COOKIE)
    if raw is not None:
        if raw and cities.get_city(raw):
            resp.set_cookie(CITY_COOKIE, raw, max_age=60 * 60 * 24 * 400, samesite="Lax",
                            secure=app.config["SESSION_COOKIE_SECURE"])
        elif raw == "":
            resp.delete_cookie(CITY_COOKIE)
    return resp


def _next_miqaats(today: date, priority: str | None, count: int = 3) -> list[dict]:
    """The next few days with miqaats, crossing into next Hijri year if needed."""
    h = HijriDate.from_gregorian(today)
    upcoming = [e for e in _year_payload(h.year, priority, None) if e["gregorian_date"] > today.isoformat()]
    if len(upcoming) < count:
        upcoming += _year_payload(h.year + 1, priority, None)
    for e in upcoming:
        e["days_away"] = (date.fromisoformat(e["gregorian_date"]) - today).days
    return upcoming[:count]


# ---------------------------------------------------------------- pages

@app.get("/")
def index():
    today = date.today()
    today_h = HijriDate.from_gregorian(today)
    hijri_year = request.args.get("year", type=int) or today_h.year
    raw_priority = request.args.get("priority")
    priority = "1" if raw_priority is None else _parse_priority(raw_priority)
    city = _city()

    entries = _year_payload(hijri_year, priority, city)
    today_iso = today.isoformat()
    resp = make_response(render_template(
        "index.html",
        hijri_year=hijri_year,
        priority=priority,
        priority_names=miqaats.priority_names(),
        city=city,
        today=_day_payload(today, None, city),
        next_up=_next_miqaats(today, "1"),
        past_entries=[e for e in entries if e["gregorian_date"] < today_iso],
        upcoming_entries=[e for e in entries if e["gregorian_date"] >= today_iso],
        today_iso=today_iso,
        is_current_year=hijri_year == today_h.year,
        today_hijri_year=today_h.year,
        seo_years=seo.year_range(),
    ))
    return _remember_city(resp)


@app.get("/calendar")
def calendar_view():
    """Month grid (default) or week list. Month: ?y=&m=  Week: ?view=week&d=YYYY-MM-DD.
    Both take ?priority= and the remembered city."""
    today = date.today()
    priority = _parse_priority(request.args.get("priority"))
    city = _city()
    view = "week" if request.args.get("view") == "week" else "month"
    common = dict(view=view, priority=priority, priority_names=miqaats.priority_names(), city=city,
                  today_iso=today.isoformat(), weekday_headers=["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"])

    if view == "week":
        try:
            anchor = date.fromisoformat(request.args.get("d", "")) if request.args.get("d") else today
        except ValueError:
            anchor = today
        start = anchor - timedelta(days=(anchor.weekday() + 1) % 7)  # Sunday
        days = [_day_payload(start + timedelta(days=i), priority, city) for i in range(7)]
        end = start + timedelta(days=6)
        h1, h2 = HijriDate.from_gregorian(start), HijriDate.from_gregorian(end)
        title = (f"{start.strftime('%b')} {start.day} – {end.day}, {end.year}" if start.month == end.month
                 else f"{start.strftime('%b')} {start.day} – {end.strftime('%b')} {end.day}, {end.year}")
        resp = make_response(render_template(
            "calendar.html", **common, days=days, title=title, hijri_span=_hijri_span(h1, h2),
            year=anchor.year, month=anchor.month, anchor_iso=anchor.isoformat(),
            prev_d=(start - timedelta(days=7)).isoformat(), next_d=(start + timedelta(days=7)).isoformat(),
        ))
        return _remember_city(resp)

    year = request.args.get("y", type=int) or today.year
    month = max(1, min(12, request.args.get("m", type=int) or today.month))
    days = {d["gregorian_date"]: d for d in _month_payload(year, month, priority, city)}
    weeks = [[days.get(d.isoformat()) if d.month == month else None for d in week]
             for week in pycal.Calendar(firstweekday=6).monthdatescalendar(year, month)]
    first, last = date(year, month, 1), date(year, month, pycal.monthrange(year, month)[1])
    # the day selected under the grid: today if it's in this month, else the first day with a miqaat
    selected = today.isoformat() if (today.year, today.month) == (year, month) else         next((iso for iso, d in days.items() if d["miqaats"]), first.isoformat())
    resp = make_response(render_template(
        "calendar.html", **common, weeks=weeks, days=list(days.values()), selected=selected,
        title=f"{first.strftime('%B')} {year}", hijri_span=_hijri_span(HijriDate.from_gregorian(first), HijriDate.from_gregorian(last)),
        year=year, month=month, anchor_iso=selected,
        prev_m=(year - 1, 12) if month == 1 else (year, month - 1),
        next_m=(year + 1, 1) if month == 12 else (year, month + 1),
    ))
    return _remember_city(resp)


def _hijri_span(h1: HijriDate, h2: HijriDate) -> str:
    if (h1.month, h1.year) == (h2.month, h2.year):
        return f"{h1.month_name_short} {h1.year}H"
    return f"{h1.month_name_short}{' ' + str(h1.year) + 'H' if h1.year != h2.year else ''} – {h2.month_name_short} {h2.year}H"


@app.get("/ask")
def ask_page():
    return _remember_city(make_response(render_template("ask.html", city=_city())))


@app.get("/sponsors/<sponsor_id>")
def sponsor_page(sponsor_id: str):
    s = sponsors.get(sponsor_id)
    if not s:
        abort(404)
    return render_template("sponsor.html", sponsor=sponsors.public_view(s))


@app.get("/manifest.webmanifest")
def manifest():
    data = {
        "name": APP_NAME, "short_name": APP_NAME, "start_url": "/", "display": "standalone",
        "background_color": "#ffffff", "theme_color": "#063d33",
        "icons": [
            {"src": url_for("static", filename="icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": url_for("static", filename="icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": url_for("static", filename="icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    resp = jsonify(data)
    resp.mimetype = "application/manifest+json"
    return resp


@app.get("/download.csv")
def download_csv():
    """The Home list (same filters) as a spreadsheet."""
    import csv
    import io

    today_h = HijriDate.from_gregorian(date.today())
    hijri_year = request.args.get("year", type=int) or today_h.year
    if not 1 <= hijri_year <= 2000:
        abort(400)
    raw = request.args.get("priority")
    priority = "1" if raw is None else _parse_priority(raw)
    city = _city()
    buf = io.StringIO()
    w = csv.writer(buf)
    head = ["Gregorian Date", "Day", "Hijri Date"] + (["Sunrise", "Sunset"] if city else []) + ["Miqaat", "Description", "Phase", "Priority"]
    w.writerow(head)
    for e in _year_payload(hijri_year, priority, city):
        h = e["hijri_date"]
        for m in e["miqaats"]:
            w.writerow([e["gregorian_date"], e["day_name"], f"{h['day']} {h['month_name']} {h['year']}H"]
                       + ([e["sun"]["sunrise"], e["sun"]["sunset"]] if city else [])
                       + [m["title"], m["description"] or "", m["phase"], f"{m['priority_id']} - {m['priority_name']}"])
    name = f"miqaats-{hijri_year}H" + (f"-p{priority}" if priority else "") + (f"-{city['name'].replace(' ', '_')}" if city else "")
    return app.response_class(buf.getvalue(), mimetype="text/csv",
                              headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


FEED_CHOICES = {"main": "1", "all": None}  # ?miqaats= -> priority filter


def subscribe_links(miqaats_choice: str = "main", city_id: str | None = None) -> dict:
    """URLs that add the miqaat feed to Apple / Google / Outlook calendars."""
    from urllib.parse import quote

    args = {"miqaats": miqaats_choice}
    if city_id:
        args["city_id"] = city_id
    https = url_for("calendar_feed", _external=True, **args)
    webcal = "webcal://" + https.split("://", 1)[1]
    return {
        "https": https,
        "apple": webcal,
        "google": "https://calendar.google.com/calendar/render?cid=" + quote(webcal, safe=""),
        "outlook": "https://outlook.live.com/calendar/0/addfromweb?url=" + quote(https, safe="") + "&name=" + quote(APP_NAME),
    }


app.jinja_env.globals["subscribe_links"] = subscribe_links


@app.get("/calendar.ics")
def calendar_feed():
    """Subscribable miqaat calendar: this Hijri year and next, always rolling forward.
    ?miqaats=main (Priority 1, default) | all; ?city_id= puts night miqaats at that city's sunset."""
    import calfeed

    choice = request.args.get("miqaats", "main")
    if choice not in FEED_CHOICES:
        choice = "main"
    priority = FEED_CHOICES[choice]
    city = cities.get_city(request.args.get(CITY_COOKIE))  # never the cookie: calendar apps don't send it
    year = HijriDate.from_gregorian(date.today()).year
    entries = _year_payload(year, priority, None) + _year_payload(year + 1, priority, None)
    name = APP_NAME if choice == "main" else f"{APP_NAME} (all)"
    desc = ("Dawoodi Bohra miqaats" + (" (main)" if choice == "main" else "") + " from " + url_for("index", _external=True)
            + (f" - night miqaats at sunset in {city['name']}" if city else ""))
    body = calfeed.build(entries, name=name, description=desc, site_url=url_for("index", _external=True), city=city)
    traffic.feed_fetch()
    return app.response_class(body, mimetype="text/calendar", headers={
        "Content-Disposition": 'inline; filename="mumineen-miqats.ics"',
        "Cache-Control": "public, max-age=3600",
    })


@app.get("/healthz")
def healthz():
    return "ok"


@app.get("/robots.txt")
def robots():
    # Search engines and AI assistants (OAI-SearchBot, GPTBot, ClaudeBot, PerplexityBot,
    # Google-Extended...) are all welcome: the calendar is public and meant to be found.
    body = "\n".join([
        "User-agent: *",
        "Allow: /",
        "Disallow: /admin",
        "Disallow: /login",
        "Disallow: /auth",
        "Disallow: /api/v1/t",
        "Disallow: /api/v1/ask",
        "Disallow: /api/v1/sponsors/",
        "Disallow: /download.csv",
        "Disallow: /my/",
        "Disallow: /api/v1/my/",
        "Disallow: /api/v1/sync/",
        "Disallow: /api/v1/push/",
        "Disallow: /tasks/",
        "",
        f"Sitemap: {url_for('sitemap', _external=True)}",
        "",
    ])
    return Response(body, mimetype="text/plain", headers={"Cache-Control": "public, max-age=3600"})


# ---------------------------------------------------------------- indexable pages (SEO / AI assistants)

@app.get("/miqaats")
def miqaat_list():
    groups = seo.groups()
    by_month: dict[int, list[dict]] = {}
    for g in groups.values():
        by_month.setdefault(g["rows"][0]["hijri_month"], []).append(g)
    return render_template("seo/miqaat_list.html", months=[(MONTH_NAMES[m], by_month[m]) for m in sorted(by_month)],
                           total=len(groups), years=list(seo.year_range()), this_year=seo.current_hijri_year(),
                           hijri_day_label=seo.hijri_day_label)


@app.get("/miqaats/<key>")
def miqaat_page(key: str):
    key = key.lower()
    m = seo.YEAR_RE.match(key)
    if m:
        return _year_page(int(m.group(1)))
    group = seo.groups().get(key)
    if not group:
        abort(404)
    today = date.today()
    occ = seo.occurrences(group, today)
    upcoming = next((o for o in occ if not o["past"]), None)
    return render_template("seo/miqaat.html", g=group, occurrences=occ, upcoming=upcoming,
                           priority_name=miqaats.priority_names().get(group["priority_id"], group["priority_id"]),
                           days=[seo.hijri_day_label(r) + (" (night)" if r["phase"] == "night" else "") for r in group["rows"]],
                           this_year=seo.current_hijri_year(today))


def _year_page(hijri_year: int):
    if hijri_year not in seo.year_range():
        abort(404)
    entries = _year_payload(hijri_year, None, None)
    slugs = {g["title"]: g["slug"] for g in seo.groups().values()}
    first, last = seo.year_span(hijri_year)
    return render_template("seo/year.html", hijri_year=hijri_year, months=seo.year_months(entries), slugs=slugs,
                           first=first, last=last, count=sum(len(e["miqaats"]) for e in entries),
                           years=list(seo.year_range()), today_iso=date.today().isoformat())


@app.get("/calendar-sync")
def calendar_sync():
    return render_template("seo/calendar_sync.html", main=subscribe_links("main"), all_=subscribe_links("all"))


# ---------------------------------------------------------------- personal pages (/my/)
# Personal data (events, notes, reminders, chats) lives ONLY in the visitor's browser
# (IndexedDB, static/personal/db.js). These routes serve the page shell and its code.
# The optional extras in personal_api.py never see readable personal data: sync
# stores ciphertext, push stores wake-up times, and the assistant keeps nothing.

MY_PAGES = {  # endpoint -> (path, template, nav label)
    "my_home": ("/my/", "my/index.html", "Overview"),
    "my_calendar": ("/my/calendar", "my/calendar.html", "My Calendar"),
    "my_notes": ("/my/notes", "my/notes.html", "My Notes"),
    "my_reminders": ("/my/reminders", "my/reminders.html", "Amal Reminders"),
    "my_ask": ("/my/ask", "my/ask.html", "Ask My Planner"),
    "my_settings": ("/my/settings", "my/settings.html", "Settings & Sync"),
}


def _my_page(endpoint: str):
    _path, template, _label = MY_PAGES[endpoint]
    resp = make_response(render_template(template, my_pages=MY_PAGES, push_enabled=push.enabled(),
                                         ai_enabled=ai.enabled()))
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


for _ep, (_path, _tpl, _label) in MY_PAGES.items():
    app.add_url_rule(_path, _ep, (lambda ep: lambda: _my_page(ep))(_ep), methods=["GET"])


@app.get("/my/sw.js")
def my_sw():
    """Offline support for /my/ pages (scope = /my/, so the public pages are unaffected)."""
    resp = send_from_directory(app.static_folder, "personal/sw.js", mimetype="text/javascript", max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/my/"
    return resp


@app.get("/about")
def about():
    return render_template("seo/about.html", this_year=seo.current_hijri_year())


@app.get("/security")
def security_page():
    return render_template("seo/security.html")


@app.get("/.well-known/security.txt")
def security_txt():
    """RFC 9116 contact file for security researchers; Expires rolls forward so it never goes stale."""
    expires = (datetime.now(timezone.utc) + timedelta(days=180)).strftime("%Y-%m-%dT00:00:00Z")
    body = "\n".join([
        "Contact: mailto:etched.memories53@gmail.com",
        f"Expires: {expires}",
        "Preferred-Languages: en",
        f"Canonical: {url_for('security_txt', _external=True)}",
        f"Policy: {url_for('security_page', _external=True)}#report",
    ]) + "\n"
    return Response(body, mimetype="text/plain", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/sitemap.xml")
def sitemap():
    today = date.today().isoformat()
    urls = [(url_for("index", _external=True), "daily", "1.0"),
            (url_for("calendar_view", _external=True), "daily", "0.8"),
            (url_for("ask_page", _external=True), "monthly", "0.7"),
            (url_for("miqaat_list", _external=True), "weekly", "0.9"),
            (url_for("calendar_sync", _external=True), "monthly", "0.8"),
            (url_for("about", _external=True), "monthly", "0.5"),
            (url_for("security_page", _external=True), "monthly", "0.4"),
            (url_for("api_docs", _external=True), "monthly", "0.5")]
    this_year = seo.current_hijri_year()
    urls += [(url_for("miqaat_page", key=f"{y}h", _external=True), "weekly", "0.9" if y in (this_year, this_year + 1) else "0.6")
             for y in seo.year_range()]
    urls += [(url_for("miqaat_page", key=slug, _external=True), "monthly", "0.7") for slug in seo.groups()]
    urls += [(url_for("sponsor_page", sponsor_id=s["id"], _external=True), "monthly", "0.4") for s in sponsors.all_sponsors()]
    body = render_template("seo/sitemap.xml", urls=urls, today=today)
    return Response(body, mimetype="application/xml", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/llms.txt")
def llms_txt():
    """A plain-text guide for AI assistants (llmstxt.org): what the site is and where the data lives."""
    body = render_template("seo/llms.txt", this_year=seo.current_hijri_year())
    return Response(body, mimetype="text/plain", headers={"Cache-Control": "public, max-age=3600"})


@app.errorhandler(404)
def not_found(_e):
    if request.path.startswith("/api/"):
        return jsonify({"error": "not found"}), 404
    return render_template("message.html", title="Not found", message="That page doesn't exist."), 404


# ---------------------------------------------------------------- API v1 (web + mobile)

def _api_city() -> dict | None:
    return cities.get_city(request.args.get("city_id"))


@app.get("/api")
def api_docs():
    spec = apidocs.spec(url_for("index", _external=True))
    return render_template("api_docs.html", spec=spec, groups=apidocs.grouped(spec), limit=ratelimit.REQUESTS_PER_MIN)


@app.get("/api/v1/openapi.json")
def api_openapi():
    resp = jsonify(apidocs.spec(url_for("index", _external=True)))
    resp.headers["Cache-Control"] = "public, max-age=3600"
    return resp


@app.get("/api/v1/today")
def api_today():
    today = date.today()
    city = _api_city()
    return jsonify({**_day_payload(today, _parse_priority(request.args.get("priority")), city),
                    "next": _next_miqaats(today, "1"), "city": city})


@app.get("/api/v1/days/<iso_date>")
def api_day(iso_date: str):
    try:
        d = datetime.strptime(iso_date, "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"error": "date must be YYYY-MM-DD"}), 400
    return jsonify(_day_payload(d, _parse_priority(request.args.get("priority")), _api_city()))


@app.get("/api/v1/years/<int:hijri_year>")
def api_year(hijri_year: int):
    if not 1 <= hijri_year <= 2000:
        return jsonify({"error": "hijri year out of range"}), 400
    return jsonify(_year_payload(hijri_year, _parse_priority(request.args.get("priority")), _api_city()))


@app.get("/api/v1/miqaats/upcoming")
def api_upcoming():
    """The next days with miqaats from today (?count=1..50, ?priority=1|2|3; all priorities by default)."""
    count = max(1, min(50, request.args.get("count", default=10, type=int)))
    return jsonify(_next_miqaats(date.today(), _parse_priority(request.args.get("priority")), count))


@app.get("/api/v1/miqaats")
def api_miqaat_catalog():
    """Every miqaat (one entry per name) with its Hijri date(s) and its page on this site."""
    return jsonify([{
        "title": g["title"],
        "priority_id": g["priority_id"],
        "priority_name": miqaats.priority_names().get(g["priority_id"], g["priority_id"]),
        "description": g["description"] or None,
        "hijri_dates": [{"day": r["hijri_day"], "month_number": r["hijri_month"] + 1, "month_name": MONTH_NAMES[r["hijri_month"]],
                         "night": r["phase"] == "night"} for r in g["rows"]],
        "page_url": url_for("miqaat_page", key=g["slug"], _external=True),
    } for g in seo.groups().values()])


@app.get("/api/v1/months/<int:year>/<int:month>")
def api_month(year: int, month: int):
    if not (1 <= month <= 12 and 1 <= year <= 9999):
        return jsonify({"error": "bad month"}), 400
    return jsonify(_month_payload(year, month, _parse_priority(request.args.get("priority")), _api_city()))


@app.get("/api/v1/miqaats/search")
def api_search():
    return jsonify([miqaats.describe(r) for r in miqaats.search(request.args.get("q", ""))])


@app.get("/api/v1/priorities")
def api_priorities():
    return jsonify([{"id": k, "name": v} for k, v in sorted(miqaats.priority_names().items())])


@app.get("/api/v1/hijri/months")
def api_months():
    return jsonify([{"month": i, "month_number": i + 1, "name": n, "short": s}
                    for i, (n, s) in enumerate(zip(MONTH_NAMES, MONTH_NAMES_SHORT))])


@app.get("/api/v1/cities")
def api_cities():
    return jsonify(cities.search_cities(request.args.get("q", "")))


@app.get("/api/v1/cities/nearest")
def api_nearest_city():
    lat, lon = request.args.get("lat", type=float), request.args.get("lon", type=float)
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return jsonify({"error": "lat and lon required"}), 400
    return jsonify(cities.nearest(lat, lon))


@app.get("/api/v1/sponsors")
def api_sponsors():
    return jsonify([sponsors.public_view(s) | {"logo_url": url_for("static", filename=s["logo"], _external=True) if s.get("logo") else None}
                    for s in sponsors.all_sponsors()])


def _chat_guard(kind: str):
    if not ai.enabled():
        return jsonify({"error": "The assistant isn't set up yet. Please check back soon."}), 503
    ok, msg = ratelimit.allow(kind, ratelimit.client_ip(request))
    if not ok:
        return jsonify({"error": msg}), 429
    return None


@app.post("/api/v1/ask")
def api_ask():
    body = request.get_json(silent=True) or {}
    if (blocked := _chat_guard("ask")):
        return blocked
    traffic.event("chat_miqat")
    try:
        result = ai.ask_miqat(body.get("messages"), body.get("city_id"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except ai.ChatUnavailable as e:
        return jsonify({"error": str(e)}), 503
    result["suggestion"] = _plugin_for(_last_user_text(body.get("messages")) + "\n" + result.get("reply", ""))
    return jsonify(result)


# ---------------------------------------------------------------- sponsor plugins (chat suggestion cards)

def _sponsor_logo_url(s: dict) -> str | None:
    return url_for("static", filename=s["logo"], _external=True) if s.get("logo") else None


def _sponsor_page_url(s: dict) -> str:
    return url_for("sponsor_page", sponsor_id=s["id"], _external=True)


def _last_user_text(messages) -> str:
    for m in reversed(messages or []):
        if isinstance(m, dict) and m.get("role") == "user":
            return str(m.get("text") or "")[:1500]
    return ""


def _plugin_for(text: str) -> dict | None:
    """One Sponsored card for this question + answer, or None. Never breaks the chat."""
    try:
        card = plugins.pick(text, _sponsor_logo_url, _sponsor_page_url)
    except Exception:
        logging.exception("sponsor plugin pick failed")
        return None
    if card:
        traffic.event(f"plugin_{card['sponsor_id']}")
    return card


@app.get("/api/v1/plugins")
def api_plugins():
    """Every active sponsor suggestion and the words that trigger it - public, so apps
    (and the on-device personal assistant) can match them locally."""
    resp = jsonify({"topics": {k: label for k, (label, _w) in plugins.TOPICS.items()},
                    "suggestions": plugins.catalog(_sponsor_logo_url, _sponsor_page_url)})
    resp.headers["Cache-Control"] = "public, max-age=600"
    return resp


@app.post("/api/v1/sponsors/<sponsor_id>/chat")
def api_sponsor_chat(sponsor_id: str):
    body = request.get_json(silent=True) or {}
    if not sponsors.get(sponsor_id):
        return jsonify({"error": "not found"}), 404
    if (blocked := _chat_guard(f"sponsor_{sponsor_id}")):
        return blocked
    traffic.event(f"chat_{sponsor_id}")
    try:
        result = ai.ask_sponsor(sponsor_id, body.get("messages"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except LookupError:
        return jsonify({"error": "not found"}), 404
    except ai.ChatUnavailable as e:
        return jsonify({"error": str(e)}), 503
    return jsonify(result)


@app.post("/api/v1/sponsors/<sponsor_id>/leads")
def api_sponsor_lead(sponsor_id: str):
    """The "Leave your details" form - works even without Gemini."""
    if not sponsors.get(sponsor_id):
        return jsonify({"error": "not found"}), 404
    body = request.get_json(silent=True) or {}
    if body.get("website"):  # honeypot field, invisible to people
        return jsonify({"ok": True})
    ok, msg = ratelimit.allow(f"lead_{sponsor_id}", ratelimit.client_ip(request))
    if not ok:
        return jsonify({"error": msg}), 429
    transcript = [{"role": "assistant" if m.get("role") == "assistant" else "user", "text": str(m.get("text", ""))[:1500]}
                  for m in (body.get("messages") or [])[-20:] if isinstance(m, dict)]
    try:
        sponsors.add_lead(sponsor_id, body.get("name", ""), body.get("contact", ""), body.get("interest", ""),
                          source="form", transcript=transcript)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"ok": True})


@app.post("/api/v1/t")
def api_track():
    """Beacon for outbound clicks (website / WhatsApp / email / product), sent with
    navigator.sendBeacon so the links themselves stay ordinary links."""
    name = (request.get_data(as_text=True) or "")[:80].strip()
    m = traffic.CLICK_RE.match(name)
    p = traffic.PLUGIN_RE.match(name)
    if (m and sponsors.get(m.group(2))) or (p and sponsors.get(p.group(1))) or traffic.SUB_RE.match(name):
        traffic.event(name)
    return "", 204


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)), debug=True)
