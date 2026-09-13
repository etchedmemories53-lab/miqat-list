"""Caterer directory - a reusable list of caterers so the same one doesn't
need re-typing (name/phone/ITS/email/specialities) every time a Niyaz
record tracks who catered what. Managed under Settings > Niyaz Settings,
selected from a dropdown in both the Niyaz Finance and Menu tabs.
"""

from __future__ import annotations

import re

import db

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9 ()-]{7,20}$")
ITS_RE = re.compile(r"^\d{8}$")


def list_all() -> list[dict]:
    docs = db.client().collection(db.CATERERS).stream()
    rows = [{**d.to_dict(), "id": d.id} for d in docs]
    rows.sort(key=lambda r: (r.get("name") or "").lower())
    return rows


def get(caterer_id: str) -> dict | None:
    snap = db.client().collection(db.CATERERS).document(caterer_id).get()
    return {**snap.to_dict(), "id": snap.id} if snap.exists else None


def validate(name: str, phone: str, its: str, email: str) -> list[str]:
    errors = []
    if not name:
        errors.append("Caterer name is required.")
    if its and not ITS_RE.match(its):
        errors.append("ITS must be exactly 8 digits.")
    if email and not EMAIL_RE.match(email):
        errors.append("Enter a valid email address.")
    if phone and not PHONE_RE.match(phone):
        errors.append("Enter a valid phone number.")
    return errors


def _data(name: str, phone: str, its: str, email: str, specialities: str) -> dict:
    return {"name": name, "phone": phone, "its": its, "email": email, "specialities": specialities}


def create(name: str, phone: str, its: str, email: str, specialities: str) -> str:
    ref = db.client().collection(db.CATERERS).document()
    ref.set(_data(name, phone, its, email, specialities))
    return ref.id


def update(caterer_id: str, name: str, phone: str, its: str, email: str, specialities: str) -> None:
    db.client().collection(db.CATERERS).document(caterer_id).set(_data(name, phone, its, email, specialities))


def delete(caterer_id: str) -> None:
    db.client().collection(db.CATERERS).document(caterer_id).delete()
