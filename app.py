# Momentum Scanner - Web App (Finnhub version)
# Same scanner, swapped Yahoo Finance for Finnhub API, which is built for
# this kind of programmatic access and will not rate-limit you the way
# Yahoo does from cloud servers.
#
# SETUP:
#   1. Get a free API key at finnhub.io (no credit card needed)
#   2. On Render: go to your service, then Environment, then Add
#      Environment Variable, Key: FINNHUB_API_KEY, Value: your key, Save
#   3. Locally: set the FINNHUB_API_KEY environment variable before
#      running the app

from flask import Flask, jsonify, render_template, request
import datetime
import os
import pytz
import requests
import time

app = Flask(__name__)

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------

FINNHUB_API_KEY = os.environ.get("FINNHUB_API_KEY", "")
FINNHUB_BASE = "https://finnhub.io/api/v1"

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

# ---------------------------------------------------------------------------


def in_scan_window():
    et = pytz.timezone("US/Eastern")
    now = datetime.datetime.now(et)
    return SCAN_START_HOUR_ET <= now.hour < SCAN_END_HOUR_ET, now


def finnhub_get(path, params):
    params = dict(params)
    params["token"] = FINNHUB_API_KEY
    resp = requests.get(f"{FINNHUB_BASE}{path}", params=params, timeout=8)
    if resp.status_code == 429:
        raise RuntimeError("rate limited by Finnhub, wait a moment and rescan")
    resp.raise_for_status()
    return resp.json()


def check_hot_sector(profile):
    industry = (profile.get("finnhubIndustry") or "").lower()
    return any(keyword in industry for keyword in HOT_SECTOR_KEYWORDS)


def scan_ticker(symbol):
    result = {
        "symbol": symbol, "matches": [], "fails": [],
        "price": None, "pct_change": None, "rel_volume": None,
        "float": None, "hot_sector": None, "core_hit": False,
    }

    if not FINNHUB_API_KEY:
        result["fails"].append("no Finnhub API key configured")
        return result

    try:
        # --- Quote: current price, % change, day volume ---
        quote = finnhub_get("/quote", {"symbol": symbol})
        current_price = quote.get("c")   # current price
        pct_change = quote.get("dp")     # percent change from prev close

        if not current_price:
            result["fails"].append("no price data")
            return result

        result["price"] = round(float(current_price), 2)
        result["pct_change"] = round(float(pct_change), 1) if pct_change is not None else None

        price_ok = PRICE_MIN <= current_price <= PRICE_MAX
        (result["matches"] if price_ok else result["fails"]).append(
            f"Price ${current_price:.2f}" + ("" if price_ok else f" (need ${PRICE_MIN}-${PRICE_MAX})")
        )

        pct_ok = pct_change is not None and pct_change >= MIN_PCT_UP
        if pct_change is not None:
            (result["matches"] if pct_ok else result["fails"]).append(
                f"{pct_change:.1f}% today" + ("" if pct_ok else f" (need {MIN_PCT_UP}%+)")
            )
        else:
            result["fails"].append("% change unavailable")

        # --- Basic financials: float shares, industry ---
        time.sleep(0.15)  # stay comfortably under 60 calls/min
        financials = finnhub_get("/stock/metric", {"symbol": symbol, "metric": "all"})
        metric = financials.get("metric", {})
        float_shares = metric.get("shareOutstanding")  # in millions
        rel_vol = None
        if float_shares:
            float_shares_actual = float_shares * 1_000_000
            result["float"] = int(float_shares_actual)
            float_ok = float_shares_actual < MAX_FLOAT
            (result["matches"] if float_ok else result["fails"]).append(
                f"Float {float_shares_actual:,.0f}" + ("" if float_ok else " (too high)")
            )
        else:
            result["fails"].append("float unavailable")

        # --- Relative volume approximation using 10-day avg volume metric ---
        avg_vol_10d = metric.get("10DayAverageTradingVolume")  # in millions of shares
        current_volume = quote.get("v")  # not always populated by /quote; fallback below
        if avg_vol_10d:
            # Use today cumulative volume via candle endpoint for accuracy
            time.sleep(0.15)
            today = datetime.date.today()
            candle = finnhub_get("/stock/candle", {
                "symbol": symbol, "resolution": "D",
                "from": int(datetime.datetime.combine(today, datetime.time.min).timestamp()),
                "to": int(time.time()),
            })
            todays_volume = None
            if candle.get("s") == "ok" and candle.get("v"):
                todays_volume = candle["v"][-1]

            if todays_volume:
                avg_vol_shares = avg_vol_10d * 1_000_000
                rel_vol = todays_volume / avg_vol_shares if avg_vol_shares else None

        rel_ok = False
        if rel_vol is not None:
            result["rel_volume"] = round(float(rel_vol), 1)
            rel_ok = rel_vol >= MIN_REL_VOLUME
            (result["matches"] if rel_ok else result["fails"]).append(
                f"{rel_vol:.1f}x rel. volume" + ("" if rel_ok else f" (need {MIN_REL_VOLUME}x+)")
            )
        else:
            result["fails"].append("relative volume unavailable")

        # --- Company profile: sector/industry for hot-sector tag ---
        time.sleep(0.15)
        profile = finnhub_get("/stock/profile2", {"symbol": symbol})
        if profile:
            result["hot_sector"] = check_hot_sector(profile)
            if result["hot_sector"]:
                industry_name = profile.get("finnhubIndustry", "unknown")
                result["matches"].append(f"Hot sector: {industry_name}")

        result["core_hit"] = price_ok and pct_ok and rel_ok

    except RuntimeError as e:
        result["fails"].append(str(e))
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
    results = []
    for sym in tickers:
        results.append(scan_ticker(sym))
        time.sleep(0.2)  # pace requests across tickers, stay under rate limit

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
