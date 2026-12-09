"""Watches: re-check saved searches, alert on changes that matter, and slowly build price history.

Alerts are about change, not fixed targets. Each check compares the cheapest fare per
departure day with the previous check and sends, depending on the watch's sensitivity:
  - "mega":  only MEGA deals (deal model) and new lows at least 15% under the previous low
  - "deals": new lows for the window, plus any day whose fare scores "great" or "mega"
  - "all":   the above, plus a digest of big moves (10%+ up or down) on the cheapest days
The same day/price is never alerted twice unless it drops further. On top of that, each watch
sends at most one Discord message a day (ALERT_MIN_HOURS), and only when its cheapest alert-worthy
fare is lower than the last alert (ALERT_MIN_DROP). Each check prices different dates, so without
this the same ~price kept turning up on "new" dates and alerting every check.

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
RETRY_AFTER_ERROR_S = 30 * 60
running: dict[int, float] = {}          # watch id -> when its current check started
heartbeat = {"scheduler": None, "trickle": None, "trickle_ok": None, "trickle_note": None}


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
    db.set_snapshot(w["id"], _merge_snapshot(w.get("snapshot") or {}, snap))

    events = []  # (priority, kind, fare, note)
    # 1) New low for the whole window.
    if new_low and prev_best is not None:
        drop = (prev_best - best_price) / prev_best
        if drop >= 0.02 and (sens != "mega" or drop >= 0.15):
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

    held = _alert_gate(w, events)
    sent = []
    if send and config.DISCORD_WEBHOOK_URL and (events or moves) and not held:
        names = await tp.airlines()
        embeds = []
        if events:   # one card: the cheapest fare worth alerting about
            prio, kind, f, note = min(events, key=lambda e: (e[2]["price"], -e[0]))
            others = len({e[2]["departure_at"][:10] for e in events} - {f["departure_at"][:10]})
            title = note or f"{w['name']}: {f['deal']['pct_below']:.0%} under the usual price for this date"
            if first_check:
                title = "Found on the first check: " + title
            if others:
                title += f" (+{others} more cheap date{'s' if others > 1 else ''})"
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
            db.set_last_alert(w["id"], min((e[2]["price"] for e in events), default=best_price or 0))
        except Exception as e:  # a Discord problem must never stop checks
            log.warning("Discord alert failed: %s", e)
    for prio, kind, f, note in events:
        d = f.get("deal") or {}
        db.add_event(w["id"], kind, f"{f['departure_at'][:10]} {f['price']:,.0f}"
                     + (f" ({d.get('pct_below', 0):.0%} under usual)" if d else "") + (f": {note}" if note else ""))
    for m in moves:
        db.add_event(w["id"], "move", f"{m['date']} {m['old']:,.0f} → {m['new']:,.0f}")

    start = max(params.date_from, date.today())
    days_total = max((params.date_to - start).days + 1, 0)
    g = result["meta"].get("google") or {}
    if sent:
        note = "Sent a Discord alert"
    elif held and (events or moves):
        note = held
    elif events or moves:
        note = "Something changed, but Discord isn't set up" if not config.DISCORD_WEBHOOK_URL else "Discord send failed"
    elif not fares:
        note = "No prices found yet, so nothing to compare"
    elif prev_best is None and first_check:
        note = "First check: this is the baseline future checks compare against"
    else:
        note = "No alert: nothing beat the previous low or counted as a deal"
    return {"best": best, "previous_best": prev_best, "new_low": new_low, "alerted": sent,
            "events": len(events), "moves": len(moves), "model": result.get("model"),
            "summary": {
                "fares": len(fares), "cheapest": best_price, "currency": params.currency,
                "days_priced": len(snap), "days_total": days_total,
                "routes": len(result.get("coverage") or []),
                "empty_routes": [f"{c['origin']}-{c['destination']}" for c in result.get("coverage") or [] if not c["fares"]],
                "google_searched": g.get("searched", 0), "google_cached": g.get("from_cache", 0),
                "google_error": g.get("error"),
                "alerts_sent": len(sent), "note": note,
                "best": _compact(best),
            }}


def _alert_gate(w: dict, events: list) -> str | None:
    """Why this check's alert is held back, or None to send it."""
    last_at, last_price = w.get("last_alert_at"), w.get("last_alert_price")
    if not last_at:
        return None
    hours = (time.time() - last_at) / 3600
    if hours < config.ALERT_MIN_HOURS:
        return f"Alert held: the last one went out {hours:.0f} h ago (max one a day)"
    if events and last_price and hours < config.ALERT_RESET_DAYS * 24:
        cheapest = min(e[2]["price"] for e in events)
        if cheapest > last_price * (1 - config.ALERT_MIN_DROP):
            return f"Alert held: cheapest deal ({cheapest:,.0f}) isn't lower than the last alert ({last_price:,.0f})"
    return None


