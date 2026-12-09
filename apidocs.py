"""The public API, described once: served as OpenAPI 3.1 (/api/v1/openapi.json, for
Swagger / Postman / AI tools) and rendered as the human docs page (/api).

Admin routes and the click beacon are deliberately left out.
"""

from __future__ import annotations

from datetime import date

from hijri import HijriDate

PRIORITY = {"name": "priority", "in": "query", "description": "Only this priority: 1 = main miqaats, 2, 3. Omit for all.",
            "schema": {"type": "string", "enum": ["1", "2", "3"]}}
CITY = {"name": "city_id", "in": "query", "description": "Add sunrise/sunset for this city (an id from /api/v1/cities).",
        "schema": {"type": "string"}, "example": "2643743"}

TAGS = [
    {"name": "Calendar", "description": "Hijri dates and the miqaats on them, by day, month or Hijri year."},
    {"name": "Miqaats", "description": "Look up miqaats by name, list them all, or get the next ones."},
    {"name": "Cities", "description": "Cities for sunrise and sunset times."},
    {"name": "Sponsors", "description": "The sponsors shown in the app."},
    {"name": "Used by this site", "description": "Endpoints the website itself calls. Rate-limited; not for bulk use."},
]


def _op(tag: str, summary: str, description: str = "", params: list | None = None, *, try_it: bool = True,
        body: dict | None = None, example: dict | None = None, produces: str = "application/json") -> dict:
    op = {"tags": [tag], "summary": summary, "description": description, "parameters": params or [],
          "responses": {"200": {"description": "OK", "content": {produces: {}}},
                        "429": {"description": "Too many requests - slow down (see Retry-After)."}},
          "x-try-it": try_it}
    if body:
        op["requestBody"] = {"required": True, "content": {"application/json": {"schema": body, "example": example}}}
    return op


def _path(name: str, description: str, example, type_: str = "string", fmt: str | None = None) -> dict:
    schema = {"type": type_}
    if fmt:
        schema["format"] = fmt
    return {"name": name, "in": "path", "required": True, "description": description, "schema": schema, "example": example}


def _query(name: str, description: str, example=None, type_: str = "string", required: bool = False) -> dict:
    p = {"name": name, "in": "query", "required": required, "description": description, "schema": {"type": type_}}
    if example is not None:
        p["example"] = example
    return p


MESSAGES = {"type": "object", "required": ["messages"], "properties": {
    "messages": {"type": "array", "description": "The conversation so far, oldest first; the last one is the question.",
                 "items": {"type": "object", "properties": {"role": {"enum": ["user", "assistant"]}, "text": {"type": "string"}}}},
}}


