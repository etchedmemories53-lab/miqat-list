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

import re
from typing import Optional

from google.cloud import firestore

import db
from hijri import MONTH_NAMES, MONTH_NAMES_SHORT, HijriDate, days_in_month

HOSTED_PRIORITY_ID = "4"

WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

_MONTH_LOOKUP = {name.lower(): i for i, name in enumerate(MONTH_NAMES)}
_MONTH_LOOKUP.update({name.lower(): i for i, name in enumerate(MONTH_NAMES_SHORT)})
_WEEKDAY_LOOKUP = {name.lower(): i for i, name in enumerate(WEEKDAY_NAMES)}


def _effective_month_day(data: dict, hijri_year: int) -> tuple[int, int]:
    """The (month, day) this doc actually falls on in hijri_year - the
    override for that year if one was set, otherwise its normal recurring
    date. Only "hijri" recurrence ever has overrides."""
    if data.get("recurrence_type", "hijri") == "hijri":
        override = (data.get("date_overrides") or {}).get(str(hijri_year))
        if override:
            return override["hijri_month"], override["hijri_day"]
    return data["hijri_month"], data["hijri_day"]


def occurrence_date_for_year(data: dict, hijri_year: int):
    """The Gregorian date this hosted miqaat's Niyaz would be keyed under for
    hijri_year - None for "weekly" recurrence, which has no single date (it
    happens every week, not once a year)."""
    if data.get("recurrence_type", "hijri") == "weekly":
        return None
    month, day = _effective_month_day(data, hijri_year)
    return HijriDate(hijri_year, month, day).to_gregorian()


def _parse_hijri_date_text(text: str) -> Optional[tuple[int, int]]:
    """"10 Moharram" or "10 Moharram al-Haraam" -> (month, day). Accepts
    either the full honorific month name or its short form. None if the
    text doesn't match or the day is out of range for that month."""
    match = re.match(r"^\s*(\d{1,2})\s+(.+?)\s*$", text)
    if not match:
        return None
    day = int(match.group(1))
    month = _MONTH_LOOKUP.get(match.group(2).strip().lower())
    if month is None or not (1 <= day <= days_in_month(2, month)):
        return None
    return month, day


def parse_recurrence_text(text: str) -> Optional[dict]:
    """Parses the free-text "Recurs" column (bulk-edit table) back into
    structured recurrence fields, accepting the exact formats used to
    display it:
      "every Thursday"              -> weekly
      "10 Moharram al-Haraam"       -> hijri (short "10 Moharram" also works)
      "1 Moharram al-Haraam – 10 Moharram al-Haraam" -> hijri_range
                                        ("-" or "to" as the separator also works)
    Returns None if the text doesn't match any of these shapes, so the
    caller can reject the edit rather than silently guessing.
    """
    text = text.strip()
    if not text:
        return None

    every_match = re.match(r"^every\s+(\w+)$", text, re.IGNORECASE)
    if every_match:
        weekday = _WEEKDAY_LOOKUP.get(every_match.group(1).lower())
        return {"recurrence_type": "weekly", "weekday": weekday} if weekday is not None else None

    for sep in (" – ", " - ", " to "):
        if sep in text:
            start_text, end_text = text.split(sep, 1)
            start = _parse_hijri_date_text(start_text)
            end = _parse_hijri_date_text(end_text)
            if not start or not end:
                return None
            if HijriDate(2, *end).day_of_year() < HijriDate(2, *start).day_of_year():
                return None
            return {
                "recurrence_type": "hijri_range",
                "hijri_month": start[0], "hijri_day": start[1],
                "end_hijri_month": end[0], "end_hijri_day": end[1],
            }

    single = _parse_hijri_date_text(text)
    return {"recurrence_type": "hijri", "hijri_month": single[0], "hijri_day": single[1]} if single else None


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
        "default_thals": data.get("default_thals") if recurrence_type == "weekly" else None,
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


