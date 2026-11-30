"""Data-source health: notices when a source keeps failing and tells you on Discord.

Deliberately quiet: a problem must fail many times in a row AND keep failing for hours
(min_hours) before you hear about it, you get one message when it starts and one when it
clears, and after clearing the same problem stays silent for COOLDOWN_HOURS.

Problems tracked:
  google_block    Google answered with a block / "unusual traffic" / consent page, or HTTP 429
  google_broken   the scraping library or our parsing threw an error (Google changed its page?)
  google_typical  Google results came back but without the typical-price data the deal model uses
  travelpayouts   the Aviasales Data API keeps failing (token rejected, rate limit, outage)
One alert when a problem starts, one when it clears. State is kept in the database so a
restart doesn't re-alert.
"""
import asyncio
import logging
import time

import config
import db

log = logging.getLogger("flightwatch.health")

PROBLEMS = {
    "google_block": {
        "threshold": 6,
        "min_hours": 3,
        "title": "Google is blocking Flight Watch",
        "impact": "Google Flights gap-filling and typical prices are paused. Searches and watches still "
                  "work from Aviasales data, with fewer days covered.",
        "fix": "Usually clears by itself within a few hours. If it keeps happening, raise "
               "GOOGLE_DELAY_SECONDS or lower GOOGLE_DAILY_CAP / GOOGLE_MAX_SEARCHES in .env.",
    },
    "google_broken": {
        "threshold": 6,
        "min_hours": 3,
        "title": "Google Flights reader is broken",
        "impact": "Google results can't be read, probably because Google changed its page. Watches keep "
                  "running on Aviasales data.",
        "fix": "On the Pi: `~/flight-watch/.venv/bin/pip install -U fast-flights`, then "
               "`sudo systemctl restart flightwatch`. If that doesn't fix it, the library needs an update.",
    },
    "google_typical": {
        "threshold": 20,
        "min_hours": 12,
        "title": "Google's typical-price data disappeared",
        "impact": "Google results still work, but its typical price per date is missing, so deal scores "
                  "lean on the price model and your window's median instead.",
        "fix": "Google probably changed this undocumented part of its page. Scores still work; "
               "the parser in gflights.py (_insight) needs updating to get them back.",
    },
    "travelpayouts": {
        "threshold": 6,
        "min_hours": 3,
        "title": "Travelpayouts (Aviasales) API is failing",
        "impact": "Cached Aviasales prices are unavailable. Google gap-filling still runs where enabled.",
        "fix": "Check TRAVELPAYOUTS_TOKEN in .env and the Travelpayouts status. A rate limit clears by itself.",
    },
}

COOLDOWN_HOURS = 12
_state: dict = {}   # kind -> {"fails": int, "alerted": bool, "last_error": str, "since": float}
_loaded = False


def _load():
    global _loaded
    if _loaded:
        return
    _loaded = True
    saved = db.cache_get("health_state", 10 * 365 * 86400)
    if saved:
        _state.update(saved)


def _save():
    db.cache_put("health_state", _state)


def snapshot() -> dict:
    _load()
    return {k: {"failing": v.get("fails", 0) >= PROBLEMS[k]["threshold"], **v} for k, v in _state.items()}


def ok(kind: str) -> None:
    _load()
    s = _state.get(kind)
    if not s or (not s.get("fails") and not s.get("alerted")):
        return
    was_alerted = s.get("alerted")
    _state[kind] = {"fails": 0, "alerted": False,
                    "recovered_at": time.time() if was_alerted else s.get("recovered_at", 0)}
    _save()
    if was_alerted:
        _notify(kind, recovered=True, detail="", since=s.get("since"))


def fail(kind: str, detail: str) -> None:
    _load()
    s = _state.setdefault(kind, {"fails": 0, "alerted": False})
    s["fails"] = s.get("fails", 0) + 1
    s["last_error"] = detail[:300]
    s.setdefault("since", time.time())
    if s["fails"] == 1:
        s["since"] = time.time()
    log.warning("Health: %s failure #%d: %s", kind, s["fails"], detail[:200])
    p = PROBLEMS[kind]
    long_enough = time.time() - s["since"] >= p["min_hours"] * 3600
    cooled = time.time() - s.get("recovered_at", 0) >= COOLDOWN_HOURS * 3600
    if s["fails"] >= p["threshold"] and long_enough and cooled and not s.get("alerted"):
        s["alerted"] = True
        _notify(kind, recovered=False, detail=detail, since=s["since"])
    _save()


def _notify(kind: str, *, recovered: bool, detail: str, since) -> None:
    if not config.DISCORD_WEBHOOK_URL:
        return
    import notify  # local import: notify imports nothing from here, keeps startup light
    embed = notify.health_embed(kind, PROBLEMS[kind], recovered=recovered, detail=detail, since=since)
    try:
        asyncio.get_running_loop().create_task(_send(embed))
    except RuntimeError:  # no loop (called from a thread or a script)
        asyncio.run(_send(embed))


async def _send(embed):
    import notify
    try:
        await notify.send("", [embed])
    except Exception as e:
        log.warning("Health alert to Discord failed: %s", e)
