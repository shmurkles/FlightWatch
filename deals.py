"""Deal scoring: how cheap is a fare compared with what's normal for that date?

Expected price for a trip, best source first:
  1. "google": Google Flights' own typical price for that exact date (median of its
     typical range), recorded whenever we search Google for that date.
  2. "model":  a ridge regression on log(price), fit per route from
       - Google's typical prices (strong labels),
       - Google's 61-day price history for each date it returns (teaches how
         prices move as departure gets closer),
       - every price the Pi has seen itself, one cheapest price per date per day.
     log(price) = baseline + season (yearly sine/cosine) + day of week
                  + lead time (days until departure, with a late-booking term)
                  + holidays + trip length
  3. "window": with too little data, the median of the cheapest price per day
     across your current window.

Each fare then gets:
  pct_below   (expected - price) / expected
  percentile  P(normal price > this price), from the model's spread (sigma) on log price
  level       mega / great / good / typical / high
  window_rank 1 = cheapest departure day in the current window
"""
import json
import math
import time
from datetime import date, datetime, timedelta

import db
import fx

SCHEMA = """
CREATE TABLE IF NOT EXISTS obs (
    origin TEXT, destination TEXT, trip TEXT, dep TEXT, ret TEXT, obs_day TEXT, source TEXT,
    price REAL, PRIMARY KEY (origin, destination, trip, dep, ret, obs_day, source)
);
CREATE TABLE IF NOT EXISTS gref (
    origin TEXT, destination TEXT, trip TEXT, dep TEXT, ret TEXT,
    typical REAL, lo REAL, hi REAL, current REAL, history TEXT, fetched_at REAL,
    PRIMARY KEY (origin, destination, trip, dep, ret)
);
"""

LEVELS = [  # (name, min percentile AND min % below, OR this % below on its own)
    ("mega", 0.95, 0.20, 0.30),
    ("great", 0.85, 0.12, 0.20),
    ("good", 0.70, 0.05, 0.10),
]
MIN_LABELS = 25
_fit_cache: dict = {}


def init() -> None:
    with db.connect() as c:
        c.executescript(SCHEMA)


def _trip(round_trip: bool) -> str:
    return "rt" if round_trip else "ow"


# ---------- recording -------------------------------------------------------

def record_fares(fares: list[dict], round_trip: bool, currency: str = "usd") -> None:
    """Keep the cheapest price seen today for each route, date pair and source (stored in USD)."""
    today = date.today().isoformat()
    best: dict = {}
    for f in fares:
        o, d = f["pair"]
        key = (o, d, _trip(round_trip), f["departure_at"][:10], (f["return_at"] or "")[:10], today, f["source"])
        usd = fx.to_usd(f["price"], currency)
        if key not in best or usd < best[key]:
            best[key] = usd
    if not best:
        return
    with db.connect() as c:
        for key, price in best.items():
            c.execute(
                """INSERT INTO obs VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT (origin, destination, trip, dep, ret, obs_day, source)
                   DO UPDATE SET price = MIN(price, excluded.price)""",
                (*key, price),
            )


def record_google(o: str, d: str, round_trip: bool, dep: date, ret: date | None, insight: dict,
                  currency: str = "usd") -> None:
    if not insight or not insight.get("lo") or not insight.get("hi"):
        return
    conv = lambda v: fx.to_usd(v, currency) if v else v   # history is kept in USD
    insight = {**insight, "lo": conv(insight["lo"]), "hi": conv(insight["hi"]), "typical": conv(insight.get("typical")),
               "current": conv(insight.get("current")), "history": [[t, conv(p)] for t, p in insight.get("history") or []]}
    typical = insight.get("typical") or (insight["lo"] + insight["hi"]) / 2
    with db.connect() as c:
        c.execute(
            "INSERT OR REPLACE INTO gref VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (o, d, _trip(round_trip), dep.isoformat(), ret.isoformat() if ret else "",
             typical, insight["lo"], insight["hi"], insight.get("current"),
             json.dumps(insight.get("history") or []), time.time()),
        )
    _fit_cache.pop((o, d, _trip(round_trip)), None)


