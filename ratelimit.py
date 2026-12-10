"""Rate limits for the public Gemini chats.

Cloud Run may run several instances, so counters live in Firestore (one doc
per key per window) rather than in memory. Two limits:
  - per visitor (hashed IP) per hour, per chat kind
  - a global daily cap across everyone, so a burst can't run up the bill
"""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timedelta, timezone

from google.cloud import firestore

import db

PER_HOUR = int(os.environ.get("CHAT_LIMIT_PER_HOUR", "30"))
PER_DAY_GLOBAL = int(os.environ.get("CHAT_LIMIT_PER_DAY", "3000"))


def client_ip(request) -> str:
    # ProxyFix already resolved X-Forwarded-For into remote_addr.
    return request.remote_addr or "unknown"


def _hash(value: str) -> str:
    salt = os.environ.get("SECRET_KEY", "")
    return hashlib.sha256((salt + value).encode()).hexdigest()[:24]


@firestore.transactional
def _bump(tx, ref, limit: int, expires: datetime) -> bool:
    snap = ref.get(transaction=tx)
    count = (snap.to_dict() or {}).get("count", 0) if snap.exists else 0
    if count >= limit:
        return False
    tx.set(ref, {"count": count + 1, "expires_at": expires})
    return True


def allow(kind: str, ip: str, per_hour: int | None = None) -> tuple[bool, str]:
    """(allowed, message). Counts this call if allowed."""
    now = datetime.now(timezone.utc)
    col = db.client().collection(db.RATE_LIMITS)
    day_ref = col.document(f"all_{now:%Y%m%d}")
    hour_ref = col.document(f"{kind}_{_hash(ip)}_{now:%Y%m%d%H}")
    try:
        if not _bump(db.client().transaction(), hour_ref, per_hour or PER_HOUR, now + timedelta(hours=2)):
            return False, "You've asked a lot of questions this hour. Please try again a bit later."
        if not _bump(db.client().transaction(), day_ref, PER_DAY_GLOBAL, now + timedelta(days=2)):
            return False, "The assistant is very busy today. Please try again tomorrow."
    except Exception:  # never block a visitor because the counter itself failed
        return True, ""
    return True, ""


# ---------------------------------------------------------------- per-visitor request limit (pages + API)
# A cheap in-memory counter per worker process (no Firestore write per request).
# It stops one client from hogging the site; it isn't exact across instances,
# which is fine - each instance protects itself. Floods at the network level are
# absorbed by Google's front end before they get here.

import threading  # noqa: E402
import time  # noqa: E402

REQUESTS_PER_MIN = int(os.environ.get("RATE_LIMIT_PER_MIN", "120"))
_MAX_TRACKED = 50_000  # memory cap; past it the window just resets early
_lock = threading.Lock()
_window = 0
_counts: dict[str, int] = {}


def hit(ip: str) -> int:
    """Count one request from ip in the current minute; returns seconds to wait (0 = allowed)."""
    global _window
    now = time.time()
    minute = int(now // 60)
    with _lock:
        if minute != _window or len(_counts) > _MAX_TRACKED:
            _window = minute
            _counts.clear()
        n = _counts.get(ip, 0) + 1
        _counts[ip] = n
    if n > REQUESTS_PER_MIN:
        return max(1, 60 - int(now % 60))
    return 0
