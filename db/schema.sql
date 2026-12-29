-- Spooldb data model, first version. Needs SQLite 3.37 or newer (STRICT tables).
--
--   brand ----+
--             +--> filament_product --> color_variant --> spool
--   material -+                              |
--                                            +--> store_link
--
-- spool is the heart of it: one row per physical spool you own, each with a
-- permanent code for its QR label. The other tables describe the filament once,
-- so ten spools of the same filament share one description.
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
    -- Recommended moisture %: the highest relative humidity of the air the
    -- filament should be stored in, not the water inside the plastic.
    max_humidity_pct   REAL CHECK (max_humidity_pct BETWEEN 0 AND 100),
    drying_temp_c      INTEGER CHECK (drying_temp_c > 0),
    drying_hours       REAL CHECK (drying_hours > 0),
    empty_spool_g      REAL CHECK (empty_spool_g >= 0),  -- weight of the bare spool
    CHECK (nozzle_temp_min_c <= nozzle_temp_max_c),
    CHECK (bed_temp_min_c <= bed_temp_max_c),
    UNIQUE (brand_id, name, diameter_mm)
) STRICT;

CREATE INDEX filament_product_material ON filament_product (material_id);

-- One color choice of one product line, as the shop sells it. That can be a single
-- color or a multicolor filament. color_hex is the main or first color, and
-- extra_color holds any others. Leave color_hex NULL if it is unknown.
CREATE TABLE color_variant (
    id         INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES filament_product (id) ON DELETE RESTRICT,
    name       TEXT NOT NULL COLLATE NOCASE CHECK (trim(name) <> ''),
    color_hex  TEXT CHECK (length(color_hex) = 7
                           AND color_hex GLOB '#*'
                           AND substr(color_hex, 2) NOT GLOB '*[^0-9A-Fa-f]*'),
    maker_color_code TEXT,  -- the brand's own code for the color, if it has one
    -- For multicolor filament. 'side by side': the strand has every color at once,
    -- as in dual-color silk. 'gradient': the color changes along the strand.
    -- NULL for a single color, or if not known.
    color_pattern TEXT CHECK (color_pattern IN ('side by side', 'gradient')),
    UNIQUE (product_id, name)
) STRICT;

-- The second and later colors of a multicolor filament, in order.
CREATE TABLE extra_color (
    color_variant_id INTEGER NOT NULL REFERENCES color_variant (id) ON DELETE CASCADE,
    position         INTEGER NOT NULL CHECK (position >= 2),  -- 1 is color_variant.color_hex
    color_hex        TEXT NOT NULL CHECK (length(color_hex) = 7
                                          AND color_hex GLOB '#*'
                                          AND substr(color_hex, 2) NOT GLOB '*[^0-9A-Fa-f]*'),
    PRIMARY KEY (color_variant_id, position)
) STRICT;

-- Where to buy a color again, and what it costs there now.
-- Use the store names 'Amazon' and 'Bambu Lab': spool_details looks for those.
-- GUESS: one link per color and store, whatever the pack size.
-- update_amazon_prices.py refreshes Amazon prices. price_checked_on says how old
-- a price is. match_kind is 'similar' when that script picked the product by
-- searching. After correcting such a link by hand, set it back to 'exact'.
-- bambu_price.py saves Bambu Lab links and prices. Refill and with-spool versions
-- share one row, so matched_title says which of them was checked last.
CREATE TABLE store_link (
    id               INTEGER PRIMARY KEY,
    color_variant_id INTEGER NOT NULL REFERENCES color_variant (id) ON DELETE RESTRICT,
    store            TEXT NOT NULL COLLATE NOCASE CHECK (trim(store) <> ''),
    url              TEXT NOT NULL CHECK (url LIKE 'https://%'),
    price_minor      INTEGER CHECK (price_minor >= 0),  -- in cents or equivalent
    currency         TEXT CHECK (currency GLOB '[A-Z][A-Z][A-Z]'),  -- such as USD
    price_checked_on TEXT CHECK (date(price_checked_on) IS price_checked_on),
    match_kind       TEXT NOT NULL DEFAULT 'exact' CHECK (match_kind IN ('exact', 'similar')),
    matched_title    TEXT,  -- the store's own title for the product, once looked up
    CHECK ((price_minor IS NULL) = (currency IS NULL)),
    CHECK ((price_minor IS NULL) = (price_checked_on IS NULL)),
    UNIQUE (color_variant_id, store)
) STRICT;

-- When each color's Amazon price was last looked up, and how that went. Colors
-- tried longest ago go first, so a failing one cannot use up every lookup.
CREATE TABLE amazon_lookup (
    color_variant_id INTEGER PRIMARY KEY REFERENCES color_variant (id) ON DELETE CASCADE,
    tried_at         TEXT NOT NULL,  -- UTC, YYYY-MM-DD HH:MM:SS.SSS
    result           TEXT NOT NULL
) STRICT;

