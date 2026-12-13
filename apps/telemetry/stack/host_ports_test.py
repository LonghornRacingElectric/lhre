"""Check that host-side telemetry services do not share a loopback port.

logsync uses host networking, so its port is in the same space as the ports
that the Compose stacks publish on the server. A clash makes the service that
starts second fail to bind. It can also send viewer log-sync requests to the
wrong service. This test also checks that each place that names the logsync
port uses the same value. It also checks that the web tools behind the sign-in
proxy cannot be reached without it.
"""

import os
import re
import unittest
from urllib.parse import urlparse

LOGSYNC = "apps/telemetry/stack/logsync"
OAUTH2_PROXY = "apps/telemetry/stack/oauth2_proxy"
INGEST = "apps/telemetry/stack/ingest"
VIEWER = "apps/telemetry/analysis/database/viewer_tool"
COMPOSE_FILES = (
    "apps/telemetry/stack/ingest/docker-compose.yml",
    "apps/telemetry/stack/kafka/docker-compose.yml",
)
# A Compose port mapping: "[host_ip:]host_port:container_port".
PUBLISHED = re.compile(r'"(?:[0-9.]+:)?(\d+):\d+"')


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def one_int(pattern, path):
    found = {int(value) for value in re.findall(pattern, read(path))}
    if len(found) != 1:
        raise AssertionError(f"{path}: expected one match for {pattern!r}, got {sorted(found)}")
    return found.pop()


def url_port(pattern, path):
    urls = set(re.findall(pattern, read(path)))
    if len(urls) != 1:
        raise AssertionError(f"{path}: expected one URL for {pattern!r}, got {sorted(urls)}")
    return urlparse(urls.pop()).port


class HostPortsTest(unittest.TestCase):
    def setUp(self):
        # Bazel runs tests from the runfiles root. Without Bazel, run from the
        # repository root.
        workspace = os.environ.get("TEST_WORKSPACE")
        if workspace and os.environ.get("TEST_SRCDIR"):
            os.chdir(os.path.join(os.environ["TEST_SRCDIR"], workspace))
        self.logsync_port = one_int(r"LOGSYNC_PORT: (\d+)", f"{LOGSYNC}/docker-compose.yml")

    def test_logsync_defaults_agree(self):
        self.assertEqual(one_int(r"LOGSYNC_PORT:-(\d+)", f"{LOGSYNC}/Dockerfile"), self.logsync_port)
        self.assertEqual(one_int(r'_int\("LOGSYNC_PORT", (\d+)\)', f"{LOGSYNC}/app/config.py"), self.logsync_port)

    def test_logsync_port_is_not_published_by_compose(self):
        for path in COMPOSE_FILES:
            published = {int(port) for port in PUBLISHED.findall(read(path))}
            self.assertTrue(published, f"{path}: no published ports found, so the pattern is stale")
            self.assertNotIn(self.logsync_port, published, f"{path} publishes the logsync port")

    def test_viewer_points_at_logsync(self):
        sources = {
            f"{VIEWER}/ecosystem.config.js": r"LOGSYNC_URL: '([^']+)'",
            f"{VIEWER}/src/app/api/logsync/[...path]/route.ts": r'LOGSYNC_URL \?\? "([^"]+)"',
            ".env.example": r"^LOGSYNC_URL=(\S+)",
        }
        for path, pattern in sources.items():
            with self.subTest(path=path):
                self.assertEqual(url_port(re.compile(pattern, re.M), path), self.logsync_port)

    def test_gateway_url_is_not_logsync(self):
        gateway = url_port(re.compile(r"^QUERY_GATEWAY_URL=(\S+)", re.M), ".env.example")
        self.assertNotEqual(gateway, self.logsync_port)

    def test_web_tools_are_reached_only_through_the_sign_in_proxy(self):
        proxy = read(f"{OAUTH2_PROXY}/docker-compose.yml")
        viewer = one_int(r"args: 'start -H 127\.0\.0\.1 -p (\d+)'", f"{VIEWER}/ecosystem.config.js")
        websocket = one_int(r"listener (\d+)\nprotocol websockets", f"{INGEST}/mosquitto.conf")
        grafana = 3000
        upstreams = set(re.findall(r"--upstream=(http://[^/]+)/", proxy))
        self.assertEqual(upstreams, {f"http://127.0.0.1:{port}" for port in (viewer, websocket, grafana)})
        published = re.findall(r'- "([0-9.:]+)"', read(f"{INGEST}/docker-compose.yml"))
        for port in (websocket, grafana):
            mappings = [mapping for mapping in published if mapping.endswith(f":{port}")]
            self.assertEqual(mappings, [f"127.0.0.1:{port}:{port}"])

    def test_sign_in_proxy_port_is_free(self):
        port = one_int(r"--http-address=127\.0\.0\.1:(\d+)", f"{OAUTH2_PROXY}/docker-compose.yml")
        used = {self.logsync_port, one_int(r"-p (\d+)'", f"{VIEWER}/ecosystem.config.js")}
        for path in COMPOSE_FILES:
            used |= {int(published) for published in PUBLISHED.findall(read(path))}
        self.assertNotIn(port, used)


if __name__ == "__main__":
    unittest.main()
