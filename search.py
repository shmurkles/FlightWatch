"""Turns a search form into API calls, then merges, filters and sorts the fares."""
import asyncio
import re
from datetime import date, datetime, timedelta
from urllib.parse import quote

import httpx
from pydantic import BaseModel, Field, field_validator

import config
import deals
import fx
import gflights
import tp


class SearchParams(BaseModel):
    origins: list[str] = Field(min_length=1, max_length=5)
    destinations: list[str] = Field(min_length=1, max_length=5)
    trip_type: str = "roundtrip"            # "roundtrip" | "oneway"
    date_from: date                          # earliest departure
    date_to: date                            # latest departure
    min_nights: int = Field(3, ge=0, le=60)  # round trip only
    max_nights: int = Field(10, ge=0, le=60)
    max_stops: int | None = None             # None = any, 0 = nonstop, 1, 2
    airlines: list[str] = []                 # IATA codes to keep; empty = all
    sort: str = "price"                      # price | stops | duration | departure
    google_fill: bool = False                # also ask Google Flights about empty days (slow)
    currency: str = Field(default_factory=lambda: config.CURRENCY, pattern="^(usd|cad)$")

    @field_validator("origins", "destinations", "airlines")
    @classmethod
    def _upper(cls, v):
        return [x.strip().upper() for x in v if x.strip()]

    @property
    def round_trip(self) -> bool:
        return self.trip_type == "roundtrip"


