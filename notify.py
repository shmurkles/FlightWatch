"""Discord webhook alerts, casino edition: a gold embed plus a generated slot-machine GIF."""
import io
import json
import math
import random
import time
from datetime import datetime

import httpx

import config

try:
    from PIL import Image, ImageDraw, ImageFont
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False

GOLD = 0xFFC53D
CUR_SYMBOL = {"usd": "$", "eur": "€", "gbp": "£"}


def _when(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).strftime("%a %b %d")
    except ValueError:
        return iso[:10]


def _stops(n) -> str:
    if n is None:
        return "see Google"
    return "nonstop" if n == 0 else f"{n} stop" + ("s" if n > 1 else "")


_cur = config.CURRENCY


def _money(v: float, cur: str | None = None) -> str:
    cur = (cur or _cur).lower()
    if cur == "cad":
        return f"CA${v:,.0f}"
    if cur == "usd":
        return f"US${v:,.0f}"   # same labels Google Flights and booking sites use
    sym = CUR_SYMBOL.get(cur)
    return f"{sym}{v:,.0f}" if sym else f"{v:,.0f} {cur.upper()}"


def _other(v: float) -> str:
    """The same amount in the other currency, e.g. "≈ US$296", for comparing with sites that use it."""
    import fx
    if _cur == "cad":
        return "≈ " + _money(fx.to_usd(v, "cad"), "usd")
    return "≈ " + _money(fx.from_usd(v, "cad"), "cad")


# ---------- the GIF ----------------------------------------------------------

def _font(size: int):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/seguisb.ttf"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _symbol_font(size: int):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/seguisym.ttf"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return _font(size)


def jackpot_gif(price_text: str, route_text: str, headline: str = "JACKPOT", land: str = "✈") -> bytes:
    """Three spinning reels that land on `land`, then the price, with confetti and flashing lights."""
    W, H = 480, 270
    rnd = random.Random(price_text + route_text)
    reel_syms = ["7", "$", "✈", "★", "♦", "%", "♥"]
    reel_cols = {"7": (255, 64, 64), "$": (40, 200, 120), "✈": (56, 118, 255), "★": (255, 197, 61),
                 "♦": (180, 90, 255), "%": (255, 120, 60), "♥": (255, 60, 120)}
    f_big, f_mid, f_small, f_sym = _font(58), _font(30), _font(16), _symbol_font(46)
    confetti = [[rnd.uniform(0, W), rnd.uniform(-H, 0), rnd.uniform(2, 5), rnd.uniform(0, 6.28),
                 rnd.choice([(255, 197, 61), (56, 118, 255), (255, 92, 168), (18, 183, 106), (255, 255, 255)])]
                for _ in range(70)]
    frames, durations = [], []
    spin_frames, total = 22, 44
    for t in range(total):
        im = Image.new("RGB", (W, H), (18, 10, 34))
        d = ImageDraw.Draw(im)
        # radial-ish glow
        for r in range(6, 0, -1):
            c = 30 + r * 8
            d.ellipse([W / 2 - r * 50, H / 2 - r * 34, W / 2 + r * 50, H / 2 + r * 34], fill=(c, 12 + r * 3, 60 + r * 6))
        # marquee bulbs
        for i in range(24):
            on = (i + t) % 3 == 0
            x = 16 + i * (W - 32) / 23
            for y in (10, H - 10):
                d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=(255, 220, 90) if on else (90, 60, 20))
        # reels
        box_w, box_h, gap = 104, 92, 14
        x0 = (W - (3 * box_w + 2 * gap)) / 2
        y0 = 34
        for k in range(3):
            stop_at = spin_frames + k * 4
            x = x0 + k * (box_w + gap)
            d.rounded_rectangle([x, y0, x + box_w, y0 + box_h], 14, fill=(250, 248, 240), outline=(255, 197, 61), width=4)
            if t < stop_at:
                sym = reel_syms[(t * 2 + k * 3) % len(reel_syms)]
                dy = (t * 37 + k * 11) % 30 - 15
            else:
                sym = land
                dy = int(6 * math.exp(-(t - stop_at) / 2) * math.cos((t - stop_at) * 2.2))  # bounce on landing
            d.text((x + box_w / 2, y0 + box_h / 2 + dy), sym, font=f_sym, fill=reel_cols[sym], anchor="mm")
        landed = t >= spin_frames + 8
        if landed:
            k = t - (spin_frames + 8)
            scale = 1 + 0.18 * math.exp(-k / 3) * math.cos(k * 1.7)
            base = 58 if len(price_text) <= 8 else max(30, int(58 * 8 / len(price_text)))
            fb = _font(int(base * scale))
            flash = (255, 230, 90) if k % 4 < 2 else (255, 255, 255)
            d.text((W / 2, 168), price_text, font=fb, fill=flash, anchor="mm", stroke_width=3, stroke_fill=(120, 40, 0))
            d.text((W / 2, 214), headline, font=f_mid, fill=(255, 92, 168) if k % 2 else (255, 197, 61), anchor="mm",
                   stroke_width=2, stroke_fill=(40, 0, 40))
            d.text((W / 2, 244), route_text, font=f_small, fill=(220, 220, 240), anchor="mm")
            for c in confetti:
                c[1] += c[2] * 2.2
                c[3] += 0.4
                if c[1] > H:
                    c[1] = rnd.uniform(-40, 0)
                w = 7 * abs(math.cos(c[3])) + 1
                d.rectangle([c[0] - w / 2, c[1], c[0] + w / 2, c[1] + 9], fill=c[4])
        else:
            d.text((W / 2, 180), "SPINNING...", font=f_mid, fill=(255, 197, 61) if t % 2 else (255, 255, 255), anchor="mm")
        frames.append(im.quantize(colors=128, method=Image.Quantize.MEDIANCUT))
        durations.append(70 if t < spin_frames + 8 else 90)
    durations[-1] = 1600
    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=durations, loop=0, optimize=True)
    return buf.getvalue()


