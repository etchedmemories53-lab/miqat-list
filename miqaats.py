"""Miqaat/urus data: Firestore-backed, read through a small in-memory cache.

Data model:
  priorities/{id} -> {"name": str}            ("1" = Miqat, "2"/"3" = lesser urus)
  miqaats/{id}    -> {
      "title": str, "description": str | None, "phase": "day" | "night",
      "year": int | None,          # first Hijri year it applies to (None = always)
      "priority_id": str,          # "foreign key" into priorities/{id}
      "hijri_month": int,          # 0-indexed, 0 = Moharram
      "hijri_day": int,
  }

The whole collection is a few hundred small documents and almost never
changes, while this app is public and read-heavy - so every view reads one
cached snapshot instead of querying Firestore per request. Admin writes call
invalidate(); other Cloud Run instances pick the change up within CACHE_TTL.

Seeded from https://github.com/mygulamali/mumineen_calendar_js
(source/data/miqaats.json, MIT) - see scripts/seed_firestore.py.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import date
from typing import Optional

import db
from hijri import MONTH_NAMES, HijriDate, days_in_month

CACHE_TTL = 300  # seconds

_lock = threading.Lock()
_cache: dict = {"at": None,  # None = never loaded (monotonic() can start near 0 in a fresh container)
          "rows": [], "priorities": {}}


def invalidate() -> None:
    with _lock:
        _cache["at"] = None


def _load() -> None:
    rows = []
    for doc in db.client().collection(db.MIQAATS).stream():
        data = doc.to_dict()
        if data.get("hijri_month") is None or data.get("hijri_day") is None:
            continue
        rows.append({
            "id": doc.id,
            "title": data.get("title", ""),
            "description": data.get("description") or None,
            "phase": data.get("phase", "day"),
            "year": data.get("year"),
            "priority_id": str(data.get("priority_id", "3")),
            "hijri_month": int(data["hijri_month"]),
            "hijri_day": int(data["hijri_day"]),
        })
    _cache["rows"] = rows
    _cache["priorities"] = {pid: p.get("name", pid) for pid, p in db.all_priorities().items()}
    _cache["at"] = time.monotonic()


def _ensure() -> None:
    with _lock:
        if _cache["at"] is None or time.monotonic() - _cache["at"] > CACHE_TTL:
            _load()


def all_rows() -> list[dict]:
    _ensure()
    return list(_cache["rows"])


def priority_names() -> dict[str, str]:
    _ensure()
    return dict(_cache["priorities"])


def get(miqaat_id: str) -> Optional[dict]:
    return next((r for r in all_rows() if r["id"] == miqaat_id), None)


def _public(row: dict) -> dict:
    """The shape every view/API returns for one miqaat."""
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "phase": row["phase"],
        "priority_id": row["priority_id"],
        "priority_name": priority_names().get(row["priority_id"], row["priority_id"]),
    }


def _applies(row: dict, hijri_year: int, priority: Optional[str]) -> bool:
    if priority is not None and row["priority_id"] != priority:
        return False
    return row["year"] is None or row["year"] <= hijri_year


def year_index(hijri_year: int, priority: Optional[str] = None) -> dict[tuple[int, int], list[dict]]:
    """(hijri_month, hijri_day) -> miqaats on that Hijri date, for one Hijri year."""
    index: dict[tuple[int, int], list[dict]] = {}
    for row in all_rows():
        if _applies(row, hijri_year, priority):
            index.setdefault((row["hijri_month"], row["hijri_day"]), []).append(_public(row))
    for entries in index.values():
        entries.sort(key=lambda m: (m["priority_id"], m["title"]))
    return index


def for_hijri_date(hijri: HijriDate, priority: Optional[str] = None) -> list[dict]:
    return year_index(hijri.year, priority).get((hijri.month, hijri.day), [])


def occurrence(row: dict, hijri_year: int) -> Optional[date]:
    """Gregorian date of this miqaat in hijri_year (None if it didn't apply yet).
    30 Zilhaj only exists in Kabisa years - falls back to 29 otherwise."""
    if row["year"] is not None and row["year"] > hijri_year:
        return None
    day = min(row["hijri_day"], days_in_month(hijri_year, row["hijri_month"]))
    return HijriDate(hijri_year, row["hijri_month"], day).to_gregorian()


# ---------------------------------------------------------------- search

_WORD = re.compile(r"[a-z0-9]+")


def _norm(text: str) -> str:
    """Lower-case, and fold the common transliteration variants together
    (Moula/Maula/Mawla, Syedna/Sayedna, ...) so searches are forgiving."""
    t = (text or "").lower()
    for a, b in (("aa", "a"), ("ee", "i"), ("oo", "u"), ("ou", "u"), ("aw", "au"),
                 ("w", "u"), ("y", "i"), ("q", "k"), ("dh", "z"), ("th", "t")):
        t = t.replace(a, b)
    return t


def search(query: str, limit: int = 15) -> list[dict]:
    """Miqaats whose title/description best match query (all words, any order)."""
    words = [_norm(w) for w in _WORD.findall((query or "").lower()) if len(w) > 1]
    if not words:
        return []
    scored = []
    for row in all_rows():
        title = _norm(row["title"])
        hay = title + " " + _norm(row["description"] or "")
        hits = sum(1 for w in words if w in hay)
        if not hits:
            continue
        title_hits = sum(1 for w in words if w in title)
        scored.append((-(hits * 2 + title_hits), row["priority_id"], row["title"], row))
    scored.sort(key=lambda t: t[:3])
    best = -scored[0][0] if scored else 0
    return [r for s, *_rest, r in scored if -s >= best - 1][:limit]


def describe(row: dict) -> dict:
    """search() result for the Q&A tools - includes its Hijri date."""
    return {
        **_public(row),
        "hijri_date": f"{row['hijri_day']} {MONTH_NAMES[row['hijri_month']]}",
        "hijri_month_number": row["hijri_month"] + 1,
        "hijri_day": row["hijri_day"],
        "first_observed_hijri_year": row["year"],
    }


def hijri_label(d: date) -> str:
    h = HijriDate.from_gregorian(d)
    return f"{h.day} {MONTH_NAMES[h.month]} {h.year}H"


# ---------------------------------------------------------------- admin writes

def save(miqaat_id: Optional[str], fields: dict) -> str:
    db.require_priority(fields["priority_id"])
    col = db.client().collection(db.MIQAATS)
    ref = col.document(miqaat_id) if miqaat_id else col.document()
    ref.set(fields, merge=bool(miqaat_id))
    invalidate()
    return ref.id


def delete(miqaat_id: str) -> None:
    db.client().collection(db.MIQAATS).document(miqaat_id).delete()
    invalidate()
