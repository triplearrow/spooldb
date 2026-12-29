-- Spooldb data model, first version. Needs SQLite 3.37 or newer (STRICT tables).
--
--   brand ----+
--             +--> filament_product --> color_variant --> spool
--   material -+
--
-- Everything up to color_variant is the catalogue: things you could buy.
-- spool is the tracker: one row per physical spool you own.
-- Leave spool empty to use this as a catalogue only.
--
-- Comments starting with GUESS mark choices the project owner has not confirmed.
--
-- SQLite only enforces foreign keys when each connection asks for it, so every
-- program that opens the database must run this line too:
PRAGMA foreign_keys = ON;

BEGIN;

CREATE TABLE brand (
    id      INTEGER PRIMARY KEY,
    name    TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK (trim(name) <> ''),
    website TEXT
) STRICT;

-- The generic plastic, such as PLA or PETG.
-- GUESS: filled plastics such as PLA-CF are materials of their own.
CREATE TABLE material (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK (trim(name) <> ''),
    density_g_cm3 REAL CHECK (density_g_cm3 > 0)  -- typical value
) STRICT;

-- One product line from one brand, in any color.
-- GUESS: a line sold in two diameters is two rows, and print temperatures are
-- the same for every color in the line.
CREATE TABLE filament_product (
    id                 INTEGER PRIMARY KEY,
    brand_id           INTEGER NOT NULL REFERENCES brand (id) ON DELETE RESTRICT,
    material_id        INTEGER NOT NULL REFERENCES material (id) ON DELETE RESTRICT,
    name               TEXT NOT NULL COLLATE NOCASE CHECK (trim(name) <> ''),
    diameter_mm        REAL NOT NULL DEFAULT 1.75 CHECK (diameter_mm > 0),
    density_g_cm3      REAL CHECK (density_g_cm3 > 0),  -- NULL: use the material's
    nozzle_temp_min_c  INTEGER CHECK (nozzle_temp_min_c > 0),
    nozzle_temp_max_c  INTEGER CHECK (nozzle_temp_max_c > 0),
    bed_temp_min_c     INTEGER CHECK (bed_temp_min_c >= 0),
    bed_temp_max_c     INTEGER CHECK (bed_temp_max_c >= 0),
    empty_spool_g      REAL CHECK (empty_spool_g >= 0),  -- weight of the bare spool
    CHECK (nozzle_temp_min_c <= nozzle_temp_max_c),
    CHECK (bed_temp_min_c <= bed_temp_max_c),
    UNIQUE (brand_id, name, diameter_mm)
) STRICT;

CREATE INDEX filament_product_material ON filament_product (material_id);

-- One color of one product line.
-- GUESS: one hex value is enough. Leave it NULL for multicolor or unknown.
CREATE TABLE color_variant (
    id         INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES filament_product (id) ON DELETE RESTRICT,
    name       TEXT NOT NULL COLLATE NOCASE CHECK (trim(name) <> ''),
    color_hex  TEXT CHECK (length(color_hex) = 7
                           AND color_hex GLOB '#*'
                           AND substr(color_hex, 2) NOT GLOB '*[^0-9A-Fa-f]*'),
    UNIQUE (product_id, name)
) STRICT;

-- One physical spool. Two identical spools are two rows.
-- GUESS: remaining_g is a running number you overwrite. There is no usage log.
-- GUESS: location is free text, and there is one owner for the whole database.
CREATE TABLE spool (
    id               INTEGER PRIMARY KEY,
    color_variant_id INTEGER NOT NULL REFERENCES color_variant (id) ON DELETE RESTRICT,
    initial_g        REAL NOT NULL CHECK (initial_g > 0),  -- filament only, when new
    remaining_g      REAL NOT NULL CHECK (remaining_g >= 0),  -- filament only, now
    empty_spool_g    REAL CHECK (empty_spool_g >= 0),  -- NULL: use the product's
    location         TEXT,
    purchased_on     TEXT CHECK (date(purchased_on) IS purchased_on),  -- YYYY-MM-DD
    opened_on        TEXT CHECK (date(opened_on) IS opened_on),
    archived_on      TEXT CHECK (date(archived_on) IS archived_on),  -- used up or given away
    price_minor      INTEGER CHECK (price_minor >= 0),  -- in cents or equivalent
    currency         TEXT CHECK (currency GLOB '[A-Z][A-Z][A-Z]'),  -- such as EUR
    notes            TEXT,
    CHECK (remaining_g <= initial_g),
    CHECK ((price_minor IS NULL) = (currency IS NULL))
) STRICT;

CREATE INDEX spool_color_variant ON spool (color_variant_id);

-- Every spool with its catalogue details filled in.
-- expected_scale_g is what the spool should weigh on a scale right now.
CREATE VIEW spool_details AS
SELECT s.id AS spool_id,
       b.name AS brand,
       m.name AS material,
       p.name AS product,
       c.name AS color,
       c.color_hex,
       p.diameter_mm,
       s.initial_g,
       s.remaining_g,
       round(100.0 * s.remaining_g / s.initial_g, 1) AS remaining_percent,
       s.remaining_g + coalesce(s.empty_spool_g, p.empty_spool_g) AS expected_scale_g,
       s.location,
       s.archived_on
FROM spool s
JOIN color_variant c ON c.id = s.color_variant_id
JOIN filament_product p ON p.id = c.product_id
JOIN brand b ON b.id = p.brand_id
JOIN material m ON m.id = p.material_id;

COMMIT;
