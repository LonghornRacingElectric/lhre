"""Run the real oauth2-proxy, nginx and Grafana against a fake GitHub.

This sign-in is the only check in front of the MQTT WebSocket, and the viewer
and Grafana trust what it sends. So this test uses the images and the settings
of the Compose files and the nginx files. It replaces only the addresses
and the time that an answer from GitHub stays good.
"""

import base64
import hashlib
import hmac
import http.client
import http.cookiejar
import json
import os
import re
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse

HERE = Path(__file__).parent
INGEST_COMPOSE = HERE.parent / "ingest/docker-compose.yml"
# The base of lhre/telemetry-grafana, with the digest from MODULE.bazel.
GRAFANA_IMAGE = "grafana/grafana:11.3.0@sha256:a0f881232a6fb71a0554a47d0fe2203b6888fe77f4cefb7ea62bed7eb54e13c3"
ORG = "LonghornRacingElectric"
# In this test, nginx uses an answer from GitHub for 1 second in place of
# 1 minute. It counts in whole seconds, so the answer can last almost 2.
ANSWER_TIME = 2.1
SECRETS = {
    "OAUTH2_PROXY_CLIENT_ID": "test-client",
    "OAUTH2_PROXY_CLIENT_SECRET": "test-client-secret",
    "OAUTH2_PROXY_COOKIE_SECRET": "0123456789abcdef0123456789abcdef",
    "SIGN_IN_PROXY_SECRET": "proxy-secret",
}
# Each person's teams in the organization. None means that they are not a member.
PEOPLE = {
    "lead": ["telemetry"],
    "driver": ["pit-crew"],
    "admin": [],  # The same name as Grafana's own administrator.
    "newcomer": [],
    "stranger": None,
}
# The session of a person in so many teams needs two cookies.
MANY_TEAMS = ["telemetry"] + [hashlib.sha256(bytes([number])).hexdigest() for number in range(120)]


def free_port():
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        return free.getsockname()[1]


