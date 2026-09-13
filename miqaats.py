"""Firestore-backed miqaat/urus queries.

Data model:
  priorities/{id}   -> {"name": str}
  miqaats/{id}      -> {
      "title": str, "description": str | None, "phase": "day" | "night",
      "year": int | None,
      "priority_id": str,   # "foreign key" into priorities/{id}
      "recurrence_type": "hijri" | "weekly" | "hijri_range",   # missing on old rows == "hijri"
      # recurrence_type == "hijri":
      "hijri_month": int, "hijri_day": int,
      # recurrence_type == "weekly":
      "weekday": int,   # 0 = Monday .. 6 = Sunday, same as date.weekday()
      # recurrence_type == "hijri_range" (e.g. 1-10 Moharram, or all of Ramadan):
      "hijri_month": int, "hijri_day": int,             # start (inclusive)
      "end_hijri_month": int, "end_hijri_day": int,     # end (inclusive), same Hijri year - no wraparound
      # optional, "hijri" recurrence only - a hosted miqaat "moved" for one
      # specific year (e.g. observed the night before) without touching any
      # other year's occurrence:
      "date_overrides": {"<hijri_year>": {"hijri_month": int, "hijri_day": int}, ...},
  }

Originally sourced from https://github.com/mygulamali/mumineen_calendar_js
(source/data/miqaats.json, MIT licensed) - that file is now only the seed
data (see scripts/seed_firestore.py), not something the app reads directly.
Every row seeded from there is "hijri" recurrence; "weekly" rows are only
ever user-added, straight into the HOSTED_PRIORITY_ID bucket.
"""

from __future__ import annotations

from typing import Optional

from google.cloud import firestore

import db
from hijri import MONTH_NAMES, HijriDate

HOSTED_PRIORITY_ID = "4"

WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _effective_month_day(data: dict, hijri_year: int) -> tuple[int, int]:
    """The (month, day) this doc actually falls on in hijri_year - the
    override for that year if one was set, otherwise its normal recurring
    date. Only "hijri" recurrence ever has overrides."""
    if data.get("recurrence_type", "hijri") == "hijri":
        override = (data.get("date_overrides") or {}).get(str(hijri_year))
        if override:
            return override["hijri_month"], override["hijri_day"]
    return data["hijri_month"], data["hijri_day"]


def _entry_dict(doc, hijri_year: Optional[int] = None) -> dict:
    data = doc.to_dict()
    recurrence_type = data.get("recurrence_type", "hijri")
    weekday = data.get("weekday")

    recurrence_label = None
    if recurrence_type == "weekly" and weekday is not None:
        recurrence_label = f"every {WEEKDAY_NAMES[weekday]}"
    elif recurrence_type == "hijri_range":
        start = f"{data['hijri_day']} {MONTH_NAMES[data['hijri_month']]}"
        end = f"{data['end_hijri_day']} {MONTH_NAMES[data['end_hijri_month']]}"
        recurrence_label = f"{start} – {end}, every year"

    moved_from = None
    if recurrence_type == "hijri" and hijri_year is not None:
        if (data.get("date_overrides") or {}).get(str(hijri_year)):
            moved_from = f"{data['hijri_day']} {MONTH_NAMES[data['hijri_month']]}"

    return {
        "id": doc.id,
        "title": data["title"],
        "description": data.get("description"),
        "phase": data["phase"],
        "year": data.get("year"),
        "priority_id": data["priority_id"],
        "recurrence_type": recurrence_type,
        "weekday": weekday,
        "recurrence_label": recurrence_label,
        "moved_from": moved_from,
    }


def for_hijri_date(hijri: HijriDate, priority: Optional[str] = None) -> list[dict]:
    """Miqaats/urus falling on the given Hijri date, honoring any per-year
    date override.

    priority=None returns every priority; priority="1".."4" filters to that
    exact priority_id. Scans "hijri"-recurrence docs (the collection is
    small enough that this is still cheap) rather than an exact-match query,
    since a doc's *effective* date for this year may differ from its stored
    hijri_month/hijri_day.
    """
    query = db.client().collection(db.MIQAATS)
    if priority is not None:
        query = query.where("priority_id", "==", priority)

    result = []
    for doc in query.stream():
        data = doc.to_dict()
        if data.get("recurrence_type", "hijri") != "hijri":
            continue
        if data.get("year") is not None and data["year"] > hijri.year:
            continue
        if _effective_month_day(data, hijri.year) != (hijri.month, hijri.day):
            continue
        result.append(_entry_dict(doc, hijri.year))
    return result


