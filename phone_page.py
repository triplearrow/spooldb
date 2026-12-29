"""The family's phone page: scan a spool's QR code, see its details. See web/README.md."""
import argparse
import hashlib
import hmac
import os
import re
import signal
import sqlite3
import sys
import threading
import time
from collections import deque
from contextlib import closing
from html import escape
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, quote, urlencode
from wsgiref.simple_server import WSGIServer, make_server

from bambu_price import check_bambu_price
from update_amazon_prices import LookupFailed, ServiceFailed, call_serpapi, load_key, words

HERE = Path(__file__).resolve().parent
WEB = HERE / "web"
COOKIE = "spooldb"
SIGNED_IN_S = 365 * 24 * 3600
MIN_PASSCODE = 8
WRONG_TRIES_PER_HOUR = 20  # for everyone together; phones already signed in are unaffected
# Each check uses two or three of the 250 monthly searches shared with Amazon prices.
CHECKS_PER_DAY = 10
CODE = re.compile(r"/s/([0-9A-Fa-f]{10})")

NOTICES = {
    "found": "Price updated.",
    "sold_out": "Price updated. Bambu Lab shows it as out of stock.",
    "not_found": "Couldn't find a price for this exact filament. Bambu Lab may still sell it.",
    "recent": "Already checked in the last 24 hours, so no search was used.",
    "recent_missing": "Already checked in the last 24 hours, and no price was found.",
    "recent_other": "Already checked in the last 24 hours. The price shown is for the other "
                    "version, which was checked later.",
    "limit": "That's enough price checks for today. Try again tomorrow.",
    "failed": "The price check didn't work this time. Try again later.",
    "refused": "The price service refused the check. The monthly searches may be used up.",
    "no_key": "Price checks aren't set up on this server yet.",
}


def h(value):
    return escape(str(value), quote=True)


def money(minor, currency):
    return f"${minor / 100:.2f}" if currency == "USD" else f"{minor / 100:.2f} {currency}"


def span(low, high, unit):
    if low is None and high is None:
        return None
    if low is None:
        return f"up to {high:g}{unit}"
    if high is None:
        return f"from {low:g}{unit}"
    return f"{low:g}{unit}" if low == high else f"{low:g}–{high:g}{unit}"


def facts(rows):
    """A list of label and value, leaving out what isn't known."""
    items = "".join(f"<div><dt>{h(k)}</dt><dd>{h(v)}</dd></div>" for k, v in rows if v)
    return f"<dl>{items}</dl>" if items else '<p class="soft">Nothing recorded yet.</p>'


def swatch(s, extra=""):
    colors = (s["color_hexes"] or "").split(",")
    if colors == [""]:
        return f'<span class="swatch none {extra}"></span>'
    if s["color_pattern"] == "gradient":
        stops = colors
    else:  # equal stripes with hard edges
        n = len(colors)
        stops = [f"{c} {100 * i / n:.4g}% {100 * (i + 1) / n:.4g}%" for i, c in enumerate(colors)]
    paint = colors[0] if len(colors) == 1 else f"linear-gradient(90deg, {', '.join(stops)})"
    return f'<span class="swatch {extra}" style="background:{h(paint)}"></span>'


def layout(title, body):
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{h(title)}</title>
<link rel="stylesheet" href="/style.css">
<script src="/app.js" defer></script>
</head>
<body>
{body}
</body>
</html>"""


def login_page(next_path, error=""):
    message = f'<p class="warn" role="alert">{h(error)}</p>' if error else ""
    return layout("Family filament", f"""<main class="card">
<h1>Family filament</h1>
<p class="soft">Enter the family passcode. This phone stays signed in for a year.</p>
{message}
<form method="post" action="/login">
<input type="hidden" name="next" value="{h(next_path)}">
<label for="passcode">Passcode</label>
<input id="passcode" name="passcode" type="password" autocomplete="current-password" required>
<button>Open</button>
</form>
</main>""")


def library_page(spools, query):
    items = "".join(f"""<li><a href="/s/{s['code']}">{swatch(s, 'small')}
<span>{h(s['brand'])} {h(s['product'])}<small>{h(s['color'])} · {h(s['material'])}{
    ' · ' + h(s['location']) if s['location'] else ''}</small></span>
<span>{s['remaining_g']:.0f} g</span></a></li>""" for s in spools)
    if items:
        listing = f'<ul class="card list">{items}</ul>'
    else:
        listing = f'<p class="card">{"No spools match." if query else "No spools yet."}</p>'
    return layout("Family filament", f"""<header class="head"><h1>Family filament</h1></header>