def wait_for(check, seconds):
    """Repeat a check until it returns something true, and return that."""
    end = time.monotonic() + seconds
    while not (found := check()):
        if time.monotonic() > end:
            raise AssertionError(f"not true after {seconds} s")
        time.sleep(0.2)
    return found


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, status=200, headers=None):
        data = json.dumps(body).encode()
        self.send_response(status)
        for name, value in {"Content-Length": len(data), **(headers or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)


class GitHub(Handler):
    """The access token of a person is the person's login."""

    person = ""
    failure = None  # The status of every answer while GitHub has a problem.
    ended = set()  # Tokens that GitHub does not accept any more.
    cookies = []

    def do_GET(self):
        url = urlparse(self.path)
        login = self.headers.get("Authorization", "").split(" ")[-1]
        teams = PEOPLE.get(login)
        GitHub.cookies += self.headers.get_all("Cookie", [])
        # GitHub sends these. They tell a shared cache not to keep the answer.
        private = {"Cache-Control": "private, max-age=60, s-maxage=60", "Vary": "Accept, Authorization, Cookie"}
        if GitHub.failure:
            self.reply({}, GitHub.failure)
        elif url.path == "/login/oauth/authorize":
            query = dict(parse_qsl(url.query))
            back = urlencode({"code": GitHub.person, "state": query["state"]})
            self.reply({}, 302, {"Location": f"{query['redirect_uri']}?{back}"})
        elif login in GitHub.ended:
            self.reply({}, 401)
        elif url.path == f"/user/memberships/orgs/{ORG}":
            self.reply({"state": "active"}, 404 if teams is None else 200, private)
        elif url.path == f"/orgs/{ORG}/teams/telemetry/memberships/{login}":
            self.reply({"state": "active"}, 200 if "telemetry" in (teams or []) else 404, private)
        elif url.path == "/user/orgs":
            first_page = dict(parse_qsl(url.query)).get("page", "1") == "1"
            self.reply([{"login": "OtherOrg" if teams is None else ORG}] if first_page else [])
        elif url.path == "/user/teams":
            first_page = dict(parse_qsl(url.query)).get("page", "1") == "1"
            mine = [{"slug": team, "name": team.title(), "organization": {"login": ORG}} for team in teams or []]
            other = [{"slug": "aero", "name": "Aero", "organization": {"login": "OtherOrg"}}]
            self.reply(mine + other if first_page else [])
        elif url.path == "/user/emails":
            self.reply([{"email": f"{login}@example.com", "primary": True, "verified": True}])
        elif url.path in ("/", "/user"):
            self.reply({"login": login, "email": f"{login}@example.com"})
        else:
            self.reply({}, 404)

    def do_POST(self):
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        self.reply({"access_token": form["code"][0], "token_type": "bearer"}, headers={"Content-Type": "application/json"})


def tool(name):
    """A web tool that answers with its name and the headers that it received."""

    class Tool(Handler):
        requests = []
        sent = []
        first_event_read = threading.Event()

        def do_GET(self):
            Tool.requests.append(self.path)
            if self.headers.get("Upgrade") == "websocket":
                self.send_response(101)
                self.send_header("Connection", "Upgrade")
                self.send_header("Upgrade", "websocket")
                self.end_headers()
                # Keep what the browser sends, until the connection closes.
                while data := self.connection.recv(65536):
                    Tool.sent.append(data)
                self.close_connection = True
            elif self.path == "/api/stream":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b"data: first\n\n")
                released = Tool.first_event_read.wait(10)
                self.wfile.write(b"data: second\n\n" if released else b"data: held back\n\n")
            else:
                self.reply({"tool": name, "headers": self.headers.items()})

        def do_POST(self):
            left = length = int(self.headers["Content-Length"])
            while left:
                left -= len(self.rfile.read(min(left, 65536)))
            self.reply({"length": length})

    return Tool


def make_certificate(path):
    """Write a certificate for 127.0.0.1 that signs itself, with its key."""
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=github"]
        + ["-addext", "subjectAltName=DNS:127.0.0.1", "-keyout", f"{path}.key", "-out", path],
        check=True, stderr=subprocess.DEVNULL,
    )
    return path, f"{path}.key"


def serve(handler, tls=None):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    if tls:
        server.socket = tls.wrap_socket(server.socket, server_side=True)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


class SignInTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compose = ["docker", "compose", "-f", str(HERE / "docker-compose.yml"), "config", "--format", "json"]
        services = json.loads(subprocess.check_output(compose, env={**os.environ, **SECRETS}))["services"]
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        authority = Path(folder.name) / "github.crt"
        cls.certificate = make_certificate(authority)
        cls.other_certificate = make_certificate(Path(folder.name) / "other.crt")
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2  # On the local name, or CodeQL does not see it.
        cls.tls = tls
        cls.tls.load_cert_chain(*cls.certificate)
        cls.tls.num_tickets = 0  # Show the certificate on each connection.

        cls.viewer, cls.dash_send, cls.dash_watch = tool("viewer"), tool("dash_send"), tool("dash_watch")
        cls.address = f"127.0.0.1:{free_port()}"
        cls.url = f"http://{cls.address}"
        grafana_port = free_port()
        addresses = {
            "127.0.0.1:4180": cls.address,
            "https://telemetry.lhre.org": cls.url,
            "127.0.0.1:4181": f"127.0.0.1:{free_port()}",
            "127.0.0.1:4182": f"127.0.0.1:{free_port()}",
            "127.0.0.1:3001": f"127.0.0.1:{serve(cls.viewer)}",
            "127.0.0.1:8080": f"127.0.0.1:{serve(cls.dash_send)}",
            "127.0.0.1:8081": f"127.0.0.1:{serve(cls.dash_watch)}",
            "127.0.0.1:3000": f"127.0.0.1:{grafana_port}",
            "https://api.github.com": f"https://127.0.0.1:{serve(GitHub, cls.tls)}",
            "404 1m;": "404 1s;",  # See ANSWER_TIME.
        }

        def local(text):
            for real, test in addresses.items():
                text = text.replace(real, test)
            return text.replace("$$", "$")  # `config` escapes the dollar sign again.

        # The sign-in settings of the real Grafana service.
        found = re.findall(r"^      (GF_AUTH_\w+): '?([^'\n]*)'?$", INGEST_COMPOSE.read_text(), re.M)
        environment = dict(found) | {
            "GF_SERVER_HTTP_ADDR": "127.0.0.1",
            "GF_SERVER_HTTP_PORT": str(grafana_port),
            "GF_SERVER_ROOT_URL": f"{cls.url}/grafana/",
            "GF_SERVER_SERVE_FROM_SUB_PATH": "true",
        }
        cls.start({"image": GRAFANA_IMAGE, "environment": environment}, [], [], f"http://127.0.0.1:{grafana_port}/api/health")

        mounts = [f"--volume={authority}:/etc/ssl/certs/ca-certificates.crt:ro"]
        for mount in services["access_check"]["volumes"]:
            settings = Path(folder.name) / Path(mount["source"]).name
            settings.write_text(local(Path(mount["source"]).read_text()))
            mounts.append(f"--volume={settings}:{mount['target']}:ro")
        for file in (folder.name, *Path(folder.name).iterdir()):
            os.chmod(file, 0o755)
        mounts += [f"--tmpfs={path}" for path in services["access_check"]["tmpfs"]]
        cls.start(services["access_check"], mounts, services["access_check"]["command"], f"http://{addresses['127.0.0.1:4181']}/")

        github = f"http://127.0.0.1:{serve(GitHub)}"
        flags = [local(flag) for flag in services["oauth2_proxy"]["command"]]
        flags += [
            f"--login-url={github}/login/oauth/authorize",
            f"--redeem-url={github}/login/oauth/access_token",
            f"--validate-url={github}/",
            "--cookie-secure=false",  # The test has no HTTPS.
        ]
        cls.start(services["oauth2_proxy"], [], flags, f"{cls.url}/ping")

    @classmethod
    def start(cls, service, mounts, command, ready):
        environment = [f"--env={name}={value}" for name, value in service["environment"].items()]
        run = ["docker", "run", "--detach", "--network=host", *environment, *mounts, service["image"], *command]
        container = subprocess.check_output(run, text=True).strip()
        cls.addClassCleanup(subprocess.run, ["docker", "rm", "--force", "--volumes", container], stdout=subprocess.DEVNULL)

        def answers():
            try:
                urllib.request.urlopen(ready, timeout=1).close()
                return True
            except urllib.error.HTTPError as error:
                error.close()
                return True
            except OSError:
                return False

        try:
            wait_for(answers, 60)
        except AssertionError as error:
            logs = subprocess.run(["docker", "logs", container], check=False, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            raise AssertionError(f"{service['image']} did not start:\n{logs.stdout}") from error

    def sign_in(self, person, then="/"):
        """Sign in and return a browser, and the status of the page that it ends on."""
        GitHub.person = person
        browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        return browser, self.get(f"/oauth2/start?rd={then}", browser)[0]

    def get(self, path, browser=None, headers=None, data=None):
        opener = browser or urllib.request.build_opener()
        try:
            with opener.open(urllib.request.Request(self.url + path, data, headers or {}), timeout=15) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read()

    def received(self, browser, path="/api/me", headers=None):
        """The headers that a tool gets for a request of this browser, with every value of each."""
        sent = {}
        for name, value in json.loads(self.get(path, browser, headers)[1])["headers"]:
            sent.setdefault(name.lower().replace("_", "-"), []).append(value)
        return sent

    def role(self, browser):
        return self.received(browser)["x-telemetry-role"]

    def grafana_role(self, browser):
        (org,) = json.loads(self.get("/grafana/api/user/orgs", browser)[1])
        return org["role"]

    def cookies(self, browser):
        return next(h.cookiejar for h in browser.handlers if isinstance(h, urllib.request.HTTPCookieProcessor))

    def signed_in_ago(self, browser, seconds):
        """Change the time of the sign-in, and sign the cookie again like oauth2-proxy does."""
        (cookie,) = (cookie for cookie in self.cookies(browser) if cookie.name == "_oauth2_proxy")
        session, _, _ = cookie.value.split("|")
        at = str(int(time.time() - seconds))
        signature = hmac.new(SECRETS["OAUTH2_PROXY_COOKIE_SECRET"].encode(), (cookie.name + session + at).encode(), hashlib.sha256)
        cookie.value = f"{session}|{at}|{base64.urlsafe_b64encode(signature.digest()).decode()}"

    def upgrade(self, path, browser=None, page=None):
        return self.open_socket(path, browser, page)[0]

    def open_socket(self, path, browser=None, page=None, first_cookie=""):
        """Open a WebSocket like a script of a page, and return the status and the socket.

        An empty page is a client that is not a browser. The first cookie goes
        before the cookies of the browser.
        """
        jar = self.cookies(browser) if browser else ()
        connection = http.client.HTTPConnection(self.address, timeout=15)
        self.addCleanup(connection.close)
        connection.request("GET", path, headers={
            "Connection": "Upgrade", "Upgrade": "websocket", "Sec-WebSocket-Version": "13",
            "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==",
            "Cookie": first_cookie + "; ".join(f"{cookie.name}={cookie.value}" for cookie in jar),
            **({} if page == "" else {"Origin": page or self.url}),
        })
        opened = connection.sock  # getresponse() lets go of it when the answer has no length.
        response = connection.getresponse()
        self.addCleanup(response.close)
        return response.status, opened

    def test_nothing_passes_without_sign_in(self):
        tools = (self.viewer, self.dash_send, self.dash_watch)
        before = [len(each.requests) for each in tools]
        forged = {
            "Authorization": "Basic " + base64.b64encode(b"lead:proxy-secret").decode(),
            "X-Forwarded-User": "lead",
            "X-Forwarded-Access-Token": "lead",
            "X-Telemetry-User": "github:lead",
            "X-Telemetry-Role": "Admin",
        }
        for headers in ({}, forged, {"Authorization": "Bearer query-token"}):
            for path in ("/api/me", "/api/query/sessions", "/mqtt", "/grafana/api/user"):
                self.assertEqual(self.get(path, headers=headers)[0], 401, path)
            for path in ("/", "/telem_logo.png", "/grafana/", "/mqtt/", "/_github/team"):
                self.assertEqual(self.get(path, headers=headers)[0], 403, path)
        self.assertEqual(self.upgrade("/mqtt"), 401)
        self.assertEqual([len(each.requests) for each in tools], before)

    def test_a_person_outside_the_organization_is_refused(self):
        browser, status = self.sign_in("stranger")
        self.assertGreaterEqual(status, 400)
        self.assertEqual(self.get("/api/me", browser)[0], 401)

    def test_each_path_reaches_its_tool(self):
        for person, mqtt in {"driver": "dash_watch", "lead": "dash_send"}.items():
            browser, status = self.sign_in(person)
            self.assertEqual(status, 200)
            paths = {"/": "viewer", "/api/me?a=/mqtt": "viewer", "/grafana-notes": "viewer"}
            paths |= dict.fromkeys(("/mqtt", "/MQTT", "//mqtt", "/%6dqtt", "/a/../mqtt", "/mqtt?role=Admin"), mqtt)
            for path, name in paths.items():
                self.assertEqual(json.loads(self.get(path, browser)[1])["tool"], name, path)
            for path in ("/grafana", "/grafana/"):
                self.assertIn(b"<title>Grafana</title>", self.get(path, browser)[1])
            self.assertEqual(self.get("/_github/team", browser)[0], 403)
            self.assertEqual(self.upgrade("/mqtt", browser), 101)
            self.assertEqual(self.upgrade("/grafana/api/live/ws", browser), 101)

    def test_only_a_page_of_the_telemetry_address_can_act_as_the_person(self):
        # The browser sends the cookie to a request from another lhre.org page, because it is the same site.
        others = ("https://www.lhre.org", "https://lhre.org", f"{self.url}.lhre.org", "http://localhost:3000", "null")
        tools = (self.viewer, self.dash_send, self.dash_watch)
        for person in ("driver", "lead"):
            browser, _ = self.sign_in(person)
            before = [len(each.requests) for each in tools]
            for page in others:
                for path in ("/mqtt", "/grafana/api/live/ws"):
                    self.assertEqual(self.upgrade(path, browser, page), 403, (page, path))
                for path in ("/api/dash/messages", "/grafana/api/dashboards/db"):
                    self.assertEqual(self.get(path, browser, {"Origin": page}, b"{}")[0], 403, (page, path))
            self.assertEqual([len(each.requests) for each in tools], before)
            for page in (self.url, ""):
                self.assertEqual(self.upgrade("/mqtt", browser, page), 101, page)
                self.assertEqual(self.get("/api/dash/messages", browser, {"Origin": page} if page else {}, b"{}")[0], 200, page)

    def test_a_tool_gets_the_name_and_the_role_but_not_the_token(self):
        forged = {
            "Authorization": "Basic Zm9yZ2VkOmZvcmdlZA==",
            "X-Forwarded-User": "lead",
            "X-Forwarded-Access-Token": "lead",
            "X-Telemetry-User": "github:lead",
            "X-Telemetry-Role": "Admin",
            "X_Telemetry_Role": "Admin",
        }
        for person, role in {"driver": "Viewer", "lead": "Admin"}.items():
            browser, _ = self.sign_in(person)
            secret = "Basic " + base64.b64encode(f"{person}:proxy-secret".encode()).decode()
            for path, authorization in {"/api/me": [secret], "/mqtt": None}.items():
                sent = self.received(browser, path, forged)
                self.assertEqual(sent["x-telemetry-role"], [role])
                self.assertEqual(sent["x-telemetry-user"], [f"github:{person}"])
                # Only the viewer gets the shared secret.
                self.assertEqual(sent.get("authorization"), authorization)
                self.assertNotIn("x-forwarded-access-token", sent)
        self.assertEqual([cookie for cookie in GitHub.cookies if "_oauth2_proxy=" in cookie], [])

    def test_only_the_viewer_gets_the_teams_from_github(self):
        forged = {
            "X-Forwarded-Groups": f"{ORG}:telemetry",
            "X_Forwarded_Groups": f"{ORG}:telemetry",
            "X-Telemetry-Teams": f"{ORG}:telemetry",
            "X_Telemetry_Teams": f"{ORG}:telemetry",
        }
        for person, groups in {"driver": [ORG, f"{ORG}:pit-crew", "OtherOrg:aero"], "admin": [ORG, "OtherOrg:aero"]}.items():
            browser, _ = self.sign_in(person)
            sent = self.received(browser, "/api/me", forged)
            # oauth2-proxy joins the groups with commas. The viewer keeps only the organization's teams.
            (teams,) = sent["x-telemetry-teams"]
            self.assertEqual(sorted(teams.split(",")), sorted(groups))
            self.assertNotIn("x-telemetry-teams", self.received(browser, "/mqtt", forged))

    def test_an_open_page_cannot_send_to_the_dash_after_its_sign_in_ends(self):
        browser, _ = self.sign_in("lead")
        self.signed_in_ago(browser, 24 * 3600 - 6)
        status, page = self.open_socket("/mqtt", browser)
        self.assertEqual((status, self.get("/api/me", browser)[0]), (101, 200))
        page.sendall(b"before the end")
        wait_for(lambda: b"before the end" in self.dash_send.sent, 3)
        wait_for(lambda: self.get("/api/me", browser)[0] == 401, 10)
        page.sendall(b"after the end")
        self.assertEqual(page.recv(100), b"")  # nginx closed the socket.
        self.assertNotIn(b"after the end", b"".join(self.dash_send.sent))
        self.assertEqual(self.upgrade("/mqtt", browser), 401)

    def test_a_person_in_many_teams_can_send_to_the_dash(self):
        # Their session does not fit in one cookie, and the time is at the end of the last one.
        PEOPLE["busy"] = MANY_TEAMS
        browser, _ = self.sign_in("busy")
        self.assertIn("_oauth2_proxy_1", [cookie.name for cookie in self.cookies(browser)])
        status, page = self.open_socket("/mqtt", browser)
        self.assertEqual(status, 101)
        page.sendall(b"from a person in many teams")
        wait_for(lambda: b"from a person in many teams" in self.dash_send.sent, 3)

    def test_nobody_can_send_to_the_dash_with_a_later_sign_in_time(self):
        # oauth2-proxy ignores each of these cookies and uses the real one. nginx does not ignore them.
        later = "x|9999999999|x; "
        PEOPLE["busy"] = MANY_TEAMS
        for person, names in {"lead": [""], "busy": ["", "_1"]}.items():
            browser, _ = self.sign_in(person)
            self.assertEqual(self.upgrade("/mqtt", browser), 101)
            for name in names:
                for cookie in (f"_OAUTH2_PROXY{name}=", f"a=b,_oauth2_proxy{name}=", f"_oauth2_proxy{name}=\\"):
                    with self.subTest(person=person, cookie=cookie):
                        self.assertEqual(self.open_socket("/mqtt", browser, first_cookie=cookie + later)[0], 502)

    def test_a_team_change_reaches_an_open_session(self):
        PEOPLE["mover"] = []
        browser, _ = self.sign_in("mover")
        for teams, role in (([], "Viewer"), (["telemetry"], "Admin"), ([], "Viewer"), (["telemetry"], "Admin")):
            PEOPLE["mover"] = teams
            wait_for(lambda role=role: self.role(browser) == [role], 5)
            self.assertEqual(self.grafana_role(browser), role)
            # Only the team can send to the driver's dash.
            mqtt = json.loads(self.get("/mqtt", browser)[1])["tool"]
            self.assertEqual(mqtt, "dash_send" if role == "Admin" else "dash_watch")

    def test_a_removed_person_loses_an_open_session(self):
        for teams in ([], ["telemetry"]):
            PEOPLE["leaver"] = teams
            browser, _ = self.sign_in("leaver")
            time.sleep(ANSWER_TIME)  # The session stays open when GitHub says yes again.
            self.assertEqual(self.get("/api/me", browser)[0], 200)
            PEOPLE["leaver"] = None
            wait_for(lambda browser=browser: self.get("/api/me", browser)[0] == 403, 5)
            for path in ("/", "/grafana/", "/grafana/api/user", "/mqtt"):
                self.assertEqual(self.get(path, browser)[0], 403, path)

    def test_a_github_failure_stops_nobody_who_is_active(self):
        self.addCleanup(setattr, GitHub, "failure", None)
        driver, lead = self.sign_in("driver")[0], self.sign_in("lead")[0]
        new, _ = self.sign_in("newcomer", "/oauth2/auth")  # Not seen by nginx yet.
        for failure in (500, 503):
            GitHub.failure = failure
            time.sleep(ANSWER_TIME)
            self.assertEqual([self.role(driver), self.role(lead)], [["Viewer"], ["Admin"]])
            self.assertEqual(self.get("/api/me", new)[0], 500)

    def test_nobody_keeps_access_with_too_many_requests_to_github(self):
        # GitHub counts requests for each person. A removed person could use up
        # their own limit, so this failure must not keep the last answer.
        self.addCleanup(setattr, GitHub, "failure", None)
        browser, _ = self.sign_in("lead")
        self.assertEqual(self.role(browser), ["Admin"])
        for failure, status in {429: 500, 403: 403}.items():
            GitHub.failure = failure
            time.sleep(ANSWER_TIME)
            self.assertEqual(self.get("/api/me", browser)[0], status)

    def test_only_the_real_github_can_answer(self):
        self.addCleanup(self.tls.load_cert_chain, *self.certificate)
        browser, _ = self.sign_in("newcomer", "/oauth2/auth")
        self.tls.load_cert_chain(*self.other_certificate)
        self.assertEqual(self.get("/api/me", browser)[0], 500)

    def test_a_person_signs_in_again_when_github_ends_the_token(self):
        PEOPLE["renewer"] = []
        browser, _ = self.sign_in("renewer")
        GitHub.ended.add("renewer")
        wait_for(lambda: self.get("/api/me", browser)[0] == 401, 5)
        self.assertIn(b"Sign in with GitHub", self.get("/", browser)[1])

    def test_one_person_can_use_two_browsers(self):
        laptop, phone = self.sign_in("driver")[0], self.sign_in("driver")[0]
        for _ in range(3):
            self.assertEqual([self.role(laptop), self.role(phone)], [["Viewer"], ["Viewer"]])
            time.sleep(ANSWER_TIME)

    def test_grafana_takes_the_name_and_the_role_from_github(self):
        for person, role in {"driver": "Viewer", "lead": "Admin"}.items():
            browser, _ = self.sign_in(person)
            user = json.loads(self.get("/grafana/api/user", browser)[1])
            self.assertEqual((user["login"], user["isGrafanaAdmin"]), (f"github:{person}", False))
            self.assertEqual(self.grafana_role(browser), role)
            self.assertEqual(self.get("/grafana/api/org/users", browser)[0], 200 if role == "Admin" else 403)

    def test_nobody_becomes_the_grafana_administrator(self):
        # `admin` is also a GitHub login here, and Grafana's password is the default one.
        for person in ("admin", "driver"):
            browser, _ = self.sign_in(person)
            password = json.dumps({"user": "admin", "password": "admin"}).encode()
            self.get("/grafana/login", browser, {"Content-Type": "application/json"}, password)
            basic = {"Authorization": "Basic " + base64.b64encode(b"admin:admin").decode()}
            for headers in (None, basic):
                user = json.loads(self.get("/grafana/api/user", browser, headers)[1])
                self.assertEqual((user["login"], user["isGrafanaAdmin"]), (f"github:{person}", False))

    def test_a_large_upload_passes_whole(self):
        for person in ("driver", "lead"):
            data = b"x" * 5_000_000
            status, body = self.get("/api/upload", self.sign_in(person)[0], data=data)
            self.assertEqual((status, json.loads(body)), (200, {"length": len(data)}))

    def test_live_data_is_not_held_back(self):
        browser, _ = self.sign_in("driver")
        with browser.open(f"{self.url}/api/stream", timeout=15) as stream:
            self.assertEqual(stream.readline(), b"data: first\n")
            self.viewer.first_event_read.set()
            self.assertEqual(stream.read(), b"\ndata: second\n\n")

    def test_sign_out(self):
        browser, _ = self.sign_in("driver")
        self.assertEqual(self.get("/api/me", browser)[0], 200)
        self.get("/oauth2/sign_out", browser)
        self.assertEqual(self.get("/api/me", browser)[0], 401)


if __name__ == "__main__":
    unittest.main()
