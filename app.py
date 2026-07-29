"""
Momentum Scanner - Web App
============================
Flask web app version of the Warrior Trading style scanner.
Mobile-friendly UI, runs locally or can be deployed to Render/Railway.

RUN LOCALLY:
    pip install flask yfinance pytz requests
    python app.py
    -> open http://localhost:5000 (or http://<your-computer-ip>:5000 from your phone
       if on the same wifi)

DEPLOY (free):
    See README.md for Render.com / Railway.app deployment steps.
"""

from flask import Flask, jsonify, render_template, request
import datetime
import pytz
import yfinance as yf
import requests

app = Flask(__name__)

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------

DEFAULT_WATCHLIST = [
    "SNDL", "MULN", "GOEV", "NKLA", "CEI", "ATER", "PROG", "BBIG",
    "MARA", "RIOT", "SOUN", "BBAI", "IONQ", "RGTI", "ACHR", "JOBY",
]

PRICE_MIN = 5.00
PRICE_MAX = 10.00
MIN_PCT_UP = 30.0
MIN_REL_VOLUME = 5.0
MAX_FLOAT = 10_000_000
HOT_SECTOR_KEYWORDS = ["biotech", "pharmaceutical", "crypto", "blockchain",
                        "artificial intelligence", "semiconductor"]
SCAN_START_HOUR_ET = 7
SCAN_END_HOUR_ET = 10
NEWS_API_KEY = ""  # optional, https://newsapi.org

# ---------------------------------------------------------------------------


def in_scan_window():
    et = pytz.timezone("US/Eastern")
    now = datetime.datetime.now(et)
    return SCAN_START_HOUR_ET <= now.hour < SCAN_END_HOUR_ET, now


def get_relative_volume(ticker_obj, current_volume):
    try:
        hist = ticker_obj.history(period="30d")
        if hist.empty:
            return None
        avg_daily_volume = hist["Volume"].mean()
        if avg_daily_volume == 0:
            return None
        et = pytz.timezone("US/Eastern")
        now = datetime.datetime.now(et)
        market_open = now.replace(hour=9, minute=30, second=0, microsecond=0)
        minutes_since_open = max((now - market_open).total_seconds() / 60, 1)
        pct_of_day_elapsed = min(minutes_since_open / 390, 1.0)
        expected_volume_by_now = avg_daily_volume * max(pct_of_day_elapsed, 0.02)
        return current_volume / expected_volume_by_now
    except Exception:
        return None


def check_news(ticker):
    if not NEWS_API_KEY:
        return None
    try:
        url = (f"https://newsapi.org/v2/everything?q={ticker}"
               f"&from={datetime.date.today()}&sortBy=publishedAt&apiKey={NEWS_API_KEY}")
        resp = requests.get(url, timeout=5)
        articles = resp.json().get("articles", [])
        return len(articles) > 0
    except Exception:
        return None


def check_hot_sector(info):
    sector = (info.get("sector") or "").lower()
    industry = (info.get("industry") or "").lower()
    combined = f"{sector} {industry}"
    return any(k in combined for k in HOT_SECTOR_KEYWORDS)


def scan_ticker(symbol):
    result = {
        "symbol": symbol, "matches": [], "fails": [],
        "price": None, "pct_change": None, "rel_volume": None,
        "float": None, "hot_sector": None, "core_hit": False,
    }
    try:
        t = yf.Ticker(symbol)
        info = t.info
        hist = t.history(period="2d")

        if hist.empty or len(hist) < 2:
            result["fails"].append("no price data")
            return result

        prev_close = hist["Close"].iloc[-2]
        current_price = hist["Close"].iloc[-1]
        current_volume = hist["Volume"].iloc[-1]
        pct_change = ((current_price - prev_close) / prev_close) * 100

        result["price"] = round(float(current_price), 2)
        result["pct_change"] = round(float(pct_change), 1)

        price_ok = PRICE_MIN <= current_price <= PRICE_MAX
        (result["matches"] if price_ok else result["fails"]).append(
            f"Price ${current_price:.2f}" + ("" if price_ok else f" (need ${PRICE_MIN}-${PRICE_MAX})")
        )

        pct_ok = pct_change >= MIN_PCT_UP
        (result["matches"] if pct_ok else result["fails"]).append(
            f"{pct_change:.1f}% today" + ("" if pct_ok else f" (need {MIN_PCT_UP}%+)")
        )

        rel_vol = get_relative_volume(t, current_volume)
        rel_ok = False
        if rel_vol is not None:
            result["rel_volume"] = round(float(rel_vol), 1)
            rel_ok = rel_vol >= MIN_REL_VOLUME
            (result["matches"] if rel_ok else result["fails"]).append(
                f"{rel_vol:.1f}x rel. volume" + ("" if rel_ok else f" (need {MIN_REL_VOLUME}x+)")
            )

        float_shares = info.get("floatShares")
        if float_shares:
            result["float"] = int(float_shares)
            float_ok = float_shares < MAX_FLOAT
            (result["matches"] if float_ok else result["fails"]).append(
                f"Float {float_shares:,}" + ("" if float_ok else " (too high)")
            )
        else:
            result["fails"].append("float unavailable")

        result["hot_sector"] = check_hot_sector(info)
        if result["hot_sector"]:
            result["matches"].append(f"Hot sector: {info.get('sector', '?')}")

        has_news = check_news(symbol)
        if has_news:
            result["matches"].append("Recent news")

        result["core_hit"] = price_ok and pct_ok and rel_ok

    except Exception as e:
        result["fails"].append(f"error: {e}")

    return result


@app.route("/")
def index():
    return render_template("index.html", default_watchlist=", ".join(DEFAULT_WATCHLIST))


@app.route("/api/scan")
def api_scan():
    tickers_param = request.args.get("tickers", "")
    tickers = [t.strip().upper() for t in tickers_param.split(",") if t.strip()] or DEFAULT_WATCHLIST

    window_ok, now = in_scan_window()
    results = [scan_ticker(sym) for sym in tickers]

    return jsonify({
        "results": results,
        "scan_time": now.strftime("%I:%M %p ET"),
        "in_window": window_ok,
        "criteria": {
            "price_min": PRICE_MIN, "price_max": PRICE_MAX,
            "min_pct_up": MIN_PCT_UP, "min_rel_volume": MIN_REL_VOLUME,
            "max_float": MAX_FLOAT,
        }
    })


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
