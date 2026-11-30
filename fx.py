"""Exchange rates (USD base), refreshed daily from the free Frankfurter API (ECB reference rates).

Fares are fetched from Travelpayouts and Google directly in the currency you pick, so search
prices need no conversion. Rates are only used to keep price history in one currency (USD) for
the deal model, and to show its "normal" price in your currency.
"""
import logging
import time

import httpx

import db

log = logging.getLogger("flightwatch.fx")
SUPPORTED = ("usd", "cad")
_FALLBACK = {"usd": 1.0, "cad": 1.37}   # used only if the rate service has never answered
_mem: dict = {}


def rate(cur: str) -> float:
    """Units of `cur` per 1 USD."""
    cur = cur.lower()
    if cur == "usd":
        return 1.0
    hit = _mem.get(cur)
    if hit and time.time() - hit[1] < 86400:
        return hit[0]
    cached = db.cache_get("fx?" + cur, 86400)
    if cached:
        _mem[cur] = (cached, time.time())
        return cached
    try:
        r = httpx.get("https://api.frankfurter.app/latest", params={"from": "USD", "to": cur.upper()},
                      timeout=10, follow_redirects=True)
        r.raise_for_status()
        value = float(r.json()["rates"][cur.upper()])
        db.cache_put("fx?" + cur, value)
        _mem[cur] = (value, time.time())
        return value
    except Exception as e:
        stale = db.cache_get("fx?" + cur, 365 * 86400)
        log.warning("Exchange rate fetch failed (%s); using %s", e, "last known" if stale else "fallback")
        value = stale or _FALLBACK.get(cur, 1.0)
        _mem[cur] = (value, time.time() - 86400 + 3600)  # retry in an hour, not on every call
        return value


def to_usd(amount: float, cur: str) -> float:
    return amount / rate(cur)


def from_usd(amount: float, cur: str) -> float:
    return amount * rate(cur)
