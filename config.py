"""Settings, read from environment variables or a .env file next to this one."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

TOKEN = os.environ.get("TRAVELPAYOUTS_TOKEN", "").strip()
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
CURRENCY = os.environ.get("CURRENCY", "cad").lower()
MARKET = os.environ.get("MARKET", "us").lower()
CHECK_INTERVAL_HOURS = float(os.environ.get("CHECK_INTERVAL_HOURS", "6"))
CACHE_MINUTES = float(os.environ.get("CACHE_MINUTES", "120"))
# Demo mode serves generated fares so the UI works before you have a token.
DEMO = os.environ.get("DEMO", "").lower() in ("1", "true", "yes") or not TOKEN
DB_PATH = DATA_DIR / "flightwatch.db"

# Google Flights fills days Travelpayouts has no price for (see gflights.py).
GOOGLE_FILL = os.environ.get("GOOGLE_FILL", "true").lower() in ("1", "true", "yes")
GOOGLE_MAX_SEARCHES = int(os.environ.get("GOOGLE_MAX_SEARCHES", "12"))  # per route, per run
GOOGLE_DELAY_SECONDS = float(os.environ.get("GOOGLE_DELAY_SECONDS", "5"))
# Slow background collection for watched routes only (see watcher.trickle).
TRICKLE_MINUTES = float(os.environ.get("TRICKLE_MINUTES", "30"))
# Discord alerts: at most one per watch in this many hours, and only when the cheapest fare
# is at least ALERT_MIN_DROP below the last alert (that comparison resets after ALERT_RESET_DAYS).
ALERT_MIN_HOURS = float(os.environ.get("ALERT_MIN_HOURS", "23"))
ALERT_MIN_DROP = float(os.environ.get("ALERT_MIN_DROP", "0.03"))
ALERT_RESET_DAYS = float(os.environ.get("ALERT_RESET_DAYS", "7"))
TRICKLE_SEARCHES = int(os.environ.get("TRICKLE_SEARCHES", "2"))       # Google searches per run
TRICKLE_MAX_AGE_HOURS = float(os.environ.get("TRICKLE_MAX_AGE_HOURS", "24"))
GOOGLE_DAILY_CAP = int(os.environ.get("GOOGLE_DAILY_CAP", "100"))      # trickle searches per day
# Hard ceiling on ALL Google searches per day (searches + watch checks + trickle).
GOOGLE_DAILY_BUDGET = int(os.environ.get("GOOGLE_DAILY_BUDGET", "400"))
