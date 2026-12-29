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

## Run it on Unraid

The page runs in a Docker container that only your home network can reach. The image holds
no key, passcode or filament. Those stay in `appdata/spooldb` on the NAS.

**1. Create the folder and the private settings file.** In the Unraid terminal:

```sh
mkdir -p /mnt/user/appdata/spooldb/data
chown 99:100 /mnt/user/appdata/spooldb/data
nano /mnt/user/appdata/spooldb/spooldb.env
```

Put these lines in the file, with your own values straight after each `=` and no quotes.
The passcode needs at least 8 characters. `TZ` is your time zone.

```
SERPAPI_API_KEY=
SPOOLDB_PASSCODE=
TZ=America/New_York
```

Then make the file readable only by you:

```sh
chmod 600 /mnt/user/appdata/spooldb/spooldb.env
```

**2. Build and start it.** Run the same commands again to update it later:

```sh
rm -rf /tmp/spooldb && mkdir /tmp/spooldb &&
wget -qO- https://github.com/triplearrow/spooldb/archive/refs/heads/main.tar.gz |
  tar xz -C /tmp/spooldb --strip-components=1 &&
docker build -t spooldb /tmp/spooldb &&
{ docker rm -f spooldb 2>/dev/null; true; } &&
docker run -d --name spooldb --restart unless-stopped \
  --env-file /mnt/user/appdata/spooldb/spooldb.env \
  -p 8321:8000 -v /mnt/user/appdata/spooldb/data:/data spooldb
```

The first start creates an empty `filament.db` in `appdata/spooldb/data`. Back that folder
up. If the page doesn't open, `docker logs spooldb` says why.

**3. Give it an address.** In your router, reserve the NAS's IP address so it never
changes, then add a DNS entry that points `spooldb.home.arpa` to it. The page is then at
`http://spooldb.home.arpa:8321/`. Try it on every phone before printing any label, because
the address is part of each QR code.

- Avoid `spooldb.local`. Names ending in `.local` are reserved for another lookup method,
  so [Apple devices might not find an ordinary DNS entry](https://support.apple.com/en-qa/101903).
  `home.arpa` is [set aside for home networks](https://www.rfc-editor.org/rfc/rfc8375.html).
- A phone set to use its own DNS service or a VPN may not see your router's entry.
- If your router can't add DNS entries, use the reserved IP address in its place.

Don't forward the port on your router. The page uses plain HTTP, which is meant only for
your home network.

## Hosting it another way

`phone_page.App` is a standard WSGI application, so other Python web servers can run it.
Use a single process, because the count of wrong passcodes is kept in memory.
