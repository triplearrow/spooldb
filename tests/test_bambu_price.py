"""Checks the Bambu Lab price lookup against stand-in SerpApi answers, without the network."""
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bambu_price as bambu  # noqa: E402

CODE = "00000000B1"
TITLE = "PLA Basic - Jade White (10100) / Refill / 1kg"
WITH_SPOOL = "PLA Basic - Jade White (10100) / Filament with spool / 1kg"
URL = "https://us.store.bambulab.com/products/pla-basic-filament?id=404"
COLOR = {"material": "PLA", "product": "PLA Basic", "color": "Jade White",
         "maker_color_code": "10100", "initial_g": 1000.0}


def listing(title="Bambu Lab PLA Basic Filament", source="Bambu Lab US", token="first"):
    return {"title": title, "source": source, "immersive_product_page_token": token}


def product(title=TITLE, price="$14.99", link=URL + "&skr=yes&srsltid=x", stock="In stock online"):
    return {"product_results": {
        "stores": [
            {"name": "Reseller", "title": TITLE, "link": "https://example.com/products/x?id=1",
             "price": "$1.00", "extracted_price": 1.0},
            {"name": "Bambu Lab US", "title": title, "link": link, "price": price,
             "extracted_price": float(price[1:]), "details_and_offers": [stock]}]}}


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.addCleanup(self.con.close)
        for name in ("schema.sql", "sample_data.sql"):
            self.con.executescript((ROOT / "db" / name).read_text(encoding="utf-8"))
        self.con.executescript(f"""
            INSERT INTO brand (id, name) VALUES (9, 'Bambu Lab');
            INSERT INTO filament_product (id, brand_id, material_id, name)
                VALUES (9, 9, 1, 'PLA Basic');
            INSERT INTO color_variant (id, product_id, name, maker_color_code)
                VALUES (9, 9, 'Jade White', '10100');
            INSERT INTO spool (code, color_variant_id, initial_g, remaining_g)
                VALUES ('{CODE}', 9, 1000, 1000);""")
        self.calls = []

    def check(self, *answers, code=CODE, refill=True):
        answers = list(answers)

        def fetch(params):
            self.calls.append(params)
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return bambu.check_bambu_price(self.con, code, fetch, refill=refill, today="2026-12-29")

    def saved(self):
        return self.con.execute(
            "SELECT bambu_lab_url, bambu_lab_price_minor, bambu_lab_currency,"
            " bambu_lab_price_checked_on, bambu_lab_matched_title"
            " FROM spool_details WHERE code = ?", (CODE,)).fetchone()

    def lookups(self):
        return self.con.execute("SELECT color_variant_id, refill, result FROM bambu_lookup"
                                " ORDER BY refill").fetchall()

    def test_found_is_returned_and_saved(self):
        found = self.check({"shopping_results": [listing()]}, product())
        self.assertEqual(found, {"status": "found", "url": URL, "price_minor": 1499,
                                 "currency": "USD", "matched_title": TITLE, "in_stock": True})
        self.assertEqual(self.saved(), (URL, 1499, "USD", "2026-12-29", TITLE))
        self.assertEqual(self.lookups(), [(9, 1, f"found: {TITLE}")])
        self.assertFalse(self.con.in_transaction)

    def test_a_second_check_replaces_the_first(self):
        self.check({"shopping_results": [listing()]}, product())
        self.check({"shopping_results": [listing()]},
                   product(WITH_SPOOL, "$17.99", URL + "5", "Out of stock online"), refill=False)
        self.assertEqual(self.saved(), (URL + "5", 1799, "USD", "2026-12-29", WITH_SPOOL))
        self.assertEqual(len(self.lookups()), 2)

    def test_not_found_keeps_the_saved_link(self):
        self.check({"shopping_results": [listing()]}, product())
        before = self.saved()
        shop = {"shopping_results": [listing()]}
        for answers in (
                [{}],
                [{"shopping_results": [listing(source="MatterHackers")]}],
                [shop, {}],
                [shop, product(link="https://us.store.bambulab.com.example.com/products/x?id=1")],
                [shop, product(link="https://us.store.bambulab.com/products/x")],
                [shop, product("PLA Basic - Black (10101) / Filament with spool / 1kg")],
                [shop, product("PLA Basic - Jade White (10100) / Refill / 0.5kg")],
                [shop, product(WITH_SPOOL)],
                [bambu.LookupFailed("SerpApi: Google hasn't returned any results.")]):
            with self.subTest(answers):
                self.assertEqual(self.check(*answers), {"status": "not_found"})
                self.assertEqual(self.saved(), before)
        self.assertEqual(self.lookups(), [(9, 1, "not found")])

    def test_failure_is_recorded_and_raised(self):
        for error in (bambu.LookupFailed("down"), bambu.ServiceFailed("no searches left")):
            with self.subTest(error), self.assertRaises(type(error)):
                self.check(error)
            self.assertEqual(self.lookups(), [(9, 1, f"failed: {error}")])

    def test_other_brands_and_unknown_codes_use_no_search(self):
        self.assertEqual(self.check(code="00000000A1"), {"status": "not_found"})
        with self.assertRaises(KeyError):
            self.check(code="NOSUCHCODE")
        self.assertEqual((self.calls, self.lookups()), ([], []))


class MatchTest(unittest.TestCase):
    def exact(self, title, refill=True, **changes):
        return bambu.is_exact(title, {**COLOR, **changes}, refill)

    def test_every_detail_counts(self):
        self.assertTrue(self.exact(TITLE))
        self.assertTrue(self.exact(TITLE, maker_color_code=None))
        self.assertTrue(self.exact(WITH_SPOOL, refill=False))
        self.assertFalse(self.exact(TITLE, refill=False))
        for change in ({"initial_g": 500.0}, {"maker_color_code": "10101"},
                       {"maker_color_code": None, "color": "White"}, {"product": "PLA Matte"},
                       {"product": "PLA Silk+"}, {"product": "PLA Basic Gradient"},
                       {"product": "PLA"}):
            self.assertFalse(self.exact(TITLE, **change), change)
        self.assertFalse(self.exact("PLA Basic 10 Pack Black / Filament with spool / 1kg*10"))

    def test_ways_a_product_can_be_named(self):
        for name in ("PLA Basic", "Basic", "Basic PLA", "Bambu PLA Basic", "PLA Basic Filament"):
            self.assertTrue(self.exact(TITLE, product=name), name)
        black = {"color": "Black", "maker_color_code": None}
        self.assertTrue(self.exact("PLA Tough+ - Black (12104) / Refill / 1kg",
                                   product="PLA Tough+", **black))
        self.assertFalse(self.exact("ABS-GF - Black (41101) / Refill / 1kg",
                                    material="ABS", product="ABS", **black))

    def test_listing_choice(self):
        def pick(*titles, refill=True):
            chosen = bambu.choose_listing([listing(t) for t in titles], COLOR, refill)
            return chosen and chosen["title"]
        plain, refill = "Bambu Lab PLA Basic Filament", "Bambu Lab PLA Basic Filament Refill"
        self.assertEqual(pick(plain, refill), refill)
        self.assertEqual(pick(refill, plain, refill=False), plain)
        self.assertIsNone(pick("Bambu Lab PLA Pure Filament", "PLA Basic 10 Pack",
                               "Bambu Lab PLA Basic Ash Gray", "PLA Basic Starter Classic Pack"))


if __name__ == "__main__":
    unittest.main()
