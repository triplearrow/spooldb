"""Look up current Amazon prices for the filament you own. See db/README.md."""
import argparse
import http.client
import json
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from decimal import Decimal
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent / ".env"
ENV_STUB = """\
# Your private SerpApi key, from https://serpapi.com/manage-api-key
# Paste it right after the = sign and save. Git ignores this file, so it stays on
# this computer. Do not rename it, share it, or upload it to GitHub.
SERPAPI_API_KEY=
"""

# Amazon site: (currency, symbol its prices are shown with)
SITES = {
    "amazon.com": ("USD", "$"),
    "amazon.ca": ("CAD", "$"),
    "amazon.com.au": ("AUD", "$"),
    "amazon.co.uk": ("GBP", "£"),
    "amazon.de": ("EUR", "€"),
    "amazon.fr": ("EUR", "€"),
    "amazon.it": ("EUR", "€"),
    "amazon.es": ("EUR", "€"),
}
BASIC_COLORS = {
    "black", "white", "gray", "red", "orange", "yellow", "green", "blue", "purple",
    "pink", "brown", "beige", "gold", "silver", "bronze", "copper", "clear",
}
# Words that make a filament a different, differently priced product.
FINISHES = {
    "silk", "matte", "marble", "glow", "wood", "galaxy", "sparkle", "glitter", "rainbow",
    "multicolor", "metallic", "translucent", "cf", "gf", "refill", "sample", "samples",
    "gradient", "bundle",
}
# Words that mark another line of the same material, often at another price.
LINES = {"pro", "hs"}
# Words that can stand right before a color without changing the shade, unlike "Lake" Blue.
NOT_SHADES = {
    "filament", "filaments", "printer", "printing", "material", "materials", "spool", "refill",
    "color", "in", "kg", "g", "mm", "basic", "pro", "plus", "hs", "speed",
} | FINISHES


class LookupFailed(Exception):
    """This color could not be priced. Others may still work."""


class ServiceFailed(Exception):
    """The price service refused us, so there is no point in going on."""


def load_key(env_file=ENV_FILE):
    """Return the key, or None. An environment variable wins over the file."""
    key = os.environ.get("SERPAPI_API_KEY", "").strip()
    if key:
        return key
    try:
        # Notepad can save with a byte order mark, which utf-8-sig drops.
        lines = env_file.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return None
    for line in lines:
        name, _, value = line.partition("=")
        if name.strip() == "SERPAPI_API_KEY":
            return value.strip().strip("\"'") or None
    return None


def create_env_file(env_file=ENV_FILE):
    """Create the file to paste the key into. Never touches one that exists."""
    try:
        with env_file.open("x", encoding="utf-8") as f:
            f.write(ENV_STUB)
    except FileExistsError:
        return f"{env_file} already exists. Put your key after SERPAPI_API_KEY= in it."
    return f"Created {env_file}. Open it and paste your key after SERPAPI_API_KEY="


def call_serpapi(params, key):
    query = urllib.parse.urlencode({**params, "api_key": key})
    try:
        with urllib.request.urlopen(f"https://serpapi.com/search.json?{query}", timeout=60) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429):
            raise ServiceFailed(f"SerpApi refused the request (HTTP {e.code}): "
                                "check the key and the searches left this month") from None
        raise LookupFailed(f"SerpApi error (HTTP {e.code})") from None
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise LookupFailed(f"could not reach SerpApi ({type(e).__name__})") from None
    if data.get("error"):
        # This text is printed and saved, so make sure it never repeats the key.
        raise LookupFailed(f"SerpApi: {data['error']}".replace(key, "[key]"))
    return data


def parse_amazon_url(url):
    """Return (site, product ID) from an Amazon product link."""
    parts = urllib.parse.urlsplit(url)
    site = (parts.hostname or "").lower()
    site = re.sub(r"^(www|smile|m)\.", "", site)
    asin = re.search(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})(?![A-Z0-9])", parts.path, re.I)
    if site not in SITES or not asin:
        raise LookupFailed("not a full Amazon product link: open it and copy the address "
                           "that contains /dp/")
    return site, asin[1].upper()


def read_price(item, site):
    """Return the price in cents, or None if there is none in the site's currency."""
    amount = item.get("extracted_price")
    if not isinstance(amount, (int, float)) or amount <= 0:
        return None
    if SITES[site][1] not in str(item.get("price", "")):
        return None
    return int((Decimal(str(amount)) * 100).quantize(Decimal(1)))


def words(text):
    text = text.lower().replace("grey", "gray")
    text = re.sub(r"carbon[\s-]*fib(?:er|re)", "cf", text)
    text = re.sub(r"glass[\s-]*fib(?:er|re)", "gf", text)
    text = re.sub(r"multi[\s-]+colou?r", "multicolor", text)
    text = re.sub(r"high[\s-]*speed|\bhf\b", "hs", text)
    text = re.sub(r"\b(pla|petg|abs|asa)\s+plus\b", r"\1+", text)
    return re.findall(r"[a-z0-9]+\+?", text)