<form method="get" action="/" role="search" class="card">
<label for="q">Find by name, color, type, place or label code</label>
<input id="q" name="q" type="search" value="{h(query)}">
<button>Find</button>
</form>
<main>{listing}</main>""")


def is_bambu(s):
    # The same test check_bambu_price makes before it spends a search.
    return bool({"bambu", "bambulab"} & set(words(s["brand"]))) and s["diameter_mm"] == 1.75


def store_card(store, s, prefix, extra=""):
    url, minor = s[f"{prefix}_url"], s[f"{prefix}_price_minor"]
    parts = [f"<h2>{h(store)}</h2>"]
    if minor is not None:
        parts.append(f'<p class="price">{h(money(minor, s[prefix + "_currency"]))}</p>')
        parts.append(f'<p class="soft">Checked {h(s[prefix + "_price_checked_on"])}</p>')
    elif url or extra:
        parts.append('<p class="soft">No price checked yet.</p>')
    if s[f"{prefix}_matched_title"]:
        parts.append(f"<p>{h(s[prefix + '_matched_title'])}</p>")
    if prefix == "amazon" and s["amazon_match_kind"] == "similar":
        parts.append('<p class="warn">Similar product. Check it before you buy.</p>')
    if url:
        parts.append(f'<p><a href="{h(url)}" rel="noreferrer">Open at {h(store)}</a></p>')
    return f'<section class="card" id="{prefix}">{"".join(parts)}{extra}</section>' if len(parts) > 1 else ""


def spool_page(s, notice="", refill=None):
    status = f'<p role="status"><strong>{h(NOTICES[notice])}</strong></p>' if notice else ""
    button = ""
    if is_bambu(s):
        def pick(value):
            return " checked" if refill == value else ""
        button = f"""{status}
<form method="post" action="/s/{s['code']}/bambu-price" data-busy="Checking, up to a minute…">
<fieldset><legend>Which one do you want the price of?</legend>
<label><input type="radio" name="refill" value="1" required{pick('1')}> Refill</label>
<label><input type="radio" name="refill" value="0" required{pick('0')}> With spool</label>
</fieldset>
<button>Check Bambu price</button>
</form>"""
    paid = money(s["price_minor"], s["currency"]) if s["price_minor"] is not None else None
    drying = " for ".join(filter(None, [
        f"{s['drying_temp_c']}°C" if s["drying_temp_c"] else None,
        f"{s['drying_hours']:g} hours" if s["drying_hours"] else None]))
    used_up = (f'<p class="warn">Used up or given away on {h(s["archived_on"])}.</p>'
               if s["archived_on"] else "")
    humidity = s["max_humidity_pct"]
    scale = s["expected_scale_g"]
    return layout(f"{s['product']} {s['color']}", f"""<nav><a href="/">All filament</a></nav>
<header class="head">{swatch(s)}
<div><h1>{h(s['color'])}</h1><p>{h(s['brand'])} {h(s['product'])}</p></div></header>
<main>
<section class="card"><h2>{s['remaining_g']:.0f} g left of {s['initial_g']:.0f} g</h2>
<progress max="100" value="{s['remaining_percent']}" aria-label="Filament left"></progress>
{used_up}
{facts([("Where it is", s["location"]),
        ("Weight on a scale", f"{scale:.0f} g with spool" if scale is not None else None)])}
</section>
<section class="card"><h2>Printing and storage</h2>
{facts([("Type", s["material"]),
        ("Nozzle", span(s["nozzle_temp_min_c"], s["nozzle_temp_max_c"], "°C")),
        ("Bed", span(s["bed_temp_min_c"], s["bed_temp_max_c"], "°C")),
        ("Store below", f"{humidity:g}% humidity" if humidity is not None else None),
        ("Dry at", drying),
        ("Last dried", s["last_dried_on"]),
        ("Diameter", f"{s['diameter_mm']:g} mm"),
        ("Color code", " · ".join(filter(None, [
            s["maker_color_code"], *(s["color_hexes"] or "").split(",")])))])}
</section>
{store_card("Bambu Lab", s, "bambu_lab", button)}
{store_card("Amazon", s, "amazon")}
<section class="card"><h2>This spool</h2>
{facts([("Paid", paid), ("Bought from", s["purchased_from"]), ("Bought on", s["purchased_on"]),
        ("Opened", s["opened_on"]), ("Notes", s["notes"]), ("Label code", s["code"])])}
