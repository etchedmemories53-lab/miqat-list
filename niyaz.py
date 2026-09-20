"""Cost/logistics breakdown for a hosted miqaat's Niyaz (food) on one
specific date - kept separate from the miqaat's own recurring definition,
since thal counts and grocery costs change every time it's actually served
(e.g. "Milad Imam uz-Zaman" recurs every year, but each year gets its own
Niyaz record, keyed by that year's Gregorian date).

Data model:
  niyaz/{miqaat_id}__{gregorian_date} -> {
      "miqaat_id": str, "gregorian_date": "YYYY-MM-DD",
      "thals": int,
      "host_name": str, "host_its": str, "host_email": str, "host_phone": str,
      "line_items": [{"label": str, "amount": float}, ...],
      "caterer_expenses": [{"caterer_id": str, "caterer_name": str, "amount": float}, ...],
      "menu_items": [{"label": str, "details": str, "caterer_id": str|None, "caterer_name": str|None}, ...],
  }
"""

from __future__ import annotations

import re
import secrets

from google.cloud import firestore
from werkzeug.security import check_password_hash, generate_password_hash

import db

DEFAULT_LINE_ITEMS = ["Grocery - Rice", "Grocery - Meat", "Mawaid Cost", "Cleaning", "Jamaat Laagat"]

DEFAULT_MENU_ITEMS = [
    "Namak", "Kharas 1", "Roti", "Tarkari", "Rice",
    "Gravy/Soup/Matho", "Salad", "Fruits", "Mithas", "Sharbat",
]

_DEFAULTS_COLLECTION = "app_settings"
_DEFAULTS_DOC_ID = "niyaz_line_items"
_MENU_DEFAULTS_DOC_ID = "niyaz_menu_items"

ITS_RE = re.compile(r"^\d{8}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9 ()-]{7,20}$")


def _doc_id(miqaat_id: str, gregorian_date: str) -> str:
    return f"{miqaat_id}__{gregorian_date}"


def get(miqaat_id: str, gregorian_date: str) -> dict | None:
    snap = db.client().collection(db.NIYAZ).document(_doc_id(miqaat_id, gregorian_date)).get()
    return snap.to_dict() if snap.exists else None


def summary_index() -> dict[str, dict]:
    """"{miqaat_id}__{gregorian_date}" -> {"host_name", "total_cost", "thals"}
    for every saved Niyaz record - lets the table show host/cost/thals and
    "Edit" vs "Add" without a per-row Firestore read."""
    index = {}
    for doc in db.client().collection(db.NIYAZ).stream():
        data = doc.to_dict()
        index[doc.id] = {
            "host_name": data.get("host_name", ""),
            "total_cost": grand_total(data.get("line_items") or [], data.get("caterer_expenses") or []),
            "thals": data.get("thals"),
        }
    return index


def all_records() -> dict[str, dict]:
    """"{miqaat_id}__{gregorian_date}" -> full Niyaz record, for bulk exports
    (CSV) that need every field rather than just the table's summary."""
    return {doc.id: doc.to_dict() for doc in db.client().collection(db.NIYAZ).stream()}


def validate(host_name: str, host_its: str, host_email: str, host_phone: str, thals: int | None, line_items: list[dict]) -> list[str]:
    errors = []
    if host_its and not ITS_RE.match(host_its):
        errors.append("Host ITS must be exactly 8 digits.")
    if host_email and not EMAIL_RE.match(host_email):
        errors.append("Enter a valid host email address.")
    if host_phone and not PHONE_RE.match(host_phone):
        errors.append("Enter a valid host phone number.")
    if thals is None or thals < 1:
        errors.append("Number of thals must be at least 1.")
    if not line_items:
        errors.append("Add at least one cost line item.")
    return errors


def save(
    miqaat_id: str,
    gregorian_date: str,
    *,
    thals: int,
    host_name: str,
    host_its: str,
    host_email: str,
    host_phone: str,
    line_items: list[dict],
    caterer_expenses: list[dict] | None = None,
) -> None:
    """Saves the Finance half of the record - merges rather than replaces,
    so it never wipes out a menu already saved independently via save_menu()."""
    data = {
        "miqaat_id": miqaat_id,
        "gregorian_date": gregorian_date,
        "thals": thals,
        "host_name": host_name,
        "host_its": host_its,
        "host_email": host_email,
        "host_phone": host_phone,
        "line_items": line_items,
        "caterer_expenses": caterer_expenses or [],
    }
    db.client().collection(db.NIYAZ).document(_doc_id(miqaat_id, gregorian_date)).set(data, merge=True)