-- When each color's Bambu Lab price was last looked up, as a refill (1) or with a
-- spool (0), and how that went. Only lookups that used a search are recorded.
CREATE TABLE bambu_lookup (
    color_variant_id INTEGER NOT NULL REFERENCES color_variant (id) ON DELETE CASCADE,
    refill           INTEGER NOT NULL CHECK (refill IN (0, 1)),
    tried_at         TEXT NOT NULL,  -- UTC, YYYY-MM-DD HH:MM:SS.SSS
    result           TEXT NOT NULL,
    PRIMARY KEY (color_variant_id, refill)
) STRICT;

-- One physical spool. Two identical spools are two rows.
-- GUESS: remaining_g is a running number you overwrite. There is no usage log.
-- GUESS: location is free text, and the whole family shares one
-- library, with no separate accounts.
CREATE TABLE spool (
    id               INTEGER PRIMARY KEY,
    -- Goes in the QR code. Filled in by itself: 10 random characters, 0-9 and A-F,
    -- short enough to type by hand if a label is damaged.
    code             TEXT NOT NULL UNIQUE DEFAULT (upper(hex(randomblob(5))))
                     CHECK (length(code) = 10 AND code NOT GLOB '*[^0-9A-F]*'),
    color_variant_id INTEGER NOT NULL REFERENCES color_variant (id) ON DELETE RESTRICT,
    initial_g        REAL NOT NULL CHECK (initial_g > 0),  -- filament only, when new
    remaining_g      REAL NOT NULL CHECK (remaining_g >= 0),  -- filament only, now
    empty_spool_g    REAL CHECK (empty_spool_g >= 0),  -- NULL: use the product's
    location         TEXT,
    purchased_from   TEXT,  -- the shop it came from
    purchased_on     TEXT CHECK (date(purchased_on) IS purchased_on),  -- YYYY-MM-DD
    opened_on        TEXT CHECK (date(opened_on) IS opened_on),
    last_dried_on    TEXT CHECK (date(last_dried_on) IS last_dried_on),
    archived_on      TEXT CHECK (date(archived_on) IS archived_on),  -- used up or given away
    price_minor      INTEGER CHECK (price_minor >= 0),  -- what you paid, in cents
    currency         TEXT CHECK (currency GLOB '[A-Z][A-Z][A-Z]'),  -- such as USD
    notes            TEXT,
    CHECK (remaining_g <= initial_g),
    CHECK ((price_minor IS NULL) = (currency IS NULL))
) STRICT;

CREATE INDEX spool_color_variant ON spool (color_variant_id);

-- A spool's code never changes, because it is printed on a label.
CREATE TRIGGER spool_code_is_permanent
BEFORE UPDATE OF code ON spool
WHEN NEW.code IS NOT OLD.code
BEGIN
    SELECT RAISE(ABORT, 'a spool code cannot be changed');
END;

-- Every spool with its catalogue details filled in: what a page opened by
-- scanning a QR code would show. Look a spool up by its code.
-- expected_scale_g is what the spool should weigh on a scale right now.
-- color_hexes lists every color in order, such as '#D4AF37,#1E4FA3'. For a single
-- color it is the same as color_hex.
CREATE VIEW spool_details AS
SELECT s.code,
       b.name AS brand,
       m.name AS material,
       p.name AS product,
       c.name AS color,
       c.color_hex,
       c.color_hex || coalesce(
           (SELECT ',' || group_concat(color_hex, ',')
            FROM (SELECT e.color_hex FROM extra_color e
                  WHERE e.color_variant_id = c.id ORDER BY e.position)), '') AS color_hexes,
       c.color_pattern,
       c.maker_color_code,
       p.diameter_mm,
       p.nozzle_temp_min_c,
       p.nozzle_temp_max_c,
       p.bed_temp_min_c,
       p.bed_temp_max_c,
       p.max_humidity_pct,
       p.drying_temp_c,
       p.drying_hours,
       s.initial_g,
       s.remaining_g,
       round(100.0 * s.remaining_g / s.initial_g, 1) AS remaining_percent,
       s.remaining_g + coalesce(s.empty_spool_g, p.empty_spool_g) AS expected_scale_g,
       s.location,
       s.purchased_from,
       s.purchased_on,
       s.price_minor,
       s.currency,
       s.opened_on,
       s.last_dried_on,
       s.archived_on,
       amazon.url AS amazon_url,
       amazon.price_minor AS amazon_price_minor,
       amazon.currency AS amazon_currency,
       amazon.price_checked_on AS amazon_price_checked_on,
       amazon.match_kind AS amazon_match_kind,
       amazon.matched_title AS amazon_matched_title,
       bambu.url AS bambu_lab_url,
       bambu.price_minor AS bambu_lab_price_minor,
       bambu.currency AS bambu_lab_currency,
       bambu.price_checked_on AS bambu_lab_price_checked_on,
       bambu.matched_title AS bambu_lab_matched_title,
       s.notes
FROM spool s
JOIN color_variant c ON c.id = s.color_variant_id
JOIN filament_product p ON p.id = c.product_id
JOIN brand b ON b.id = p.brand_id
JOIN material m ON m.id = p.material_id
LEFT JOIN store_link amazon ON amazon.color_variant_id = c.id AND amazon.store = 'Amazon'
LEFT JOIN store_link bambu ON bambu.color_variant_id = c.id AND bambu.store = 'Bambu Lab';

COMMIT;
