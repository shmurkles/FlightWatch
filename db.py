"""SQLite storage: API response cache, saved watches and their price history."""
import json
import sqlite3
import time
from contextlib import contextmanager

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS cache (
    key TEXT PRIMARY KEY,
    fetched_at REAL NOT NULL,
    body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS watches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    params TEXT NOT NULL,
    target_price REAL,
    best_price REAL,
    best_fare TEXT,
    last_checked REAL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    watch_id INTEGER NOT NULL REFERENCES watches(id) ON DELETE CASCADE,
    checked_at REAL NOT NULL,
    best_price REAL,
    best_fare TEXT
);
"""


@contextmanager
def connect():
    conn = sqlite3.connect(config.DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init() -> None:
    with connect() as c:
        c.executescript(SCHEMA)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(watches)")}
        if "sensitivity" not in cols:
            c.execute("ALTER TABLE watches ADD COLUMN sensitivity TEXT DEFAULT 'deals'")
        if "snapshot" not in cols:
            c.execute("ALTER TABLE watches ADD COLUMN snapshot TEXT")
        if "last_alert_at" not in cols:
            c.execute("ALTER TABLE watches ADD COLUMN last_alert_at REAL")
            c.execute("ALTER TABLE watches ADD COLUMN last_alert_price REAL")
            # Start from the most recent alert already sent, so an upgrade doesn't re-alert straight away.
            if c.execute("SELECT name FROM sqlite_master WHERE name = 'alerts'").fetchone():
                c.execute("""UPDATE watches SET
                    last_alert_at = (SELECT MAX(sent_at) FROM alerts a WHERE a.watch_id = watches.id),
                    last_alert_price = (SELECT MIN(price) FROM alerts a WHERE a.watch_id = watches.id
                        AND a.sent_at = (SELECT MAX(sent_at) FROM alerts b WHERE b.watch_id = watches.id))""")
        c.execute("""CREATE TABLE IF NOT EXISTS alerts (
            watch_id INTEGER, dep TEXT, ret TEXT, price REAL, level TEXT, sent_at REAL,
            PRIMARY KEY (watch_id, dep, ret))""")
        c.execute("""CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, watch_id INTEGER, at REAL, kind TEXT, text TEXT)""")
        # One row per watch check, so the UI can prove checks really happen (and show why one failed).
        c.execute("""CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, watch_id INTEGER, trigger TEXT, started_at REAL,
            finished_at REAL, status TEXT, summary TEXT, error TEXT)""")
        # A check still marked "running" was cut off by a restart.
        c.execute("UPDATE runs SET status='interrupted', finished_at=? WHERE status='running'", (time.time(),))


def start_run(watch_id: int, trigger: str) -> int:
    with connect() as c:
        return c.execute("INSERT INTO runs (watch_id, trigger, started_at, status) VALUES (?,?,?, 'running')",
                         (watch_id, trigger, time.time())).lastrowid


def finish_run(run_id: int, status: str, summary: dict | None = None, error: str | None = None) -> None:
    with connect() as c:
        c.execute("UPDATE runs SET finished_at=?, status=?, summary=?, error=? WHERE id=?",
                  (time.time(), status, json.dumps(summary) if summary else None, error, run_id))


def runs(watch_id: int, limit: int = 6) -> list[dict]:
    with connect() as c:
        rows = c.execute("SELECT * FROM runs WHERE watch_id=? ORDER BY started_at DESC LIMIT ?",
                         (watch_id, limit)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["summary"] = json.loads(d["summary"]) if d["summary"] else None
        out.append(d)
    return out


def set_snapshot(watch_id: int, snapshot: dict) -> None:
    with connect() as c:
        c.execute("UPDATE watches SET snapshot = ? WHERE id = ?", (json.dumps(snapshot), watch_id))


def set_last_alert(watch_id: int, price: float) -> None:
    with connect() as c:
        c.execute("UPDATE watches SET last_alert_at = ?, last_alert_price = ? WHERE id = ?", (time.time(), price, watch_id))


def set_sensitivity(watch_id: int, sensitivity: str) -> None:
    with connect() as c:
        c.execute("UPDATE watches SET sensitivity = ? WHERE id = ?", (sensitivity, watch_id))


def alerted_price(watch_id: int, dep: str, ret: str):
    with connect() as c:
        row = c.execute("SELECT price FROM alerts WHERE watch_id=? AND dep=? AND ret=?", (watch_id, dep, ret)).fetchone()
    return row["price"] if row else None


def mark_alerted(watch_id: int, dep: str, ret: str, price: float, level: str) -> None:
    with connect() as c:
        c.execute("INSERT OR REPLACE INTO alerts VALUES (?,?,?,?,?,?)", (watch_id, dep, ret, price, level, time.time()))


def add_event(watch_id: int, kind: str, text: str) -> None:
    with connect() as c:
        c.execute("INSERT INTO events (watch_id, at, kind, text) VALUES (?,?,?,?)", (watch_id, time.time(), kind, text))


def events(watch_id: int, limit: int = 8) -> list[dict]:
    with connect() as c:
        rows = c.execute("SELECT at, kind, text FROM events WHERE watch_id=? ORDER BY at DESC LIMIT ?",
                         (watch_id, limit)).fetchall()
    return [dict(r) for r in rows]


# ---- cache -----------------------------------------------------------------

def cache_get(key: str, max_age_s: float):
    with connect() as c:
        row = c.execute("SELECT fetched_at, body FROM cache WHERE key = ?", (key,)).fetchone()
    if row and time.time() - row["fetched_at"] < max_age_s:
        return json.loads(row["body"])
    return None


def cache_put(key: str, body) -> None:
    with connect() as c:
        c.execute(
            "INSERT OR REPLACE INTO cache (key, fetched_at, body) VALUES (?, ?, ?)",
            (key, time.time(), json.dumps(body)),
        )


# ---- watches ---------------------------------------------------------------

def _watch(row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "params": json.loads(row["params"]),
        "target_price": row["target_price"],
        "best_price": row["best_price"],
        "best_fare": json.loads(row["best_fare"]) if row["best_fare"] else None,
        "last_checked": row["last_checked"],
        "created_at": row["created_at"],
        "sensitivity": row["sensitivity"] if "sensitivity" in row.keys() else "deals",
        "snapshot": json.loads(row["snapshot"]) if "snapshot" in row.keys() and row["snapshot"] else None,
        "last_alert_at": row["last_alert_at"] if "last_alert_at" in row.keys() else None,
        "last_alert_price": row["last_alert_price"] if "last_alert_price" in row.keys() else None,
    }


def list_watches() -> list[dict]:
    with connect() as c:
        return [_watch(r) for r in c.execute("SELECT * FROM watches ORDER BY id")]


def get_watch(watch_id: int):
    with connect() as c:
        row = c.execute("SELECT * FROM watches WHERE id = ?", (watch_id,)).fetchone()
    return _watch(row) if row else None


def add_watch(name: str, params: dict, target_price, sensitivity: str = "deals") -> int:
    with connect() as c:
        cur = c.execute(
            "INSERT INTO watches (name, params, target_price, created_at, sensitivity) VALUES (?, ?, ?, ?, ?)",
            (name, json.dumps(params), target_price, time.time(), sensitivity),
        )
        return cur.lastrowid


def delete_watch(watch_id: int) -> None:
    with connect() as c:
        c.execute("DELETE FROM watches WHERE id = ?", (watch_id,))
        c.execute("DELETE FROM alerts WHERE watch_id = ?", (watch_id,))
        c.execute("DELETE FROM events WHERE watch_id = ?", (watch_id,))
        c.execute("DELETE FROM runs WHERE watch_id = ?", (watch_id,))


def record_check(watch_id: int, best_price, best_fare, new_best: bool) -> None:
    now = time.time()
    with connect() as c:
        c.execute(
            "INSERT INTO history (watch_id, checked_at, best_price, best_fare) VALUES (?, ?, ?, ?)",
            (watch_id, now, best_price, json.dumps(best_fare) if best_fare else None),
        )
        if new_best:
            c.execute(
                "UPDATE watches SET best_price = ?, best_fare = ?, last_checked = ? WHERE id = ?",
                (best_price, json.dumps(best_fare), now, watch_id),
            )
        else:
            c.execute("UPDATE watches SET last_checked = ? WHERE id = ?", (now, watch_id))


def history(watch_id: int, limit: int = 200) -> list[dict]:
    with connect() as c:
        rows = c.execute(
            "SELECT checked_at, best_price, best_fare FROM history WHERE watch_id = ? ORDER BY checked_at DESC LIMIT ?",
            (watch_id, limit),
        ).fetchall()
    out = []
    for r in reversed(rows):
        f = json.loads(r["best_fare"]) if r["best_fare"] else {}
        out.append({"checked_at": r["checked_at"], "best_price": r["best_price"],
                    "departure_at": f.get("departure_at"), "return_at": f.get("return_at"),
                    "airline": f.get("airline"), "stops": f.get("stops_out"),
                    "route": f"{f['origin']}-{f['destination']}" if f.get("origin") else None})
    return out
