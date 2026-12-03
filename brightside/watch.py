"""Brightside Haul price watcher.

Every run:
  1. Logs in to CJ with the API key (secret CJ_API_KEY).
  2. Reads today's CJ cost for every SKU in products.json.
  3. Compares with yesterday's costs in data/costs.json.
  4. For any change, works out the new TikTok price with our rule
     and sends a Telegram update. First run sends a full cost report.
  5. Saves today's costs and a dated log in data/.
"""
import json
import os
import time
import datetime as dt
import urllib.request
import urllib.parse

API = "https://developers.cjdropshipping.com/api2.0/v1"
HERE = os.path.dirname(os.path.abspath(__file__))
COSTS_FILE = os.path.join(HERE, "data", "costs.json")
LOG_FILE = os.path.join(HERE, "data", "log.md")


def http(method, url, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def cj_token(api_key):
    res = http("POST", f"{API}/authentication/getAccessToken", {"apiKey": api_key})
    if not res.get("result"):
        raise SystemExit(f"CJ login failed: {res.get('message')}")
    return res["data"]["accessToken"]


def cj_variant_cost(token, sku):
    """Return (cost, product_name) for one CJ variant SKU, or (None, error)."""
    q = urllib.parse.urlencode({"variantSku": sku, "countryCode": "US"})
    res = http("GET", f"{API}/product/query?{q}", headers={"CJ-Access-Token": token})
    time.sleep(1.2)  # CJ allows 1 call per second
    if not res.get("result") or not res.get("data"):
        return None, res.get("message", "no data")
    for v in res["data"].get("variants") or []:
        if v.get("variantSku") == sku:
            return float(v["variantSellPrice"]), res["data"].get("productNameEn", "")
    return None, "sku not found in product"


def target_price(cost, cfg, on_sale):
    price = (cost + cfg["handling"]) / (1 - 2 * cfg["tiktok_fee"])
    if on_sale:
        price = price / (1 - cfg["sale_pct"])
    return round(price, 2)


def telegram(text):
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        print("[no telegram secrets]\n" + text)
        return
    for i in range(0, len(text), 3800):
        http("POST", f"https://api.telegram.org/bot{tok}/sendMessage",
             {"chat_id": chat, "text": text[i:i + 3800]})


def main():
    cfg = json.load(open(os.path.join(HERE, "products.json")))
    old = json.load(open(COSTS_FILE)) if os.path.exists(COSTS_FILE) else {}
    first_run = not old
    token = cj_token(os.environ["CJ_API_KEY"])

    new, changes, errors, report = {}, [], [], []
    for p in cfg["products"]:
        lines = []
        for sku in p["skus"]:
            cost, info = cj_variant_cost(token, sku)
            if cost is None:
                errors.append(f"{p['name']} {sku}: {info}")
                if sku in old:
                    new[sku] = old[sku]
                continue
            new[sku] = cost
            price = target_price(cost, cfg, p["on_sale"])
            lines.append(f"  {sku}: cost ${cost:.2f} -> TikTok price ${price:.2f}")
            if sku in old and abs(old[sku] - cost) >= 0.01:
                changes.append(
                    f"{p['name']} ({sku}): CJ cost ${old[sku]:.2f} -> ${cost:.2f}. "
                    f"New TikTok price ${price:.2f}"
                    + (" (base, before 10% sale)" if p["on_sale"] else "")
                    + f" — product {p['tiktok_id']}")
        if lines:
            report.append(p["name"] + "\n" + "\n".join(lines))

    today = dt.datetime.utcnow().strftime("%Y-%m-%d")
    os.makedirs(os.path.dirname(COSTS_FILE), exist_ok=True)
    json.dump(new, open(COSTS_FILE, "w"), indent=1, sort_keys=True)

    if first_run:
        msg = "Brightside: price watcher is ON. Today's CJ costs and our prices:\n\n" + "\n\n".join(report)
    elif changes:
        msg = ("Brightside: CJ price change found. Claude will fix these TikTok prices:\n\n"
               + "\n".join("- " + c for c in changes))
    else:
        msg = f"Brightside: daily check {today} — no CJ price changes ({len(new)} options checked)."
    if errors:
        msg += "\n\nCould not read:\n" + "\n".join("- " + e for e in errors[:20])

    with open(LOG_FILE, "a") as f:
        f.write(f"\n## {today}\n{msg}\n")
    telegram(msg)
    print(msg)


if __name__ == "__main__":
    main()
