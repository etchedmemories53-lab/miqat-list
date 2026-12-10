"""Sponsor "plugins": a small, clearly labelled Sponsored card under a chat answer
when the conversation is about something a sponsor can help with (a wedding ->
invitation cards and bridal henna, Ramadan -> Ramadan silats, ...).

Our code picks the card, never the AI: the answer itself stays purely factual,
there is at most one card per answer, and sponsors whose suggestions match take
turns at random so it stays fair.

Each sponsor has built-in suggestions (DEFAULTS below) until an admin saves their
own on the sponsor's admin page (stored as sponsors/{id}.suggestions):

    {"id", "topics": [topic keys], "keywords": "extra, words", "message", "cta",
     "url" (optional; default = the sponsor's page on this site), "active"}

The list of suggestions is public (GET /api/v1/plugins): the personal "Ask My
Miqats" assistant downloads it and matches it on the device, so a person's own
notes and events are never sent anywhere to pick a card.
"""

from __future__ import annotations

import random
import re
import secrets
from typing import Optional

import db
import sponsors

# topic key -> (label shown to admins, words that mean it). Matched as whole words /
# phrases, case-insensitive, against the question and the answer.
TOPICS: dict[str, tuple[str, list[str]]] = {
    "wedding": ("Weddings, nikah, walima", ["wedding", "weddings", "nikah", "nikaah", "nikkah", "walima", "walimah", "shaadi",
                                            "shadi", "misaq", "misaaq", "engagement", "mehendi", "mehndi", "bride", "bridal",
                                            "reception", "marriage"]),
    "anniversary": ("Anniversaries", ["anniversary", "anniversaries"]),
    "birthday": ("Birthdays, aqiqah", ["birthday", "birthdays", "bday", "salgirah", "aqiqah", "aqeeqah", "aqiqa"]),
    "eid": ("Eid", ["eid", "eid ul fitr", "eid al-fitr", "eid ul adha", "eid al-adha", "idd", "fitr", "adha", "eidi"]),
    "ramadan": ("Ramadan", ["ramadan", "ramadaan", "ramazan", "ramzan", "roza", "rozah", "iftar", "sehri", "lailat al-qadr",
                            "laylat al-qadr", "lailatul qadr", "qadr"]),
    "ashara": ("Ashara, Moharram, majlis", ["ashara", "ashura", "aashura", "moharram", "muharram", "majlis", "majalis",
                                            "waaz", "vaaz", "shahadat", "matam"]),
    "milad": ("Milad, wiladat", ["milad", "meelad", "milaad", "wiladat", "veladat", "mawlid"]),
    "urs": ("Urs", ["urs", "urus"]),
    "gift": ("Gifts, favours", ["gift", "gifts", "present", "presents", "souvenir", "favour", "favours", "favor", "favors",
                                "shitabi", "keepsake", "keepsakes"]),
    "kids": ("Kids, parties, community events", ["kids", "children", "party", "parties", "fair", "carnival", "picnic"]),
    "print": ("Cards, invitations, printing", ["card", "cards", "invitation", "invitations", "invite", "invites", "flyer",
                                               "flyers", "banner", "banners", "printing", "stationery"]),
}

DEFAULTS: dict[str, list[dict]] = {
    "etched-memories": [
        {"id": "em-ramadan", "topics": ["ramadan"], "message": "Ramadan silats and personalised Ramadan gifts, made to order.",
         "cta": "See Ramadan gifts"},
        {"id": "em-majlis", "topics": ["ashara", "urs", "milad"], "message": "Majalis decoration and engraved keepsakes for your majlis or milad.",
         "cta": "See Etched Memories"},
        {"id": "em-occasions", "topics": ["anniversary", "birthday", "wedding", "gift"],
         "message": "Mark the day with an engraved gift: names, dates and photos on wood, glass or metal.", "cta": "See engraved gifts"},
        {"id": "em-eid", "topics": ["eid"], "message": "Eid gifts and Shitabi favours, engraved or printed with names.",
         "cta": "See Eid gifts"},
    ],
    "colorful-smiles": [
        {"id": "cs-henna", "topics": ["wedding", "eid"], "message": "Bridal and Eid henna by Colorful Smiles.", "cta": "Book henna"},
        {"id": "cs-party", "topics": ["birthday", "kids"], "message": "Face painting, balloon twisting and glitter tattoos for kids' parties.",
         "cta": "See party fun"},
    ],
    "minuteman-press-orland-park": [
        {"id": "mm-wedding", "topics": ["wedding"], "message": "Nikah, walima and reception cards, printed locally. Free quote.",
         "cta": "Get a free quote"},
        {"id": "mm-eid", "topics": ["eid"], "message": "Eid and greeting cards, designed and printed for you.", "cta": "See Eid cards"},
        {"id": "mm-invites", "topics": ["print", "birthday", "milad", "ashara"],
         "message": "Invitations for majlis, aqiqah and family events. Free quote.", "cta": "See invitations"},
    ],
}

MAX_SUGGESTIONS = 12


def _phrase_re(words: list[str]) -> Optional[re.Pattern]:
    words = [w.strip().lower() for w in words if w and w.strip()]
    if not words:
        return None
    alts = sorted({re.escape(w).replace(r"\ ", r"[\s-]+").replace(r"\-", r"[\s-]+") for w in words}, key=len, reverse=True)
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(alts) + r")(?![a-z0-9])", re.I)