</section>
</main>""")


def safe_next(path):
    """Only ever go to our own pages after signing in."""
    return path if CODE.fullmatch(path) else "/"


class App:
    """The WSGI application. Run one process of it: the sign-in limit is kept in memory."""

    def __init__(self, database, passcode, fetch=None, check=check_bambu_price, clock=time.time):
        if len(passcode) < MIN_PASSCODE:
            raise ValueError(f"the family passcode needs at least {MIN_PASSCODE} characters")
        self.database = Path(database).resolve()
        self.passcode = passcode.encode()
        # Slow to compute, so a stolen cookie doesn't give the passcode away easily.
        # A new passcode signs every phone out.
        self.secret = hashlib.scrypt(self.passcode, salt=b"spooldb cookie", n=2**14, r=8, p=1)
        self.fetch, self.check, self.clock = fetch, check, clock
        self.wrong = deque()
        self.login_lock, self.check_lock = threading.Lock(), threading.Lock()

    def __call__(self, environ, start_response):
        status, headers, body = self.respond(environ)
        body = body.encode()
        headers = [
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            ("Content-Security-Policy",
             "default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self'; "
             "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"),
            ("Referrer-Policy", "same-origin"),
            ("X-Content-Type-Options", "nosniff"),
            ("X-Robots-Tag", "noindex"),
        ] + headers
        start_response(status, headers)
        return [body if environ["REQUEST_METHOD"] != "HEAD" else b""]

    def respond(self, environ):
        path = environ.get("PATH_INFO") or "/"
        method = environ["REQUEST_METHOD"]
        if method not in ("GET", "HEAD", "POST"):
            return self.html("405 Method Not Allowed", layout("Not allowed", "<h1>Not allowed</h1>"))
        if method != "POST" and path in ("/style.css", "/app.js"):
            kind = "text/css" if path.endswith("css") else "text/javascript"
            text = (WEB / path[1:]).read_text(encoding="utf-8")
            return "200 OK", [("Content-Type", f"{kind}; charset=utf-8")], text
        if path == "/login" and method == "POST":
            return self.sign_in(environ)
        if not self.signed_in(environ):
            return self.html("401 Unauthorized", login_page(safe_next(path)))
        if method == "POST":
            match = re.fullmatch(CODE.pattern + "/bambu-price", path)
            return self.bambu_price(environ, match[1].upper()) if match else self.missing()
        query = parse_qs(environ.get("QUERY_STRING", ""))
        if path == "/":
            return self.library(query.get("q", [""])[0].strip()[:100])
        match = CODE.fullmatch(path)
        if match:
            notice = query.get("check", [""])[0]
            return self.spool(match[1].upper(), notice if notice in NOTICES else "",
                              query.get("refill", [None])[0])
        return self.missing()

    @staticmethod
    def html(status, text, headers=()):
        return status, [("Content-Type", "text/html; charset=utf-8"), *headers], text

    def redirect(self, location, headers=()):
        return self.html("303 See Other", "", [("Location", location), *headers])

    def missing(self):
        return self.html("404 Not Found", layout("Not found", """<main class="card">
<h1>No spool here</h1><p>Check the code on the label, or look in the list.</p>
<p><a href="/">All filament</a></p></main>"""))

    @staticmethod
    def form(environ):
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        data = environ["wsgi.input"].read(max(0, min(length, 4096)))
        return {k: v[0] for k, v in parse_qs(data.decode("utf-8", "replace")).items()}

    # Signing in

    def token(self, expires):
        mark = hmac.new(self.secret, str(expires).encode(), hashlib.sha256).hexdigest()
        return f"{expires}.{mark}"

    def signed_in(self, environ):
        try:
            cookie = SimpleCookie(environ.get("HTTP_COOKIE", "")).get(COOKIE)
        except CookieError:
            return False
        expires = cookie.value.partition(".")[0] if cookie else ""
        if not re.fullmatch(r"[0-9]{1,12}", expires):
            return False
        return (hmac.compare_digest(cookie.value.encode(), self.token(int(expires)).encode())
                and int(expires) > self.clock())

    def sign_in(self, environ):
        form = self.form(environ)
        next_path = safe_next(form.get("next", ""))
        now = self.clock()
        with self.login_lock:
            while self.wrong and self.wrong[0] <= now - 3600:
                self.wrong.popleft()
            if len(self.wrong) >= WRONG_TRIES_PER_HOUR:
                return self.html("429 Too Many Requests", login_page(
                    next_path, "Too many wrong tries. Wait an hour, then try again."))
            if not hmac.compare_digest(form.get("passcode", "").strip().encode(), self.passcode):
                self.wrong.append(now)
                return self.html("401 Unauthorized",
                                 login_page(next_path, "That passcode isn't right."))
        https = "https" in (environ.get("wsgi.url_scheme"), environ.get("HTTP_X_FORWARDED_PROTO"))
        cookie = (f"{COOKIE}={self.token(int(now) + SIGNED_IN_S)}; Path=/; Max-Age={SIGNED_IN_S}; "
                  f"HttpOnly; SameSite=Lax{'; Secure' if https else ''}")
        return self.redirect(next_path, [("Set-Cookie", cookie)])

    # Filament

    def connect(self):
        # mode=rw: a wrong path is an error, not a new empty database.
        con = sqlite3.connect(f"file:{quote(self.database.as_posix())}?mode=rw", uri=True)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con

    def library(self, query):
        with closing(self.connect()) as con:
            spools = con.execute("""
                SELECT * FROM spool_details WHERE archived_on IS NULL
                ORDER BY material, brand, product, color, code""").fetchall()
        wanted = query.lower().split()
        fields = ("code", "brand", "product", "color", "material", "location")
        spools = [s for s in spools
                  if all(w in " ".join(s[f] or "" for f in fields).lower() for w in wanted)]
        return self.html("200 OK", library_page(spools, query))

    def spool(self, code, notice="", refill=None):
        with closing(self.connect()) as con:
            s = con.execute("SELECT * FROM spool_details WHERE code = ?", (code,)).fetchone()
        return self.html("200 OK", spool_page(s, notice, refill)) if s else self.missing()

    def bambu_price(self, environ, code):
        refill = self.form(environ).get("refill")
        if refill not in ("0", "1"):
            return self.html("400 Bad Request", layout("Choose one", f"""<main class="card">
