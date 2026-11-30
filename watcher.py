"""Watches: re-check saved searches, alert on changes that matter, and slowly build price history.

Alerts are about change, not fixed targets. Each check compares the cheapest fare per
departure day with the previous check and sends, depending on the watch's sensitivity:
  - "mega":  only MEGA deals (deal model) and new lows at least 15% under the previous low
  - "deals": new lows for the window, plus any day whose fare scores "great" or "mega"
  - "all":   the above, plus a digest of big moves (10%+ up or down) on the cheapest days
The same day/price is never alerted twice unless it drops further.

The trickle collector refreshes a few dates at a time for watched routes only, spread
through the day, so history builds without bursts of traffic.
"""
import asyncio
import logging
import time
from datetime import date, timedelta

import config
import db
import deals
import gflights
import notify
import search
import tp

log = logging.getLogger("flightwatch.watcher")
SENSITIVITIES = ("mega", "deals", "all")
_trickle_count = {"day": None, "n": 0}


def _snapshot(fares: list[dict]) -> dict:
    """Cheapest fare per departure day: {date: {price, level, fare}}."""
    snap = {}
    for f in fares:
        k = f["departure_at"][:10]
        if k not in snap or f["price"] < snap[k]["price"]:
            snap[k] = {"price": f["price"], "level": (f.get("deal") or {}).get("level"), "fare": f}
    return snap


async def check_watch(w: dict, *, force: bool = True, send: bool = True) -> dict:
    params = search.SearchParams(**{**w["params"], "sort": "price", "google_fill": True})
    result = await search.run(params, force=force)
    fares = result["fares"]
    snap = _snapshot(fares)
    best = min(fares, key=lambda f: f["price"]) if fares else None
    best_price = best["price"] if best else None
    prev_best = w["best_price"]
    prev_snap = {k: v["price"] for k, v in (w.get("snapshot") or {}).items()}
    sens = w.get("sensitivity") or "deals"
    first_check = w.get("last_checked") is None

    new_low = best is not None and (prev_best is None or best_price < prev_best)
    db.record_check(w["id"], best_price, best, new_low)
    db.set_snapshot(w["id"], {k: {"price": v["price"], "level": v["level"]} for k, v in snap.items()})

    events = []  # (priority, kind, fare, note)
    # 1) New low for the whole window.
    if new_low and prev_best is not None:
        drop = (prev_best - best_price) / prev_best
        if sens != "mega" or drop >= 0.15:
            events.append((3, "new_low", best, f"New low for this watch, down {drop:.0%} from {prev_best:,.0f}"))
    # 2) Days that score as deals.
    want = {"mega"} if sens == "mega" else {"mega", "great"}
    for day, v in sorted(snap.items(), key=lambda kv: kv[1]["price"]):
        f = v["fare"]
        lvl = v["level"]
        if lvl not in want:
            continue
        ret = (f["return_at"] or "")[:10]
        already = db.alerted_price(w["id"], day, ret)
        if already is not None and f["price"] >= already * 0.97:
            continue  # same deal, not meaningfully cheaper
        events.append((4 if lvl == "mega" else 2, "deal", f, None))
    # 3) Movement digest.
    moves = []
    if sens == "all" and prev_snap:
        cheapest_days = sorted(snap, key=lambda k: snap[k]["price"])[:10]
        for day in cheapest_days:
            old = prev_snap.get(day)
            if old and abs(snap[day]["price"] - old) / old >= 0.10:
                moves.append({"date": day, "old": old, "new": snap[day]["price"]})

    sent = []
    if send and config.DISCORD_WEBHOOK_URL and (events or moves):
        names = await tp.airlines()
        embeds, seen = [], set()
        for prio, kind, f, note in sorted(events, key=lambda e: (-e[0], e[2]["price"]))[:3]:
            key = (f["departure_at"][:10], (f["return_at"] or "")[:10])
            if key in seen:
                continue
            seen.add(key)
            title = note or f"{w['name']}: {f['deal']['pct_below']:.0%} under the usual price for this date"
            if first_check:
                title = "Found on the first check: " + title
            embeds.append(notify.fare_embed(title, f, names.get(f["airline"], ""),
                                            previous=prev_best if kind == "new_low" else None))
        if moves:
            embeds.append(notify.moves_embed(w["name"], moves, params.currency))
        try:
            await notify.send("", embeds)
            for prio, kind, f, note in events:
                db.mark_alerted(w["id"], f["departure_at"][:10], (f["return_at"] or "")[:10], f["price"],
                                (f.get("deal") or {}).get("level") or kind)
            sent = [e["title"] for e in embeds]
        except Exception as e:  # a Discord problem must never stop checks
            log.warning("Discord alert failed: %s", e)
    for prio, kind, f, note in events:
        d = f.get("deal") or {}
        db.add_event(w["id"], kind, f"{f['departure_at'][:10]} {f['price']:,.0f}"
                     + (f" ({d.get('pct_below', 0):.0%} under usual)" if d else "") + (f": {note}" if note else ""))
    for m in moves:
        db.add_event(w["id"], "move", f"{m['date']} {m['old']:,.0f} → {m['new']:,.0f}")

    return {"best": best, "previous_best": prev_best, "new_low": new_low, "alerted": sent,
            "events": len(events), "moves": len(moves), "model": result.get("model")}


