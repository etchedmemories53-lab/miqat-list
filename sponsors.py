"""Sponsors (the businesses behind the app), their chat knowledge, and leads.

This is deliberately not a business directory: only the businesses seeded in
scripts/seed_firestore.py (Etched Memories, Colorful Smiles) are shown, as
"Powered by" / "Sponsored by". Each one gets an "Ask us anything" chat grounded
in knowledge an admin loads (pasted text or PDFs), and that chat can collect
leads for the business to follow up.

  sponsors/{slug} -> {
      name, role ("Powered by" | "Sponsored by"), tagline, description,
      website_url, logo (static path), email, phone, whatsapp,
      greeting, order, active, chat_enabled, lead_prompt,
  }
  sponsors/{slug}/knowledge/{id} -> {title, kind ("text"|"pdf"), filename, text, chars, created_at, created_by}
  leads/{id} -> {sponsor_id, name, contact, interest, notes, source ("chat"|"form"),
                 transcript, status ("new"|"contacted"|"closed"), created_at}

PDFs are turned into text once, at upload (pypdf; Gemini reads scanned PDFs
pypdf can't), and only the text is stored - no file storage needed.
"""

from __future__ import annotations

import io
import threading
import time
from datetime import datetime, timezone
from typing import Optional

import db
from google.cloud.firestore_v1.base_query import FieldFilter

CACHE_TTL = 120
MAX_DOC_CHARS = 200_000          # one knowledge doc (Firestore caps a doc at 1 MiB)
WARN_TOTAL_CHARS = 120_000       # ~30k tokens sent with every chat message

LEAD_STATUSES = ("new", "contacted", "closed")

EDITABLE_FIELDS = (
    "name", "role", "tagline", "description", "website_url", "logo",
    "email", "phone", "whatsapp", "greeting", "lead_prompt",
)

_lock = threading.Lock()
_cache: dict = {"at": None,  # None = never loaded (monotonic() can start near 0 in a fresh container)
          "list": []}


def _now():
    return datetime.now(timezone.utc)


def invalidate() -> None:
    with _lock:
        _cache["at"] = None


def all_sponsors(include_inactive: bool = False) -> list[dict]:
    with _lock:
        if _cache["at"] is None or time.monotonic() - _cache["at"] > CACHE_TTL:
            rows = [{**d.to_dict(), "id": d.id} for d in db.client().collection(db.SPONSORS).stream()]
            rows.sort(key=lambda s: (s.get("order", 99), s.get("name", "")))
            _cache["list"] = rows
            _cache["at"] = time.monotonic()
        rows = list(_cache["list"])
    return rows if include_inactive else [s for s in rows if s.get("active", True)]


def get(sponsor_id: str, include_inactive: bool = False) -> Optional[dict]:
    return next((s for s in all_sponsors(include_inactive) if s["id"] == sponsor_id), None)


def tag_lines(tagline: str | None) -> list[str]:
    """Admin writes several short offer lines separated by '|'; the sponsor bar cycles them."""
    return [x.strip() for x in (tagline or "").split("|") if x.strip()]


def public_view(s: dict) -> dict:
    """What the web page / mobile app gets - never the knowledge itself."""
    return {
        "id": s["id"],
        "name": s.get("name"),
        "role": s.get("role"),
        "tagline": " · ".join(tag_lines(s.get("tagline"))) or None,
        "tag_lines": tag_lines(s.get("tagline")),
        "description": s.get("description"),
        "website_url": s.get("website_url"),
        "logo": s.get("logo"),
        "email": s.get("email"),
        "phone": s.get("phone"),
        "whatsapp": s.get("whatsapp"),
        "greeting": s.get("greeting") or f"Salaam! Ask me anything about {s.get('name')}.",
        "chat_enabled": bool(s.get("chat_enabled", True)),
        "products": [{k: p.get(k) for k in PRODUCT_FIELDS} for p in s.get("products") or []],
    }


def update(sponsor_id: str, fields: dict) -> None:
    clean = {k: (v.strip() if isinstance(v, str) else v) for k, v in fields.items() if k in EDITABLE_FIELDS}
    for flag in ("active", "chat_enabled"):
        if flag in fields:
            clean[flag] = bool(fields[flag])
    if "order" in fields:
        clean["order"] = int(fields["order"] or 0)
    db.client().collection(db.SPONSORS).document(sponsor_id).set(clean, merge=True)
    invalidate()