def _recurrence_update_fields(
    recurrence_type: str,
    hijri_month: Optional[int] = None,
    hijri_day: Optional[int] = None,
    weekday: Optional[int] = None,
    end_hijri_month: Optional[int] = None,
    end_hijri_day: Optional[int] = None,
) -> dict:
    """Fields for a Firestore update() that sets one recurrence type and
    clears whichever fields belong to the other two - shared by update_hosted
    (one at a time) and bulk_update_hosted (via the Recurs text column)."""
    data = {
        "recurrence_type": recurrence_type,
        "hijri_month": firestore.DELETE_FIELD,
        "hijri_day": firestore.DELETE_FIELD,
        "weekday": firestore.DELETE_FIELD,
        "end_hijri_month": firestore.DELETE_FIELD,
        "end_hijri_day": firestore.DELETE_FIELD,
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
    return data


def update_hosted(
    miqaat_id: str,
    title: str,
    description: Optional[str],
    phase: str,
    recurrence_type: str,
    hijri_month: Optional[int] = None,
    hijri_day: Optional[int] = None,
    weekday: Optional[int] = None,
    end_hijri_month: Optional[int] = None,
    end_hijri_day: Optional[int] = None,
) -> None:
    """Edits a hosted miqaat's own fields in place - preserves copied_from
    and date_overrides (if any), unlike create_hosted which always starts a
    brand new doc. Refuses anything whose priority_id isn't HOSTED_PRIORITY_ID.
    """
    ref = db.client().collection(db.MIQAATS).document(miqaat_id)
    snap = ref.get()
    if not snap.exists:
        raise ValueError(f"miqaat {miqaat_id!r} does not exist")
    if snap.to_dict().get("priority_id") != HOSTED_PRIORITY_ID:
        raise ValueError(f"miqaat {miqaat_id!r} is not a hosted entry - refusing to edit")

    data = {"title": title, "description": description, "phase": phase}
    data.update(_recurrence_update_fields(recurrence_type, hijri_month, hijri_day, weekday, end_hijri_month, end_hijri_day))
    ref.update(data)


def list_hosted(hijri_year: int) -> list[dict]:
    """Every hosted miqaat's core editable fields, a read-only recurrence
    summary, its Gregorian occurrence date in hijri_year (None for weekly
    entries), and its default_thals (weekly entries only - a fallback count
    used on any occurrence that doesn't coincide with a specific miqaat's
    own Niyaz thals). Sorted chronologically by occurrence date, with
    weekly entries (no single date) at the end, alphabetically."""
    query = db.client().collection(db.MIQAATS).where("priority_id", "==", HOSTED_PRIORITY_ID)
    rows = []
    for doc in query.stream():
        data = doc.to_dict()
        occurrence_date = occurrence_date_for_year(data, hijri_year)
        rows.append({
            "id": doc.id,
            "title": data.get("title", ""),
            "description": data.get("description") or "",
            "phase": data.get("phase", "day"),
            "recurrence_summary": _entry_dict(doc)["recurrence_label"] or _hijri_label(data),
            "occurrence_date": occurrence_date.isoformat() if occurrence_date else None,
            "default_thals": data.get("default_thals"),
        })
    rows.sort(key=lambda r: (r["occurrence_date"] is None, r["occurrence_date"] or "", r["title"].lower()))
    return rows


def _hijri_label(data: dict) -> str:
    return f"{data.get('hijri_day')} {MONTH_NAMES[data['hijri_month']]}" if data.get("hijri_month") is not None else ""


def bulk_update_hosted(updates: list[dict]) -> None:
    """updates: [{"id", "title", "description", "phase",
                  "recurrence": dict|None, "default_thals": int|None}, ...].
    "recurrence", when present, is a dict of parse_recurrence_text()'s shape
    (recurrence_type + whichever date fields apply) - a row without one
    keeps its existing recurrence untouched. "default_thals" is only
    meaningful for weekly rows; omit the key entirely to leave it untouched.
    Skips any id that isn't actually a hosted entry."""
    collection = db.client().collection(db.MIQAATS)
    batch = db.client().batch()
    for row in updates:
        ref = collection.document(row["id"])
        snap = ref.get()
        if not snap.exists or snap.to_dict().get("priority_id") != HOSTED_PRIORITY_ID:
            continue
        data = {
            "title": row["title"],
            "description": row["description"],
            "phase": row["phase"],
        }
        if row.get("recurrence"):
            data.update(_recurrence_update_fields(**row["recurrence"]))
        if "default_thals" in row:
            data["default_thals"] = row["default_thals"] if row["default_thals"] is not None else firestore.DELETE_FIELD
        batch.update(ref, data)
    batch.commit()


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
