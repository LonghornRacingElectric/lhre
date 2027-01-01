"""The two HTTP servers: the site with its API, and the address where the machines send to."""

import collections
import contextlib
import functools
import gzip
import hashlib
import http.server
import importlib.resources
import io
import re
import socket
import sys
import threading
import time
import urllib.parse

from ..contract import Invalid
from . import fields, ingest
from .access import Refused
from .marks import Taken
from .store import dump
from .view import NotFound

# The tunnel keeps a connection open for 90 s. If we close it first, it sends a request into the closed one.
IDLE = 120
POST_BODY = 1024
# One connection of the tunnel carries the requests of many people.
MEMBER = "a member"
# Each open connection has a thread, and the unit allows 128 tasks. A machine needs one or two.
SITE_CONNECTIONS, MACHINE_CONNECTIONS, EACH_MACHINE = 64, 48, 4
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

    def forget(self):
        """Make the value again at the next call."""
        with self.lock:
            self.at = None


def read_site(folder=None):
    """{path: Answer} of the files of the site. A request can get only these, so no path leads out."""
    folder = folder or importlib.resources.files("lhre_machines") / "web"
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


class Visit:
    """One open connection: its address, who it is when that is known, and if it works on a request."""

    def __init__(self, host):
        self.host, self.name, self.busy = host, None, False


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, address, handler, most, each):
        """At most `most` open connections, and `each` for one token."""
        super().__init__(address, handler)
        self.most, self.each = most, each
        # The open connections, the one that was used last at the end. All users of a machine share its
        # address, and the tunnel shares one with all programs here. So an address says little, and only
        # a token or a sign-in gives a right to stay.
        self.open, self.open_lock = {}, threading.Lock()

    def process_request(self, request, client_address):
        with self.open_lock:
            full = len(self.open) >= self.most
            if full:
                full = not self._make_room()
            if not full:
                self.open[request] = Visit(client_address[0])
        if full:
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except BaseException:  # There was no thread for it.
            self._forget(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._forget(request)

    def _forget(self, request):
        with self.open_lock:
            self.open.pop(request, None)

    def _make_room(self):
        """Close the connection that is needed least. False if all of them work on something."""
        unknown = {request: visit.host for request, visit in self.open.items() if visit.name is None}
        if unknown:
            # Take it from the address with the most, so that the others get time to show their token.
            most = collections.Counter(unknown.values()).most_common(1)[0][0]
            return self._close(next(request for request, host in unknown.items() if host == most))
        idle = next((request for request, visit in self.open.items() if not visit.busy), None)
        return idle is not None and self._close(idle)

    def _close(self, request):
        del self.open[request]
        with contextlib.suppress(OSError):  # The other side was faster.
            request.shutdown(socket.SHUT_RDWR)  # Its thread wakes up, and closes it.
        return True

    def welcome(self, request, name):
        """This connection showed a valid token or sign-in."""
        with self.open_lock:
            visit = self.open.get(request)
            if visit is None:
                return
            visit.name, visit.busy = name, True
            same = [other for other, its in self.open.items() if its.name == name]
            if self.each and len(same) > self.each:
                self._close(next(other for other in same if other is not request))

    def rest(self, request):
        """This connection waits for its next request."""
        with self.open_lock:
            if visit := self.open.pop(request, None):
                visit.busy = False
                self.open[request] = visit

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

    def handle_one_request(self):
        super().handle_one_request()
        self.server.rest(self.connection)

    def version_string(self):
        return "lhre-machines"

    def log_request(self, code="-", size="-"):
        if int(code) >= 400 and int(code) != 404:
            # Without the question, because a person can search for an email.
            self.log_message("%s %s %s", self.command, self.path.partition("?")[0], int(code))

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

    def fail(self, status, text, **more):
        self.send(status, to_json({"ok": False, "error": text, **more}))

    def length(self, default=""):
        """The length of the body, or None if the request does not say it."""
        length = self.headers.get("Content-Length", default)
        return int(length) if length.isascii() and length.isdigit() and "Transfer-Encoding" not in self.headers else None

    def refuse(self, status, text, length):
        """Read a part of the body away first. Without that, the sender sees a broken connection and no reason."""
        left = min(length, 4 * ingest.BODY)
        while left > 0 and (data := self.rfile.read(min(left, 1 << 16))):
            left -= len(data)
        self.fail(status, text)

    def answer(self, build):
        """Send what `build` returns, or the error that it raises."""
        try:
            self.send(200, build())
        except NotFound as error:
            self.fail(404, str(error))
        except ingest.TooLarge as error:
            self.fail(413, str(error))
        except Invalid as error:
            self.fail(400, str(error))
        except Taken as error:
            self.fail(409, str(error), person=error.person)
        except ConnectionError:
            raise
        except Exception:
            self.close_connection = True
            self.fail(500, "the server failed. Its log has the cause.")
            raise  # `handle_error` writes the cause to the log.


class Site(Handler):
    """The pages and the API. `self.server` has `who`, `view`, `overview`, `files` and `origins`."""

    PAGES = re.compile(r"/|/(?:jobs|how|use)/?|/[mj]/[\w.-]+/?")

    def sign_in(self):
        """Who asks, or Refused. A sign-in with GitHub would replace `who`."""
        email = self.server.who(self.headers)
        self.server.welcome(self.connection, MEMBER)
        return email

    def do_GET(self):
        # A body of a GET would be read as the next request on this connection.
        if self.headers.get("Content-Length", "0") != "0" or "Transfer-Encoding" in self.headers:
            self.close_connection = True
            return self.fail(400, "a GET request has no body")
        try:
            email = self.sign_in()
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

    def do_POST(self):
        """Claim a computer or give it back. Nothing else on the site changes anything."""
        # Until the body is read, the connection cannot take another request.
        keep, self.close_connection = not self.close_connection, True
        length = self.length("0")
        if length is None:
            return self.fail(411, "the request needs a Content-Length")
        try:
            email = self.sign_in()
        except Refused as error:
            self.log_error("refused: %s", error)
            return self.refuse(403, str(error), length)
        # The browser sends the sign-in also when another web site makes it ask. But it says which site
        # asks, and only our own site can send JSON without a question first.
        if self.headers.get_content_type() != "application/json":
            return self.refuse(415, "the request is not application/json", length)
        if self.headers.get("Origin") not in self.server.origins:
            return self.refuse(400, "the request does not come from the site", length)
        if length > POST_BODY:
            return self.refuse(413, f"the body is over {POST_BODY} bytes", length)
        self.rfile.read(length)
        self.close_connection = not keep
        return self.answer(lambda: self.change(urllib.parse.unquote(self.path).split("/"), email))

    def change(self, path, email):
        match path:
            case ["", "api", "v1", "machines", name, "claim"]:
                mark = self.server.view.claim(name, email)
            case ["", "api", "v1", "machines", name, "release"]:
                mark = self.server.view.release(name, email)
            case _:
                raise NotFound("no such call")
        self.server.overview.forget()
        return to_json(mark)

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
            case ["timeline"]:
                return Answer(view.timeline(self.server.overview.get()[0], number("from"), number("to"), number("points", 300, int)).encode())
            case ["use"]:
                return to_json(view.use(self.server.overview.get()[0], number("from"), number("to")))
            case ["jobs"]:
                return to_json(view.jobs(query.get("state"), query.get("person"), query.get("machine"), query.get("q"),
                                         number("from"), number("to"), query.get("before"), number("limit", 50, int)))
            case ["jobs", name]:
                return to_json(view.job(name))
        raise NotFound("no such call")


class _Until(io.RawIOBase):
    """Reads from a connection until a moment, also when the other side sends one byte at a time."""

    def __init__(self, connection):
        super().__init__()
        self.connection, self.until = connection, 0

    def readable(self):
        return True

    def readinto(self, buffer):
        left = self.until - time.monotonic()
        if left <= 0:
            raise TimeoutError("the sender is too slow")
        self.connection.settimeout(left)
        return self.connection.recv_into(buffer)


class Ingest(Handler):
    """POST /ingest only. `self.server` has `store`, `known`, `overview`, `clock` and `busy`."""

    # Seconds to send the head of a request, which has the token. Between two requests, a machine can wait
    # longer. Who has a token gets more time for the body.
    HEAD, NEXT, BODY = 10, 30, 60

    def setup(self):
        super().setup()
        self.rfile.close()
        self.reads = _Until(self.connection)
        self.rfile = io.BufferedReader(self.reads, 1 << 16)
        self.time_for(self.HEAD)

    def time_for(self, seconds):
        self.reads.until = time.monotonic() + seconds

    def handle_one_request(self):
        super().handle_one_request()
        self.time_for(self.NEXT)

    def send(self, status, answer):
        self.connection.settimeout(self.NEXT)
        super().send(status, answer)

    def do_POST(self):
        # Until the body is read, the connection cannot take another request.
        keep, self.close_connection = not self.close_connection, True
        length = self.length()
        if length is None:
            return self.fail(411, "the request needs a Content-Length")
        sender = self.server.store.sender((self.headers.get("Authorization") or "").removeprefix("Bearer "))
        if sender is None:
            self.log_error("refused: wrong token")
            return self.refuse(401, "the token is not known", length)
        self.server.welcome(self.connection, sender)
        if self.path != "/ingest":
            return self.refuse(404, "no such call", length)
        if length > ingest.BODY:
            return self.refuse(413, f"the body is over {ingest.BODY} bytes", length)
        self.time_for(self.BODY)
        data = self.rfile.read(length)
        if len(data) < length:
            return None  # The sender went away.
        self.close_connection = not keep
        return self.answer(lambda: self.take(sender, data))

    def take(self, sender, data):
        now = self.server.clock()
        # One batch at a time, because a large one needs much memory while it is open.
        with self.server.busy:
            body = ingest.read_body(data)
            if body.get("machine") != sender:
                raise Invalid(f"this token belongs to {sender}, not to {body.get('machine')!r}")
            # Each time, because a machine can join or leave while we run.
            good, refused, known = [], [], self.server.known()
            for number, entry in enumerate(body["records"]):
                try:
                    good.append(ingest.check(entry, sender, known, now))
                except Invalid as error:
                    refused.append(f"record {number}: {error}")
            about = None
            if body.get("about") is not None:
                try:
                    about = fields.clean("about", fields.ABOUT, body["about"], now)
                except Invalid as error:
                    refused.append(str(error))
            refused += self.server.store.add(sender, about, good, now)
        refused = [text[:300] for text in refused]
        for text in refused[:10]:
            self.log_error("refused from %s: %s", sender, text)
        if len(refused) > 10:
            self.log_error("refused from %s: %d more", sender, len(refused) - 10)
        # `requests` will carry stop requests from the site. Today nothing makes one.
        answer = {"ok": True, "refused": refused, "requests": []}
        if "people" in body.get("want", []) and known.get(sender):
            answer["people"] = self.server.store.people()
        head = dump(answer)
        return Answer(head[:-1].encode() + b',"status":' + self.server.overview.get()[1].body + b"}")


def run(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def site(address, who, view, overview, files, origins):
    server = Server(address, Site, SITE_CONNECTIONS, None)
    server.who, server.view, server.overview, server.files, server.origins = who, view, overview, files, origins
    return server


def machines(address, known, store, overview, clock):
    server = Server(address, Ingest, MACHINE_CONNECTIONS, EACH_MACHINE)
    server.known, server.store, server.overview, server.clock = known, store, overview, clock
    server.busy = threading.Lock()
    return server


def overview_of(view):
    """The answer of `now` as (value, Answer). All people, agents and machines share one for 3 s."""
    def build():
        value = view.now()
        return value, to_json(value)
    return Cached(build, 3)
