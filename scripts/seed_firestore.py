"""Idempotent seed: miqaats, priorities and the sponsors -> Firestore.

Run against the local emulator (docker compose run --rm seed) or, with real
GCP credentials, against the MumineenMiqats project. Deterministic document
ids make re-running safe: miqaats/priorities are overwritten in place.

Sponsors are only CREATED if missing - re-running never overwrites details or
knowledge an admin has since edited. Pass --reset-sponsors to force it.

Usage: python scripts/seed_firestore.py [--reset-sponsors]
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import db  # noqa: E402

DATA_PATH = Path(__file__).parent.parent / "data" / "miqaats.json"

PRIORITY_NAMES = {
    "1": "Miqat",
    "2": "Priority 2",
    "3": "Priority 3",
}

BATCH_LIMIT = 400  # Firestore caps a batch at 500 writes

SPONSORS = {
    "etched-memories": {
        "name": "Etched Memories",
        "role": "Powered by",
        "order": 1,
        "tagline": "Ramadan Silats · Shitabi gifts · Majalis decoration | Engraving · Sublimation · UV Printing · Embroidery",
        "description": "Custom engraved and printed keepsakes, gifts and event favours - made to order.",
        "website_url": "https://etchedmemories.net",
        "logo": "sponsors/etched-memories.png",
        "email": "", "phone": "", "whatsapp": "",
        "greeting": "Salaam! I'm the Etched Memories assistant. Ask me about personalised gifts, engraving, printing or embroidery.",
        "lead_prompt": "Would you like the Etched Memories team to get in touch about this? Just share your name and a phone number or email.",
        "active": True,
        "chat_enabled": True,
        "knowledge": [{
            "title": "Starter notes (replace with real details)",
            "text": "Etched Memories makes personalised products to order.\n"
                    "Processes: laser engraving, sublimation printing, UV printing and embroidery.\n"
                    "Website: https://etchedmemories.net\n"
                    "Prices, turnaround times and delivery details: not loaded yet - offer to have the team get in touch.",
        }],
    },
    "colorful-smiles": {
        "name": "Colorful Smiles",
        "role": "Sponsored by",
        "order": 2,
        "tagline": "Bridal henna · Paint parties · Henna workshops | Face painting · Balloon twisting · Glitter tattoos",
        "description": "Fun for kids' parties and community events.",
        "website_url": "https://www.colorfulsmiles.org",
        "logo": "sponsors/colorful-smiles.png",
        "email": "", "phone": "", "whatsapp": "",
        "greeting": "Salaam! I'm the Colorful Smiles assistant. Ask me about face painting, balloons, henna, or booking us for your event.",
        "lead_prompt": "Would you like Colorful Smiles to get in touch about your event? Just share your name and a phone number or email.",
        "active": True,
        "chat_enabled": True,
        "knowledge": [{
            "title": "Starter notes (replace with real details)",
            "text": "Colorful Smiles provides entertainment for parties and events.\n"
                    "Services: face painting, balloon twisting, henna tattoos, glitter tattoos, art & craft parties, "
                    "drawing lessons (group or private), sand art and spin art.\n"
                    "Website: https://www.colorfulsmiles.org\n"
                    "Prices, availability and service areas: not loaded yet - offer to have the team get in touch.",
        }],
    },
    "minuteman-press-orland-park": {
        "name": "Minuteman Press Orland Park",
        "role": "Sponsored by",
        "order": 3,
        "tagline": "Wedding cards · Invitations · Custom envelopes | Eid & greeting cards · Business cards · Flyers | Banners · Signs · Custom apparel",
        "description": "Full-service printing, design and promotional products in Orland Park, IL - serving the community for over 25 years.",
        "website_url": "https://minuteman.com/us/locations/il/orland-park/",
        "logo": "sponsors/minuteman-press-orland-park.png",
        "email": "mmporland@minutemanpress.com", "phone": "+1 708-403-8210", "whatsapp": "",
        "greeting": "Salaam! I'm the Minuteman Press Orland Park assistant. Ask me about wedding cards, invitations, envelopes, banners or any printing job.",
        "lead_prompt": "Would you like Minuteman Press Orland Park to get in touch with a quote? Just share your name and a phone number or email.",
        "active": True,
        "chat_enabled": True,
        "knowledge": [{
            "title": "Starter notes (replace with real details)",
            "text": "Minuteman Press Orland Park: printing, graphic design and promotional products.\n"
                    "Address: 9226 W 159th Street, Orland Park, IL 60462. Phone: 708-403-8210.\n"
                    "Prices: not loaded yet - offer to have the team get in touch.",
        }],
    },
}


def seed_priorities() -> None:
    for priority_id, name in PRIORITY_NAMES.items():
        ref = db.client().collection(db.PRIORITIES).document(priority_id)
        if not ref.get().exists:  # keep names an admin renamed
            ref.set({"name": name})
    print(f"Ensured {len(PRIORITY_NAMES)} priorities.")


def seed_miqaats() -> None:
    with DATA_PATH.open(encoding="utf-8") as f:
        raw = json.load(f)

    batch = db.client().batch()
    pending = total = 0
    for day_entry in raw:
        month, date_ = day_entry["month"], day_entry["date"]
        for i, m in enumerate(day_entry["miqaats"]):
            priority_id = str(m["priority"])
            if priority_id not in PRIORITY_NAMES:
                raise db.ForeignKeyError(f"priority {priority_id!r} at month={month} date={date_}")
            ref = db.client().collection(db.MIQAATS).document(f"{month:02d}-{date_:02d}-{i}")
            batch.set(ref, {
                "hijri_month": month,
                "hijri_day": date_,
                "title": m["title"],
                "description": m["description"],
                "phase": m["phase"],
                "year": m["year"],
                "priority_id": priority_id,
            })
            total += 1
            pending += 1
            if pending >= BATCH_LIMIT:
                batch.commit()
                batch = db.client().batch()
                pending = 0
    if pending:
        batch.commit()
    print(f"Seeded {total} miqaat documents.")


def seed_sponsors(reset: bool) -> None:
    now = datetime.now(timezone.utc)
    for sid, data in SPONSORS.items():
        ref = db.client().collection(db.SPONSORS).document(sid)
        if ref.get().exists and not reset:
            print(f"Sponsor {sid} exists - left as is.")
            continue
        fields = {k: v for k, v in data.items() if k != "knowledge"}
        ref.set(fields)
        kcol = ref.collection(db.KNOWLEDGE)
        if reset:
            for doc in kcol.stream():
                doc.reference.delete()
        for k in data["knowledge"]:
            kcol.add({"title": k["title"], "kind": "text", "filename": None, "text": k["text"],
                      "chars": len(k["text"]), "created_at": now, "created_by": "seed"})
        print(f"Seeded sponsor {sid}.")


if __name__ == "__main__":
    seed_priorities()
    seed_miqaats()
    seed_sponsors(reset="--reset-sponsors" in sys.argv)