def stale_google_days(o, d, round_trip, candidates: list[date], n: int, max_age_h: float = 24) -> list[date]:
    """Up to n of the candidate days whose Google typical price is missing or old, oldest first."""
    if n <= 0 or not candidates:
        return []
    with db.connect() as c:
        rows = c.execute("SELECT dep, fetched_at FROM gref WHERE origin=? AND destination=? AND trip=?",
                         (o, d, _trip(round_trip))).fetchall()
    age = {r["dep"]: r["fetched_at"] for r in rows}
    cutoff = time.time() - max_age_h * 3600
    stale = [x for x in candidates if age.get(x.isoformat(), 0) < cutoff]
    stale.sort(key=lambda x: age.get(x.isoformat(), 0))
    if len(stale) <= n:
        return stale
    step = len(stale) / n  # spread across the window
    return sorted(stale[int(i * step)] for i in range(n))


# ---------- features & model ------------------------------------------------

def _nth_weekday(y, m, weekday, n):
    d = date(y, m, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(y, m, weekday):
    d = date(y, m + 1, 1) - timedelta(days=1) if m < 12 else date(y, 12, 31)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _is_holiday(d: date) -> float:
    y = d.year
    days = [date(y, 7, 4), _nth_weekday(y, 11, 3, 4), _last_weekday(y, 5, 0), _nth_weekday(y, 9, 0, 1),
            _nth_weekday(y, 2, 0, 3)]
    if any(abs((d - h).days) <= 3 for h in days):
        return 1.0
    if (d.month == 12 and d.day >= 18) or (d.month == 1 and d.day <= 3):
        return 1.0  # Christmas / New Year
    if d.month == 3 and 7 <= d.day <= 25:
        return 0.5  # spring break, roughly
    return 0.0


def _features(dep: date, nights: int | None, lead_days: int) -> list[float]:
    doy = dep.timetuple().tm_yday / 365.25 * 2 * math.pi
    dow = [1.0 if dep.weekday() == i else 0.0 for i in range(6)]  # Sunday is the baseline
    lead = max(lead_days, 0)
    return [
        1.0,
        math.sin(doy), math.cos(doy), math.sin(2 * doy), math.cos(2 * doy),
        *dow,
        min(lead, 150) / 150,
        max(0, 21 - lead) / 21,      # late-booking surge
        max(0, 7 - lead) / 7,
        _is_holiday(dep),
        (nights or 0) / 14,
    ]


def _solve(A, b):
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(M[r][col]))
        M[col], M[piv] = M[piv], M[col]
        if abs(M[col][col]) < 1e-12:
            continue
        for r in range(n):
            if r != col and M[r][col]:
                f = M[r][col] / M[col][col]
                for k in range(col, n + 1):
                    M[r][k] -= f * M[col][k]
    return [M[i][n] / M[i][i] if abs(M[i][i]) > 1e-12 else 0.0 for i in range(n)]


def _labels(o, d, trip):
    """Training rows: (features, log price, weight)."""
    rows = []
    with db.connect() as c:
        grefs = c.execute("SELECT * FROM gref WHERE origin=? AND destination=? AND trip=?", (o, d, trip)).fetchall()
        obs = c.execute(
            """SELECT dep, ret, obs_day, MIN(price) AS price FROM obs
               WHERE origin=? AND destination=? AND trip=? GROUP BY dep, ret, obs_day""", (o, d, trip)).fetchall()
    for g in grefs:
        dep = date.fromisoformat(g["dep"])
        nights = (date.fromisoformat(g["ret"]) - dep).days if g["ret"] else None
        fetched = datetime.fromtimestamp(g["fetched_at"]).date()
        rows.append((_features(dep, nights, (dep - fetched).days), math.log(g["typical"]), 3.0))
        for ts, price in json.loads(g["history"] or "[]"):
            if price:
                seen = datetime.fromtimestamp(ts / 1000).date()
                rows.append((_features(dep, nights, (dep - seen).days), math.log(price), 0.3))
    for r in obs:
        dep = date.fromisoformat(r["dep"])
        nights = (date.fromisoformat(r["ret"]) - dep).days if r["ret"] else None
        rows.append((_features(dep, nights, (dep - date.fromisoformat(r["obs_day"])).days), math.log(r["price"]), 1.0))
    return rows, grefs


