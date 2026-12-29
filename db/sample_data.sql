-- SAMPLE DATA. The brands, products and spools are made up, and every number is
-- illustrative, not a manufacturer's specification.
-- Load it into a new test database after schema.sql, never into a real one.
PRAGMA foreign_keys = ON;

BEGIN;

INSERT INTO brand (id, name) VALUES
    (1, 'SAMPLE Brand A'),
    (2, 'SAMPLE Brand B');

INSERT INTO material (id, name, density_g_cm3) VALUES
    (1, 'PLA', 1.24),
    (2, 'PETG', 1.27);

INSERT INTO filament_product
    (id, brand_id, material_id, name, diameter_mm,
     nozzle_temp_min_c, nozzle_temp_max_c, bed_temp_min_c, bed_temp_max_c,
     max_humidity_pct, drying_temp_c, drying_hours, empty_spool_g)
VALUES
    (1, 1, 1, 'SAMPLE Basic PLA', 1.75, 190, 220, 50, 60, 20, 55, 8, 200),
    (2, 1, 2, 'SAMPLE Tough PETG', 1.75, 230, 250, 70, 85, 20, 65, 8, 200),
    (3, 2, 1, 'SAMPLE Silk PLA', 1.75, 200, 230, 50, 60, 20, 55, 8, NULL);

INSERT INTO color_variant (id, product_id, name, color_hex, maker_color_code) VALUES
    (1, 1, 'Black', '#000000', 'SAMPLE-101'),
    (2, 1, 'Red', '#CC0000', 'SAMPLE-102'),
    (3, 2, 'Clear', NULL, NULL),
    (4, 3, 'Gold and Blue', '#D4AF37', NULL);  -- in the catalogue, not owned

-- Makes the last one a dual-color filament: gold and blue.
UPDATE color_variant SET color_pattern = 'side by side' WHERE id = 4;
INSERT INTO extra_color (color_variant_id, position, color_hex) VALUES (4, 2, '#1E4FA3');

INSERT INTO store_link
    (color_variant_id, store, url, price_minor, currency, price_checked_on)
VALUES
    (1, 'Amazon', 'https://example.com/sample-amazon-black', 2199, 'USD', '2026-02-01'),
    (1, 'Bambu Lab', 'https://example.com/sample-bambu-black', NULL, NULL, NULL);

-- Real spools should leave code out, so that the database makes one up.
INSERT INTO spool
    (id, code, color_variant_id, initial_g, remaining_g, empty_spool_g, location,
     purchased_from, purchased_on, opened_on, last_dried_on, archived_on, price_minor, currency, notes)
VALUES
    (1, '00000000A1', 1, 1000, 640, NULL, 'Shelf 1', 'SAMPLE Shop', '2026-01-10', '2026-01-15', '2026-01-20', NULL, 1999, 'USD', 'SAMPLE'),
    (2, '00000000A2', 1, 1000, 1000, NULL, 'Dry box', 'SAMPLE Shop', '2026-01-10', NULL, NULL, NULL, 1999, 'USD', 'SAMPLE: second identical spool'),
    (3, '00000000A3', 3, 750, 0, 180, NULL, NULL, '2025-11-02', '2025-11-03', NULL, '2026-02-01', NULL, NULL, 'SAMPLE: used up');

COMMIT;
