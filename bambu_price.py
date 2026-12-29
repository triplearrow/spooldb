"""Look up one filament's price in Bambu Lab's own US store. See db/README.md."""
import argparse
import re
import sqlite3
import sys
import urllib.parse
from datetime import date
from pathlib import Path

from update_amazon_prices import (
    LookupFailed, ServiceFailed, call_serpapi, create_env_file, is_multipack, load_key,
    read_price, weights_g, words)

STORE_HOST = "us.store.bambulab.com"
FORMS = {True: "Refill", False: "Filament with spool"}
# Words in a Google listing's name that do not say which product line it is.
NOISE = {"bambu", "lab", "filament", "refill", "with", "spool", "1kg"}


def line_words(color):
    """The product line as a set of words, so 'Matte PLA' equals 'PLA Matte'."""
    line = set(words(f"{color['material']} {color['product']}")) - NOISE
    # PLA+ recorded with the material PLA is one plastic, not two.
    return {w for w in line if w + "+" not in line}


def parse_title(title):
    """Split a title such as 'PLA Basic - Jade White (10100) / Refill / 1kg', or return None."""
    m = re.fullmatch(r"(.+?) - (.+?)(?:\s*\((\w+)\))?\s*/\s*([^/]+?)\s*/\s*([^/]+)", title.strip())
    return m and dict(zip(("line", "color", "code", "form", "weight"), m.groups()))


def is_exact(title, color, refill):
    """Whether a store title is this filament, in every detail."""
    found = parse_title(title)
    if not found or is_multipack(title):
        return False
    code = (color["maker_color_code"] or "").strip()
    if code and found["code"]:
        same_color = code.lower() == found["code"].lower()
    else:
        same_color = words(found["color"]) == words(color["color"])
    return (same_color
            and set(words(found["line"])) - NOISE == line_words(color)
            and words(found["form"]) == words(FORMS[refill])
            and weights_g(found["weight"]) == {color["initial_g"]})


def choose_listing(results, color, refill):
    """Return the Google listing sold by Bambu Lab that can hold this filament, or None."""
    line, shade = line_words(color), set(words(color["color"]))
    best, best_rank = None, None
    for item in results:
        title = item.get("title") or ""
        if (item.get("source") not in ("Bambu Lab US", "bambulab.com") or is_multipack(title)
                or not item.get("immersive_product_page_token")):
            continue
        have = set(words(title))
        extra = have - NOISE - line
        if not line <= have or not extra <= shade:
            continue
        # A listing that names the wanted form is most likely to open on it.
        rank = ("refill" in have) != refill
        if best is None or rank < best_rank:
            best, best_rank = item, rank
    return best


def exact_offer(product, color, refill):
    """Return Bambu Lab's own offer of this very filament in a Google listing, or None."""
    for offer in product.get("stores") or []:
        parts = urllib.parse.urlsplit(offer.get("link") or "")
        if (parts.scheme == "https" and parts.hostname == STORE_HOST
                and is_exact(offer.get("title") or "", color, refill)):
            return offer
    return None


def clean_url(link):
    """Keep only the part of the link that picks the product and its color and form."""
    parts = urllib.parse.urlsplit(link)
    chosen = urllib.parse.parse_qs(parts.query).get("id")
    if not chosen or not parts.path.startswith("/products/"):
        return None
    return f"https://{STORE_HOST}{parts.path}?{urllib.parse.urlencode({'id': chosen[0]})}"


def look_up(color, refill, fetch):
    """Return the exact filament's price, or None. Uses at most two searches."""
    def search(params):
        try:
            return fetch(params)
        except LookupFailed as e:
            if "hasn't returned any results" in str(e):  # SerpApi's wording for no matches
                return {}
            raise

    code = f" ({color['maker_color_code']})" if color["maker_color_code"] else ""
    # Worded like the store's own titles, which finds its listings most reliably.
    query = (f"Bambu Lab US {color['product']} - {color['color']}{code} / {FORMS[refill]} / "
             f"{color['initial_g'] / 1000:g}kg")
    place = {"gl": "us", "hl": "en"}
    data = search({"engine": "google_shopping", "q": query, "location": "United States", **place})
    listing = choose_listing(data.get("shopping_results") or [], color, refill)
    if listing is None:
        return None
    data = search({"engine": "google_immersive_product", "more_stores": "true",
                   "page_token": listing["immersive_product_page_token"], **place})
    offer = exact_offer(data.get("product_results") or {}, color, refill)
    if offer is None:
        return None
    url, price = clean_url(offer["link"]), read_price(offer, "amazon.com")  # US dollars
    if url is None or price is None:
        return None
    details = " ".join(map(str, offer.get("details_and_offers") or [])).lower()
    in_stock = False if "out of stock" in details else True if "in stock" in details else None
    return {"url": url, "price_minor": price, "currency": "USD", "matched_title": offer["title"],
            "in_stock": in_stock}


