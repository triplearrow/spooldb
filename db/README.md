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

Run the checks, which need only Python 3.8+ with SQLite 3.37+:

```sh
python3 -m unittest discover tests
```
