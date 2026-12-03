"""Brightside Haul product picker.

Searches CJ's US warehouse for cheap, well-stocked gift/jewelry items that
other sellers already list a lot (proof of demand), skips anything we already
sell or that looks risky, and writes the best ones to data/candidates.md
with our TikTok price from the same formula the price watcher uses.
"""
import json
import os
import re
import time
import urllib.parse

from watch import API, HERE, http, cj_token, target_price

KEYWORDS = ["necklace", "bracelet", "ring", "earrings", "anklet", "pendant",
            "jewelry set", "keychain", "hair clip", "christmas gift", "gift for her",
            "gift for him", "charm", "brooch", "cuff"]
BAD = re.compile(r"disney|marvel|pokemon|hello kitty|sanrio|barbie|lego|harry potter|"
                 r"star wars|nfl|nba|nike|adidas|chanel|gucci|louis|cartier|tiffany|pandora|"
                 r"sexy|adult|erotic|lingerie|knife|gun|weapon|tactical|pepper|taser|"
                 r"medical|vape|cigarette|baby|infant|kids|children|toddler|teether|"
                 r"tattoo|replica|magnetic therapy|weight loss|battery", re.I)
MAX_COST = 6.0
MIN_STOCK = 200
WANT = int(os.environ.get("PICK_COUNT", "58"))


def search(token, kw, page):
    q = urllib.parse.urlencode({
        "keyWord": kw, "page": page, "size": 100, "countryCode": "US",
        "startWarehouseInventory": MIN_STOCK, "endSellPrice": MAX_COST,
        "orderBy": 1, "sort": "desc", "features": "enable_category"})
    res = http("GET", f"{API}/product/listV2?{q}", headers={"CJ-Access-Token": token})
    time.sleep(1.2)
    data = res.get("data") or {}
    items = data.get("content") or data.get("productList") or data.get("list") or []
    if items and isinstance(items[0], dict) and "productList" in items[0]:
        items = [p for block in items for p in block.get("productList", [])]
    return items


def first_price(s):
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(s))]
    return max(nums) if nums else None


def main():
    cfg = json.load(open(os.path.join(HERE, "products.json")))
    ours = [p["name"].lower() for p in cfg["products"]] + [
        n.lower() for n in cfg.get("other_live_names", [])]
    token = cj_token(os.environ["CJ_API_KEY"])
    seen, picks = set(), []
    for kw in KEYWORDS:
        for page in (1, 2):
            items = search(token, kw, page)
            if not items:
                break
            for it in items:
                pid = str(it.get("id") or it.get("pid"))
                name = it.get("nameEn") or it.get("productNameEn") or ""
                cost = first_price(it.get("sellPrice"))
                stock = int(it.get("warehouseInventoryNum") or 0)
                listed = int(it.get("listedNum") or 0)
                if not pid or pid in seen or cost is None or cost > MAX_COST:
                    continue
                seen.add(pid)
                if BAD.search(name) or stock < MIN_STOCK:
                    continue
                if any(w for w in ours if w[:18] and w[:18] in name.lower()):
                    continue
                picks.append({"pid": pid, "name": name, "cost": cost, "stock": stock,
                              "listed": listed, "kw": kw,
                              "price": target_price(cost, cfg, False),
                              "img": it.get("bigImage") or it.get("productImage") or ""})
    # demand first (how many sellers list it), then stock
    picks.sort(key=lambda p: (p["listed"], p["stock"]), reverse=True)
    top = picks[:WANT]
    out = os.path.join(HERE, "data", "candidates.md")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        f.write(f"# Candidates ({len(top)} of {len(picks)} found)\n\n")
        f.write("| # | CJ id | Name | CJ cost | TikTok price | US stock | Listed by | Search |\n")
        f.write("|---|---|---|---|---|---|---|---|\n")
        for i, p in enumerate(top, 1):
            f.write(f"| {i} | {p['pid']} | {p['name'][:70]} | ${p['cost']:.2f} | ${p['price']:.2f} "
                    f"| {p['stock']} | {p['listed']} | {p['kw']} |\n")
    json.dump(top, open(os.path.join(HERE, "data", "candidates.json"), "w"), indent=1)
    print(open(out).read())


if __name__ == "__main__":
    main()
