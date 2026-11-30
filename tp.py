"""Travelpayouts (Aviasales Data API) client, plus a demo-data generator.

Endpoints used (https://support.travelpayouts.com/hc/en-us/articles/203956163):
  GET /aviasales/v3/prices_for_dates  - cheapest cached tickets for a route and month
  GET /aviasales/v3/grouped_prices    - cheapest ticket per departure day
Prices are cached from real Aviasales searches in the last ~48 hours, not live.
"""
import asyncio
import hashlib
import json
import random
from datetime import date, datetime, timedelta

import httpx

import config
import db
import health

BASE = "https://api.travelpayouts.com"
AUTOCOMPLETE = "https://autocomplete.travelpayouts.com/places2"
AIRLINES_URL = "https://api.travelpayouts.com/data/en/airlines.json"

_sem = asyncio.Semaphore(3)  # keep a few requests in flight at most


class ApiError(Exception):
    pass


async def _get(client: httpx.AsyncClient, path: str, params: dict, force: bool) -> dict:
    params = {k: v for k, v in params.items() if v is not None}
    key = path + "?" + json.dumps(params, sort_keys=True)
    if not force:
        cached = db.cache_get(key, config.CACHE_MINUTES * 60)
        if cached is not None:
            return {"body": cached, "cached": True}
    try:
        async with _sem:
            r = await client.get(
                BASE + path, params=params, headers={"X-Access-Token": config.TOKEN}, timeout=30
            )
        if r.status_code == 429:
            raise ApiError("Travelpayouts rate limit hit (HTTP 429). Try again in a bit.")
        if r.status_code in (401, 403):
            raise ApiError("Travelpayouts rejected the token (check TRAVELPAYOUTS_TOKEN).")
        r.raise_for_status()
        body = r.json()
        if body.get("success") is False:
            raise ApiError(f"Travelpayouts error: {body.get('error') or body}")
    except Exception as e:
        health.fail("travelpayouts", f"{type(e).__name__}: {e}")
        raise
    health.ok("travelpayouts")
    db.cache_put(key, body)
    return {"body": body, "cached": False}


def _bool(v: bool) -> str:
    return "true" if v else "false"


async def fetch_route_month(
    client, origin, destination, month, *, round_trip, return_months, direct,
    min_nights, max_nights, force, currency=None,
) -> tuple[list[dict], int, int]:
    """All fares the API has for one route and departure month. Returns (fares, calls, cached)."""
    common = {
        "origin": origin,
        "destination": destination,
        "currency": (currency or config.CURRENCY).lower(),
        "market": config.MARKET,
        "direct": _bool(direct) if direct else None,
    }
    jobs = []
    # 1) Per-day cheapest, so the calendar is filled in.
    grouped = dict(common, group_by="departure_at", departure_at=month)
    if round_trip:
        grouped.update(min_trip_duration=min_nights, max_trip_duration=max_nights)
    jobs.append(("/aviasales/v3/grouped_prices", grouped))
    # 2) A longer list of individual tickets, for variety of airlines and stops.
    if round_trip:
        for rm in return_months:
            jobs.append(("/aviasales/v3/prices_for_dates", dict(
                common, departure_at=month, return_at=rm, one_way="false",
                sorting="price", limit=1000, page=1)))
    else:
        jobs.append(("/aviasales/v3/prices_for_dates", dict(
            common, departure_at=month, one_way="true", sorting="price", limit=1000, page=1)))

    results = await asyncio.gather(*(_get(client, p, q, force) for p, q in jobs))
    fares, cached = [], 0
    for res in results:
        cached += res["cached"]
        data = res["body"].get("data") or []
        if isinstance(data, dict):  # grouped_prices: {"2026-01-05": {...}}
            data = list(data.values())
        fares.extend(data)
    return fares, len(jobs), cached


async def places(term: str) -> list[dict]:
    key = "places?" + term.lower()
    cached = db.cache_get(key, 7 * 86400)
    if cached is not None:
        return cached
    params = [("term", term), ("locale", "en"), ("types[]", "city"), ("types[]", "airport")]
    async with httpx.AsyncClient() as client:
        r = await client.get(AUTOCOMPLETE, params=params, timeout=10)
    r.raise_for_status()
    out = [
        {
            "code": p.get("code"),
            "type": p.get("type"),
            "name": p.get("name"),
            "city": p.get("city_name") or p.get("name"),
            "country": p.get("country_name"),
        }
        for p in r.json()
        if p.get("code")
    ]
    db.cache_put(key, out)
    return out