def _months(start: date, end: date) -> list[str]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _parse_dt(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def google_flights_url(f: dict) -> str:
    q = f"Flights from {f['origin']} to {f['destination']} on {f['departure_at'][:10]}"
    if f.get("return_at"):
        q += f" through {f['return_at'][:10]}"
    else:
        q += " one way"
    return "https://www.google.com/travel/flights?q=" + quote(q)


def with_currency(url: str | None, cur: str) -> str | None:
    """Make a Google Flights link open in the same currency as the app (curr=CAD / curr=USD)."""
    if not url or "google.com/travel/flights" not in url:
        return url
    url = re.sub(r"([?&])curr=[A-Za-z]{3}&?", r"\1", url).rstrip("&?")
    return url + ("&" if "?" in url else "?") + "curr=" + cur.upper()


def _normalise(raw: dict) -> dict | None:
    dep = _parse_dt(raw.get("departure_at"))
    if not dep or raw.get("price") is None:
        return None
    ret = _parse_dt(raw.get("return_at"))
    stops_out = int(raw.get("transfers") or 0)
    # None = unknown (Google only details the outbound leg of a round trip).
    stops_back = (None if raw.get("return_transfers") is None and raw.get("source") == "google"
                  else int(raw.get("return_transfers") or 0)) if ret else 0
    f = {
        "source": raw.get("source", "travelpayouts"),
        "pair": tuple(raw.get("_pair") or (raw.get("origin"), raw.get("destination"))),
        "airline_names": raw.get("airline_names"),
        "origin": raw.get("origin_airport") or raw.get("origin"),
        "destination": raw.get("destination_airport") or raw.get("destination"),
        "price": float(raw["price"]),
        "airline": (raw.get("airline") or "").upper(),
        "flight_number": str(raw.get("flight_number") or ""),
        "departure_at": raw["departure_at"],
        "return_at": raw.get("return_at") if ret else None,
        "nights": (ret.date() - dep.date()).days if ret else None,
        "stops_out": stops_out,
        "stops_back": stops_back,
        "max_stops": max(stops_out, stops_back or 0),
        "total_stops": stops_out + (stops_back if stops_back is not None else stops_out),
        "duration": raw.get("duration") or None,
        "duration_to": raw.get("duration_to") or (raw.get("duration") if not ret else None),
        "duration_back": raw.get("duration_back"),
        "aviasales_url": ("https://www.aviasales.com" + raw["link"]) if raw.get("link") else None,
    }
    f["google_url"] = raw.get("google_url") or google_flights_url(f)
    return f


SORTS = {
    "price": lambda f: (f["price"], f["total_stops"]),
    "stops": lambda f: (f["total_stops"], f["price"]),
    "duration": lambda f: (f["duration"] or 10**6, f["price"]),
    "departure": lambda f: (f["departure_at"], f["price"]),
    # Grouped view: each destination you asked for, then by departure date.
    "destination": lambda f: (f["pair"][1], f["departure_at"][:10], f["price"]),
}


def filter_and_sort(fares: list[dict], p: SearchParams) -> list[dict]:
    keep = set(p.airlines)
    out = []
    for f in fares:
        d = f["departure_at"][:10]
        if not (p.date_from.isoformat() <= d <= p.date_to.isoformat()):
            continue
        if p.round_trip:
            if f["nights"] is None or not (p.min_nights <= f["nights"] <= p.max_nights):
                continue
        elif f["return_at"]:
            continue
        if p.max_stops is not None and f["max_stops"] > p.max_stops:
            continue
        if keep and f["airline"] not in keep:
            continue
        out.append(f)
    out.sort(key=SORTS.get(p.sort, SORTS["price"]))
    return out


def calendar(fares: list[dict]) -> list[dict]:
    """Cheapest fare per departure day."""
    best: dict[str, dict] = {}
    for f in fares:
        d = f["departure_at"][:10]
        if d not in best or f["price"] < best[d]["price"]:
            best[d] = f
    return [{"date": d, "price": best[d]["price"], "nights": best[d]["nights"],
             "level": (best[d].get("deal") or {}).get("level")} for d in sorted(best)]


async def run(p: SearchParams, force: bool = False) -> dict:
    if p.date_to < p.date_from:
        raise ValueError("Latest departure is before earliest departure.")
    if (p.date_to - p.date_from).days > 365:
        raise ValueError("Keep the departure window to a year or less.")
    if p.round_trip and p.min_nights > p.max_nights:
        raise ValueError("Minimum nights is more than maximum nights.")
    # Saved watches outlive their window's start: never search dates already past.
    today = date.today()
    if p.date_from < today:
        p = p.model_copy(update={"date_from": min(today, p.date_to)})

    months = _months(p.date_from, p.date_to)
    direct = p.max_stops == 0
    raw: list[dict] = []
    calls = cached = 0

    if config.DEMO:
        for o in p.origins:
            for d in p.destinations:
                for m in months:
                    raw += tp.demo_route_month(o, d, m, round_trip=p.round_trip,
                                               min_nights=p.min_nights, max_nights=p.max_nights,
                                               direct=direct)
    else:
        async with httpx.AsyncClient() as client:
            jobs, pairs = [], []
            for o in p.origins:
                for d in p.destinations:
                    if o == d:
                        continue
                    for m in months:
                        first = date.fromisoformat(m + "-01")
                        last_return = (first + timedelta(days=31 + p.max_nights))
                        return_months = _months(first, last_return) if p.round_trip else []
                        pairs.append((o, d))
                        jobs.append(tp.fetch_route_month(
                            client, o, d, m, round_trip=p.round_trip, return_months=return_months,
                            direct=direct, min_nights=p.min_nights, max_nights=p.max_nights,
                            force=force, currency=p.currency))
            for (o, d), (fares, n, c) in zip(pairs, await asyncio.gather(*jobs)):
                for r in fares:
                    r["_pair"] = (o, d)
                raw += fares
                calls += n
                cached += c

    merged = _merge(raw)

    google = {"searched": 0, "from_cache": 0, "fares": 0, "typicals": 0}
    if p.google_fill and gflights.enabled():
        # Budget per route: first the days Travelpayouts left empty, then days whose
        # Google "typical price" is missing or stale (that's what the deal model learns from).
        nights = (p.min_nights + p.max_nights) // 2
        unfiltered = not p.airlines and p.max_stops is None
        for o in p.origins:
            for d in p.destinations:
                if o == d:
                    continue
                have = {f["departure_at"][:10] for f in filter_and_sort(merged, p) if f["pair"] == (o, d)}
                days = gflights.pick_days(p.date_from, p.date_to, have, config.GOOGLE_MAX_SEARCHES)
                if unfiltered:
                    rest = [p.date_from + timedelta(days=i) for i in range((p.date_to - p.date_from).days + 1)]
                    rest = [x for x in rest if x not in days]
                    days += deals.stale_google_days(o, d, p.round_trip, rest,
                                                    config.GOOGLE_MAX_SEARCHES - len(days))
                for dep in sorted(days):
                    ret = dep + timedelta(days=nights) if p.round_trip else None
                    try:
                        found, insight, was_cached = await gflights.search_day(
                            o, d, dep, ret, p.airlines, p.max_stops, force, currency=p.currency)
                    except Exception as e:
                        google["error"] = f"{type(e).__name__}: {e}"[:200]
                        break
                    google["searched" if not was_cached else "from_cache"] += 1
                    if insight and unfiltered and not was_cached:
                        deals.record_google(o, d, p.round_trip, dep, ret, insight, p.currency)
                        google["typicals"] += 1
                    for r in found:
                        r["_pair"] = (o, d)
                    raw += found
                    google["fares"] += len(found)
        merged = _merge(raw)

    if not config.DEMO:
        try:
            deals.record_fares(filter_and_sort(merged, p.model_copy(update={"airlines": [], "max_stops": None})),
                               p.round_trip, p.currency)
        except Exception as e:  # history is a bonus; never fail a search over it
            google["history_error"] = str(e)[:200]

    fares = filter_and_sort(merged, p)
    for f in merged:
        f["currency"] = p.currency
        f["google_url"] = with_currency(f["google_url"], p.currency)
    model = deals.score(fares, p.round_trip, p.currency) if fares else {}

    # How much data each route actually has for your dates and trip length (ignoring
    # airline/stops filters), so "no results" can say which routes are empty.
    base = filter_and_sort(merged, p.model_copy(update={"airlines": [], "max_stops": None}))
    coverage = []
    for o in p.origins:
        for d in p.destinations:
            if o == d:
                continue
            mine = [f for f in base if tuple(f["pair"]) == (o, d)]
            coverage.append({"origin": o, "destination": d, "fares": len(mine),
                             "days": len({f["departure_at"][:10] for f in mine}),
                             "cheapest": min((f["price"] for f in mine), default=None)})

    # Your airline/stops filters removed everything: show what those filters hid.
    # (Dates and trip length are never loosened: those are what you asked for.)
    relaxed = None
    if not fares and base and (p.airlines or p.max_stops is not None):
        loosened = (["airline"] if p.airlines else []) + (["stops"] if p.max_stops is not None else [])
        alt = sorted(base, key=SORTS["price"])
        deals.score(alt, p.round_trip, p.currency)
        relaxed = {"loosened": loosened, "fares": alt[:20], "total": len(alt)}

    return {
        "fares": fares[:500],
        "total": len(fares),
        "calendar": calendar(fares),
        "relaxed": relaxed,
        "coverage": coverage,
        "model": model,
        "airlines_found": sorted({f["airline"] for f in merged if f["airline"]}),
        "meta": {
            "demo": config.DEMO,
            "currency": p.currency,
            "cad_per_usd": fx.rate("cad"),   # only for the small "≈ other currency" hint
            "api_calls": calls,
            "from_cache": cached,
            "unfiltered": len(merged),
            "google": google,
            "google_available": gflights.enabled(),
        },
    }


def _merge(raw: list[dict]) -> list[dict]:
    seen, merged = set(), []
    for r in raw:
        f = _normalise(r)
        if not f:
            continue
        key = (f["origin"], f["destination"], f["departure_at"][:16], (f["return_at"] or "")[:10],
               f["airline"], f["flight_number"], f["price"], f["source"])
        if key not in seen:
            seen.add(key)
            merged.append(f)
    return merged
