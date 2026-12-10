"""Anonymous traffic counts for the admin Traffic page.

Who: each browser gets a random visitor id cookie ("vid", 400 days). Raw IPs
are never stored - only a salted hash, so visits from the same network can be
grouped. Admins (signed in), bots and link-preview fetchers are not counted.

Storage (Firestore), written with merge + Increment so no reads per hit:
  traffic_days/{YYYY-MM-DD}: views, pages{key: n}, events{key: n},
                             v{vid: true}, n{ip_hash: true}
  traffic_visitors/{vid}:    ip, device, os, city, last_seen, views,
                             days{date: n}, pages{key: n}, events{key: n}

Event keys: chat_miqat, chat_<sponsor>, lead_<sponsor>,
click_<website|whatsapp|email|product|plugin>_<sponsor>, plugin_<sponsor> (a Sponsored card shown under a chat answer).
"""

from __future__ import annotations

import logging
import re
import secrets
from datetime import date, datetime, timedelta, timezone

from flask import g, has_request_context, request
from google.cloud import firestore

import db

log = logging.getLogger(__name__)

KEEP_DAYS = 400  # a year plus a bit, so this month can be compared with last year's
VID_COOKIE = "vid"
VID_RE = re.compile(r"^[A-Za-z0-9_-]{16,32}$")
CLICK_RE = re.compile(r"^click_(website|whatsapp|email|product|plugin)_([a-z0-9-]{1,40})$")
PLUGIN_RE = re.compile(r"^plugin_([a-z0-9-]{1,40})$")  # a Sponsored chat card was shown
SUB_RE = re.compile(r"^sub_(apple|google|outlook|copy)$")  # "Add to my calendar" buttons
FEED_CLIENTS = (("google", ("google",)), ("apple", ("ios/", "macos", "calendaragent", "dataaccessd", "iphone", "mac os")),
                ("outlook", ("microsoft", "outlook", "exchange")))
BOT_RE = re.compile(
    r"bot|crawl|spider|slurp|preview|monitor|headless|lighthouse|pingdom|uptime|curl|wget|python|httpx|go-http|java/"
    r"|facebookexternalhit|whatsapp|telegram|discord|slack|skype|embedly|vercel|googleother|feedfetcher",
    re.I,
)

# endpoint -> page key (sponsor pages get their id appended)
PAGE_ENDPOINTS = {"index": "home", "calendar_view": "calendar", "ask_page": "ask",
                  "sponsor_page": "sponsor", "download_csv": "csv", "miqaat_page": "miqaat pages",
                  "miqaat_list": "miqaat pages", "calendar_sync": "calendar sync", "about": "about", "api_docs": "api docs"}


def _today() -> str:
    return date.today().isoformat()


def _skip() -> bool:
    import auth  # late: auth imports nothing from here, but keep startup order simple

    if (auth.current_user() or {}).get("is_admin"):
        return True
    ua = request.headers.get("User-Agent", "")
    return not ua or bool(BOT_RE.search(ua))


def visitor_id() -> str:
    """This browser's id; a new one (set on the response) if it has none."""
    if "vid" not in g:
        raw = request.cookies.get(VID_COOKIE, "")
        g.vid = raw if VID_RE.match(raw) else secrets.token_urlsafe(12)
        g.vid_new = not VID_RE.match(raw)
    return g.vid


