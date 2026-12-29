import io
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import phone_page  # noqa: E402
from bambu_price import check_bambu_price  # noqa: E402
from update_amazon_prices import LookupFailed, ServiceFailed  # noqa: E402

PASSCODE = "correct horse"
SPOOL = "/s/00000000A1"
CHECK = SPOOL + "/bambu-price"
KEY = "very-private-key"


class PhonePage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "test.db"
        self.sql((ROOT / "db/schema.sql").read_text() + (ROOT / "db/sample_data.sql").read_text()
                 + "UPDATE brand SET name = 'Bambu Lab' WHERE id = 1;")
        self.now = 1_800_000_000
        self.checks = []
        self.outcome = {"status": "found", "in_stock": True}
        self.app = phone_page.App(self.db, PASSCODE, lambda params: KEY, self.check,
                                  lambda: self.now)
        self.cookie = ""

    def sql(self, script):
        with closing(sqlite3.connect(self.db)) as con:
            con.executescript(script)

    def check(self, con, code, fetch, *, refill):
        self.checks.append((code, refill))
        failed = isinstance(self.outcome, Exception)
        if not failed and self.outcome["status"] == "found":
            title = f"PLA / {'Refill' if refill else 'With spool'}"
            self.sql(f"UPDATE store_link SET matched_title = '{title}' WHERE id = 2;")
            result = f"found: {title}"
        else:
            result = "failed: x" if failed else "not found"
        with con:
            con.execute("""
                INSERT INTO bambu_lookup (color_variant_id, refill, tried_at, result)
                VALUES ((SELECT color_variant_id FROM spool WHERE code = ?), ?,
                        strftime('%Y-%m-%d %H:%M:%f', 'now'), ?)
                ON CONFLICT DO UPDATE SET tried_at = excluded.tried_at,
                    result = excluded.result""", (code, refill, result))
        if failed:
            raise self.outcome
        return self.outcome

    def ask(self, path, form=None, **extra):
        path, _, query = path.partition("#")[0].partition("?")
        body = urlencode(form or {}).encode()
        seen = {}

        def start(status, headers):
            seen.update(status=int(status[:3]), headers=dict(headers))
        environ = {"REQUEST_METHOD": "GET" if form is None else "POST", "PATH_INFO": path,
                   "QUERY_STRING": query, "CONTENT_LENGTH": str(len(body)),
                   "wsgi.input": io.BytesIO(body), "wsgi.url_scheme": "http",
                   "HTTP_COOKIE": self.cookie, **extra}
        text = b"".join(self.app(environ, start)).decode()
        return seen["status"], seen["headers"], text

    def sign_in(self):
        _, headers, _ = self.ask("/login", {"passcode": PASSCODE})
        self.cookie = headers["Set-Cookie"].partition(";")[0]

    def test_strangers_see_nothing_and_cannot_spend_searches(self):
        for path, form in (("/", None), (SPOOL, None), (CHECK, {"refill": "1"})):
            status, _, text = self.ask(path, form)
            self.assertEqual(status, 401)
            self.assertNotIn("SAMPLE", text)
        self.assertEqual(self.checks, [])

    def test_signing_in_opens_the_scanned_spool(self):
        self.assertIn(f'value="{SPOOL}"', self.ask(SPOOL)[2])
        status, headers, _ = self.ask("/login", {"passcode": PASSCODE, "next": SPOOL})
        self.assertEqual((status, headers["Location"]), (303, SPOOL))
        self.assertIn("HttpOnly; SameSite=Lax", headers["Set-Cookie"])
        self.assertNotIn("Secure", headers["Set-Cookie"])
        _, headers, _ = self.ask("/login", {"passcode": PASSCODE},
                                 HTTP_X_FORWARDED_PROTO="https")
        self.assertIn("Secure", headers["Set-Cookie"])

    def test_signing_in_never_leads_to_another_site(self):
        for target in ("https://evil.example", "//evil.example", SPOOL + "\r\nX: y"):
            _, headers, _ = self.ask("/login", {"passcode": PASSCODE, "next": target})
            self.assertEqual(headers["Location"], "/")

    def test_bad_cookies_are_refused(self):
        self.sign_in()
        good = self.cookie
        self.assertEqual(self.ask("/")[0], 200)
        later = str(int(good.partition("=")[2].partition(".")[0]) + 1)
        for cookie in ("spooldb=", "spooldb=1.x", "spooldb=\u00b2.x", "spooldb=" + later + "."
                       + good.partition(".")[2]):
            self.cookie = cookie
            self.assertEqual(self.ask("/")[0], 401, cookie)
        self.cookie = good
        self.now += phone_page.SIGNED_IN_S
        self.assertEqual(self.ask("/")[0], 401)

    def test_guessing_the_passcode_is_limited(self):
        for _ in range(phone_page.WRONG_TRIES_PER_HOUR):
            self.assertEqual(self.ask("/login", {"passcode": "wrong"})[0], 401)
        self.assertEqual(self.ask("/login", {"passcode": PASSCODE})[0], 429)
        self.now += 3601
        self.assertEqual(self.ask("/login", {"passcode": PASSCODE})[0], 303)

    def test_new_database_opens_as_an_empty_list(self):
        self.app.database = self.db.with_name("new.db")
        phone_page.create_database(self.app.database)
        self.sign_in()
        self.assertIn("No spools yet.", self.ask("/")[2])
        self.assertEqual([p.name for p in self.db.parent.glob("*.new")], [])

    def test_short_passcode_is_refused(self):
        with self.assertRaises(ValueError):
            phone_page.App(self.db, "")

    def test_spool_page_shows_the_details(self):
        self.sign_in()
        status, headers, text = self.ask(SPOOL.lower())
        self.assertEqual(status, 200)
        for part in ("640 g left of 1000 g", "190–220°C", "20% humidity", "$19.99", "$21.99",
                     "SAMPLE Shop", "SAMPLE-101", "840 g with spool", "Check Bambu price"):
            self.assertIn(part, text)
        self.assertNotIn(KEY, text)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(self.ask("/s/FFFFFFFFFF")[0], 404)

    def test_every_sample_spool_opens_even_with_details_missing(self):
        self.sign_in()
        self.assertIn("Used up", self.ask("/s/00000000A3")[2])
        self.assertEqual(self.ask("/s/00000000A2")[0], 200)

    def test_swatch_shows_every_color(self):
        self.sql("INSERT INTO extra_color (color_variant_id, position, color_hex) "
                 "VALUES (1, 2, '#1E4FA3');")
        self.sign_in()
        stripes = "linear-gradient(90deg, #000000 0% 50%, #1E4FA3 50% 100%)"
        for path in (SPOOL, "/"):
            self.assertIn(stripes, self.ask(path)[2])
        self.assertIn("#000000 · #1E4FA3", self.ask(SPOOL)[2])
        self.sql("UPDATE color_variant SET color_pattern = 'gradient' WHERE id = 1;")
        self.assertIn("linear-gradient(90deg, #000000, #1E4FA3)", self.ask(SPOOL)[2])

    def test_text_from_the_database_cannot_add_markup(self):
        self.sql("UPDATE spool SET notes = '<script>x</script>', location = '\"><b>';")
        self.sign_in()
        for path in (SPOOL, "/", "/?q=%3Cscript%3E"):
            text = self.ask(path)[2]
            self.assertNotIn("<script>", text)
            self.assertNotIn('"><b>', text)

    def test_library_finds_spools_in_use(self):
        self.sign_in()
        text = self.ask("/")[2]
        self.assertIn("00000000A1", text)
        self.assertNotIn("00000000A3", text)
        text = self.ask("/?q=black+dry")[2]
        self.assertNotIn("00000000A1", text)
        self.assertIn("00000000A2", text)

    def test_button_only_for_bambu_filament(self):
        self.sql("UPDATE brand SET name = 'Other' WHERE id = 1;")
        self.sign_in()
        self.assertNotIn("Check Bambu price", self.ask(SPOOL)[2])
        self.assertEqual(self.ask(CHECK, {"refill": "1"})[0], 404)
        self.assertEqual(self.checks, [])

    def test_button_checks_the_chosen_form_and_says_how_it_went(self):
        self.sign_in()
        for refill, outcome, notice in (
                ("1", {"status": "found", "in_stock": None}, "found"),
                ("0", {"status": "found", "in_stock": False}, "sold_out"),
                ("0", {"status": "not_found"}, "not_found"),
                ("0", LookupFailed("x"), "failed"),
                ("0", ServiceFailed("x"), "refused")):
            self.sql("DELETE FROM bambu_lookup;")
            self.outcome = outcome
            status, headers, _ = self.ask(CHECK, {"refill": refill})
            self.assertEqual(status, 303)
            self.assertEqual(headers["Location"], f"{SPOOL}?check={notice}&refill={refill}#bambu_lab")
            self.assertEqual(self.checks[-1], ("00000000A1", refill == "1"))
            self.assertIn(phone_page.h(phone_page.NOTICES[notice]),
                          self.ask(headers["Location"])[2])
        self.assertEqual(self.ask(CHECK, {})[0], 400)

    def test_repeat_checks_use_no_searches(self):
        self.sign_in()
        self.ask(CHECK, {"refill": "1"})
        # The same color on another spool shares the price, so it counts as a repeat.
        for path in (CHECK, "/s/00000000A2/bambu-price"):
            self.assertIn("check=recent", self.ask(path, {"refill": "1"})[1]["Location"])
        self.assertEqual(len(self.checks), 1)
        self.ask(CHECK, {"refill": "0"})
        self.assertEqual(len(self.checks), 2)
        self.assertIn("check=recent_other", self.ask(CHECK, {"refill": "1"})[1]["Location"])
        self.sql("UPDATE bambu_lookup SET tried_at = '2020-01-01 00:00:00.000';")
        self.ask(CHECK, {"refill": "1"})
        self.assertEqual(len(self.checks), 3)

    def test_repeat_after_no_answer(self):
        self.sign_in()
        self.outcome = LookupFailed("x")
        self.ask(CHECK, {"refill": "1"})
        self.outcome = {"status": "not_found"}
        self.assertIn("check=not_found", self.ask(CHECK, {"refill": "1"})[1]["Location"])
        self.assertIn("check=recent_missing", self.ask(CHECK, {"refill": "1"})[1]["Location"])
        self.assertEqual(len(self.checks), 2)

    def test_with_the_real_price_check(self):
        self.sql("""
            UPDATE filament_product SET name = 'PLA Basic' WHERE id = 1;
            UPDATE color_variant SET name = 'Jade White', maker_color_code = '10100'
            WHERE id = 1;""")
        title = "PLA Basic - Jade White (10100) / Refill / 1kg"
        link = "https://us.store.bambulab.com/products/pla-basic-filament?id=1"
        answers = {
            "google_shopping": {"shopping_results": [{
                "title": "Bambu Lab PLA Basic Refill", "source": "Bambu Lab US",
                "immersive_product_page_token": "t"}]},
            "google_immersive_product": {"product_results": {"stores": [{
                "title": title, "link": link, "price": "$14.99", "extracted_price": 14.99}]}}}
        self.app.fetch = lambda params: answers[params["engine"]]
        self.app.check = check_bambu_price
        self.sign_in()
        _, headers, _ = self.ask(CHECK, {"refill": "1"})
        self.assertIn("check=found", headers["Location"])
        text = self.ask(headers["Location"])[2]
        for part in ("$14.99", title, link):
            self.assertIn(part, text)

    def test_daily_limit(self):
        self.sign_in()
        self.app.fetch = None
        self.assertIn("check=no_key", self.ask(CHECK, {"refill": "1"})[1]["Location"])
        self.app.fetch = lambda params: KEY
        self.sql("".join(f"""
            INSERT INTO color_variant (id, product_id, name) VALUES ({i}, 1, 'c{i}');
            INSERT INTO bambu_lookup VALUES ({i}, 1, strftime('%Y-%m-%d %H:%M:%f', 'now'), 'x');"""
                         for i in range(100, 100 + phone_page.CHECKS_PER_DAY)))
        self.assertIn("check=limit", self.ask(CHECK, {"refill": "1"})[1]["Location"])
        self.assertEqual(self.checks, [])


if __name__ == "__main__":
    unittest.main()
