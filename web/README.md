# Phone page

`phone_page.py` is a small website for the family's phones:

- `/s/<code>` shows one spool. A QR label will hold this address with the spool's code.
- `/` lists the spools in use, with a search box.
- Bambu Lab filament has a **Check Bambu price** button for the refill or the version
  with a spool.

## Try it on your own computer

It needs only Python 3.8+ with SQLite 3.37+. Choose a passcode of at least 8 characters.

```sh
SPOOLDB_PASSCODE='your family passcode' python3 phone_page.py filament.db
```

In Windows PowerShell:

```powershell
$env:SPOOLDB_PASSCODE = 'your family passcode'
py phone_page.py filament.db
```

Then open <http://127.0.0.1:8000/>. This address works only on that computer. Don't put
the page on the internet without HTTPS, because the passcode would be readable on the way.

## What keeps it private

- Every page asks for the family passcode once, then that phone stays signed in for a
  year. Changing the passcode signs every phone out.
- After 20 wrong passcodes in an hour, nobody new can sign in until the hour is up.
- The SerpApi key is read on the server, as in [the price lookups](../db/README.md), and
  is never sent to a phone. Keep the key, passcode and database out of this repository.

## What limits the searches

The searches are shared with the Amazon prices, 250 a month on the free plan.

- The same color and version is searched for at most once in 24 hours, unless the check failed.
- All phones together can check 10 color versions in 24 hours.

## Hosting

`phone_page.App` is a standard WSGI application, so other Python web servers can run it.
Use a single process, because the count of wrong passcodes is kept in memory.
