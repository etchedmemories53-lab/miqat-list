"""Search-engine / AI-assistant discoverability: one plain-HTML page per Hijri year
(/miqaats/1448h) and per miqaat (/miqaats/<slug>), plus the sitemap and llms.txt.

Everything here is server-rendered from the same miqaat data the app uses, so
crawlers that don't run JavaScript still read every date.
"""

from __future__ import annotations

import re
from datetime import date

import miqaats
from hijri import MONTH_NAMES, HijriDate, days_in_month

YEAR_RE = re.compile(r"^(\d{3,4})h$")
# Year pages that exist (and are in the sitemap): a span around today, so the
# site doesn't offer crawlers an endless list of years.
YEARS_BACK, YEARS_AHEAD = 5, 10
# Dates shown on a miqaat's own page: previous year .. a few years ahead.
MIQAAT_YEARS_BACK, MIQAAT_YEARS_AHEAD = 1, 5


def slugify(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:90]


def current_hijri_year(today: date | None = None) -> int:
    return HijriDate.from_gregorian(today or date.today()).year


def year_range(today: date | None = None) -> range:
    y = current_hijri_year(today)
    return range(y - YEARS_BACK, y + YEARS_AHEAD + 1)


def year_span(hijri_year: int) -> tuple[date, date]:
    """First and last Gregorian day of a Hijri year."""
    return (HijriDate(hijri_year, 0, 1).to_gregorian(),
            HijriDate(hijri_year, 11, days_in_month(hijri_year, 11)).to_gregorian())


def groups() -> dict[str, dict]:
    """slug -> one page per miqaat name. A name observed on several days
    (e.g. Ayyam ul-Beez) is one page listing each of its days."""
    out: dict[str, dict] = {}
    for row in sorted(miqaats.all_rows(), key=lambda r: (r["hijri_month"], r["hijri_day"])):
        slug = slugify(row["title"])
        if not slug or YEAR_RE.match(slug):
            continue
        g = out.setdefault(slug, {"slug": slug, "title": row["title"], "rows": [],
                                  "priority_id": row["priority_id"], "description": ""})
        g["rows"].append(row)
        g["priority_id"] = min(g["priority_id"], row["priority_id"])
        if row.get("description") and not g["description"]:
            g["description"] = row["description"]
    return out


def hijri_day_label(row: dict) -> str:
    return f"{row['hijri_day']} {MONTH_NAMES[row['hijri_month']]}"


def occurrences(group: dict, today: date | None = None) -> list[dict]:
    """Gregorian dates of this miqaat around today, oldest first."""
    today = today or date.today()
    y = current_hijri_year(today)
    out = []
    for hy in range(y - MIQAAT_YEARS_BACK, y + MIQAAT_YEARS_AHEAD + 1):
        for row in group["rows"]:
            d = miqaats.occurrence(row, hy)
            if d:
                out.append({"hijri_year": hy, "hijri": f"{hijri_day_label(row)} {hy}H", "date": d,
                            "night": row["phase"] == "night", "past": d < today, "days_away": (d - today).days})
    out.sort(key=lambda o: o["date"])
    return out


def year_months(entries: list[dict]) -> list[tuple[str, list[dict]]]:
    """_year_payload() entries grouped by Hijri month name, in order."""
    months: list[tuple[str, list[dict]]] = []
    for e in entries:
        name = e["hijri_date"]["month_name"]
        if not months or months[-1][0] != name:
            months.append((name, []))
        months[-1][1].append(e)
    return months
