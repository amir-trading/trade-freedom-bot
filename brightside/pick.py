"""Brightside Haul product picker (v2 — real US stock only).

1. Searches CJ (US warehouse filter) for cheap gift/jewelry items.
2. For each candidate, reads REAL per-option stock in the US warehouse
   (productDetail/query -> variantInventory -> countryCode US -> cjInventory)
   and the per-option cost (product/query -> variants).
3. Keeps only products with at least MIN_OPTIONS options that have
   >= MIN_OPTION_STOCK real US units. Lists only those in-stock options.
4. Skips anything we already sell / already tried (products.json skip_pids).
Writes data/candidates.md + data/candidates.json.
"""
import json
import os
import re
import time
import urllib.parse

from watch import API, HERE, http, cj_token, target_price

KEYWORDS = ["necklace", "bracelet", "ring", "earrings", "anklet", "pendant",
            "jewelry set", "christmas gift", "gift for her", "gift for him", "charm"]
BAD = re.compile(r"disney|marvel|pokemon|hello kitty|sanrio|barbie|lego|harry potter|"
                 r"star wars|nfl|nba|nike|adidas|chanel|gucci|louis|cartier|tiffany|pandora|"
                 r"sexy|adult|erotic|lingerie|knife|gun|weapon|tactical|pepper|taser|"
                 r"medical|vape|cigarette|baby|infant|kids|children|toddler|teether|"
                 r"tattoo|replica|magnetic therapy|weight loss|battery|healing|reiki|"
                 r"anti.?emf|radiation|therapy|detox|hair removal|shaver|trimmer|"
                 r"dredg|drain|oil|serum|nail|eyebrow|cleaner", re.I)
MAX_COST = 6.0
MIN_OPTION_STOCK = 20
MIN_OPTIONS = 1
WANT = int(os.environ.get("PICK_COUNT", "30"))


def get(path, params, token):
    q = urllib.parse.urlencode(params)
    res = http("GET", f"{API}/{path}?{q}", headers={"CJ-Access-Token": token})
    time.sleep(1.2)
    return res


def search(token, kw, page):
    res = get("product/listV2", {
        "keyWord": kw, "page": page, "size": 100, "countryCode": "US",
        "endSellPrice": MAX_COST, "orderBy": 1, "sort": "desc"}, token)
    data = res.get("data") or {}
    items = data.get("content") or data.get("productList") or data.get("list") or []
    if items and isinstance(items[0], dict) and "productList" in items[0]:
        items = [p for block in items for p in block.get("productList", [])]
    return items


def us_stock_by_vid(token, pid):
    res = http("POST", f"{API}/product/productDetail/query", {"id": pid},
               headers={"CJ-Access-Token": token})
    time.sleep(1.2)
    out = {}
    for v in ((res.get("data") or {}).get("variantInventory") or []):
        us = [i for i in (v.get("inventory") or []) if i.get("countryCode") == "US"]
        out[v.get("vid")] = sum(int(i.get("cjInventory") or 0) for i in us)
    return out


def variants(token, pid):
    res = get("product/query", {"pid": pid, "countryCode": "US"}, token)
    d = res.get("data") or {}
    return d.get("productNameEn", ""), d.get("variants") or []


def main():
    cfg = json.load(open(os.path.join(HERE, "products.json")))
    skip = set(cfg.get("skip_pids", []))
    skip_names = [n.lower() for n in cfg.get("skip_names", [])]
    token = cj_token(os.environ["CJ_API_KEY"])
    seen, cands = set(), []
    for kw in KEYWORDS:
        for page in (1, 2):
            items = search(token, kw, page)
            if not items:
                break
            for it in items:
                pid = str(it.get("id") or it.get("pid"))
                name = it.get("nameEn") or it.get("productNameEn") or ""
                if not pid or pid in seen or pid in skip or BAD.search(name) or any(n in name.lower() for n in skip_names):
                    continue
                seen.add(pid)
                cands.append({"pid": pid, "name": name, "listed": int(it.get("listedNum") or 0), "kw": kw})
    cands.sort(key=lambda c: c["listed"], reverse=True)

    picks = []
    for c in cands[:WANT * 4]:
        if len(picks) >= WANT:
            break
        stock = us_stock_by_vid(token, c["pid"])
        good = {vid: n for vid, n in stock.items() if n >= MIN_OPTION_STOCK}
        if len(good) < MIN_OPTIONS:
            continue
        _, vs = variants(token, c["pid"])
        opts = []
        for v in vs:
            if v.get("vid") in good:
                cost = float(v.get("variantSellPrice") or 0)
                if 0 < cost <= MAX_COST:
                    opts.append({"sku": v.get("variantSku"), "vid": v.get("vid"), "cost": cost,
                                 "us_stock": good[v["vid"]],
                                 "price": target_price(cost, cfg, False)})
        if opts:
            c["options"] = opts
            picks.append(c)

    out = os.path.join(HERE, "data", "candidates.md")
    with open(out, "w") as f:
        f.write(f"# Candidates with REAL US stock ({len(picks)})\n\n")
        f.write("| # | CJ id | Name | In-stock options (sku: cost -> price, US units) | Listed by |\n|---|---|---|---|---|\n")
        for i, p in enumerate(picks, 1):
            o = "; ".join(f"{x['sku']}: ${x['cost']:.2f}->${x['price']:.2f} ({x['us_stock']})" for x in p["options"][:6])
            f.write(f"| {i} | {p['pid']} | {p['name'][:60]} | {o} | {p['listed']} |\n")
    json.dump(picks, open(os.path.join(HERE, "data", "candidates.json"), "w"), indent=1)
    print(open(out).read())


if __name__ == "__main__":
    main()