def load_year_index(hijri_year: int, priority: Optional[str] = None) -> dict[tuple[int, int], list[dict]]:
    """(hijri_month, hijri_day) -> matching entries, for the whole Hijri year.

    One Firestore read for the whole year's view instead of one per day -
    every date in a single Hijri year shares the same year-cutoff check.
    """
    query = db.client().collection(db.MIQAATS)
    if priority is not None:
        query = query.where("priority_id", "==", priority)

    index: dict[tuple[int, int], list[dict]] = {}
    for doc in query.stream():
        data = doc.to_dict()
        if data.get("recurrence_type", "hijri") != "hijri":
            continue  # weekly-recurring rows live in load_weekly_index instead
        if data.get("year") is not None and data["year"] > hijri_year:
            continue
        key = _effective_month_day(data, hijri_year)
        index.setdefault(key, []).append(_entry_dict(doc, hijri_year))
    return index


def for_hijri_range(hijri: HijriDate, priority: Optional[str] = None) -> list[dict]:
    """Miqaats/urus whose Hijri date range (e.g. 1-10 Moharram) includes this date."""
    query = db.client().collection(db.MIQAATS).where("recurrence_type", "==", "hijri_range")
    if priority is not None:
        query = query.where("priority_id", "==", priority)

    doy = hijri.day_of_year()
    result = []
    for doc in query.stream():
        data = doc.to_dict()
        if data.get("year") is not None and data["year"] > hijri.year:
            continue
        start_doy = HijriDate(hijri.year, data["hijri_month"], data["hijri_day"]).day_of_year()
        end_doy = HijriDate(hijri.year, data["end_hijri_month"], data["end_hijri_day"]).day_of_year()
        if start_doy <= doy <= end_doy:
            result.append(_entry_dict(doc))
    return result


def load_hijri_range_index(hijri_year: int, priority: Optional[str] = None) -> dict[tuple[int, int], list[dict]]:
    """(hijri_month, hijri_day) -> matching entries, for every day within any
    hijri_range miqaat's span in the given Hijri year - mirrors load_year_index
    so the whole year's view is still one Firestore read for this recurrence type."""
    query = db.client().collection(db.MIQAATS).where("recurrence_type", "==", "hijri_range")
    if priority is not None:
        query = query.where("priority_id", "==", priority)

    index: dict[tuple[int, int], list[dict]] = {}
    for doc in query.stream():
        data = doc.to_dict()
        if data.get("year") is not None and data["year"] > hijri_year:
            continue
        entry = _entry_dict(doc)
        start_doy = HijriDate(hijri_year, data["hijri_month"], data["hijri_day"]).day_of_year()
        end_doy = HijriDate(hijri_year, data["end_hijri_month"], data["end_hijri_day"]).day_of_year()
        for doy in range(start_doy, end_doy + 1):
            key_date = HijriDate.from_day_of_year(hijri_year, doy)
            index.setdefault((key_date.month, key_date.day), []).append(entry)
    return index


def for_weekday(weekday: int, priority: Optional[str] = None) -> list[dict]:
    """Weekly-recurring miqaats/majalis that fall on the given weekday (0=Monday..6=Sunday)."""
    query = (
        db.client().collection(db.MIQAATS)
        .where("recurrence_type", "==", "weekly")
        .where("weekday", "==", weekday)
    )
    if priority is not None:
        query = query.where("priority_id", "==", priority)
    return [_entry_dict(doc) for doc in query.stream()]


def load_weekly_index(priority: Optional[str] = None) -> dict[int, list[dict]]:
    """weekday (0=Monday..6=Sunday) -> matching weekly-recurring entries.

    One Firestore read for every weekly entry, mirroring load_year_index -
    the same handful of rows apply to every week of the year being rendered.
    """
    query = db.client().collection(db.MIQAATS).where("recurrence_type", "==", "weekly")
    if priority is not None:
        query = query.where("priority_id", "==", priority)

    index: dict[int, list[dict]] = {}
    for doc in query.stream():
        entry = _entry_dict(doc)
        index.setdefault(entry["weekday"], []).append(entry)
    return index


def create_hosted(
    title: str,
    description: Optional[str],
    phase: str,
    recurrence_type: str,
    hijri_month: Optional[int] = None,
    hijri_day: Optional[int] = None,
    weekday: Optional[int] = None,
    end_hijri_month: Optional[int] = None,
    end_hijri_day: Optional[int] = None,
) -> str:
    """User-authored addition, straight into the "ASChicago Hosted" priority.

    Unlike copy_to_hosted, this has no source miqaat - it's a brand new row,
    so there's no "copied_from" and it never shows up in copied_source_ids().
    """
    db.require_priority(HOSTED_PRIORITY_ID)

    data = {
        "title": title,
        "description": description,
        "phase": phase,
        "year": None,
        "priority_id": HOSTED_PRIORITY_ID,
        "recurrence_type": recurrence_type,
    }
    if recurrence_type == "hijri":
        data["hijri_month"] = hijri_month
        data["hijri_day"] = hijri_day
    elif recurrence_type == "weekly":
        data["weekday"] = weekday
    elif recurrence_type == "hijri_range":
        data["hijri_month"] = hijri_month
        data["hijri_day"] = hijri_day
        data["end_hijri_month"] = end_hijri_month
        data["end_hijri_day"] = end_hijri_day
    else:
        raise ValueError(f"unknown recurrence_type {recurrence_type!r}")

    ref = db.client().collection(db.MIQAATS).document()
    ref.set(data)
    return ref.id