def contains(haystack, needle):
    """Whether the words of needle appear in haystack, together and in order."""
    n = len(needle)
    return n > 0 and any(haystack[i:i + n] == needle for i in range(len(haystack) - n + 1))


def weights_g(title):
    found = re.findall(r"(\d+(?:\.\d+)?)\s*(kg|g|grams?|kilograms?)\b", title.lower())
    return {float(n) * (1000 if unit.startswith("k") else 1) for n, unit in found}


def is_multipack(title):
    title = title.lower()
    counts = re.findall(r"(\d+)[\s-]*(?:pack|pcs|rolls?|spools?)\b", title)
    counts += re.findall(r"pack of (\d+)", title)
    return any(int(n) > 1 for n in counts) or bool(re.search(r"\d\s*kg\s*[x*×]\s*[2-9]", title))


def is_equivalent(title, color):
    """Same material, finish, diameter and weight, whatever the brand and color."""
    have = words(title)
    described = words(f"{color['material']} {color['product']} {color['color']}")
    material = words(color["material"])
    # PLA+ is not PLA. The plus may be recorded in the product name only.
    plus = [w + "+" for w in material if not w.endswith("+") and w + "+" in described]
    if not contains(have, plus or material):
        return False
    if {w for w in have if w.endswith("+")} != {w for w in described if w.endswith("+")}:
        return False
    if FINISHES & set(have) != FINISHES & set(described):
        return False
    diameters = {float(d) for d in re.findall(r"(\d\.\d+)\s*mm", title.lower())}
    # Titles also give tolerances such as +/- 0.02 mm, which are not diameters.
    diameters = {d for d in diameters if d >= 1}
    if diameters and color["diameter_mm"] not in diameters:
        return False
    return weights_g(title) == {color["initial_g"]} and not is_multipack(title)


def item_brand(item):
    """Return the brand SerpApi gives apart from the title, or ''. Some results lack it."""
    brand = item.get("brand")
    if not isinstance(brand, str):
        return ""
    return re.sub(r"^(?:Visit the (.+) Store|Brand:\s*(.+))$",
                  lambda m: m[1] or m[2], brand.strip())


def starts_with(title, brand):
    brand = words(brand)
    return bool(brand) and words(title)[:len(brand)] == brand


def is_brand(item, brand):
    # In a title, only the start counts: "for Bambu Lab printers" is not Bambu Lab.
    if item_brand(item):
        return contains(words(item_brand(item)), words(brand))
    return starts_with(item.get("title") or "", brand)


def full_title(item):
    """Return the title with the brand in front, so it is clear whose product it is."""
    title, brand = (item.get("title") or "").strip("\ufeff "), item_brand(item)
    return title if not brand or starts_with(title, brand) else f"{brand} {title}".strip()


def color_distance(title, name):
    """0: that color. 1: a shade of it. 2: same basic color. None: another color."""
    have, want = words(title), words(name)
    basic = BASIC_COLORS & set(want)
    if BASIC_COLORS & set(have) != basic:
        return None
    # Look at each part between punctuation, so the word before a color belongs to it.
    parts = [words(part) for part in re.split(r"[,;:|()\[\]/]|\s-\s", title)]
    found = [part[i - 1] if i else None for part in parts for i in range(len(part))
             if part[i:i + len(want)] == want]
    if any(w is None or w in NOT_SHADES or w[0].isdigit() or w.rstrip("+") in
           {"pla", "petg", "abs", "asa", "tpu"} for w in found):
        return 0
    if found:
        return 1
    return 2 if basic else None


def choose_match(results, color, site):
    """Return the closest search result, or None.

    The brand counts most, then the product line, then the exact color: colors of
    one line usually cost the same. Ties go to the result Amazon lists first.
    """
    line = LINES & set(words(f"{color['product']} {color['color']}"))
    best, best_rank = None, None
    for item in results:
        title = item.get("title") or ""
        if not item.get("asin") or read_price(item, site) is None:
            continue
        distance = color_distance(title, color["color"])
        if distance is None or not is_equivalent(title, color):
            continue
        rank = (not is_brand(item, color["brand"]), len(line ^ (LINES & set(words(title)))),
                distance)
        if best is None or rank < best_rank:
            best, best_rank = item, rank
    return best