# ---------------------------------------------------------------- showcase products
# A short list kept on the sponsor document itself (sponsors/{id}.products),
# shown as cards on the sponsor page and added to that sponsor's chat
# knowledge. Images are linked (e.g. from the sponsor's own website), not stored.

PRODUCT_FIELDS = ("id", "name", "price", "image_url", "url", "note", "icon")
MAX_PRODUCTS = 24


def _clean_url(value: str | None) -> str:
    value = (value or "").strip()
    if value and not value.lower().startswith(("https://", "http://", "/static/")):
        raise ValueError("Links and image addresses must start with https:// (or /static/ for this app's own images)")
    return value


def _clean_product(fields: dict) -> dict:
    name = (fields.get("name") or "").strip()
    if not name:
        raise ValueError("A product needs a name.")
    return {
        "name": name[:120],
        "price": (fields.get("price") or "").strip()[:40],
        "image_url": _clean_url(fields.get("image_url")),
        "url": _clean_url(fields.get("url")),
        "note": (fields.get("note") or "").strip()[:200],
        "icon": (fields.get("icon") or "").strip()[:4],  # emoji shown when there's no photo
    }


def _save_products(sponsor_id: str, products: list[dict]) -> None:
    db.client().collection(db.SPONSORS).document(sponsor_id).set({"products": products}, merge=True)
    invalidate()
    _knowledge_cache.pop(sponsor_id, None)


def _products(sponsor_id: str) -> list[dict]:
    doc = db.client().collection(db.SPONSORS).document(sponsor_id).get()
    return list((doc.to_dict() or {}).get("products") or [])


def add_product(sponsor_id: str, fields: dict) -> None:
    products = _products(sponsor_id)
    if len(products) >= MAX_PRODUCTS:
        raise ValueError(f"Up to {MAX_PRODUCTS} products - remove one first.")
    import secrets
    products.append({"id": secrets.token_hex(4), **_clean_product(fields)})
    _save_products(sponsor_id, products)


def update_product(sponsor_id: str, product_id: str, fields: dict) -> None:
    products = _products(sponsor_id)
    for i, p in enumerate(products):
        if p.get("id") == product_id:
            products[i] = {"id": product_id, **_clean_product(fields)}
            _save_products(sponsor_id, products)
            return
    raise ValueError("That product no longer exists.")


def delete_product(sponsor_id: str, product_id: str) -> None:
    _save_products(sponsor_id, [p for p in _products(sponsor_id) if p.get("id") != product_id])


def move_product(sponsor_id: str, product_id: str, step: int) -> None:
    products = _products(sponsor_id)
    i = next((n for n, p in enumerate(products) if p.get("id") == product_id), None)
    j = None if i is None else i + step
    if i is not None and 0 <= j < len(products):
        products[i], products[j] = products[j], products[i]
        _save_products(sponsor_id, products)


def products_text(s: dict) -> str:
    rows = []
    for p in s.get("products") or []:
        line = f"- {p.get('name')}"
        if p.get("price"):
            line += f": {p['price']}"
        if p.get("note"):
            line += f" ({p['note']})"
        if p.get("url"):
            line += f" - {p['url']}"
        rows.append(line)
    if not rows:
        return ""
    return "### Products shown on the sponsor page\n" + "\n".join(rows)


# ---------------------------------------------------------------- knowledge

def _kcol(sponsor_id: str):
    return db.client().collection(db.SPONSORS).document(sponsor_id).collection(db.KNOWLEDGE)


def list_knowledge(sponsor_id: str) -> list[dict]:
    rows = [{**d.to_dict(), "id": d.id} for d in _kcol(sponsor_id).stream()]
    rows.sort(key=lambda r: r.get("created_at") or _now())
    return rows


_knowledge_cache: dict[str, tuple[float, str]] = {}


def knowledge_text(sponsor_id: str) -> str:
    """All knowledge for one sponsor, as one block for the chat prompt."""
    hit = _knowledge_cache.get(sponsor_id)
    if hit and time.monotonic() - hit[0] < CACHE_TTL:
        return hit[1]
    parts = []
    showcase = products_text(get(sponsor_id, include_inactive=True) or {})
    if showcase:
        parts.append(showcase)
    parts += [f"### {k.get('title') or 'Notes'}\n{k.get('text', '').strip()}" for k in list_knowledge(sponsor_id)]
    text = "\n\n".join(p for p in parts if p.strip())
    _knowledge_cache[sponsor_id] = (time.monotonic(), text)
    return text