def copied_source_ids() -> set[str]:
    """ids of every miqaat that already has a copy in the hosted priority."""
    query = db.client().collection(db.MIQAATS).where("priority_id", "==", HOSTED_PRIORITY_ID)
    ids = set()
    for doc in query.stream():
        source_id = doc.to_dict().get("copied_from")
        if source_id:
            ids.add(source_id)
    return ids


def copy_to_hosted(miqaat_id: str) -> str:
    """Copy an existing miqaat into the "ASChicago Hosted" priority.

    Idempotent: if this miqaat was already copied, returns the existing
    copy's id instead of creating a second one. Returns the document's id.
    Raises db.ForeignKeyError if the hosted priority somehow doesn't exist,
    or ValueError if the source doesn't.
    """
    db.require_priority(HOSTED_PRIORITY_ID)

    existing = (
        db.client().collection(db.MIQAATS)
        .where("priority_id", "==", HOSTED_PRIORITY_ID)
        .where("copied_from", "==", miqaat_id)
        .limit(1)
        .get()
    )
    if existing:
        return existing[0].id

    source = db.client().collection(db.MIQAATS).document(miqaat_id).get()
    if not source.exists:
        raise ValueError(f"miqaat {miqaat_id!r} does not exist")

    data = source.to_dict()
    data["priority_id"] = HOSTED_PRIORITY_ID
    data["copied_from"] = miqaat_id

    new_ref = db.client().collection(db.MIQAATS).document()
    new_ref.set(data)
    return new_ref.id


def set_date_override(miqaat_id: str, hijri_year: int, hijri_month: int, hijri_day: int) -> None:
    """Move a hosted miqaat's occurrence in hijri_year only (e.g. observed the
    night before that year) - every other year keeps its normal recurring
    date, since this is stored per-year rather than changing hijri_month/day
    on the doc itself.

    Refuses anything whose priority_id isn't HOSTED_PRIORITY_ID or that isn't
    "hijri" recurrence (a weekly or date-range miqaat has no single date to
    move for one year).
    """
    ref = db.client().collection(db.MIQAATS).document(miqaat_id)
    snap = ref.get()
    if not snap.exists:
        raise ValueError(f"miqaat {miqaat_id!r} does not exist")
    data = snap.to_dict()
    if data.get("priority_id") != HOSTED_PRIORITY_ID:
        raise ValueError(f"miqaat {miqaat_id!r} is not a hosted entry - refusing to move")
    if data.get("recurrence_type", "hijri") != "hijri":
        raise ValueError(f"miqaat {miqaat_id!r} has no single date to move")

    ref.update({f"date_overrides.{hijri_year}": {"hijri_month": hijri_month, "hijri_day": hijri_day}})


def clear_date_override(miqaat_id: str, hijri_year: int) -> None:
    """Reverts a moved hosted miqaat back to its normal recurring date for
    hijri_year - other years' overrides (if any) are untouched."""
    ref = db.client().collection(db.MIQAATS).document(miqaat_id)
    snap = ref.get()
    if not snap.exists:
        raise ValueError(f"miqaat {miqaat_id!r} does not exist")
    if snap.to_dict().get("priority_id") != HOSTED_PRIORITY_ID:
        raise ValueError(f"miqaat {miqaat_id!r} is not a hosted entry - refusing to move")

    ref.update({f"date_overrides.{hijri_year}": firestore.DELETE_FIELD})


def remove_hosted(miqaat_id: str) -> None:
    """Delete a hosted ("ASChicago Hosted") miqaat.

    Refuses to delete anything whose priority_id isn't HOSTED_PRIORITY_ID,
    so this can't be repurposed to wipe seeded data.
    """
    ref = db.client().collection(db.MIQAATS).document(miqaat_id)
    snap = ref.get()
    if not snap.exists:
        raise ValueError(f"miqaat {miqaat_id!r} does not exist")
    if snap.to_dict().get("priority_id") != HOSTED_PRIORITY_ID:
        raise ValueError(f"miqaat {miqaat_id!r} is not a hosted entry - refusing to remove")
    ref.delete()
