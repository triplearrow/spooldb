# Data model

The database is SQLite: a single file with no server to run, and it still
enforces the links between tables. If Spooldb later needs many people writing at
once, the tables can move to PostgreSQL with small changes.

- [`schema.sql`](schema.sql) defines the tables. Comments marked `GUESS` are
  choices still to confirm.
- [`sample_data.sql`](sample_data.sql) holds made-up rows for trying it out.

Try it with the `sqlite3` command line tool, from the top of the repository:

```sh
sqlite3 sample.db ".read db/schema.sql" ".read db/sample_data.sql" "SELECT * FROM spool_details;"
```

Run the checks, which need only Python 3.8+ with SQLite 3.37+:

```sh
python3 -m unittest discover tests
```