def find_color(con, spool_code):
    cursor = con.execute("""
        SELECT c.id, b.name AS brand, m.name AS material, p.name AS product, c.name AS color,
               c.maker_color_code, p.diameter_mm, s.initial_g
        FROM spool s
        JOIN color_variant c ON c.id = s.color_variant_id
        JOIN filament_product p ON p.id = c.product_id
        JOIN brand b ON b.id = p.brand_id
        JOIN material m ON m.id = p.material_id
        WHERE s.code = ?""", (spool_code,))
    row = cursor.fetchone()
    if row is None:
        raise KeyError(spool_code)
    return dict(zip([column[0] for column in cursor.description], row))


def check_bambu_price(con, spool_code, fetch, *, refill, today=None):
    """Price one spool's filament in Bambu Lab's US store and save what is found.

    con needs foreign keys on. fetch(params) returns SerpApi's answer. refill says
    whether to price the refill or the version with a spool. Returns a dict whose
    status is 'found' or 'not_found'. Not finding it leaves the saved link alone.
    Raises KeyError for an unknown code, and LookupFailed or ServiceFailed when the
    price service does not answer.
    """
    color = find_color(con, spool_code)
    refill = bool(refill)
    if not {"bambu", "bambulab"} & set(words(color["brand"])) or color["diameter_mm"] != 1.75:
        return {"status": "not_found"}  # Bambu Lab does not sell it, so spend no search
    found = None
    try:
        found = look_up(color, refill, fetch)
        result = f"found: {found['matched_title']}" if found else "not found"
    except (LookupFailed, ServiceFailed) as e:
        result = f"failed: {e}"
        raise
    finally:
        with con:
            if found:
                con.execute("""
                    INSERT INTO store_link (color_variant_id, store, url, matched_title,
                        price_minor, currency, price_checked_on)
                    VALUES (:id, 'Bambu Lab', :url, :matched_title,
                        :price_minor, :currency, :today)
                    ON CONFLICT (color_variant_id, store) DO UPDATE SET
                        url = excluded.url,
                        match_kind = 'exact',
                        matched_title = excluded.matched_title,
                        price_minor = excluded.price_minor,
                        currency = excluded.currency,
                        price_checked_on = excluded.price_checked_on""",
                            {**found, "id": color["id"],
                             "today": today or date.today().isoformat()})
            con.execute("""
                INSERT INTO bambu_lookup (color_variant_id, refill, tried_at, result)
                VALUES (?, ?, strftime('%Y-%m-%d %H:%M:%f', 'now'), ?)
                ON CONFLICT (color_variant_id, refill) DO UPDATE SET
                    tried_at = excluded.tried_at, result = excluded.result""",
                        (color["id"], refill, result))
    return {"status": "found", **found} if found else {"status": "not_found"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("spool_code")
    form = parser.add_mutually_exclusive_group(required=True)
    form.add_argument("--refill", action="store_true", help="price the refill")
    form.add_argument("--with-spool", action="store_true", help="price the version with a spool")
    args = parser.parse_args()
    key = load_key()
    if not key:
        sys.exit("No SerpApi key found. " + create_env_file())
    if not args.database.is_file():
        sys.exit(f"No database at {args.database}")
    con = sqlite3.connect(args.database)
    con.execute("PRAGMA foreign_keys = ON")
    try:
        found = check_bambu_price(con, args.spool_code.upper(),
                                  lambda params: call_serpapi(params, key), refill=args.refill)
    except KeyError:
        sys.exit(f"No spool with the code {args.spool_code}")
    except (LookupFailed, ServiceFailed) as e:
        sys.exit(str(e))
    finally:
        con.close()
    if found["status"] != "found":
        sys.exit("Not found in Bambu Lab's US store")
    stock = {True: "in stock", False: "out of stock", None: "stock unknown"}[found["in_stock"]]
    print(f"{found['matched_title']}: {found['price_minor'] / 100:.2f} {found['currency']}, "
          f"{stock}\n{found['url']}")


if __name__ == "__main__":
    main()