_TOPIC_RE = {k: _phrase_re(words) for k, (_label, words) in TOPICS.items()}


def topics_in(text: str) -> set[str]:
    """Which TOPICS a piece of text is about."""
    text = text or ""
    return {k for k, rx in _TOPIC_RE.items() if rx and rx.search(text)}


def _extra_words(raw: str) -> list[str]:
    return [w.strip() for w in (raw or "").split(",") if w.strip()][:30]


def clean(fields: dict) -> dict:
    """One suggestion from the admin form."""
    topics = [t for t in (fields.get("topics") or []) if t in TOPICS]
    keywords = ", ".join(w[:40] for w in _extra_words(fields.get("keywords", "")))
    message = (fields.get("message") or "").strip()[:200]
    if not message:
        raise ValueError("A suggestion needs a message.")
    if not topics and not keywords:
        raise ValueError("Pick at least one topic (or add keywords) so the suggestion knows when to show.")
    return {
        "id": (fields.get("id") or "").strip()[:40] or secrets.token_hex(4),
        "topics": topics,
        "keywords": keywords,
        "message": message,
        "cta": (fields.get("cta") or "").strip()[:40] or "Learn more",
        "url": sponsors._clean_url(fields.get("url")),
        "active": bool(fields.get("active", True)),
    }


def for_sponsor(s: dict) -> list[dict]:
    """The sponsor's suggestions: their saved ones, else the built-in defaults."""
    saved = s.get("suggestions")
    rows = saved if isinstance(saved, list) else DEFAULTS.get(s["id"], [])
    out = []
    for r in rows:
        out.append({"id": r.get("id") or "", "topics": [t for t in r.get("topics") or [] if t in TOPICS],
                    "keywords": r.get("keywords") or "", "message": r.get("message") or "",
                    "cta": r.get("cta") or "Learn more", "url": r.get("url") or "", "active": r.get("active", True) is not False})
    return out


def uses_defaults(s: dict) -> bool:
    return not isinstance(s.get("suggestions"), list)


def save_all(sponsor_id: str, rows: list[dict]) -> None:
    if len(rows) > MAX_SUGGESTIONS:
        raise ValueError(f"Up to {MAX_SUGGESTIONS} suggestions per sponsor.")
    db.client().collection(db.SPONSORS).document(sponsor_id).set({"suggestions": rows}, merge=True)
    sponsors.invalidate()


def upsert(sponsor_id: str, fields: dict) -> None:
    s = sponsors.get(sponsor_id, include_inactive=True)
    if not s:
        raise ValueError("Unknown sponsor.")
    row = clean(fields)
    rows = for_sponsor(s)
    for i, r in enumerate(rows):
        if r["id"] == row["id"]:
            rows[i] = row
            break
    else:
        rows.append(row)
    save_all(sponsor_id, rows)


def remove(sponsor_id: str, suggestion_id: str) -> None:
    s = sponsors.get(sponsor_id, include_inactive=True)
    if s:
        save_all(sponsor_id, [r for r in for_sponsor(s) if r["id"] != suggestion_id])


def reset(sponsor_id: str) -> None:
    from google.cloud import firestore

    db.client().collection(db.SPONSORS).document(sponsor_id).update({"suggestions": firestore.DELETE_FIELD})
    sponsors.invalidate()


# ---------------------------------------------------------------- picking

def _card(s: dict, row: dict, logo_url: Optional[str], page_url: str) -> dict:
    return {
        "sponsor_id": s["id"],
        "sponsor_name": s.get("name"),
        "logo_url": logo_url,
        "suggestion_id": row["id"],
        "message": row["message"],
        "cta": row["cta"],
        "url": row["url"] or page_url,
        "label": "Sponsored",
    }


def catalog(logo_url, page_url) -> list[dict]:
    """Every active suggestion of every active sponsor, with the words that trigger it.
    logo_url(sponsor) / page_url(sponsor) build absolute links (Flask url_for)."""
    out = []
    for s in sponsors.all_sponsors():
        for row in for_sponsor(s):
            if not row["active"]:
                continue
            words = [w for t in row["topics"] for w in TOPICS[t][1]] + _extra_words(row["keywords"])
            out.append({**_card(s, row, logo_url(s), page_url(s)), "topics": row["topics"], "words": words})
    return out


def pick(text: str, logo_url, page_url, rng: random.Random | None = None) -> Optional[dict]:
    """At most one card for this text: a random sponsor among those with a matching
    suggestion, then a random one of that sponsor's matching suggestions."""
    rng = rng or random
    found = topics_in(text)
    by_sponsor: dict[str, list[tuple[dict, dict]]] = {}
    for s in sponsors.all_sponsors():
        for row in for_sponsor(s):
            if not row["active"]:
                continue
            extra = _phrase_re(_extra_words(row["keywords"]))
            if found.intersection(row["topics"]) or (extra and extra.search(text or "")):
                by_sponsor.setdefault(s["id"], []).append((s, row))
    if not by_sponsor:
        return None
    s, row = rng.choice(by_sponsor[rng.choice(sorted(by_sponsor))])
    return _card(s, row, logo_url(s), page_url(s))
