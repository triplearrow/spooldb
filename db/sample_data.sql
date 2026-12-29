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
     nozzle_temp_min_c, nozzle_temp_max_c, bed_temp_min_c, bed_temp_max_c, empty_spool_g)
VALUES
    (1, 1, 1, 'SAMPLE Basic PLA', 1.75, 190, 220, 50, 60, 200),
    (2, 1, 2, 'SAMPLE Tough PETG', 1.75, 230, 250, 70, 85, 200),
    (3, 2, 1, 'SAMPLE Silk PLA', 1.75, 200, 230, 50, 60, NULL);

INSERT INTO color_variant (id, product_id, name, color_hex) VALUES
    (1, 1, 'Black', '#000000'),
    (2, 1, 'Red', '#CC0000'),
    (3, 2, 'Clear', NULL),
    (4, 3, 'Gold', '#D4AF37');  -- in the catalogue, not owned

INSERT INTO spool
    (id, color_variant_id, initial_g, remaining_g, empty_spool_g, location,
     purchased_on, opened_on, archived_on, price_minor, currency, notes)
VALUES
    (1, 1, 1000, 640, NULL, 'Shelf 1', '2026-01-10', '2026-01-15', NULL, 1999, 'EUR', 'SAMPLE'),
    (2, 1, 1000, 1000, NULL, 'Dry box', '2026-01-10', NULL, NULL, 1999, 'EUR', 'SAMPLE: second identical spool'),
    (3, 3, 750, 0, 180, NULL, '2025-11-02', '2025-11-03', '2026-02-01', NULL, NULL, 'SAMPLE: used up');

COMMIT;
