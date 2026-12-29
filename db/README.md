# Data model

Spooldb keeps track of the filament spools a family owns. Every spool gets a
permanent 10-character `code` for its QR label, and the `spool_details` view
returns everything about a spool from that code.

The database is SQLite: a single file with no server to run, and it still
enforces the links between tables. If Spooldb later needs many people writing at
once, the tables can move to PostgreSQL with small changes.

- [`schema.sql`](schema.sql) defines the tables. Comments marked `GUESS` are
  choices still to confirm.
- [`sample_data.sql`](sample_data.sql) holds made-up rows for trying it out.

The repository is public, so keep your real database out of it. Files ending in
`.db` are ignored by git.

Try it with the `sqlite3` command line tool, from the top of the repository:

```sh
sqlite3 sample.db ".read db/schema.sql" ".read db/sample_data.sql" "SELECT * FROM spool_details;"
```

## Amazon prices

`update_amazon_prices.py` looks up current Amazon prices through
[SerpApi](https://serpapi.com/amazon-product-api), a paid service with a free
plan. It is not run by Amazon. Amazon's own API is only open to affiliates with
[10 qualifying sales in the past 30 days](https://affiliate-program.amazon.com/creatorsapi/docs/en-us/introduction).

```sh
python3 update_amazon_prices.py --setup   # once: creates .env, then paste your key into it
python3 update_amazon_prices.py filament.db --dry-run   # show, save nothing
python3 update_amazon_prices.py filament.db
```

On Windows, type `py` instead of `python3`.

The repository is public, so keep the key out of it: put it only in `.env`, which git
ignores, or in a `SERPAPI_API_KEY` environment variable. The script never prints it.

- A color with an Amazon link gets the price of exactly that product.
- A color without one is searched for. Material, finish, diameter and spool weight
  must match. Among those, the same brand is preferred, then the same product line,
  then the closest color. The link is saved as `similar`, with the brand and Amazon title.
- If a lookup fails or the product has no price, the old price and its date stay.
- Only colors with a spool that is not archived are checked. Each uses one search.
  A run checks at most 8, so one run a day stays within 250 searches a month.

## Bambu Lab prices

`bambu_price.py` looks up one spool's filament in Bambu Lab's own US store, through
SerpApi's Google Shopping results and the same key. Say which version you want:

```sh
python3 bambu_price.py filament.db 0123456789 --refill
python3 bambu_price.py filament.db 0123456789 --with-spool
```

- The seller, product line, color, refill or spool, and weight must all match.
  Otherwise the answer is "not found", and a link saved earlier stays as it was.
  Some are not found even though the store sells them, because Google often lists only
  one version of a color, such as the one with a spool but not the refill.
- Enter the product and color names as the store writes them, such as `PLA Basic`
  and `Jade White`. The color code from the label, such as `10100`, makes a match surer.
- The store link and price are saved, replacing the ones from the last check. The price
  is for one roll, before shipping and discounts for buying several.
- A check uses at most two searches, out of the same 250 a month as the Amazon ones.

Other programs can call `check_bambu_price`. Its description says what it returns.

Run the checks, which need only Python 3.8+ with SQLite 3.37+:

```sh
python3 -m unittest discover tests
```
