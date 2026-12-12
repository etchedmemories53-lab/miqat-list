"""Optional Web Push notifications.

Two kinds, both opt-in per device:
  - Personal reminders while the app is closed. The server is only told WHEN to
    wake the device (a list of times), never what the reminder is: the push it
    sends carries no text at all. The device's service worker wakes up, reads the
    reminders saved on the device and shows them.
  - Public notices: the evening before a main miqaat, and announcements an admin
    sends. These carry their text (it is public information anyway).

One centralized worker (POST /tasks/notify, called every few minutes by Cloud
Scheduler) sends whatever is due, in batches - there is no job per reminder.

Firestore:
  push_subs/{sid} -> {endpoint, p256dh, auth, token_hash, tz, topics{miqaat, announcements},
                      miqaat_hour, wakes[ts], next_wake, miqaat_next, created_at, updated_at, fails}
  push_log/{YYYY-MM-DD} -> {sent, failed, removed} counters

Needs VAPID_PUBLIC_KEY / VAPID_PRIVATE_KEY (and TASK_TOKEN for the worker);
without them everything here reports "not available" and the app is unaffected.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

import db

log = logging.getLogger(__name__)

SUBS = "push_subs"
LOG = "push_log"
ANNOUNCEMENTS = "push_announcements"
MAX_WAKES = 60
WAKE_HORIZON_DAYS = 35
BATCH = 300
ENDPOINT_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:\d+)?/\S{1,1500}$")
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{16,200}={0,2}$")


class PushError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def public_key() -> str:
    return os.environ.get("VAPID_PUBLIC_KEY", "").strip()


def enabled() -> bool:
    return bool(public_key() and os.environ.get("VAPID_PRIVATE_KEY", "").strip())


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def _tz(name: str) -> str:
    try:
        ZoneInfo(str(name))
        return str(name)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return "UTC"


def _clean_wakes(raw) -> list[datetime]:
    """Unix seconds -> sorted future datetimes, rounded to the minute, within the horizon."""
    now, horizon = _now(), _now() + timedelta(days=WAKE_HORIZON_DAYS)
    out = set()
    for v in (raw or [])[:MAX_WAKES * 2]:
        try:
            ts = datetime.fromtimestamp(int(v), timezone.utc).replace(second=0, microsecond=0)
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        if now - timedelta(minutes=1) <= ts <= horizon:
            out.add(ts)
    return sorted(out)[:MAX_WAKES]


def _topics(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    return {"miqaat": bool(raw.get("miqaat")), "announcements": bool(raw.get("announcements"))}


def next_miqaat_time(tz: str, hour: int, now: Optional[datetime] = None) -> Optional[datetime]:
    """When to send the 'tomorrow is <miqaat>' notice: `hour` o'clock local time the day before
    the next main (priority 1) miqaat that is still ahead."""
    import miqaats
    from hijri import HijriDate

    now = now or _now()
    zone = ZoneInfo(_tz(tz))
    local_today = now.astimezone(zone).date()
    for offset in range(0, 400):
        d = local_today + timedelta(days=offset)
        if miqaats.for_hijri_date(HijriDate.from_gregorian(d + timedelta(days=1)), "1"):
            at = datetime.combine(d, time(hour % 24, 0), zone).astimezone(timezone.utc)
            if at > now:
                return at
    return None


def miqaat_message(tz: str, now: Optional[datetime] = None) -> Optional[dict]:
    import miqaats
    from hijri import MONTH_NAMES, HijriDate

    now = now or _now()
    tomorrow = now.astimezone(ZoneInfo(_tz(tz))).date() + timedelta(days=1)
    h = HijriDate.from_gregorian(tomorrow)
    found = miqaats.for_hijri_date(h, "1")
    if not found:
        return None
    names = ", ".join(m["title"] for m in found[:3])
    night = any(m["phase"] == "night" for m in found)
    return {"t": "miqaat", "title": f"Tomorrow: {names}",
            "body": f"{tomorrow.strftime('%A')} {tomorrow.strftime('%b')} {tomorrow.day} · {h.day} {MONTH_NAMES[h.month]} {h.year}H"
                    + (" (the night begins after sunset)" if night else ""),
            "url": "/"}


# ---------------------------------------------------------------- subscriptions

def subscribe(sub: dict, tz: str, topics, wakes, miqaat_hour: int = 19) -> dict:
    if not enabled():
        raise PushError("Notifications aren't available yet.", 503)
    if not isinstance(sub, dict):
        raise PushError("Missing subscription.")
    endpoint = str(sub.get("endpoint") or "")
    keys = sub.get("keys") or {}
    if not ENDPOINT_RE.match(endpoint) or not KEY_RE.match(str(keys.get("p256dh", ""))) or not KEY_RE.match(str(keys.get("auth", ""))):
        raise PushError("That push subscription isn't valid.")
    sid = _hash(endpoint)[:40]
    token = secrets.token_urlsafe(32)
    data = {"endpoint": endpoint, "p256dh": keys["p256dh"], "auth": keys["auth"], "token_hash": _hash(token),
            "created_at": _now(), "fails": 0}
    db.client().collection(SUBS).document(sid).set(data, merge=True)
    update(sid, token, tz=tz, topics=topics, wakes=wakes, miqaat_hour=miqaat_hour)
    return {"id": sid, "token": token}


def _auth(sid: str, token: str):
    if not re.match(r"^[0-9a-f]{40}$", str(sid or "")):
        raise PushError("Unknown subscription.", 404)
    ref = db.client().collection(SUBS).document(sid)
    snap = ref.get()
    if not snap.exists or not hmac.compare_digest(snap.get("token_hash") or "", _hash(str(token or ""))):
        raise PushError("Unknown subscription.", 404)
    return ref, snap.to_dict()


def update(sid: str, token: str, tz=None, topics=None, wakes=None, miqaat_hour=None) -> dict:
    ref, cur = _auth(sid, token)
    patch: dict = {"updated_at": _now()}
    tz = _tz(tz) if tz is not None else cur.get("tz", "UTC")
    patch["tz"] = tz
    if topics is not None:
        patch["topics"] = _topics(topics)
    if miqaat_hour is not None:
        try:
            patch["miqaat_hour"] = max(0, min(23, int(miqaat_hour)))
        except (TypeError, ValueError):
            patch["miqaat_hour"] = 19
    if wakes is not None:
        w = _clean_wakes(wakes)
        patch["wakes"] = w
        patch["next_wake"] = w[0] if w else None
    t = patch.get("topics", cur.get("topics") or {})
    hour = patch.get("miqaat_hour", cur.get("miqaat_hour", 19))
    patch["miqaat_next"] = next_miqaat_time(tz, hour) if t.get("miqaat") else None
    ref.set(patch, merge=True)
    return {"ok": True, "wakes": len(patch.get("wakes", cur.get("wakes") or []))}


def unsubscribe(sid: str, token: str) -> None:
    ref, _ = _auth(sid, token)
    ref.delete()


# ---------------------------------------------------------------- sending

def urgency(payload: dict) -> str:
    """Web Push priority: reminders/miqaat notices are due now; announcements can wait for a good moment."""
    return "normal" if payload.get("t") == "announcement" else "high"


def _send(sub: dict, payload: dict, ttl: int) -> str:
    """'ok' | 'gone' (subscription expired - remove it) | 'error'."""
    from pywebpush import WebPushException, webpush

    try:
        # Urgency "high": wake-ups and miqaat notices are time-bound. At the default "normal"
        # priority an idle Android phone (Doze) can hold the message back for hours.
        webpush(subscription_info={"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
                data=json.dumps(payload), ttl=ttl, headers={"Urgency": urgency(payload)},
                vapid_private_key=os.environ["VAPID_PRIVATE_KEY"].strip(),
                vapid_claims={"sub": os.environ.get("VAPID_SUBJECT", "mailto:etched.memories53@gmail.com")})
        return "ok"
    except WebPushException as e:
        status = getattr(getattr(e, "response", None), "status_code", None)
        if status in (404, 410):
            return "gone"
        log.warning("push failed (%s)", status)
        return "error"
    except Exception:
        log.exception("push failed")
        return "error"


def _count(stats: dict) -> None:
    if any(stats.values()):
        db.client().collection(LOG).document(_now().strftime("%Y-%m-%d")).set(
            {k: firestore.Increment(v) for k, v in stats.items()}, merge=True)


def _after(ref, sub: dict, result: str, stats: dict, patch: dict) -> None:
    if result == "gone" or (result == "error" and int(sub.get("fails", 0)) >= 9):
        ref.delete()
        stats["removed"] += 1
        return
    if result == "ok":
        stats["sent"] += 1
        patch["fails"] = 0
    else:
        stats["failed"] += 1
        patch["fails"] = int(sub.get("fails", 0)) + 1
    ref.set(patch, merge=True)


def run_due(now: Optional[datetime] = None, send=None) -> dict:
    """The worker: send every due wake-up and miqaat notice (one batch each)."""
    send = send or _send
    now = now or _now()
    stats = {"sent": 0, "failed": 0, "removed": 0}
    col = db.client().collection(SUBS)

    for snap in col.where(filter=FieldFilter("next_wake", "<=", now)).limit(BATCH).stream():
        sub = snap.to_dict()
        rest = [w for w in (sub.get("wakes") or []) if w > now]
        # No text: the device works out which of its own reminders are due.
        result = send(sub, {"t": "wake"}, 6 * 3600)
        _after(snap.reference, sub, result, stats, {"wakes": rest, "next_wake": rest[0] if rest else None})

    for snap in col.where(filter=FieldFilter("miqaat_next", "<=", now)).limit(BATCH).stream():
        sub = snap.to_dict()
        tz = sub.get("tz", "UTC")
        msg = miqaat_message(tz, now)
        nxt = next_miqaat_time(tz, sub.get("miqaat_hour", 19), now + timedelta(minutes=1))
        if msg and (sub.get("topics") or {}).get("miqaat"):
            _after(snap.reference, sub, send(sub, msg, 12 * 3600), stats, {"miqaat_next": nxt})
        else:
            snap.reference.set({"miqaat_next": nxt}, merge=True)

    _count(stats)
    return stats


def announce(title: str, body: str, url: str = "/", send=None, limit: int = 5000) -> dict:
    """Admin announcement to every device that opted in."""
    send = send or _send
    title, body = (title or "").strip()[:80], (body or "").strip()[:240]
    if not title:
        raise PushError("An announcement needs a title.")
    if url and not url.startswith(("/", "https://")):
        raise PushError("The link must start with / or https://")
    stats = {"sent": 0, "failed": 0, "removed": 0}
    payload = {"t": "announcement", "title": title, "body": body, "url": url or "/"}
    for snap in db.client().collection(SUBS).where(filter=FieldFilter("topics.announcements", "==", True)).limit(limit).stream():
        _after(snap.reference, snap.to_dict(), send(snap.to_dict(), payload, 24 * 3600), stats, {})
    db.client().collection(ANNOUNCEMENTS).add({"title": title, "body": body, "url": url, "at": _now(), **stats})
    _count(stats)
    return stats


def recent_announcements(n: int = 10) -> list[dict]:
    q = db.client().collection(ANNOUNCEMENTS).order_by("at", direction=firestore.Query.DESCENDING).limit(n)
    return [d.to_dict() for d in q.stream()]


def subscriber_counts() -> dict:
    col = db.client().collection(SUBS)
    try:
        total = col.count().get()[0][0].value
        miqaat = col.where(filter=FieldFilter("topics.miqaat", "==", True)).count().get()[0][0].value
        ann = col.where(filter=FieldFilter("topics.announcements", "==", True)).count().get()[0][0].value
    except Exception:
        return {"total": None, "miqaat": None, "announcements": None}
    return {"total": total, "miqaat": miqaat, "announcements": ann}


def task_token_ok(header: str | None) -> bool:
    expected = os.environ.get("TASK_TOKEN", "").strip()
    return bool(expected) and hmac.compare_digest(str(header or ""), expected)


def today() -> date:
    return _now().date()
