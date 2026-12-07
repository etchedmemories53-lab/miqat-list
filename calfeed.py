"""iCalendar (.ics) feed of miqaats, for subscribing in Apple / Google / Outlook.

Subscribers' calendar apps re-fetch the feed on their own schedule, so new or
corrected miqaats reach them without doing anything. Events are all-day; a
"night" miqaat sits on the Gregorian date whose evening it's observed (the
same convention as the rest of the app). With a city, night miqaats instead
start at that city's sunset.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import sun

PRODID = "-//MumineenMiqats//Miqaat calendar//EN"
NIGHT_HOURS = 2  # length of a timed (sunset) night event


def _esc(text: str) -> str:
    return (str(text).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """RFC 5545: lines are at most 75 octets; continuation lines start with a space."""
    out, cur = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        if len(cur) + len(b) > (75 if not out else 74):
            out.append(cur.decode("utf-8"))
            cur = b""
        cur += b
    out.append(cur.decode("utf-8"))
    return "\r\n ".join(out)


def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build(entries: list[dict], *, name: str, description: str, site_url: str, city: dict | None = None) -> str:
    """entries: the app's year payloads (one per Gregorian day with miqaats)."""
    now = _utc(datetime.now(timezone.utc))
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_esc(name)}", f"X-WR-CALDESC:{_esc(description)}",
        "REFRESH-INTERVAL;VALUE=DURATION:PT12H", "X-PUBLISHED-TTL:PT12H",
    ]
    for e in entries:
        d = date.fromisoformat(e["gregorian_date"])
        h = e["hijri_date"]
        hijri = f"{h['day']} {h['month_name']} {h['year']}H"
        for m in e["miqaats"]:
            night = m.get("phase") == "night"
            body = [hijri]
            if night:
                body.append(f"Observed on the night (after sunset) of {d.strftime('%A')} {d.isoformat()}.")
            if m.get("description"):
                body.append(m["description"])
            body.append(f"{site_url}calendar?y={d.year}&m={d.month}")
            lines += ["BEGIN:VEVENT", f"UID:{m['id']}-{d.isoformat()}@mumineen-miqats", f"DTSTAMP:{now}",
                      f"SUMMARY:{_esc(m['title'] + (' (night)' if night else ''))}"]
            start = sun.sunset_at(city["latitude"], city["longitude"], city["timezone"], d) if (night and city) else None
            if start:
                lines += [f"DTSTART:{_utc(start)}", f"DTEND:{_utc(start + timedelta(hours=NIGHT_HOURS))}"]
            else:
                lines += [f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}"]
            lines += [f"DESCRIPTION:{_esc(chr(10).join(body))}", f"URL:{site_url}", "TRANSP:TRANSPARENT", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(x) for x in lines) + "\r\n"
