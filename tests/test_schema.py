"""Checks that the schema and sample data load and that the rules hold."""
import sqlite3
import unittest
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "db"


class SchemaTest(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:")
        self.addCleanup(self.con.close)
        for name in ("schema.sql", "sample_data.sql"):
            self.con.executescript((DB / name).read_text(encoding="utf-8"))

    def test_sample_data_is_consistent(self):
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertEqual(self.con.execute("PRAGMA integrity_check").fetchone(), ("ok",))

    def test_spool_details(self):
        rows = self.con.execute(
            "SELECT code, brand, color, remaining_percent, expected_scale_g"
            " FROM spool_details ORDER BY code"
        ).fetchall()
        self.assertEqual(rows, [
            ("00000000A1", "SAMPLE Brand A", "Black", 64.0, 840.0),
            ("00000000A2", "SAMPLE Brand A", "Black", 100.0, 1200.0),
            ("00000000A3", "SAMPLE Brand A", "Clear", 0.0, 180.0),
        ])

    def test_store_links_in_details(self):
        rows = self.con.execute(
            "SELECT amazon_url, amazon_price_minor, bambu_lab_url"
            " FROM spool_details ORDER BY code"
        ).fetchall()
        black = ("https://example.com/sample-amazon-black", 2199,
                 "https://example.com/sample-bambu-black")
        self.assertEqual(rows, [black, black, (None, None, None)])

    def test_new_spools_get_their_own_code(self):
        self.con.executemany(
            "INSERT INTO spool (color_variant_id, initial_g, remaining_g) VALUES (?, 1000, 1000)",
            [(1,)] * 100,
        )
        codes = [row[0] for row in self.con.execute("SELECT code FROM spool WHERE id > 3")]
        self.assertEqual(len(set(codes)), 100)
        for code in codes:
            self.assertRegex(code, r"^[0-9A-F]{10}$")

    def test_catalogue_works_without_spools(self):
        self.con.execute("DELETE FROM spool")
        count = self.con.execute("SELECT count(*) FROM color_variant").fetchone()[0]
        self.assertEqual(count, 4)

    def test_bad_rows_are_rejected(self):
        spool = "INSERT INTO spool (color_variant_id, initial_g, remaining_g{}) VALUES ({})"
        cases = {
            "duplicate brand": "INSERT INTO brand (name) VALUES ('sample brand a')",
            "duplicate color": "INSERT INTO color_variant (product_id, name) VALUES (1, 'black')",
            "bad hex": "INSERT INTO color_variant (product_id, name, color_hex) VALUES (1, 'X', '#GG0000')",
            "temperatures reversed": "UPDATE filament_product SET nozzle_temp_min_c = 300 WHERE id = 1",
            "unknown color variant": spool.format("", "999, 1000, 1000"),
            "more left than when new": spool.format("", "1, 1000, 1001"),
            "negative weight": spool.format("", "1, 1000, -1"),
            "code already used": spool.format(", code", "1, 1000, 1000, '00000000A1'"),
            "malformed code": spool.format(", code", "1, 1000, 1000, 'abc'"),
            "changed code": "UPDATE spool SET code = '00000000FF' WHERE id = 1",
            "second Amazon link": "INSERT INTO store_link (color_variant_id, store, url) VALUES (1, 'amazon', 'https://example.com')",
            "link that is not https": "INSERT INTO store_link (color_variant_id, store, url) VALUES (2, 'Amazon', 'javascript:x')",
            "store price without a date": "INSERT INTO store_link (color_variant_id, store, url, price_minor, currency) VALUES (2, 'Amazon', 'https://example.com', 1, 'USD')",
            "humidity over 100": "UPDATE filament_product SET max_humidity_pct = 101 WHERE id = 1",
            "bad date": spool.format(", opened_on", "1, 1000, 1000, '2026-02-30'"),
            "price without currency": spool.format(", price_minor", "1, 1000, 1000, 1999"),
            "delete a color in use": "DELETE FROM color_variant WHERE id = 1",
        }
        for label, sql in cases.items():
            with self.subTest(label), self.assertRaises(sqlite3.IntegrityError):
                self.con.execute(sql)


if __name__ == "__main__":
    unittest.main()
