"""
Market data for the "Why The Market Moved" videos (READ ONLY - never places orders).

Runs after the close with the brain's own sources. Alpaca gives the day's prices,
Schwab (when its weekly login is valid) double-checks every number. Writes
wtmm/latest.json in the shape the n8n video workflow already reads.
The trading bot does not import or depend on this file.
"""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import requests

import schwab_data

NY = ZoneInfo("America/New_York")


def key(name):                      # same clean-up the bot does on pasted keys
    return max(re.findall(r"[A-Za-z0-9]+", os.getenv(name) or ""), key=len, default="")


HDR = {"APCA-API-KEY-ID": key("ALPACA_KEY_ID"), "APCA-API-SECRET-KEY": key("ALPACA_SECRET_KEY")}
DATA = "https://data.alpaca.markets/v2"
SCREENER = "https://data.alpaca.markets/v1beta1/screener/stocks"
ASSETS = "https://paper-api.alpaca.markets/v2/assets"
OUT = "wtmm/latest.json"

# Household names, so there are always real companies to talk about.
KNOWN = """AAPL MSFT NVDA AMZN GOOGL META TSLA AVGO BRK.B LLY JPM V MA UNH XOM CVX WMT COST HD LOW
PG KO PEP MCD SBUX NKE DIS NFLX CMCSA T VZ TMUS ORCL CRM ADBE NOW INTU IBM CSCO AMD INTC QCOM MU TXN
AMAT LRCX KLAC MRVL ARM SMCI DELL HPE HPQ PLTR SNOW CRWD PANW ZS NET DDOG SHOP UBER LYFT DASH ABNB
BKNG MAR DAL UAL AAL LUV CCL RCL BA LMT RTX NOC GD GE GEV CAT DE HON UPS FDX F GM RIVN LCID
BAC WFC C GS MS SCHW BLK AXP PYPL SOFI HOOD COIN MSTR AFRM JNJ PFE MRK ABBV BMY AMGN GILD MRNA
CVS CI HUM ELV TMO ABT ISRG MDT TGT KR DG DLTR BBY LULU CMG YUM ROKU SPOT RBLX EA TTWO PINS SNAP RDDT
OXY COP SLB HAL DVN FCX NEM NUE CLF AA LIN DOW NEE DUK SO CEG VST PLUG FSLR ENPH BABA JD PDD NIO TSM
ASML GME AMC CVNA CART DKNG WBD PARA SNDK WDC STX IREN CRWV OKLO SMR RKLB IONQ RGTI APP""".split()
FUND = re.compile(r"\b(ETF|ETN|Fund|Trust, Series|ProShares|Direxion|iShares|SPDR|Invesco|GraniteShares|"
                  r"Leveraged|Bull|Bear|2X|3X|T-REX|Tradr|Defiance|YieldMax|Vanguard|WisdomTree)\b", re.I)
JUNK = re.compile(r"\b(Warrants?|Rights?|Units?|Preferred|Notes due)\b", re.I)


