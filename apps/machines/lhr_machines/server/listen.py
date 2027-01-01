"""The two HTTP servers: the site with its API, and the address where the machines send to."""

import functools
import gzip
import hashlib
import http.server
import importlib.resources
import re
import sys
import threading
import time
import urllib.parse

from ..contract import Invalid
from . import ingest
from .access import Refused
from .store import dump
from .view import NotFound

# The tunnel keeps a connection open for 90 s. If we close it first, it sends a request into the closed one.
IDLE = 120
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2",
         ".txt": "text/plain; charset=utf-8", ".json": "application/json", ".webmanifest": "application/manifest+json"}
SECURITY = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                               "font-src 'self'; connect-src 'self'; manifest-src 'self'; base-uri 'none'; "
                               "form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


class Answer:
    def __init__(self, body, kind="application/json"):
        self.body, self.kind = body, kind
        # Weak, because the tunnel may pack the body in another way.
        self.etag = f'W/"{hashlib.sha256(body).hexdigest()[:24]}"'

    @functools.cached_property
    def packed(self):
        return gzip.compress(self.body, 5, mtime=0)


def to_json(value):
    return Answer(dump(value).encode())


class Cached:
    """The value of `build`, made again when it is older than `seconds`. One thread makes it, the others wait."""

    def __init__(self, build, seconds, clock=time.monotonic):
        self.build, self.seconds, self.clock = build, seconds, clock
        self.lock, self.value, self.at = threading.Lock(), None, None

    def get(self):
        with self.lock:
            if self.at is None or self.clock() - self.at >= self.seconds:
                self.value = self.build()
                self.at = self.clock()
            return self.value


def read_site(folder=None):
    """{path: Answer} of the files of the site. A request can get only these, so no path leads out."""
    folder = folder or importlib.resources.files("lhr_machines") / "web"
    files = {}

    def walk(here, path):
        for entry in here.iterdir():
            kind = TYPES.get("." + entry.name.rpartition(".")[2])
            if entry.is_dir():
                walk(entry, f"{path}{entry.name}/")
            elif kind and ".test." not in entry.name:
                files[path + entry.name] = Answer(entry.read_bytes(), kind)

    if folder.is_dir():
        walk(folder, "/")
    return files


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def handle_error(self, request, client_address):
        # A client that goes away is not a fault of the server.
        if not isinstance(sys.exception(), ConnectionError):
            super().handle_error(request, client_address)


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = IDLE
    # Send the head and the body together. Two small packets wait 40 ms for each other.
    wbufsize = 1 << 16
    disable_nagle_algorithm = True

    def version_string(self):
        return "lhr-machines"

    def log_request(self, code="-", size="-"):
        if int(code) >= 400 and int(code) != 404:
            super().log_request(code, size)

    def end_headers(self):
        for name, value in SECURITY.items():
            self.send_header(name, value)
        super().end_headers()

    def send(self, status, answer):
        packed = "gzip" in (self.headers.get("Accept-Encoding") or "") and len(answer.body) > 1000
        seen = [tag.strip().removeprefix("W/") for tag in (self.headers.get("If-None-Match") or "").split(",")]
        same = status == 200 and answer.etag.removeprefix("W/") in seen
        body = b"" if same else answer.packed if packed else answer.body
        self.send_response(304 if same else status)
        if not same:
            self.send_header("Content-Type", answer.kind)
            self.send_header("Content-Length", str(len(body)))
            if packed:
                self.send_header("Content-Encoding", "gzip")
        self.send_header("ETag", answer.etag)
        self.send_header("Vary", "Accept-Encoding")
        # A browser may keep it, but must ask if it is still right. A cache on the way may not keep it.
        self.send_header("Cache-Control", "private, no-cache")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def fail(self, status, text):
        self.send(status, to_json({"ok": False, "error": text}))

    def answer(self, build):
        """Send what `build` returns, or the error that it raises."""
        try:
            self.send(200, build())
        except NotFound as error:
            self.fail(404, str(error))
        except Invalid as error:
            self.fail(400, str(error))
        except ConnectionError:
            raise
        except Exception:
            self.close_connection = True
            self.fail(500, "the server failed. Its log has the cause.")
            raise  # `handle_error` writes the cause to the log.


