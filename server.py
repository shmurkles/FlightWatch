"""Flight Watch: a small web app for finding the cheapest travel window.

Run:  uvicorn server:app --host 0.0.0.0 --port 8000
"""
import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import config
import db
import deals
import fx
import gflights
import notify
import search
import tp
import watcher

log = logging.getLogger("flightwatch")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


# ---- watch checking (see watcher.py) ----------------------------------------

check_watch = watcher.check_watch


@asynccontextmanager
async def lifespan(_app):
    db.init()
    deals.init()
    tasks = [asyncio.create_task(watcher.scheduler()), asyncio.create_task(watcher.trickle())]
    log.info("Flight Watch started (%s mode)", "DEMO" if config.DEMO else "live")
    yield
    for t in tasks:
        t.cancel()


STARTED_AT = time.time()
app = FastAPI(title="Flight Watch", lifespan=lifespan)


# ---- API --------------------------------------------------------------------

@app.get("/api/status")
async def status():
    return {
        "demo": config.DEMO,
        "currency": config.CURRENCY,
        "discord": bool(config.DISCORD_WEBHOOK_URL),
        "check_interval_hours": config.CHECK_INTERVAL_HOURS,
        "google": gflights.enabled(),
        "google_max_searches": config.GOOGLE_MAX_SEARCHES,
        "google_used_today": gflights.used_today(),
        "google_daily_budget": config.GOOGLE_DAILY_BUDGET,
        "google_delay_seconds": config.GOOGLE_DELAY_SECONDS,
        "started_at": STARTED_AT,
        "heartbeat": watcher.heartbeat,
        "checking": len(watcher.running),   # the checker is busy (not dead) while a long check runs
        "trickle_minutes": config.TRICKLE_MINUTES,
        "cad_per_usd": _cad_per_usd(),
    }


def _cad_per_usd():
    try:
        return fx.rate("cad")
    except Exception:
        return None


@app.get("/api/places")
async def places(term: str):
    if len(term.strip()) < 2:
        return []
    try:
        return await tp.places(term.strip())
    except Exception as e:
        raise HTTPException(502, f"Airport lookup failed: {e}")


@app.get("/api/airlines")
async def airlines():
    return await tp.airlines()


@app.post("/api/search")
async def do_search(p: search.SearchParams):
    try:
        return await search.run(p)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except tp.ApiError as e:
        raise HTTPException(502, str(e))


class WatchIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    params: search.SearchParams
    target_price: float | None = None
    sensitivity: str = Field("deals", pattern="^(mega|deals|all)$")


@app.get("/api/watches")
async def watches():
    out = []
    for w in db.list_watches():
        w["events"] = db.events(w["id"], 5)
        w["runs"] = db.runs(w["id"], 6)
        w["running_since"] = watcher.running.get(w["id"])
        w["next_check"] = watcher.next_check_at(w)
        w["snapshot_days"] = len(w.get("snapshot") or {})
        w.pop("snapshot", None)
        out.append(w)
    return out


class SensitivityIn(BaseModel):
    sensitivity: str = Field(pattern="^(mega|deals|all)$")


@app.put("/api/watches/{watch_id}/sensitivity")
async def set_sensitivity(watch_id: int, body: SensitivityIn):
    db.set_sensitivity(watch_id, body.sensitivity)
    return {"ok": True}


@app.post("/api/watches")
async def add_watch(w: WatchIn):
    wid = db.add_watch(w.name, w.params.model_dump(mode="json"), w.target_price, w.sensitivity)
    watch = db.get_watch(wid)
    # First check runs in the background (it can take minutes); the UI shows it as "checking now".
    asyncio.create_task(watcher.run_check(watch, "new"))
    return db.get_watch(wid)


@app.delete("/api/watches/{watch_id}")
async def delete_watch(watch_id: int):
    db.delete_watch(watch_id)
    return {"ok": True}


@app.post("/api/watches/{watch_id}/check")
async def check_now(watch_id: int):
    w = db.get_watch(watch_id)
    if not w:
        raise HTTPException(404, "No such watch")
    if watch_id in watcher.running:
        return {"started": False, "already_running": True}
    asyncio.create_task(watcher.run_check(w, "manual"))
    return {"started": True}


@app.get("/api/watches/{watch_id}/history")
async def watch_history(watch_id: int):
    return db.history(watch_id)


@app.get("/api/watches/{watch_id}/days")
async def watch_days(watch_id: int):
    """Latest known cheapest fare for each departure day (built up across checks)."""
    w = db.get_watch(watch_id)
    if not w:
        raise HTTPException(404, "No such watch")
    return [{"date": k, **v} for k, v in sorted((w.get("snapshot") or {}).items())]


@app.post("/api/notify/test")
async def notify_test():
    try:
        await notify.send("", [notify.love_embed()])
    except Exception as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


# ---- static UI ---------------------------------------------------------------

app.mount("/static", StaticFiles(directory=config.ROOT / "static"), name="static")


@app.get("/")
async def index():
    return FileResponse(config.ROOT / "static" / "index.html")