def _merge_snapshot(old: dict, snap: dict) -> dict:
    """Cheapest fare per departure day, kept across checks: each check only prices some days,
    so days it didn't reach keep their last known price (with when it was seen). Past days drop off."""
    today = date.today().isoformat()
    now = time.time()
    out = {k: v for k, v in old.items() if k >= today}
    for k, v in snap.items():
        f = v["fare"]
        out[k] = {"price": v["price"], "level": v["level"], "seen": now,
                  "return_at": (f.get("return_at") or "")[:10] or None, "airline": f.get("airline"),
                  "stops": f.get("stops_out"), "route": f"{f['origin']}-{f['destination']}"}
    return out


def _compact(f: dict | None) -> dict | None:
    """The cheapest fare from this check, small enough to keep in the run log."""
    if not f:
        return None
    d = f.get("deal") or {}
    return {"price": f["price"], "departure_at": f["departure_at"], "return_at": f.get("return_at"),
            "nights": f.get("nights"), "airline": f.get("airline"), "airline_names": f.get("airline_names"),
            "stops": f.get("stops_out"), "route": f"{f['origin']}-{f['destination']}", "google_url": f.get("google_url"),
            "pct_below": d.get("pct_below"), "expected": d.get("expected"), "level": d.get("level")}


async def run_check(w: dict, trigger: str) -> dict | None:
    """Check a watch and log the run (start, finish, outcome) so the UI can show it really happened."""
    if w["id"] in running:
        return None
    running[w["id"]] = time.time()
    run_id = db.start_run(w["id"], trigger)
    try:
        res = await check_watch(w)
        db.finish_run(run_id, "ok", res["summary"])
        log.info("Checked %s (%s): %s", w["name"], trigger, res["summary"]["note"])
        return res
    except asyncio.CancelledError:
        db.finish_run(run_id, "interrupted", error="The server restarted during this check")
        raise
    except Exception as e:
        log.exception("Check failed for %s", w["name"])
        db.finish_run(run_id, "error", error=f"{type(e).__name__}: {e}"[:300])
        return None
    finally:
        running.pop(w["id"], None)


def next_check_at(w: dict) -> float:
    """When the scheduler will next check this watch (epoch seconds)."""
    last = db.runs(w["id"], 1)
    if not last:
        return time.time()
    r = last[0]
    if r["status"] == "running":
        return time.time()
    if r["status"] in ("error", "interrupted"):
        return r["started_at"] + RETRY_AFTER_ERROR_S
    return r["started_at"] + config.CHECK_INTERVAL_HOURS * 3600


async def scheduler() -> None:
    """Every minute, check any watch that is due. Due times come from the run log, so a restart
    or a new watch never has to wait for a fixed 6-hour cycle."""
    await asyncio.sleep(20)
    while True:
        heartbeat["scheduler"] = time.time()
        for w in db.list_watches():
            if w["id"] not in running and next_check_at(w) <= time.time():
                await run_check(w, "schedule")
                await asyncio.sleep(5)
        await asyncio.sleep(60)


async def trickle() -> None:
    """Refresh a couple of stale dates on watched routes every so often, within a daily cap."""
    await asyncio.sleep(120)
    while True:
        heartbeat["trickle"] = time.time()
        try:
            heartbeat["trickle_note"] = await _trickle_once()
            heartbeat["trickle_ok"] = time.time()
        except Exception as e:
            log.warning("Trickle failed: %s", e)
            heartbeat["trickle_note"] = f"failed: {e}"[:200]
        await asyncio.sleep(config.TRICKLE_MINUTES * 60)


async def _trickle_once() -> str:
    if not gflights.enabled():
        return "Google source is off"
    today = date.today()
    if _trickle_count["day"] != today:
        _trickle_count.update(day=today, n=0)
    budget = min(config.TRICKLE_SEARCHES, config.GOOGLE_DAILY_CAP - _trickle_count["n"],
                 config.GOOGLE_DAILY_BUDGET - gflights.used_today() - 20)  # leave room for your own searches
    if budget <= 0:
        return "paused: daily Google budget reached"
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
    if not candidates:
        return "nothing stale to refresh"
    done, failed = [], 0
    for o, d, rt, day, nights in candidates[:budget]:
        ret = day + timedelta(days=nights) if rt else None
        try:   # one bad date must not stop the rest
            fares, insight, _ = await gflights.search_day(o, d, day, ret, [], None, force=True, currency="usd")
        except gflights.BudgetExceeded:
            break
        except Exception as e:
            failed += 1
            log.warning("Trickle: %s-%s %s failed: %s", o, d, day, e)
            continue
        _trickle_count["n"] += 1
        if insight:
            deals.record_google(o, d, rt, day, ret, insight)
        norm = [f for f in (search._normalise({**r, "_pair": (o, d)}) for r in fares) if f]
        deals.record_fares(norm, rt)
        done.append(f"{o}-{d} {day:%b %d}")
        log.info("Trickle: %s-%s %s typical=%s fares=%d", o, d, day, insight and insight.get("typical"), len(norm))
    return ("refreshed " + ", ".join(done) if done else "no dates refreshed") + (f" ({failed} failed)" if failed else "")