def device(ua: str) -> tuple[str, str]:
    """(device class, OS) from a User-Agent, coarse on purpose."""
    if "iPad" in ua or ("Android" in ua and "Mobile" not in ua):
        kind = "Tablet"
    elif "Mobi" in ua or "iPhone" in ua or "Android" in ua:
        kind = "Mobile"
    else:
        kind = "Desktop"
    for name, needle in (("iOS", "iPhone"), ("iOS", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                         ("Mac", "Macintosh"), ("ChromeOS", "CrOS"), ("Linux", "Linux")):
        if needle in ua:
            return kind, name
    return kind, "Other"


def _ip_hash() -> str:
    import ratelimit

    return ratelimit._hash(ratelimit.client_ip(request))[:12]


def _write(day_doc: dict, visitor_doc: dict) -> None:
    # Firestore TTL policies on expires_at delete old data for free: a day's
    # counts after KEEP_DAYS, a visitor KEEP_DAYS after their last visit.
    expires = datetime.now(timezone.utc) + timedelta(days=KEEP_DAYS)
    day_doc = {**day_doc, "expires_at": expires}
    visitor_doc = {**visitor_doc, "expires_at": expires}
    try:
        batch = db.client().batch()
        batch.set(db.client().collection(db.TRAFFIC_DAYS).document(_today()), day_doc, merge=True)
        batch.set(db.client().collection(db.TRAFFIC_VISITORS).document(visitor_id()), visitor_doc, merge=True)
        batch.commit(timeout=5)
    except Exception:  # counting must never break a page
        log.warning("traffic write failed", exc_info=True)


def record_page(resp, city_name: str | None = None):
    """after_request hook: count a successful GET of a public page."""
    key = PAGE_ENDPOINTS.get(request.endpoint or "")
    if not key or request.method != "GET" or resp.status_code != 200 or _skip():
        return resp
    if key == "sponsor":
        key = f"sponsor_{(request.view_args or {}).get('sponsor_id', '')}"
    vid, ip, today = visitor_id(), _ip_hash(), _today()
    kind, os_name = device(request.headers.get("User-Agent", ""))
    inc = firestore.Increment(1)
    _write(
        {"views": inc, "pages": {key: inc}, "v": {vid: True}, "n": {ip: True}},
        {"ip": ip, "device": kind, "os": os_name, "last_seen": firestore.SERVER_TIMESTAMP, "views": inc,
         "days": {today: inc}, "pages": {key: inc}, **({"city": city_name} if city_name else {})},
    )
    if g.get("vid_new"):
        resp.set_cookie(VID_COOKIE, vid, max_age=60 * 60 * 24 * 400, samesite="Lax", httponly=True,
                        secure=request.is_secure)
    return resp


def event(name: str) -> None:
    """Count something a visitor did (a chat message, a lead, an outbound click)."""
    if not has_request_context() or _skip():
        return
    inc = firestore.Increment(1)
    _write({"events": {name: inc}, "v": {visitor_id(): True}, "n": {_ip_hash(): True}},
           {"ip": _ip_hash(), "last_seen": firestore.SERVER_TIMESTAMP, "events": {name: inc}})


def feed_client(ua: str) -> str:
    low = (ua or "").lower()
    for name, needles in FEED_CLIENTS:
        if any(n in low for n in needles):
            return name
    return "other"


def feed_fetch() -> None:
    """A calendar app re-fetching the .ics feed. These are bots by design, so
    they're counted separately: fetches per app, and distinct sources per day
    (hashed IP + app). Google fetches once from its servers for many people,
    so this undercounts Google subscribers."""
    import hashlib

    if not has_request_context():
        return
    ua = request.headers.get("User-Agent", "")
    client = feed_client(ua)
    src = hashlib.sha256((_ip_hash() + ua).encode()).hexdigest()[:12]
    inc = firestore.Increment(1)
    try:
        db.client().collection(db.TRAFFIC_DAYS).document(_today()).set(
            {"feed": {client: inc}, "feed_src": {src: client},
             "expires_at": datetime.now(timezone.utc) + timedelta(days=KEEP_DAYS)}, merge=True)
    except Exception:
        log.warning("feed count failed", exc_info=True)


# ---------------------------------------------------------------- admin summary

def _label_page(key: str, names: dict[str, str]) -> str:
    fixed = {"home": "Home", "calendar": "Calendar", "ask": "Ask about Miqat", "csv": "CSV download"}
    if key in fixed:
        return fixed[key]
    if key.startswith("sponsor_"):
        return f"Sponsor page: {names.get(key[8:], key[8:])}"
    return key


def summary(days: int, sponsor_names: dict[str, str]) -> dict:
    today = date.today()
    dates = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    col = db.client().collection(db.TRAFFIC_DAYS)
    snaps = {s.id: (s.to_dict() or {}) for s in db.client().get_all([col.document(d) for d in dates]) if s.exists}

    by_day, visitors, networks = [], set(), set()
    pages: dict[str, int] = {}
    events: dict[str, int] = {}
    feed: dict[str, int] = {}
    feed_recent: dict[str, str] = {}  # distinct calendar-app sources seen in the last 2 days
    for d in dates:
        doc = snaps.get(d, {})
        for k, n in (doc.get("feed") or {}).items():
            feed[k] = feed.get(k, 0) + n
        if d in dates[-2:]:
            feed_recent.update(doc.get("feed_src") or {})
        v = set((doc.get("v") or {}).keys())
        visitors |= v
        networks |= set((doc.get("n") or {}).keys())
        for k, n in (doc.get("pages") or {}).items():
            pages[k] = pages.get(k, 0) + n
        for k, n in (doc.get("events") or {}).items():
            events[k] = events.get(k, 0) + n
        by_day.append({"date": d, "views": doc.get("views", 0), "visitors": len(v),
                       "chats": sum(n for k, n in (doc.get("events") or {}).items() if k.startswith("chat_"))})

    # visitor docs seen in the window: who, from what device / city / network
    cutoff = datetime.combine(today - timedelta(days=days - 1), datetime.min.time(), tzinfo=timezone.utc)
    vcol = db.client().collection(db.TRAFFIC_VISITORS)
    rows = []
    for s in vcol.where(filter=firestore.FieldFilter("last_seen", ">=", cutoff)).limit(2000).stream():
        x = s.to_dict() or {}
        day_counts = {k: n for k, n in (x.get("days") or {}).items() if k in set(dates)}
        ev = x.get("events") or {}
        rows.append({
            "id": s.id, "short": s.id[:6], "ip": x.get("ip", ""), "device": x.get("device") or "—",
            "os": x.get("os") or "", "city": x.get("city") or "—", "last_seen": x.get("last_seen"),
            "first_seen": min(x.get("days") or {"": 0}) or None, "active_days": len(day_counts),
            "views": sum(day_counts.values()), "views_all": x.get("views", 0),
            "chats": sum(n for k, n in ev.items() if k.startswith("chat_")),
            "clicks": sum(n for k, n in ev.items() if k.startswith("click_")),
            "leads": sum(n for k, n in ev.items() if k.startswith("lead_")),
        })
    rows.sort(key=lambda r: (r["views"], r["chats"], r["last_seen"] or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)

    def tally(field: str) -> list[tuple[str, int]]:
        out: dict[str, int] = {}
        for r in rows:
            out[r[field]] = out.get(r[field], 0) + 1
        return sorted(out.items(), key=lambda kv: -kv[1])

    nets: dict[str, dict] = {}
    for r in rows:
        n = nets.setdefault(r["ip"] or "—", {"ip": r["ip"] or "—", "visitors": 0, "views": 0, "chats": 0,
                                             "cities": set(), "devices": set()})
        n["visitors"] += 1
        n["views"] += r["views"]
        n["chats"] += r["chats"]
        if r["city"] != "—":
            n["cities"].add(r["city"])
        n["devices"].add(r["device"])
    networks_table = sorted(nets.values(), key=lambda n: (-n["visitors"], -n["views"]))

    sponsor_rows = []
    for sid, name in sponsor_names.items():
        sponsor_rows.append({
            "name": name, "page_views": pages.get(f"sponsor_{sid}", 0), "chats": events.get(f"chat_{sid}", 0),
            "website": events.get(f"click_website_{sid}", 0), "whatsapp": events.get(f"click_whatsapp_{sid}", 0),
            "email": events.get(f"click_email_{sid}", 0), "products": events.get(f"click_product_{sid}", 0),
            "leads": events.get(f"lead_{sid}", 0),
            "plugin_shown": events.get(f"plugin_{sid}", 0), "plugin_clicks": events.get(f"click_plugin_{sid}", 0),
        })

    peak = max([d["visitors"] for d in by_day] + [1])
    return {
        "days": days,
        "visitors": len(visitors),
        "returning": sum(1 for r in rows if r["active_days"] >= 2),
        "networks": len(networks),
        "views": sum(d["views"] for d in by_day),
        "chats": sum(n for k, n in events.items() if k.startswith("chat_")),
        "clicks": sum(n for k, n in events.items() if k.startswith("click_")),
        "leads": sum(n for k, n in events.items() if k.startswith("lead_")),
        "calendar_adds": sum(n for k, n in events.items() if k.startswith("sub_")),
        "calendar_buttons": [(label, events.get(f"sub_{k}", 0)) for k, label in
                             (("apple", "Apple Calendar (iPhone / Mac)"), ("google", "Google Calendar"),
                              ("outlook", "Outlook"), ("copy", "Copied the link"))],
        "feed_fetches": sorted(((k.title(), n) for k, n in feed.items()), key=lambda kv: -kv[1]),
        "feed_sources": sorted(((c.title(), sum(1 for v in feed_recent.values() if v == c))
                                for c in set(feed_recent.values())), key=lambda kv: -kv[1]),
        "feed_sources_total": len(feed_recent),
        "by_day": by_day,
        "peak": peak,
        "pages": sorted(((_label_page(k, sponsor_names), n) for k, n in pages.items()), key=lambda kv: -kv[1]),
        "sponsors": sponsor_rows,
        "devices": tally("device"),
        "os": tally("os"),
        "cities": tally("city"),
        "top_visitors": rows[:50],
        "visitor_rows": len(rows),
        "network_table": networks_table[:30],
    }