def save_menu(miqaat_id: str, gregorian_date: str, menu_items: list[dict]) -> None:
    """Saves the Menu half of the record - merges rather than replaces, so
    it never wipes out Finance details saved independently via save()."""
    data = {
        "miqaat_id": miqaat_id,
        "gregorian_date": gregorian_date,
        "menu_items": menu_items,
    }
    db.client().collection(db.NIYAZ).document(_doc_id(miqaat_id, gregorian_date)).set(data, merge=True)


def set_thals(miqaat_id: str, gregorian_date: str, thals: int | None) -> None:
    """Merge-updates just the thals count for one occurrence, independent of
    Finance/Menu - used by the hosted-miqaats bulk-edit table, which only
    has a per-year thals field rather than full Niyaz details."""
    data = {
        "miqaat_id": miqaat_id,
        "gregorian_date": gregorian_date,
        "thals": thals if thals is not None else firestore.DELETE_FIELD,
    }
    db.client().collection(db.NIYAZ).document(_doc_id(miqaat_id, gregorian_date)).set(data, merge=True)


def total_cost(line_items: list[dict]) -> float:
    return sum(item.get("amount") or 0 for item in line_items)


def caterer_expenses_total(caterer_expenses: list[dict]) -> float:
    return sum(item.get("amount") or 0 for item in caterer_expenses)


def grand_total(line_items: list[dict], caterer_expenses: list[dict] | None = None) -> float:
    return total_cost(line_items) + caterer_expenses_total(caterer_expenses or [])


def cost_per_thal(line_items: list[dict], thals: int | None, caterer_expenses: list[dict] | None = None) -> float | None:
    if not thals:
        return None
    return grand_total(line_items, caterer_expenses) / thals


def combined_cost_rows(line_items: list[dict], caterer_expenses: list[dict] | None = None) -> list[dict]:
    """Cost-breakdown rows plus caterer-expense rows, presented as one list
    so an invoice's itemization always matches its Total Cost exactly."""
    rows = [dict(item) for item in line_items]
    for expense in (caterer_expenses or []):
        name = expense.get("caterer_name") or "Caterer"
        rows.append({"label": f"Caterer - {name}", "amount": expense.get("amount") or 0})
    return rows


def create_share(miqaat_id: str, gregorian_date: str) -> tuple[str, str]:
    """(token, plaintext_password) for a new password-protected, no-Google-login
    invoice link - regenerating replaces any previous token/password, so an
    old link stops working the moment a new one is issued. The plaintext
    password is returned once and never stored - only its hash is."""
    token = secrets.token_urlsafe(24)
    password = secrets.token_urlsafe(9)
    db.client().collection(db.NIYAZ).document(_doc_id(miqaat_id, gregorian_date)).update({
        "share_token": token,
        "share_password_hash": generate_password_hash(password),
    })
    return token, password


def get_by_token(token: str) -> dict | None:
    docs = db.client().collection(db.NIYAZ).where("share_token", "==", token).limit(1).get()
    return docs[0].to_dict() if docs else None


def verify_share_password(record: dict, password: str) -> bool:
    password_hash = record.get("share_password_hash")
    return bool(password_hash) and check_password_hash(password_hash, password)


def delete(miqaat_id: str, gregorian_date: str) -> None:
    db.client().collection(db.NIYAZ).document(_doc_id(miqaat_id, gregorian_date)).delete()


def get_default_line_item_labels() -> list[str]:
    """Admin-configurable starting checklist for a new Niyaz form (Settings >
    Niyaz Default Items) - falls back to the built-in seed list until an
    admin saves their own."""
    snap = db.client().collection(_DEFAULTS_COLLECTION).document(_DEFAULTS_DOC_ID).get()
    if snap.exists:
        items = snap.to_dict().get("items")
        if items:
            return items
    return list(DEFAULT_LINE_ITEMS)


def save_default_line_item_labels(labels: list[str]) -> None:
    db.client().collection(_DEFAULTS_COLLECTION).document(_DEFAULTS_DOC_ID).set({"items": labels})


def get_default_menu_item_labels() -> list[str]:
    """Admin-configurable starting checklist for the Menu tab - falls back to
    the built-in seed list until an admin saves their own."""
    snap = db.client().collection(_DEFAULTS_COLLECTION).document(_MENU_DEFAULTS_DOC_ID).get()
    if snap.exists:
        items = snap.to_dict().get("items")
        if items:
            return items
    return list(DEFAULT_MENU_ITEMS)


def save_default_menu_item_labels(labels: list[str]) -> None:
    db.client().collection(_DEFAULTS_COLLECTION).document(_MENU_DEFAULTS_DOC_ID).set({"items": labels})
