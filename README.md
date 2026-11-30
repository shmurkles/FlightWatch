# Flight Watch

A small web app for finding the cheapest window to fly a few routes. It runs on a Raspberry Pi (or any computer).

- Google Flights-style search: one way or round trip, several origins and destinations, a departure window, and a trip length in nights.
- Filters for stops, airlines and sort order, plus a chart of the cheapest fare for each departure day.
- Saved "watches" are re-checked every few hours and alert you on Discord for a new low or a price under your target.

## Where the prices come from

The app uses the **Travelpayouts (Aviasales) Data API**. It's free and allowed for this use. Its prices are **cached** from searches real Aviasales users ran in the last few days, not live prices. That's good for spotting cheap windows, but a fare can be gone or priced differently when you click through. Each result has a **Check on Google Flights** link so you can confirm it.

Limits:
- Routes nobody searched recently have few or no prices.
- The airline shown is the main carrier on the ticket.
- Economy only.

### Google Flights (fills the gaps)

Travelpayouts has little data for many US routes; on NYC → Lisbon only about 1 day in 6 had a price. So the app can also check **Google Flights** (with the open-source `fast-flights` library) for the days Travelpayouts left empty.
- **Watches always do this.**
- **Searches do it when you tick "Fill empty days from Google Flights."**

To keep traffic small, it runs at most `GOOGLE_MAX_SEARCHES` (default 12) searches per route each time. They run one at a time, `GOOGLE_DELAY_SECONDS` (default 5) apart, and are spread across the window. Results are cached. That makes a filled search take about a minute per route.

Each search returns Google's top handful of flights for one date. For round trips it checks one trip length, the middle of your nights range, and Google only shows details for the outbound flight. Results are tagged "Google Flights" or "Aviasales cache."

Automated access is against Google's terms. At this volume the realistic risk is Google briefly blocking your home IP address, not anything legal. If that happens, set `GOOGLE_FILL=false`.

This part doesn't run on Windows from a deeply nested folder: one of the library's parts fails to load because the path is too long. It works on the Pi.

Without a token, the app runs in **demo mode** with made-up prices, so you can try the interface first.

## Setup

1. Get a token: sign up at travelpayouts.com, then go to **Profile → API token**.
2. Get a Discord webhook (optional): **Channel settings → Integrations → Webhooks → New Webhook → Copy Webhook URL**.
3. Copy `.env.example` to `.env` and paste both in. Keep `.env` private.

### Run it on a Raspberry Pi

Clone the repo on the Pi, then create `.env` there (step 3 above):

```bash
git clone https://github.com/shmurkles/FlightWatch.git ~/flight-watch
cd ~/flight-watch
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn server:app --host 0.0.0.0 --port 8000   # try it, Ctrl+C to stop
```

Open `http://<pi-address>:8000` from any device on your home network.

To keep it running and start it at boot:

```bash
# flightwatch.service is set up for the user "shmurkles"; edit User= and the paths if that changes.
sudo cp flightwatch.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now flightwatch
journalctl -u flightwatch -f        # logs
```

To update the Pi after changes are pushed to GitHub:

```bash
~/flight-watch/update.sh    # pulls main, installs new requirements if needed, restarts the service
```

The app has no login, so keep it on your home network. Don't forward port 8000 on your router.

### Run it on Windows (for trying it out)

```powershell
cd flight-watch
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\uvicorn server:app --port 8000
```

## Settings (`.env`)

| Setting | Default | Meaning |
|---|---|---|
| `TRAVELPAYOUTS_TOKEN` | empty (demo mode) | Your API token |
| `DISCORD_WEBHOOK_URL` | empty | Where alerts go |
| `CURRENCY` | `usd` | Price currency |
| `MARKET` | `us` | Which country's Aviasales searches to use |
| `CHECK_INTERVAL_HOURS` | `6` | How often watches are re-checked |
| `CACHE_MINUTES` | `120` | How long API answers are reused |
| `GOOGLE_FILL` | `true` | Allow Google Flights to fill empty days |
| `GOOGLE_MAX_SEARCHES` | `12` | Google searches per route, per run |
| `GOOGLE_DELAY_SECONDS` | `5` | Pause between Google searches |

## Files

- `server.py`: web server, API routes and the watch scheduler
- `search.py`: turns a search into API calls, then merges, filters and sorts fares
- `tp.py`: Travelpayouts client and the demo-data generator
- `gflights.py`: Google Flights gap-filling
- `notify.py`: Discord alerts
- `db.py`: SQLite storage in `data/flightwatch.db`
- `static/`: the web page

## Deal scores and alerts

Every fare is compared with the **usual price for its date**:
1. Google Flights' own typical price for that date, when the app has checked Google for it;
2. otherwise a per-route regression on log(price), trained from Google's typical prices, Google's 61-day price history for each date, and every price this Pi has seen. It accounts for season, day of week, days until departure (with a late-booking jump), holidays and trip length;
3. otherwise the median day in your current window.

Each fare gets a level: **mega** (95th percentile and 20%+ under usual, or 30%+ under), **great**, **good**, **typical** or **high**, plus its rank among the days in your window.

Watches alert on change, not on fixed targets. Pick per watch:
- **New lows + great deals** (default): a new cheapest price for the window, or any day scoring great or mega.
- **Only mega deals**
- **Every big price move**: also a digest of 10%+ moves on your cheapest days.

The same day and price is never alerted twice unless it drops a further 3%+.

**Slow background collection:** every `TRICKLE_MINUTES` (30) the Pi refreshes `TRICKLE_SEARCHES` (2) Google dates, stalest first. It only does this for watched routes, and at most `GOOGLE_DAILY_CAP` (100) a day. History builds steadily without bursts.

History lives in `data/flightwatch.db` (tables `obs` and `gref`). Google's typical-price data is undocumented, so if Google changes its page, deal scores fall back to the model and window median.
