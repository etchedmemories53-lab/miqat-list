"""Saved preferences for the CSV export - which columns to include and the
default Niyaz thals filter. Configured once under Settings > Export CSV;
the main list's "Download CSV" link then uses these without asking again,
supplying only the current year/priority/city from whatever view you're on.
"""

from __future__ import annotations

import db

_COLLECTION = "app_settings"
_DOC_ID = "export_preferences"


def get() -> dict:
    snap = db.client().collection(_COLLECTION).document(_DOC_ID).get()
    return snap.to_dict() if snap.exists else {}


def save(columns: list[str], min_thals: int | None) -> None:
    db.client().collection(_COLLECTION).document(_DOC_ID).set({"columns": columns, "min_thals": min_thals})