# ---------- the embed --------------------------------------------------------

def fare_embed(title: str, fare: dict, airline_name: str, *, previous=None, target=None) -> dict:
    trip = _when(fare["departure_at"])
    if fare.get("return_at"):
        trip += f" → {_when(fare['return_at'])} ({fare['nights']} nights)"
    else:
        trip += " (one way)"
    stops = _stops(fare["stops_out"])
    if fare.get("return_at"):
        stops += f" out · {_stops(fare.get('stops_back'))} back"
    global _cur
    _cur = fare.get("currency") or config.CURRENCY   # all amounts in this embed use the fare's currency
    price = fare["price"]
    deal = fare.get("deal") or {}
    drop = (previous - price) / previous * 100 if previous else None
    mega = (drop is not None and drop >= 15) or (target and price <= target) or deal.get("level") == "mega"
    headline = "MEGA PRICE ALERT" if mega else "PRICE DROP"
    slots = "🎰🎰🎰" if mega else "🎰"
    fields = [
        {"name": "💰 Price", "value": f"# {_money(price)}\n-# {_other(price)}", "inline": True},
        {"name": "✈️ Airline", "value": airline_name or fare["airline"] or "?", "inline": True},
        {"name": "🛬 Stops", "value": stops, "inline": True},
    ]
    if previous:
        fields.append({"name": "📉 Was", "value": f"~~{_money(previous)}~~ (−{drop:.0f}%)", "inline": True})
    if deal:
        fields.append({"name": "🔥 vs normal", "value": f"**{-deal['pct_below']:+.0%}** (normal ≈ {_money(deal['expected'])})",
                       "inline": True})
    fields.append({"name": "🎲 Odds", "value": "🍒 🍒 🍒  **WINNER**" if mega else "🍋 🍒 🍋  nice", "inline": True})
    links = [f"**[🔎 Check on Google Flights]({fare['google_url']})**"]
    if fare.get("aviasales_url"):
        links.append(f"[Aviasales]({fare['aviasales_url']})")
    return {
        "title": f"{slots} {headline} {slots}",
        "description": (f"## {fare['origin']} ✈️ {fare['destination']}\n"
                        f"**{trip}**\n{title}\n\n" + "  ·  ".join(links)),
        "color": GOLD if mega else 0x3876FF,
        "fields": fields,
        "footer": {"text": "🎉 Flight Watch Casino · prices are cached, check before you book"},
        "timestamp": datetime.utcnow().isoformat() + "Z",
        # Not sent to Discord: tells send() to attach the slot-machine GIF.
        "_gif": {"price": _money(price), "route": f"{fare['origin']} → {fare['destination']} · {trip}",
                 "headline": "JACKPOT!!" if mega else "PRICE DROP!"},
    }