def fit(o, d, round_trip):
    trip = _trip(round_trip)
    key = (o, d, trip)
    hit = _fit_cache.get(key)
    if hit and time.time() - hit["at"] < 600:
        return hit
    rows, grefs = _labels(o, d, trip)
    model = {"at": time.time(), "n": len(rows), "coef": None, "sigma": 0.2,
             "google": {(g["dep"], g["ret"]): dict(g) for g in grefs}}
    if len(rows) >= MIN_LABELS:
        k = len(rows[0][0])
        A = [[0.0] * k for _ in range(k)]
        b = [0.0] * k
        for x, y, w in rows:
            for i in range(k):
                b[i] += w * x[i] * y
                for j in range(i, k):
                    A[i][j] += w * x[i] * x[j]
        for i in range(k):
            for j in range(i):
                A[i][j] = A[j][i]
            if i:
                A[i][i] += 2.0  # ridge: pull everything but the baseline toward zero
        coef = _solve(A, b)
        resid = [(y - sum(c * v for c, v in zip(coef, x))) for x, y, w in rows if w <= 1.0]
        if len(resid) >= 10:
            mean = sum(resid) / len(resid)
            model["sigma"] = max(0.06, math.sqrt(sum((r - mean) ** 2 for r in resid) / (len(resid) - 1)))
        model["coef"] = coef
    _fit_cache[key] = model
    return model


def _phi(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def score(fares: list[dict], round_trip: bool, currency: str = "usd") -> dict:
    """Adds f["deal"] to each fare ("expected" in `currency`). Returns a summary per route."""
    rate = fx.rate(currency)
    today = date.today()
    by_pair: dict = {}
    for f in fares:
        by_pair.setdefault(f["pair"], []).append(f)
    summary = {}
    for (o, d), group in by_pair.items():
        m = fit(o, d, round_trip)
        # Window baseline: median of the cheapest price per day.
        daily: dict = {}
        for f in group:
            k = f["departure_at"][:10]
            daily[k] = min(daily.get(k, 1e12), f["price"])
        lows = sorted(daily.values())
        window_median = lows[len(lows) // 2] if lows else None
        rank = {day: i + 1 for i, day in enumerate(sorted(daily, key=daily.get))}
        for f in group:
            dep = date.fromisoformat(f["departure_at"][:10])
            ret_key = (f["return_at"] or "")[:10]
            g = m["google"].get((dep.isoformat(), ret_key))
            sigma = m["sigma"]
            if g:
                expected, basis = g["typical"] * rate, "google"
                if g["lo"] and g["hi"] and g["hi"] > g["lo"]:
                    sigma = max(0.06, (math.log(g["hi"]) - math.log(g["lo"])) / 2.56)
            elif m["coef"]:
                x = _features(dep, f["nights"], (dep - today).days)
                expected, basis = math.exp(sum(c * v for c, v in zip(m["coef"], x))) * rate, "model"
            elif window_median:
                expected, basis = window_median, "window"
            else:
                continue
            pct_below = (expected - f["price"]) / expected
            percentile = _phi(math.log(expected / f["price"]) / sigma)
            level = "typical"
            for name, p_min, with_below, alone_below in LEVELS:
                if (percentile >= p_min and pct_below >= with_below) or pct_below >= alone_below:
                    level = name
                    break
            if level == "typical" and pct_below <= -0.10:
                level = "high"
            f["deal"] = {
                "expected": round(expected),
                "pct_below": round(pct_below, 3),
                "percentile": round(percentile, 3),
                "level": level,
                "basis": basis,
                "window_rank": rank[f["departure_at"][:10]],
                "window_days": len(daily),
            }
        summary[f"{o}-{d}"] = {"labels": m["n"], "model": bool(m["coef"]), "google_dates": len(m["google"]),
                               "sigma": round(m["sigma"], 3)}
    return summary


LEVEL_ORDER = {"mega": 4, "great": 3, "good": 2, "typical": 1, "high": 0}