_FALLBACK_AIRLINES = {
    "AA": "American Airlines", "DL": "Delta Air Lines", "UA": "United Airlines",
    "B6": "JetBlue", "AS": "Alaska Airlines", "WN": "Southwest", "NK": "Spirit",
    "F9": "Frontier", "BA": "British Airways", "AF": "Air France", "KL": "KLM",
    "LH": "Lufthansa", "IB": "Iberia", "TP": "TAP Air Portugal", "AZ": "ITA Airways",
    "LX": "Swiss", "VS": "Virgin Atlantic", "EI": "Aer Lingus", "FI": "Icelandair",
    "AC": "Air Canada", "AM": "Aeromexico", "UX": "Air Europa", "TK": "Turkish Airlines",
}


async def airlines() -> dict[str, str]:
    path = config.DATA_DIR / "airlines.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        async with httpx.AsyncClient() as client:
            r = await client.get(AIRLINES_URL, timeout=20)
        r.raise_for_status()
        names = {
            a["code"]: (a.get("name_translations") or {}).get("en") or a.get("name") or a["code"]
            for a in r.json()
            if a.get("code")
        }
        path.write_text(json.dumps(names), encoding="utf-8")
        return names
    except Exception:
        return dict(_FALLBACK_AIRLINES)


# ---- demo data -------------------------------------------------------------

_DEMO_CARRIERS = ["AA", "DL", "UA", "B6", "TP", "IB", "BA", "AF", "LH", "AZ", "UX", "FI"]


def demo_route_month(origin, destination, month, *, round_trip, min_nights, max_nights, direct):
    """Plausible fake fares so the UI can be tried without a token."""
    seed = int(hashlib.md5(f"{origin}{destination}{month}{round_trip}".encode()).hexdigest()[:8], 16)
    rnd = random.Random(seed)
    first = date.fromisoformat(month + "-01")
    base = rnd.randint(180, 520) * (1.0 if round_trip else 0.62)
    carriers = rnd.sample(_DEMO_CARRIERS, 6)
    fares = []
    day = first
    while day.month == first.month:
        for _ in range(rnd.randint(1, 4)):
            stops = rnd.choices([0, 1, 2], weights=[3, 5, 2])[0]
            if direct and stops:
                continue
            weekday_bump = 1.18 if day.weekday() in (4, 6) else 0.92 if day.weekday() in (1, 2) else 1.0
            dip = 0.55 if rnd.random() < 0.04 else 1.0  # occasional deal
            price = base * weekday_bump * dip * (1.25 if stops == 0 else 1.0 - 0.06 * stops)
            price *= rnd.uniform(0.85, 1.2)
            dep = datetime.combine(day, datetime.min.time()) + timedelta(
                hours=rnd.choice([6, 8, 11, 14, 17, 19, 21]), minutes=rnd.choice([0, 15, 30, 45]))
            dur_to = 420 + stops * rnd.randint(90, 260) + rnd.randint(-30, 60)
            fare = {
                "origin": origin, "destination": destination,
                "origin_airport": origin, "destination_airport": destination,
                "price": round(price), "airline": rnd.choice(carriers),
                "flight_number": str(rnd.randint(100, 2999)),
                "departure_at": dep.isoformat(), "transfers": stops,
                "duration_to": dur_to, "link": None,
            }
            if round_trip:
                nights = rnd.randint(min_nights, max_nights)
                back_stops = stops if rnd.random() < 0.7 else rnd.choice([0, 1, 2])
                if direct:
                    back_stops = 0
                dur_back = 450 + back_stops * rnd.randint(90, 260)
                ret = dep + timedelta(days=nights, hours=rnd.choice([-3, 0, 4]))
                fare.update(return_at=ret.isoformat(), return_transfers=back_stops,
                            duration_back=dur_back, duration=dur_to + dur_back)
            else:
                fare.update(duration=dur_to)
            fares.append(fare)
        day += timedelta(days=1)
    return fares
