"""Checks the Amazon price lookup against stand-in SerpApi answers, without the network."""
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import update_amazon_prices as prices  # noqa: E402

LINK = "https://www.amazon.com/Some-Name/dp/B000000001/ref=sr_1_1?th=1"
RED = {"brand": "Acme", "material": "PLA", "product": "Basic PLA", "color": "Red",
       "diameter_mm": 1.75, "initial_g": 1000.0}


def item(title, price=19.99, asin="B000000002", shown=None):
    return {"asin": asin, "title": title, "extracted_price": price, "price": shown or f"${price}"}


class UpdateTest(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.addCleanup(self.con.close)
        for name in ("schema.sql", "sample_data.sql"):
            self.con.executescript((ROOT / "db" / name).read_text(encoding="utf-8"))
        self.con.execute("UPDATE store_link SET url = ? WHERE store = 'Amazon'", (LINK,))
        self.con.commit()
        self.calls = []

    def run_update(self, answer, **options):
        def fetch(params):
            self.calls.append(params)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return prices.update(self.con, fetch, today="2026-12-29", out=lambda _: None, **options)

    def link(self, color=1):
        row = self.con.execute(
            "SELECT url, price_minor, currency, price_checked_on, match_kind FROM store_link"
            " WHERE store = 'Amazon' AND color_variant_id = ?", (color,)).fetchone()
        return row and tuple(row)

    def test_exact_link(self):
        self.assertEqual(self.run_update({"product_results": item("X", 18.29, "B000000001")}), 0)
        self.assertEqual(self.calls[0]["asin"], "B000000001")
        self.assertEqual(len(self.calls), 1)  # not the archived spool or unowned colors
        self.assertEqual(self.link(), (LINK, 1829, "USD", "2026-12-29", "exact"))

    def test_failures_keep_the_old_price(self):
        before = self.link()
        for answer in ({"product_results": {"asin": "B000000001", "title": "X"}},
                       {"product_results": item("X", 18, "B000000001", shown="€18")},
                       {"product_results": item("X", 18, "B000000009")},
                       prices.LookupFailed("down")):
            with self.subTest(answer):
                self.assertEqual(self.run_update(answer), 1)
                self.assertEqual(self.link(), before)

    def test_dry_run_saves_nothing(self):
        before = self.link()
        self.run_update({"product_results": item("X", 5, "B000000001")}, dry_run=True)
        self.assertEqual(self.link(), before)
        self.assertEqual(self.con.execute("SELECT count(*) FROM amazon_lookup").fetchone()[0], 0)

    def test_similar_product_is_saved_then_followed(self):
        self.con.execute("DELETE FROM store_link WHERE store = 'Amazon'")
        title = "SAMPLE Brand A PLA Filament 1.75mm Black 1kg"
        self.run_update({"organic_results": [item(title)]})
        self.assertEqual(self.calls[0]["engine"], "amazon")
        url = "https://www.amazon.com/dp/B000000002"
        self.assertEqual(self.link(), (url, 1999, "USD", "2026-12-29", "similar"))
        self.run_update({"product_results": item(title, 17.5)})
        self.assertEqual(self.calls[1]["asin"], "B000000002")
        self.assertEqual(self.link(), (url, 1750, "USD", "2026-12-29", "similar"))
        shown = self.con.execute("SELECT amazon_match_kind, amazon_matched_title"
                                 " FROM spool_details WHERE code = '00000000A1'").fetchone()
        self.assertEqual(tuple(shown), ("similar", title))

    def test_failing_color_does_not_block_others(self):
        self.con.execute("INSERT INTO spool (color_variant_id, initial_g, remaining_g)"
                         " VALUES (2, 1000, 1000)")
        for _ in range(2):
            self.run_update(prices.LookupFailed("down"), limit=1)
        self.assertEqual([c["engine"] for c in self.calls], ["amazon_product", "amazon"])


class KeyTest(unittest.TestCase):
    def test_errors_never_contain_the_key(self):
        key = "SECRET123"
        url = f"https://serpapi.com/search.json?api_key={key}"
        answers = [io.BytesIO(json.dumps({"error": f"bad key {key}"}).encode()),
                   urllib.error.HTTPError(url, 401, key, {}, None),
                   urllib.error.HTTPError(url, 500, key, {}, None),
                   urllib.error.URLError(url)]
        for answer in answers:
            with self.subTest(answer), mock.patch("urllib.request.urlopen", side_effect=[answer]):
                with self.assertRaises((prices.LookupFailed, prices.ServiceFailed)) as caught:
                    prices.call_serpapi({"engine": "amazon"}, key)
                self.assertNotIn(key, str(caught.exception))


class EnvFileTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.env = Path(folder.name) / ".env"
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("SERPAPI_API_KEY", None)

    def test_stub_has_no_key_and_is_never_overwritten(self):
        self.assertIsNone(prices.load_key(self.env))
        prices.create_env_file(self.env)
        self.assertIsNone(prices.load_key(self.env))
        filled = self.env.read_text(encoding="utf-8").replace("KEY=", "KEY=abc")
        self.env.write_text(filled, encoding="utf-8")
        self.assertNotIn("abc", prices.create_env_file(self.env))
        self.assertEqual(prices.load_key(self.env), "abc")

    def test_ways_a_key_can_be_written(self):
        for text in ("SERPAPI_API_KEY=abc", "\ufeffSERPAPI_API_KEY = abc \r\n",
                     "SERPAPI_API_KEY='abc'\n"):
            with self.subTest(text):
                self.env.write_bytes(text.encode("utf-8"))
                self.assertEqual(prices.load_key(self.env), "abc")
        os.environ["SERPAPI_API_KEY"] = "other"
        self.assertEqual(prices.load_key(self.env), "other")

    def test_git_ignores_the_file(self):
        if not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        done = subprocess.run(["git", "check-ignore", "-q", ".env"], cwd=ROOT)
        self.assertEqual(done.returncode, 0)


class MatchTest(unittest.TestCase):
    def pick(self, *titles, color=RED):
        results = [item(t, asin=f"B{i:09d}") for i, t in enumerate(titles)]
        match = prices.choose_match(results, color, "amazon.com")
        return match and match["title"]

    def test_same_brand_wins_over_a_more_relevant_other_brand(self):
        ours = "Acme PLA 3D Printer Filament, 1.75mm +/- 0.02 mm, 1 kg (2.2 lbs), Red"
        self.assertEqual(self.pick("Other PLA Filament 1.75mm 1kg Red", ours), ours)

    def test_falls_back_to_another_brand(self):
        other = "Other PLA Filament 1.75mm 1000g Red"
        self.assertEqual(self.pick(other), other)

    def test_different_products_are_not_matches(self):
        for title in ("Acme PETG Filament 1.75mm 1kg Red", "Acme PLA+ Filament 1.75mm 1kg Red",
                      "Acme Silk PLA Filament 1.75mm 1kg Red",
                      "Acme PLA Carbon Fiber Filament 1.75mm 1kg Red",
                      "Acme PLA-CF Filament 1.75mm 1kg Red",
                      "Acme PLA Filament 2.85mm 1kg Red", "Acme PLA Filament 1.75mm 250g Red",
                      "Acme PLA Filament 1.75mm 1kg Red, 2 Pack",
                      "Acme PLA Filament 1.75mm 1kg Red (Pack of 4)",
                      "Acme PLA Filament 1.75mm 1kg Blue", "Acme PLA Filament 1.75mm Red",
                      "Other PLA Filament 1.75mm 1kg Red and Blue"):
            with self.subTest(title):
                self.assertIsNone(self.pick(title))

    def pick_live(self, brand, product, color, results, material="PLA"):
        """results are (brand field, title), as live answers give them."""
        spool = {**RED, "brand": brand, "product": product, "color": color, "material": material}
        items = [{**item(title, asin=f"B{i:09d}"), **({"brand": b} if b else {})}
                 for i, (b, title) in enumerate(results)]
        match = prices.choose_match(items, spool, "amazon.com")
        return match and prices.full_title(match)

    def test_brand_in_its_own_field(self):
        results = [("HATCHBOX", "1.75mm Gray Blue PETG 3D Printer Filament, 1 KG Spool"),
                   ("HATCHBOX", "1.75mm Lake Blue High Speed PETG 3D Printer Filament, 1 kg Spool"),
                   ("SUNLU", "PETG Filament 1.75mm,1kg,Klein Blue"),
                   ("POLYMAKER", "PETG Filament 1.75mm, 1KG, Black"),
                   ("POLYMAKER", "PETG Filament 1.75mm, 1KG, Blue")]
        for brand, expected in (
                ("Polymaker", "POLYMAKER PETG Filament 1.75mm, 1KG, Blue"),
                ("Hatchbox", "HATCHBOX 1.75mm Lake Blue High Speed PETG 3D Printer Filament,"
                             " 1 kg Spool"),
                ("Unlisted", "POLYMAKER PETG Filament 1.75mm, 1KG, Blue")):
            with self.subTest(brand):
                self.assertEqual(self.pick_live(brand, "PETG", "Blue", results, "PETG"), expected)

    def test_same_line_beats_exact_color_name(self):
        cold = "PLA+ Filament 1.75mm, 3D Printer Filament PLA Plus, 1KG Spool (2.2 LBS), Cold White"
        results = [("eSUN", "PLA PRO (PLA+) 3D Printer Filament, 1kg, 1.75mm, Cool White"),
                   ("eSUN", cold), (None, "\ufeffeSUN PLA Basic Filament 1.75mm 1KG Cool White")]
        self.assertEqual(self.pick_live("eSUN", "PLA+", "Cool White", results), f"eSUN {cold}")
        self.assertEqual(self.pick_live("eSUN", "PLA Basic", "Cool White", results),
                         "eSUN PLA Basic Filament 1.75mm 1KG Cool White")

    def test_plain_pla_is_not_pla_plus(self):
        results = [("SUNLU", "PLA Plus Filament 1.75mm Black 1KG"),
                   ("OVERTURE", "PLA Plus (PLA+) 3D Printer Filament 1.75mm, 1kg Black")]
        self.assertIsNone(self.pick_live("OVERTURE", "PLA", "Black", results))

    def test_made_for_a_brand_is_not_that_brand(self):
        results = [(None, "PLA Filament 1.75mm 1KG for Bambu Lab X1, Jade White"),
                   ("Bambu Lab", "PLA 3D Printer Filament 1.75mm RFID 1kg with Spool, Jade White")]
        self.assertEqual(self.pick_live("Bambu Lab", "PLA Basic", "Jade White", results),
                         "Bambu Lab PLA 3D Printer Filament 1.75mm RFID 1kg with Spool, Jade White")

    def test_plus_and_grey(self):
        color = {**RED, "material": "PLA+", "product": "PLA+", "color": "Gray"}
        title = "Acme PLA+ Filament 1.75mm 1kg Grey"
        self.assertEqual(self.pick("Acme PLA Filament 1.75mm 1kg Grey", title, color=color), title)

    def test_links(self):
        self.assertEqual(prices.parse_amazon_url("https://amazon.co.uk/gp/product/b000000001"),
                         ("amazon.co.uk", "B000000001"))
        for url in ("https://a.co/d/abc", "https://amazon.com.evil.example/dp/B000000001",
                    "https://www.amazon.com/s?k=pla"):
            with self.subTest(url), self.assertRaises(prices.LookupFailed):
                prices.parse_amazon_url(url)


if __name__ == "__main__":
    unittest.main()