<p>Choose refill or with spool first.</p><p><a href="/s/{code}">Back</a></p></main>"""))
        with closing(self.connect()) as con:
            s = con.execute("SELECT * FROM spool_details WHERE code = ?", (code,)).fetchone()
            if s is None or not is_bambu(s):
                return self.missing()
            result = self.run_check(con, code, refill == "1")
        return self.redirect(f"/s/{code}?" + urlencode({"check": result, "refill": refill})
                             + "#bambu_lab")  # so the phone shows the answer, not the top

    def run_check(self, con, code, refill):
        """Check the price unless that would waste a search. Return a NOTICES key."""
        if self.fetch is None:
            return "no_key"
        with self.check_lock:  # one at a time, so two taps can't both pay for a search
            day = "tried_at > strftime('%Y-%m-%d %H:%M:%f', 'now', '-1 day')"
            last = con.execute(f"""
                SELECT l.result, d.bambu_lab_matched_title AS shown
                FROM bambu_lookup l
                JOIN spool s ON s.color_variant_id = l.color_variant_id
                JOIN spool_details d ON d.code = s.code
                WHERE s.code = ? AND l.refill = ? AND {day}""", (code, refill)).fetchone()
            # A check that failed gave no answer, so it may be tried again.
            if last and not last["result"].startswith("failed"):
                if not last["result"].startswith("found"):
                    return "recent_missing"
                return "recent" if last["result"] == f"found: {last['shown']}" else "recent_other"
            total = con.execute(f"SELECT count(*) FROM bambu_lookup WHERE {day}").fetchone()[0]
            if total >= CHECKS_PER_DAY:
                return "limit"
            try:
                found = self.check(con, code, self.fetch, refill=refill)
            except LookupFailed:
                return "failed"
            except ServiceFailed:
                return "refused"
        if found["status"] != "found":
            return "not_found"
        return "sold_out" if found.get("in_stock") is False else "found"


class ThreadingServer(ThreadingMixIn, WSGIServer):
    """Lets others browse while one price check is waiting for its answer."""
    daemon_threads = True


def create_database(path):
    """Create an empty database. A half-made one never appears under the real name."""
    draft = path.with_name(path.name + ".new")
    draft.unlink(missing_ok=True)
    with closing(sqlite3.connect(draft)) as con:
        con.executescript((HERE / "db" / "schema.sql").read_text(encoding="utf-8"))
    draft.rename(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("--host", default="127.0.0.1",
                        help="0.0.0.0 lets other devices on your network connect")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--create", action="store_true",
                        help="create an empty database if the file doesn't exist yet")
    args = parser.parse_args()
    if args.create and not args.database.exists():
        try:
            create_database(args.database)
        except (OSError, sqlite3.Error) as e:
            sys.exit(f"Could not create {args.database}: {e}. "
                     "Check that this program may write to its folder.")
        print(f"Created an empty database at {args.database}")
    if not args.database.is_file():
        sys.exit(f"No database at {args.database}")
    key = load_key()
    fetch = (lambda params: call_serpapi(params, key)) if key else None
    try:
        app = App(args.database, os.environ.get("SPOOLDB_PASSCODE", "").strip(), fetch)
    except ValueError as e:
        sys.exit(f"Set SPOOLDB_PASSCODE: {e}")
    with make_server(args.host, args.port, app, server_class=ThreadingServer) as server:
        print(f"Family filament page: http://{args.host}:{args.port}/")
        # Docker stops a container with SIGTERM, which Python ignores as a container's
        # main program.
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        server.serve_forever()


if __name__ == "__main__":
    main()