def add_knowledge(sponsor_id: str, title: str, text: str, kind: str, created_by: str,
                  filename: Optional[str] = None) -> list[str]:
    """Stores text, split into several docs if it's longer than one can hold."""
    text = (text or "").strip()
    if not text:
        raise ValueError("No text to save.")
    chunks = [text[i:i + MAX_DOC_CHARS] for i in range(0, len(text), MAX_DOC_CHARS)]
    ids = []
    for n, chunk in enumerate(chunks, 1):
        ref = _kcol(sponsor_id).document()
        ref.set({
            "title": title if len(chunks) == 1 else f"{title} (part {n}/{len(chunks)})",
            "kind": kind,
            "filename": filename,
            "text": chunk,
            "chars": len(chunk),
            "created_at": _now(),
            "created_by": created_by,
        })
        ids.append(ref.id)
    _knowledge_cache.pop(sponsor_id, None)
    return ids


def update_knowledge(sponsor_id: str, knowledge_id: str, title: str, text: str) -> None:
    text = (text or "").strip()
    if not text:
        raise ValueError("No text to save.")
    _kcol(sponsor_id).document(knowledge_id).update({
        "title": title, "text": text[:MAX_DOC_CHARS], "chars": len(text[:MAX_DOC_CHARS]), "updated_at": _now(),
    })
    _knowledge_cache.pop(sponsor_id, None)


def delete_knowledge(sponsor_id: str, knowledge_id: str) -> None:
    _kcol(sponsor_id).document(knowledge_id).delete()
    _knowledge_cache.pop(sponsor_id, None)


def pdf_to_text(data: bytes) -> str:
    """Text layer of a PDF via pypdf ("" for a scanned/image-only PDF)."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = []
    for i, page in enumerate(reader.pages, 1):
        t = (page.extract_text() or "").strip()
        if t:
            pages.append(f"[page {i}]\n{t}")
    return "\n\n".join(pages)


# ---------------------------------------------------------------- leads

def add_lead(sponsor_id: str, name: str, contact: str, interest: str = "", notes: str = "",
             source: str = "chat", transcript: Optional[list[dict]] = None) -> str:
    name, contact = (name or "").strip()[:120], (contact or "").strip()[:160]
    if not name or not contact:
        raise ValueError("A lead needs a name and a phone number or email.")
    ref = db.client().collection(db.LEADS).document()
    lead = {
        "sponsor_id": sponsor_id,
        "name": name,
        "contact": contact,
        "interest": (interest or "").strip()[:500],
        "notes": (notes or "").strip()[:1000],
        "source": source,
        "transcript": (transcript or [])[-20:],
        "status": "new",
        "created_at": _now(),
    }
    ref.set(lead)
    import traffic
    traffic.event(f"lead_{sponsor_id}")
    # email the sponsor; the lead is already saved whatever happens here
    import mailer
    result = mailer.notify_lead(get(sponsor_id, include_inactive=True) or {"name": sponsor_id}, lead, _admin_leads_url())
    if result.get("notify") != "off":
        ref.update(result)
    return ref.id


def _admin_leads_url() -> str:
    try:
        from flask import has_request_context, request
        return request.url_root.rstrip("/") + "/admin/leads" if has_request_context() else ""
    except Exception:
        return ""


def list_leads(sponsor_id: Optional[str] = None, status: Optional[str] = None, limit: int = 500) -> list[dict]:
    q = db.client().collection(db.LEADS)
    if sponsor_id:
        q = q.where(filter=FieldFilter("sponsor_id", "==", sponsor_id))
    if status:
        q = q.where(filter=FieldFilter("status", "==", status))
    rows = [{**d.to_dict(), "id": d.id} for d in q.limit(limit).stream()]
    rows.sort(key=lambda r: r.get("created_at") or _now(), reverse=True)
    return rows


def count_new_leads() -> int:
    q = db.client().collection(db.LEADS).where(filter=FieldFilter("status", "==", "new"))
    try:
        return int(q.count().get()[0][0].value)
    except Exception:  # emulator/older SDKs without aggregation queries
        return sum(1 for _ in q.stream())


def set_lead_status(lead_id: str, status: str) -> None:
    if status not in LEAD_STATUSES:
        raise ValueError(f"unknown status {status!r}")
    db.client().collection(db.LEADS).document(lead_id).update({"status": status, "updated_at": _now()})


def delete_lead(lead_id: str) -> None:
    db.client().collection(db.LEADS).document(lead_id).delete()

