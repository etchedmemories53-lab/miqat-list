"""Searchable city list backed by geonamescache (offline, no network calls).

Each city carries lat/lon and an IANA timezone name, which is exactly what
`sun.sun_times()` needs. There is no default city: visitors pick one, or let
the browser/phone locate them (nearest()).
"""

from __future__ import annotations

import math

import geonamescache

_gc = geonamescache.GeonamesCache()
_CITIES = _gc.get_cities()  # geonameid (str) -> {name, latitude, longitude, countrycode, population, timezone, ...}
_COUNTRIES = {code: c["name"] for code, c in _gc.get_countries().items()}


def _to_dict(city_id: str, c: dict) -> dict:
    return {
        "id": city_id,
        "name": c["name"],
        "country": c["countrycode"],
        "country_name": _COUNTRIES.get(c["countrycode"], c["countrycode"]),
        "latitude": c["latitude"],
        "longitude": c["longitude"],
        "timezone": c["timezone"],
    }


def get_city(city_id: str | None) -> dict | None:
    if not city_id:
        return None
    c = _CITIES.get(str(city_id))
    return _to_dict(str(city_id), c) if c else None


def search_cities(query: str, limit: int = 10) -> list[dict]:
    query = (query or "").strip().lower()
    country = None
    if "," in query:
        query, country = (p.strip() for p in query.split(",", 1))
    if len(query) < 2:
        return []
    matches = []
    for city_id, c in _CITIES.items():
        name = c["name"].lower()
        if query not in name:
            continue
        if country and country not in c["countrycode"].lower() and country not in _COUNTRIES.get(c["countrycode"], "").lower():
            continue
        exact = name == query or name.startswith(query)
        matches.append((not exact, -c["population"], city_id, c))
    matches.sort(key=lambda t: t[:2])
    return [_to_dict(city_id, c) for *_k, city_id, c in matches[:limit]]


def nearest(lat: float, lon: float) -> dict | None:
    """Closest city to a coordinate (for "use my location")."""
    best = None
    cos_lat = math.cos(math.radians(lat))
    for city_id, c in _CITIES.items():
        dlat = c["latitude"] - lat
        dlon = (c["longitude"] - lon) * cos_lat
        d = dlat * dlat + dlon * dlon
        if best is None or d < best[0]:
            best = (d, city_id, c)
    return _to_dict(best[1], best[2]) if best else None
