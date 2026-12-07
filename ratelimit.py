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


def allow(kind: str, ip: str) -> tuple[bool, str]:
    """(allowed, message). Counts this call if allowed."""
    now = datetime.now(timezone.utc)
    col = db.client().collection(db.RATE_LIMITS)
    day_ref = col.document(f"all_{now:%Y%m%d}")
    hour_ref = col.document(f"{kind}_{_hash(ip)}_{now:%Y%m%d%H}")
    try:
        if not _bump(db.client().transaction(), hour_ref, PER_HOUR, now + timedelta(hours=2)):
            return False, "You've asked a lot of questions this hour. Please try again a bit later."
        if not _bump(db.client().transaction(), day_ref, PER_DAY_GLOBAL, now + timedelta(days=2)):
            return False, "The assistant is very busy today. Please try again tomorrow."
    except Exception:  # never block a visitor because the counter itself failed
        return True, ""
    return True, ""
