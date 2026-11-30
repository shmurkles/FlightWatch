"""Google Flights as a second source, used to fill days Travelpayouts has no price for.

Uses the open-source `fast-flights` library, which reads the Google Flights results
page. Google's terms don't allow automated access, so this stays deliberately small:
a capped number of searches per run, one at a time, with a pause between them.
Each search returns Google's handful of "best" options for one date.
"""
import asyncio
import json
import logging
import time
from datetime import date, timedelta

import config
import db
import health

log = logging.getLogger("flightwatch.google")

try:
    from fast_flights import FlightQuery, Passengers, create_query, fetch_flights_html
    from fast_flights.exceptions import FlightsNotFound
    from fast_flights.parser import parse_js
    from selectolax.lexbor import LexborHTMLParser
    AVAILABLE = True
except Exception as e:  # missing package, or a platform problem loading it
    AVAILABLE = False
    log.warning("Google Flights source unavailable: %s", e)

class GoogleBlocked(Exception):
    pass


class BudgetExceeded(Exception):
    pass


def used_today() -> int:
    """Google searches made today, across searches, watch checks and the trickle."""
    return db.cache_get("google_used?" + date.today().isoformat(), 2 * 86400) or 0


_lock = asyncio.Lock()      # one Google search at a time, across searches and watches
_last_call = 0.0


def enabled() -> bool:
    return AVAILABLE and config.GOOGLE_FILL and not config.DEMO


def _search_sync(origin, destination, dep: date, ret: date | None, airlines, max_stops, currency):
    legs = [FlightQuery(date=dep.isoformat(), from_airport=origin, to_airport=destination,
                        airlines=airlines or None)]
    if ret:
        legs.append(FlightQuery(date=ret.isoformat(), from_airport=destination,
                                to_airport=origin, airlines=airlines or None))
    q = create_query(flights=legs, trip="round-trip" if ret else "one-way",
                     passengers=Passengers(adults=1), currency=currency.upper(),
                     language="en", max_stops=max_stops)
    html = fetch_flights_html(q)
    low = html[:20000].lower()
    if any(m in low for m in ("unusual traffic", "/sorry/", "captcha", "consent.google", "before you continue")):
        raise GoogleBlocked("Google showed a block or consent page instead of results")
    script = LexborHTMLParser(html).css_first(r"script.ds\:1")
    if script is None:
        raise GoogleBlocked("Google returned a page without flight data (likely a block or rate limit)")
    js = script.text()
    insight = _insight(js)
    try:
        results = parse_js(js)
    except FlightsNotFound:
        return {"fares": [], "insight": insight}
    except (TypeError, IndexError, KeyError) as e:
        # Google sometimes returns rows the parser can't read (e.g. separate-ticket combos).
        log.warning("Couldn't parse Google results for %s-%s %s: %s", origin, destination, dep, e)
        return {"fares": [], "insight": insight}
    meta = getattr(results, "metadata", None)
    names = {a.name.lower(): a.code for a in meta.airlines} if meta else {}
    url = q.url()
    out = []
    for r in results:
        try:
            row = _row(r, origin, destination, ret, names, url)
        except (TypeError, IndexError, KeyError, ValueError, AttributeError):
            continue   # skip one unreadable itinerary instead of failing the whole day
        if row:
            out.append(row)
    return {"fares": out, "insight": insight}