def get(url, **params):
    r = requests.get(url, headers=HDR, params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def chunks(a, n):
    return [a[i:i + n] for i in range(0, len(a), n)]


def pick(rows, names, today, schwab):
    """Turn raw snapshots into clean rows. Anything doubtful is dropped, not guessed."""
    out, dropped = [], {}

    def drop(sym, why):
        dropped.setdefault(why, []).append(sym)

    for sym, s in rows.items():
        name = names.get(sym, "")
        d, p = (s or {}).get("dailyBar") or {}, (s or {}).get("prevDailyBar") or {}
        if not d.get("c") or not p.get("c"):
            drop(sym, "no data"); continue
        if datetime.fromisoformat(d["t"].replace("Z", "+00:00")).astimezone(NY).date() != today:
            drop(sym, "not today"); continue
        if names and not name:
            drop(sym, "unknown"); continue
        if FUND.search(name) or JUNK.search(name):
            drop(sym, "fund or warrant"); continue
        price, vol = float(d["c"]), int(d.get("v") or 0)
        if price < 5 or vol < 500_000 or price * vol < 50_000_000:
            drop(sym, "too small"); continue
        chg = price - float(p["c"])
        pct = chg / float(p["c"]) * 100
        check = (schwab.get(sym) or {}).get("pct")
        if check is not None:
            if abs(check - pct) > 1.0:
                drop(sym, "sources disagree"); continue
        elif abs(pct) > 35:
            drop(sym, "big move not confirmed"); continue      # often a stock split
        out.append({"ticker": sym.replace(".", "-"), "name": name, "price": f"{price:.2f}",
                    "change_amount": f"{chg:.2f}", "change_percentage": f"{pct:.4f}%",
                    "volume": str(vol), "checked": check is not None, "_p": pct, "_d": price * vol})
    return out, dropped


def schwab_changes(symbols):
    """Schwab's regular-session % change, used only to confirm Alpaca's number."""
    out = {}
    if not schwab_data.ready():
        return out
    try:
        for c in chunks(symbols, 100):
            for sym, q in schwab_data.quotes([x.replace(".", "/") for x in c]).items():
                if not isinstance(q, dict):
                    continue
                v = (q.get("regular") or {}).get("regularMarketPercentChange")
                if v is not None:
                    out[sym.replace("/", ".")] = {"pct": float(v)}
    except Exception as e:
        print("schwab check skipped:", type(e).__name__)
    return out


def clean(rows):
    return [{k: v for k, v in r.items() if not k.startswith("_")} for r in rows]


def main():
    now = datetime.now(NY)
    ready_at = now.replace(hour=16, minute=17, second=0, microsecond=0)   # free data is 15 min late
    if now < ready_at - timedelta(minutes=45) or now.weekday() > 4:
        print("market day not over - nothing to do"); return 0
    if now < ready_at:
        time.sleep((ready_at - now).total_seconds())
    today = now.date()

    actives, movers = [], {}
    for by in ("volume", "trades"):
        try:
            actives += [x["symbol"] for x in get(SCREENER + "/most-actives", by=by, top=100)["most_actives"]]
        except Exception as e:
            print("most-actives error:", type(e).__name__)
    try:
        m = get(SCREENER + "/movers", top=50)
        movers = {x["symbol"]: float(x["percent_change"]) for x in m["gainers"] + m["losers"]}
    except Exception as e:
        print("movers error:", type(e).__name__)
    symbols = sorted({s for s in KNOWN + actives + list(movers) if re.fullmatch(r"[A-Z]{1,5}(\.[AB])?", s)})

    try:
        names = {a["symbol"]: a["name"] for a in get(ASSETS, status="active", asset_class="us_equity")}
    except Exception as e:
        names = {}
        print("names error:", type(e).__name__)
        symbols = [s for s in symbols if s in KNOWN]      # cannot spot funds without names

    rows = {}
    for c in chunks(symbols, 100):
        rows.update(get(DATA + "/stocks/snapshots", symbols=",".join(c), feed="delayed_sip"))
    schwab = schwab_changes(symbols)
    good, dropped = pick(rows, names, today, schwab)
    print({k: len(v) for k, v in dropped.items()}, "| kept", len(good), "| schwab confirmed", len(schwab))
    if dropped.get("sources disagree"):
        print("sources disagree:", dropped["sources disagree"])
    if len(good) < 30:
        print("too few clean stocks (holiday or data problem) - file not written"); return 0

    up = sorted((r for r in good if r["_p"] >= 0.5), key=lambda r: -r["_p"])[:20]
    down = sorted((r for r in good if r["_p"] <= -0.5), key=lambda r: r["_p"])[:20]
    active = sorted(good, key=lambda r: -r["_d"])[:20]
    left = schwab_data.days_left()
    why = "ok" if schwab else ("not set up" if left is None else "login expired" if left <= 0 else "no answer")
    data = {"schwab": why, "metadata": "Spy Brain: Alpaca prices" + (", confirmed with Schwab" if schwab else ""),
            "date": today.isoformat(),
            "last_updated": datetime.now(NY).strftime("%Y-%m-%d %H:%M:%S US/Eastern"),
            "top_gainers": clean(up), "top_losers": clean(down), "most_actively_traded": clean(active)}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(data, f, indent=1)
    for k in ("top_gainers", "top_losers", "most_actively_traded"):
        print(k, [(r["ticker"], r["change_percentage"]) for r in data[k][:8]])
    return 0


if __name__ == "__main__":
    sys.exit(main())
