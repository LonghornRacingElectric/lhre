"""Run the real sign-in proxy from docker-compose.yml against a fake GitHub.

The proxy is the only check in front of Grafana and the MQTT WebSocket, and the
viewer trusts the headers that it sends. So this test uses the image and the
flags of the Compose file. It replaces only the addresses: GitHub, the three
web tools, and the proxy's own port.
"""

import base64
import http.client
import http.cookiejar
import json
import os
import socket
import subprocess
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse

COMPOSE = Path(__file__).parent / "docker-compose.yml"
ORG = "LonghornRacingElectric"
SECRETS = {
    "OAUTH2_PROXY_CLIENT_ID": "test-client",
    "OAUTH2_PROXY_CLIENT_SECRET": "test-client-secret",
    "OAUTH2_PROXY_COOKIE_SECRET": "0123456789abcdef0123456789abcdef",
    "SIGN_IN_PROXY_SECRET": "proxy-secret",
}
# Each person's organizations and teams.
PEOPLE = {
    "lead": ([ORG], ["telemetry"]),
    "driver": ([ORG], []),
    "stranger": (["OtherOrg"], []),
}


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

    def do_GET(self):
        url = urlparse(self.path)
        query = dict(parse_qsl(url.query))
        login = self.headers.get("Authorization", "").split(" ")[-1]
        orgs, teams = PEOPLE.get(login, ([], []))
        first_page = query.get("page", "1") == "1"
        if url.path == "/login/oauth/authorize":
            back = urlencode({"code": GitHub.person, "state": query["state"]})
            self.reply({}, 302, {"Location": f"{query['redirect_uri']}?{back}"})
        elif url.path == "/user/orgs":
            self.reply([{"login": org} for org in orgs] if first_page else [])
        elif url.path == "/user/teams":
            found = [{"name": team, "slug": team, "organization": {"login": ORG}} for team in teams]
            self.reply(found if first_page else [])
        elif url.path == "/user/emails":
            self.reply([{"email": f"{login}@example.com", "primary": True, "verified": True}])
        elif url.path == "/user":
            self.reply({"login": login, "email": f"{login}@example.com"})
        else:
            self.reply({})

    def do_POST(self):
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        self.reply({"access_token": form["code"][0], "token_type": "bearer"}, headers={"Content-Type": "application/json"})


def tool(name):
    """A web tool that answers with its name and the headers that it received."""

    class Tool(Handler):
        requests = []
        first_event_read = threading.Event()

        def do_GET(self):
            Tool.requests.append(self.path)
            if self.headers.get("Upgrade") == "websocket":
                self.send_response(101)
                self.send_header("Connection", "Upgrade")
                self.send_header("Upgrade", "websocket")
                self.end_headers()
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

    return Tool


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


class SignInTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compose = ["docker", "compose", "-f", str(COMPOSE), "config", "--format", "json"]
        config = json.loads(subprocess.check_output(compose, env={**os.environ, **SECRETS}))
        service = config["services"]["oauth2_proxy"]
        cls.viewer, cls.mqtt, cls.grafana = tool("viewer"), tool("mqtt"), tool("grafana")
        ports = {"3001": serve(cls.viewer), "8080": serve(cls.mqtt), "3000": serve(cls.grafana)}
        github = f"http://127.0.0.1:{serve(GitHub)}"
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            cls.address = f"127.0.0.1:{free.getsockname()[1]}"
        cls.url = f"http://{cls.address}"

        flags = []
        for flag in service["command"]:
            flag = flag.replace("$$", "$")  # `config` escapes the dollar sign again.
            if flag.startswith("--upstream=http"):
                port = str(urlparse(flag.split("=", 1)[1]).port)
                flag = flag.replace(f":{port}/", f":{ports[port]}/")
            flags.append(flag)
        flags += [
            f"--http-address={cls.address}",
            f"--redirect-url={cls.url}/oauth2/callback",
            f"--login-url={github}/login/oauth/authorize",
            f"--redeem-url={github}/login/oauth/access_token",
            f"--validate-url={github}/",
            "--cookie-secure=false",  # The test has no HTTPS.
        ]
        environment = [f"--env={name}={value}" for name, value in service["environment"].items()]
        cls.container = subprocess.check_output(
            ["docker", "run", "--detach", "--network=host", *environment, service["image"], *flags], text=True
        ).strip()
        cls.addClassCleanup(subprocess.run, ["docker", "rm", "--force", cls.container], stdout=subprocess.DEVNULL)
        for _ in range(100):
            try:
                urllib.request.urlopen(f"{cls.url}/ping", timeout=1).close()
                return
            except OSError:
                time.sleep(0.1)
        raise AssertionError(subprocess.run(["docker", "logs", cls.container], check=False, capture_output=True, text=True).stderr)

    def sign_in(self, person):
        """Sign in and return a browser, and the status of the page that it ends on."""
        GitHub.person = person
        browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        return browser, self.get("/oauth2/start?rd=/", browser)[0]

    def get(self, path, browser=None, headers=None):
        opener = browser or urllib.request.build_opener()
        try:
            with opener.open(urllib.request.Request(self.url + path, headers=headers or {}), timeout=15) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read()

    def upgrade(self, cookie=""):
        connection = http.client.HTTPConnection(self.address, timeout=15)
        self.addCleanup(connection.close)
        connection.request("GET", "/mqtt", headers={"Connection": "Upgrade", "Upgrade": "websocket", "Cookie": cookie})
        return connection.getresponse().status

    def test_nothing_passes_without_sign_in(self):
        tools = (self.viewer, self.mqtt, self.grafana)
        before = [len(each.requests) for each in tools]
        forged = {
            "Authorization": "Basic " + base64.b64encode(b"lead:proxy-secret").decode(),
            "X-Forwarded-User": "lead",
            "X-Forwarded-Groups": f"{ORG}:telemetry",
        }
        for headers in ({}, forged, {"Authorization": "Bearer query-token"}):
            for path in ("/api/me", "/api/query/sessions", "/mqtt"):
                self.assertEqual(self.get(path, headers=headers)[0], 401, path)
            for path in ("/", "/telem_logo.png", "/grafana/", "/grafana/api/user", "/mqtt/"):
                self.assertEqual(self.get(path, headers=headers)[0], 403, path)
        self.assertEqual(self.upgrade(), 401)
        self.assertEqual([len(each.requests) for each in tools], before)

    def test_a_person_outside_the_organization_is_refused(self):
        browser, status = self.sign_in("stranger")
        self.assertGreaterEqual(status, 400)
        self.assertEqual(self.get("/api/me", browser)[0], 401)

    def test_each_path_reaches_its_tool(self):
        browser, status = self.sign_in("driver")
        self.assertEqual(status, 200)
        for path, name in {"/": "viewer", "/api/me": "viewer", "/mqtt": "mqtt", "/grafana/": "grafana", "/grafana": "grafana"}.items():
            self.assertEqual(json.loads(self.get(path, browser)[1])["tool"], name, path)

    def test_the_viewer_gets_the_login_the_teams_and_the_secret(self):
        forged = {
            "Authorization": "Basic Zm9yZ2VkOmZvcmdlZA==",
            "X-Forwarded-Groups": f"{ORG}:telemetry",
            "X_Forwarded_Groups": f"{ORG}:telemetry",
            "X-Forwarded-User": "lead",
        }
        for person, groups in {"driver": ORG, "lead": f"{ORG},{ORG}:telemetry"}.items():
            browser, _ = self.sign_in(person)
            received = json.loads(self.get("/api/me", browser, forged)[1])["headers"]
            sent = {}
            for name, value in received:
                sent.setdefault(name.lower().replace("_", "-"), []).append(value)
            login = base64.b64encode(f"{person}:proxy-secret".encode()).decode()
            self.assertEqual(sent["authorization"], [f"Basic {login}"])
            self.assertEqual(sent["x-forwarded-groups"], [groups])
            self.assertEqual(sent["x-forwarded-user"], [person])

    def test_live_data_is_not_held_back(self):
        browser, _ = self.sign_in("driver")
        with browser.open(f"{self.url}/api/stream", timeout=15) as stream:
            self.assertEqual(stream.readline(), b"data: first\n")
            self.viewer.first_event_read.set()
            self.assertEqual(stream.read(), b"\ndata: second\n\n")

    def test_the_mqtt_websocket_opens(self):
        browser, _ = self.sign_in("driver")
        jar = next(h for h in browser.handlers if isinstance(h, urllib.request.HTTPCookieProcessor)).cookiejar
        self.assertEqual(self.upgrade("; ".join(f"{c.name}={c.value}" for c in jar)), 101)

    def test_sign_out(self):
        browser, _ = self.sign_in("driver")
        self.assertEqual(self.get("/api/me", browser)[0], 200)
        self.get("/oauth2/sign_out", browser)
        self.assertEqual(self.get("/api/me", browser)[0], 401)


if __name__ == "__main__":
    unittest.main()