def _row(r, origin, destination, ret, names, url):
        segs = r.flights
        if not segs or not r.price:
            return None
        first, last = segs[0], segs[-1]
        y, m, d = first.departure.date
        hh, mm = first.departure.time
        # Total time = flying time + layovers (consecutive segments share a time zone at the connection).
        total = sum(s.duration or 0 for s in segs)
        for a, b in zip(segs, segs[1:]):
            arr = date(*a.arrival.date)
            dep_next = date(*b.departure.date)
            gap = (dep_next - arr).days * 1440 + (b.departure.time[0] * 60 + b.departure.time[1]) \
                - (a.arrival.time[0] * 60 + a.arrival.time[1])
            total += max(gap, 0)
        code = r.type if r.type and r.type != "multi" else names.get((r.airlines or [""])[0].lower(), "")
        return {
            "source": "google",
            "origin": origin, "destination": destination,
            "origin_airport": first.from_airport.code, "destination_airport": last.to_airport.code,
            "price": r.price,
            "airline": code,
            "airline_names": r.airlines,
            "flight_number": "",
            "departure_at": f"{y:04d}-{m:02d}-{d:02d}T{hh:02d}:{mm:02d}:00",
            "return_at": ret.isoformat() if ret else None,
            "transfers": len(segs) - 1,
            "return_transfers": None,   # Google's results page only details the outbound leg
            "duration_to": total,
            "duration": total if not ret else None,
            "link": None,
            "google_url": url,
        }



def _insight(js: str) -> dict | None:
    """Google's price insight for the searched date: typical range and 61-day history.

    Layout (observed, undocumented): payload[5] = [rating, [_, current], [_, typical],
    [_, typical - current], [_, range_low], [_, range_high], ..., [[[ms_timestamp, price], ...]]]
    """
    try:
        payload = json.loads(js.split("data:", 1)[1].rsplit(",", 1)[0])
        pi = payload[5]
        if not pi:
            return None
        val = lambda x: x[1] if isinstance(x, list) and len(x) > 1 else None
        history = pi[10][0] if len(pi) > 10 and pi[10] else []
        out = {"rating": pi[0], "current": val(pi[1]), "typical": val(pi[2]),
               "lo": val(pi[4]), "hi": val(pi[5]),
               "history": [[t, p] for t, p in history if isinstance(p, (int, float))]}
        return out if out["lo"] and out["hi"] else None
    except Exception:
        return None


async def search_day(origin, destination, dep: date, ret: date | None, airlines, max_stops, force, currency=None):
    """Returns (fares, insight, was_cached). Prices and insight are in `currency`."""
    currency = (currency or config.CURRENCY).lower()
    key = "google3?" + json.dumps([currency, origin, destination, dep.isoformat(),
                                   ret.isoformat() if ret else None, sorted(airlines or []), max_stops])
    if not force:
        cached = db.cache_get(key, config.CACHE_MINUTES * 60)
        if cached is not None:
            return cached["fares"], cached.get("insight"), True
    used = used_today()
    if used >= config.GOOGLE_DAILY_BUDGET:
        raise BudgetExceeded(f"Daily Google budget used up ({used}/{config.GOOGLE_DAILY_BUDGET}); resets at midnight")
    db.cache_put("google_used?" + date.today().isoformat(), used + 1)
    global _last_call
    async with _lock:
        wait = config.GOOGLE_DELAY_SECONDS - (time.monotonic() - _last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            res = await asyncio.to_thread(_search_sync, origin, destination, dep, ret, airlines, max_stops, currency)
        except GoogleBlocked as e:
            health.fail("google_block", str(e))
            raise
        except Exception as e:
            text = f"{type(e).__name__}: {e}"
            health.fail("google_block" if "429" in text else "google_broken", text)
            raise
        finally:
            _last_call = time.monotonic()
    health.ok("google_block")
    health.ok("google_broken")
    if res["fares"]:  # typical prices only come with a normal results page
        if res["insight"]:
            health.ok("google_typical")
        else:
            health.fail("google_typical", f"No typical-price data for {origin}-{destination} {dep}")
    db.cache_put(key, res)
    return res["fares"], res["insight"], False


def pick_days(window_start: date, window_end: date, have: set[str], budget: int) -> list[date]:
    """Days with no price yet, spread evenly across the window, at most `budget` of them."""
    missing = []
    d = window_start
    while d <= window_end:
        if d.isoformat() not in have:
            missing.append(d)
        d += timedelta(days=1)
    if len(missing) <= budget:
        return missing
    step = len(missing) / budget
    return [missing[int(i * step)] for i in range(budget)]