def spec(base_url: str, today: date | None = None) -> dict:
    today = today or date.today()
    hy = HijriDate.from_gregorian(today).year
    paths = {
        "/api/v1/today": {"get": _op("Calendar", "Today", "Today's Hijri date, its miqaats, and the next few main miqaats.", [PRIORITY, CITY])},
        "/api/v1/days/{iso_date}": {"get": _op("Calendar", "One day", "Hijri date and miqaats on a Gregorian date.",
                                                [_path("iso_date", "Gregorian date, YYYY-MM-DD", "2027-12-25", fmt="date"), PRIORITY, CITY])},
        "/api/v1/years/{hijri_year}": {"get": _op("Calendar", "A Hijri year", "Every day in the Hijri year that has miqaats.",
                                                   [_path("hijri_year", "Hijri year", hy, "integer"), PRIORITY, CITY])},
        "/api/v1/months/{year}/{month}": {"get": _op("Calendar", "A Gregorian month", "Every day of the month with its Hijri date and miqaats.",
                                                      [_path("year", "Gregorian year", today.year, "integer"),
                                                       _path("month", "Month 1-12", today.month, "integer"), PRIORITY, CITY])},
        "/api/v1/hijri/months": {"get": _op("Calendar", "Hijri month names", "The 12 Hijri month names, long and short.")},
        "/calendar.ics": {"get": _op("Calendar", "Calendar feed (.ics)", "iCalendar feed of this Hijri year and next, for calendar apps.",
                                     [{"name": "miqaats", "in": "query", "description": "main = priority 1 only, all = everything",
                                       "schema": {"type": "string", "enum": ["main", "all"]}, "example": "main"}, CITY],
                                     produces="text/calendar")},
        "/api/v1/miqaats": {"get": _op("Miqaats", "All miqaats", "Every miqaat (one entry per name) with its Hijri date(s) and its page on this site.")},
        "/api/v1/miqaats/upcoming": {"get": _op("Miqaats", "Upcoming miqaats", "The next days with miqaats, from today.",
                                                [_query("count", "How many days (1-50)", 5, "integer"), PRIORITY])},
        "/api/v1/miqaats/search": {"get": _op("Miqaats", "Search by name", "Miqaats whose name or description matches (spelling variants are tolerated).",
                                              [_query("q", "Words to look for", "lailat al-qadr", required=True)])},
        "/api/v1/priorities": {"get": _op("Miqaats", "Priorities", "The priority levels and their names.")},
        "/api/v1/cities": {"get": _op("Cities", "Search cities", "Cities matching a name.", [_query("q", "City name", "london", required=True)])},
        "/api/v1/cities/nearest": {"get": _op("Cities", "Nearest city", "The closest known city to a location.",
                                              [_query("lat", "Latitude", 41.88, "number", True), _query("lon", "Longitude", -87.63, "number", True)])},
        "/api/v1/sponsors": {"get": _op("Sponsors", "Sponsors", "The sponsors shown in the app, with logo and contact links.")},
        "/api/v1/ask": {"post": _op("Used by this site", "Ask about miqaats", "The Ask page's assistant. Limited per visitor per hour.",
                                    try_it=False, body={**MESSAGES, "properties": {**MESSAGES["properties"],
                                                        "city_id": {"type": "string", "description": "Optional, for sunrise/sunset answers"}}},
                                    example={"messages": [{"role": "user", "text": "When is Lailat al-Qadr this year?"}]})},
        "/api/v1/sponsors/{sponsor_id}/chat": {"post": _op("Used by this site", "Ask a sponsor", "A sponsor page's assistant. Limited per visitor per hour.",
                                                           [_path("sponsor_id", "Sponsor id from /api/v1/sponsors", "etched-memories")],
                                                           try_it=False, body=MESSAGES,
                                                           example={"messages": [{"role": "user", "text": "Do you engrave names?"}]})},
        "/api/v1/sponsors/{sponsor_id}/leads": {"post": _op("Used by this site", "Contact a sponsor", "The \"Leave your details\" form on a sponsor page.",
                                                            [_path("sponsor_id", "Sponsor id", "etched-memories")], try_it=False,
                                                            body={"type": "object", "required": ["name", "contact"], "properties": {
                                                                "name": {"type": "string"}, "contact": {"type": "string", "description": "Phone or email"},
                                                                "interest": {"type": "string"}}},
                                                            example={"name": "Your name", "contact": "you@example.com", "interest": "Wedding cards"})},
    }
    return {
        "openapi": "3.1.0",
        "info": {"title": "Mumineen Miqats API", "version": "1",
                 "description": "Free, read-only Dawoodi Bohra miqaat calendar data (Misri calendar). No key needed. "
                                "Please keep it under about 60 requests a minute; heavier use gets HTTP 429."},
        "servers": [{"url": base_url.rstrip("/")}],
        "tags": TAGS,
        "paths": paths,
    }


def grouped(s: dict) -> list[tuple[dict, list[dict]]]:
    """[(tag, [operation + method + path]), ...] in TAGS order, for the docs page."""
    out = []
    for tag in s["tags"]:
        ops = [{**op, "method": method.upper(), "path": path}
               for path, methods in s["paths"].items() for method, op in methods.items() if tag["name"] in op["tags"]]
        out.append((tag, ops))
    return out