def look_up(color, site, fetch):
    """Return the store_link values for one color."""
    if color["url"]:
        site, asin = parse_amazon_url(color["url"])
        data = fetch({"engine": "amazon_product", "amazon_domain": site, "asin": asin,
                      "no_cache": "true"})
        item = data.get("product_results") or {}
        if item.get("asin", asin) != asin:
            raise LookupFailed("Amazon returned a different product")
        url, kind = color["url"], color["match_kind"]
    else:
        weight = f"{color['initial_g'] / 1000:g}kg"
        query = (f"{color['brand']} {color['product']} {color['material']} {color['color']} "
                 f"filament {color['diameter_mm']:g}mm {weight}")
        data = fetch({"engine": "amazon", "amazon_domain": site, "k": query, "no_cache": "true"})
        item = choose_match(data.get("organic_results") or [], color, site)
        if item is None:
            raise LookupFailed("no similar product found")
        url, kind = f"https://www.{site}/dp/{item['asin']}", "similar"
    price = read_price(item, site)
    if price is None:
        raise LookupFailed("no price shown, it may be out of stock")
    return {"url": url, "match_kind": kind, "matched_title": full_title(item) or None,
            "price_minor": price, "currency": SITES[site][0]}


def colors_to_check(con, limit):
    # A color bought in several sizes is priced by its newest spool in use.
    return con.execute("""
        SELECT c.id, b.name AS brand, m.name AS material, p.name AS product, c.name AS color,
               p.diameter_mm, l.url, l.match_kind,
               (SELECT s.initial_g FROM spool s
                WHERE s.color_variant_id = c.id AND s.archived_on IS NULL
                ORDER BY s.id DESC LIMIT 1) AS initial_g
        FROM color_variant c
        JOIN filament_product p ON p.id = c.product_id
        JOIN brand b ON b.id = p.brand_id
        JOIN material m ON m.id = p.material_id
        LEFT JOIN store_link l ON l.color_variant_id = c.id AND l.store = 'Amazon'
        LEFT JOIN amazon_lookup a ON a.color_variant_id = c.id
        WHERE EXISTS (SELECT 1 FROM spool s
                      WHERE s.color_variant_id = c.id AND s.archived_on IS NULL)
        ORDER BY a.tried_at, c.id
        LIMIT ?""", (limit,)).fetchall()


def update(con, fetch, limit=8, site="amazon.com", dry_run=False, today=None, out=print):
    """Check up to limit colors. Return how many could not be priced."""
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    today = today or date.today().isoformat()
    failed = 0
    for color in colors_to_check(con, limit):
        label = f"{color['brand']} {color['product']} {color['color']}"
        found = None
        try:
            found = look_up(color, site, fetch)
            result = (f"{found['price_minor'] / 100:.2f} {found['currency']} "
                      f"({found['match_kind']}: {found['matched_title']})")
        except LookupFailed as e:
            failed += 1
            result = f"not updated: {e}"
        out(f"{label}: {result}")
        if dry_run:
            continue
        with con:  # each color is saved on its own, so a later failure loses nothing
            if found:
                con.execute("""
                    INSERT INTO store_link (color_variant_id, store, url, match_kind,
                        matched_title, price_minor, currency, price_checked_on)
                    VALUES (:id, 'Amazon', :url, :match_kind,
                        :matched_title, :price_minor, :currency, :today)
                    ON CONFLICT (color_variant_id, store) DO UPDATE SET
                        matched_title = excluded.matched_title,
                        price_minor = excluded.price_minor,
                        currency = excluded.currency,
                        price_checked_on = excluded.price_checked_on
                    WHERE url = excluded.url""", {**found, "id": color["id"], "today": today})
            con.execute("""
                INSERT INTO amazon_lookup (color_variant_id, tried_at, result)
                VALUES (?, strftime('%Y-%m-%d %H:%M:%f', 'now'), ?)
                ON CONFLICT (color_variant_id) DO UPDATE SET
                    tried_at = excluded.tried_at, result = excluded.result""",
                        (color["id"], result))
    return failed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path, nargs="?")
    parser.add_argument("--setup", action="store_true",
                        help="create the private .env file to paste your key into, then stop")
    parser.add_argument("--limit", type=int, default=8, help="most colors to check (default 8)")
    parser.add_argument("--site", choices=SITES, default="amazon.com",
                        help="where to search for colors without a link (default amazon.com)")
    parser.add_argument("--dry-run", action="store_true",
                        help="show prices without saving them; still uses searches")
    args = parser.parse_args()
    if args.setup:
        print(create_env_file())
        return
    if args.database is None:
        parser.error("name the database file, or use --setup")
    if args.limit < 1:
        parser.error("--limit must be at least 1")
    key = load_key()
    if not key:
        sys.exit("No SerpApi key found. " + create_env_file())
    if not args.database.is_file():
        sys.exit(f"No database at {args.database}")
    con = sqlite3.connect(args.database)
    try:
        failed = update(con, lambda params: call_serpapi(params, key),
                        args.limit, args.site, args.dry_run)
    except ServiceFailed as e:
        sys.exit(str(e))
    finally:
        con.close()
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