async def scheduler() -> None:
    await asyncio.sleep(20)
    while True:
        for w in db.list_watches():
            try:
                res = await check_watch(w)
                log.info("Checked %s: best=%s new_low=%s events=%s", w["name"],
                         res["best"] and res["best"]["price"], res["new_low"], res["events"])
            except Exception as e:
                log.warning("Check failed for %s: %s", w["name"], e)
            await asyncio.sleep(5)
        await asyncio.sleep(config.CHECK_INTERVAL_HOURS * 3600)


async def trickle() -> None:
    """Refresh a couple of stale dates on watched routes every so often, within a daily cap."""
    await asyncio.sleep(120)
    while True:
        try:
            await _trickle_once()
        except Exception as e:
            log.warning("Trickle failed: %s", e)
        await asyncio.sleep(config.TRICKLE_MINUTES * 60)


async def _trickle_once() -> None:
    if not gflights.enabled():
        return
    today = date.today()
    if _trickle_count["day"] != today:
        _trickle_count.update(day=today, n=0)
    budget = min(config.TRICKLE_SEARCHES, config.GOOGLE_DAILY_CAP - _trickle_count["n"],
                 config.GOOGLE_DAILY_BUDGET - gflights.used_today() - 20)  # leave room for your own searches
    if budget <= 0:
        return
    # Every watched route, one entry per (origin, destination, trip).
    routes = {}
    for w in db.list_watches():
        p = search.SearchParams(**w["params"])
        start = max(p.date_from, today)
        if p.date_to < start:
            continue
        for o in p.origins:
            for d in p.destinations:
                if o != d:
                    routes.setdefault((o, d, p.round_trip), (start, p.date_to, (p.min_nights + p.max_nights) // 2))
    candidates = []
    for (o, d, rt), (start, end, nights) in routes.items():
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        for day in deals.stale_google_days(o, d, rt, days, budget, max_age_h=config.TRICKLE_MAX_AGE_HOURS):
            candidates.append((o, d, rt, day, nights))
    # Round-robin across routes so one big window doesn't starve the others.
    candidates.sort(key=lambda c: (c[3], c[0], c[1]))
    for o, d, rt, day, nights in candidates[:budget]:
        ret = day + timedelta(days=nights) if rt else None
        fares, insight, _ = await gflights.search_day(o, d, day, ret, [], None, force=True, currency="usd")
        _trickle_count["n"] += 1
        if insight:
            deals.record_google(o, d, rt, day, ret, insight)
        norm = [f for f in (search._normalise({**r, "_pair": (o, d)}) for r in fares) if f]
        deals.record_fares(norm, rt)
        log.info("Trickle: %s-%s %s typical=%s fares=%d", o, d, day, insight and insight.get("typical"), len(norm))