class Site(Handler):
    """GET only. `self.server` has `who`, `view`, `overview` and `files`."""

    PAGES = re.compile(r"/|/jobs/?|/[mj]/[\w.-]+/?")

    def do_GET(self):
        # A body of a GET would be read as the next request on this connection.
        if self.headers.get("Content-Length", "0") != "0" or "Transfer-Encoding" in self.headers:
            self.close_connection = True
            return self.fail(400, "a GET request has no body")
        # The only place that says who asks. A sign-in with GitHub would replace `who`.
        try:
            email = self.server.who(self.headers)
        except Refused as error:
            self.log_error("refused: %s", error)
            return self.fail(403, str(error))
        address = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(address.path)
        if path.startswith("/api/v1/"):
            query = dict(urllib.parse.parse_qsl(address.query))
            return self.answer(lambda: self.api(path.removeprefix("/api/v1/").split("/"), query, email))
        file = self.server.files.get("/index.html" if self.PAGES.fullmatch(path) else path)
        return self.send(200, file) if file else self.fail(404, "no such page")

    def api(self, path, query, email):
        view = self.server.view

        def number(name, default=None, kind=float):
            try:
                value = kind(query[name]) if name in query else default
                if value is None or abs(value) < 1e12:
                    return value
            except ValueError:
                pass
            raise Invalid(f"`{name}` is not a number")

        match path:
            case ["now"]:
                return self.server.overview.get()[1]
            case ["me"]:
                return to_json(view.me(email))
            case ["machines", name]:
                return to_json(view.machine(name, self.server.overview.get()[0], number("at")))
            case ["machines", name, "load"]:
                return to_json(view.load(name, number("from"), number("to"), number("points", 300, int)))
            case ["jobs"]:
                return to_json(view.jobs(query.get("state"), query.get("person"), query.get("machine"), query.get("q"),
                                         number("from"), number("to"), query.get("before"), number("limit", 50, int)))
            case ["jobs", name]:
                return to_json(view.job(name))
        raise NotFound("no such call")


class Ingest(Handler):
    """POST /ingest only. `self.server` has `tokens`, `store`, `names`, `overview`, `clock` and `busy`."""

    timeout = 30

    def do_POST(self):
        # Until the body is read, the connection cannot take another request.
        keep, self.close_connection = not self.close_connection, True
        length = self.headers.get("Content-Length", "")
        if not (length.isascii() and length.isdigit()):
            return self.fail(411, "the request needs a Content-Length")
        sender = ingest.machine_of(self.server.tokens, self.headers.get("Authorization"))
        if sender is None:
            self.log_error("refused: wrong token")
            return self.refuse(401, "the token is not known", int(length))
        if self.path != "/ingest":
            return self.refuse(404, "no such call", int(length))
        if int(length) > ingest.BODY:
            return self.refuse(413, f"the body is over {ingest.BODY} bytes", int(length))
        data = self.rfile.read(int(length))
        if len(data) < int(length):
            return None  # The sender went away.
        self.close_connection = not keep
        return self.answer(lambda: self.take(sender, data))

    def refuse(self, status, text, length):
        """Read a part of the body away first. Without that, the sender sees a broken connection and no reason."""
        left = min(length, 4 * ingest.BODY)
        while left > 0 and (data := self.rfile.read(min(left, 1 << 16))):
            left -= len(data)
        self.fail(status, text)

    def take(self, sender, data):
        now = self.server.clock()
        # One batch at a time, because a large one needs much memory while it is open.
        with self.server.busy:
            body = ingest.read_body(data)
            if body.get("machine") != sender:
                raise Invalid(f"this token belongs to {sender}, not to {body.get('machine')!r}")
            good, refused = [], []
            for number, entry in enumerate(body["records"]):
                try:
                    good.append(ingest.check(entry, sender, self.server.names, now))
                except Invalid as error:
                    refused.append(f"record {number}: {error}")
            refused += self.server.store.add(sender, ingest.check_about(body.get("about")), good, now)
        for text in refused:
            self.log_error("refused from %s: %s", sender, text)
        # `requests` will carry stop requests from the site. Today nothing makes one.
        head = dump({"ok": True, "refused": refused, "requests": []})
        return Answer(head[:-1].encode() + b',"status":' + self.server.overview.get()[1].body + b"}")


def run(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def site(address, who, view, overview, files):
    server = Server(address, Site)
    server.who, server.view, server.overview, server.files = who, view, overview, files
    return server


def machines(address, tokens, names, store, overview, clock):
    server = Server(address, Ingest)
    server.tokens, server.names, server.store, server.overview, server.clock = tokens, names, store, overview, clock
    server.busy = threading.Lock()
    return server


def overview_of(view):
    """The answer of `now` as (value, Answer). All people, agents and machines share one for 3 s."""
    def build():
        value = view.now()
        return value, to_json(value)
    return Cached(build, 3)