def moves_embed(watch_name: str, moves: list[dict], cur: str | None = None) -> dict:
    global _cur
    _cur = cur or config.CURRENCY
    lines = []
    for m in sorted(moves, key=lambda m: m["new"] - m["old"]):
        pct = (m["new"] - m["old"]) / m["old"]
        arrow = "🟢 ⬇" if pct < 0 else "🔴 ⬆"
        lines.append(f"{arrow} **{_when(m['date'])}**  ~~{_money(m['old'])}~~ → **{_money(m['new'])}** ({pct:+.0%})")
    return {"title": f"📈 Price moves: {watch_name}", "description": "\n".join(lines[:10]), "color": 0x3876FF,
            "footer": {"text": "Biggest changes on your cheapest days since the last check"}}


def health_embed(kind: str, problem: dict, *, recovered: bool, detail: str, since) -> dict:
    if recovered:
        mins = int((time.time() - since) / 60) if since else None
        return {
            "title": f"✅ Fixed: {problem['title']}",
            "description": "Back to normal." + (f" It was down for about {mins // 60}h {mins % 60}m." if mins else ""),
            "color": 0x12B76A,
            "footer": {"text": "Flight Watch health"},
        }
    return {
        "title": f"⚠️ {problem['title']}",
        "description": problem["impact"],
        "color": 0xF79009,
        "fields": [
            {"name": "What to do", "value": problem["fix"], "inline": False},
            {"name": "Last error", "value": f"`{detail[:300]}`" if detail else "n/a", "inline": False},
        ],
        "footer": {"text": f"Flight Watch health · {kind} · you'll get one more message when it clears"},
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }


def love_embed() -> dict:
    """The test message: a mega alert, but for Jackson."""
    return {
        "title": "💘💘💘 MEGA LOVE ALERT 💘💘💘",
        "description": "## You ❤️ Jackson\n**Departing: right now · Returning: never**\nI love Jackson\n\n"
                       "**[💌 Check on Google Flights](https://www.google.com/travel/flights)**",
        "color": 0xFF3C78,
        "fields": [
            {"name": "💰 Price", "value": "# Priceless", "inline": True},
            {"name": "✈️ Airline", "value": "Cupid Air", "inline": True},
            {"name": "🛬 Stops", "value": "nonstop, straight to the heart", "inline": True},
            {"name": "📉 Was", "value": "~~single~~ (−100%)", "inline": True},
            {"name": "🔥 vs normal", "value": "**+∞%** (normal ≈ one heart)", "inline": True},
            {"name": "🎲 Odds", "value": "💘 💘 💘  **LOVE CONFIRMED**", "inline": True},
        ],
        "footer": {"text": "💞 Flight Watch Casino · love is never cached"},
        "timestamp": datetime.utcnow().isoformat() + "Z",
        "_gif": {"price": "I ♥ JACKSON", "route": "You → Jackson · forever (no return)",
                 "headline": "LOVE CONFIRMED", "land": "♥"},
    }


async def send(content: str, embeds: list[dict] | None = None) -> None:
    if not config.DISCORD_WEBHOOK_URL:
        raise RuntimeError("DISCORD_WEBHOOK_URL is not set in .env")
    embeds = [dict(e) for e in (embeds or [])]
    files = {}
    for i, e in enumerate(embeds):
        gif = e.pop("_gif", None)
        if gif and HAVE_PIL:
            name = f"jackpot{i}.gif"
            files[f"files[{i}]"] = (name, jackpot_gif(gif["price"], gif["route"], gif["headline"],
                                                      gif.get("land", "✈")), "image/gif")
            e["image"] = {"url": f"attachment://{name}"}
    payload = {"content": content, "embeds": embeds, "username": "Flight Watch Casino 🎰"}
    async with httpx.AsyncClient() as client:
        if files:
            r = await client.post(config.DISCORD_WEBHOOK_URL, data={"payload_json": json.dumps(payload)},
                                  files=files, timeout=30)
        else:
            r = await client.post(config.DISCORD_WEBHOOK_URL, json=payload, timeout=15)
    r.raise_for_status()
