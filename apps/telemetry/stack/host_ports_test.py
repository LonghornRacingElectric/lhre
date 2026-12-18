"""Check that host-side telemetry services do not share a loopback port.

logsync uses host networking, so its port is in the same space as the ports
that the Compose stacks publish on the server. A clash makes the service that
starts second fail to bind. It can also send viewer log-sync requests to the
wrong service. This test also checks that each place that names the logsync
port uses the same value.
"""

import os
import re
import unittest
from urllib.parse import urlparse

LOGSYNC = "apps/telemetry/stack/logsync"
VIEWER = "apps/telemetry/analysis/database/viewer_tool"
COMPOSE_FILES = (
    "apps/telemetry/stack/ingest/docker-compose.yml",
    "apps/telemetry/stack/kafka/docker-compose.yml",
)
# A Compose port mapping: "[host_ip:]host_port:container_port".
PUBLISHED = re.compile(r'"(?:[0-9.]+:)?(\d+):\d+"')
# The same mapping, with the optional host IP and the container port captured.
PUBLISHED_FULL = re.compile(r'"(?:([0-9.]+):)?(\d+):(\d+)"')

# Container ports that must publish only on loopback (host IP 127.0.0.1). These
# services have no off-box client: Postgres and the gRPC source serve the stack
# on the same host, and Kafka advertises EXTERNAL as localhost. The MQTT ports
# (1883, 8080) are left off this list on purpose: the car and trackside reach
# the broker over the tailnet, so the broker uses an ACL instead (see
# ingest/mosquitto.conf).
LOOPBACK_ONLY = {
    "apps/telemetry/stack/ingest/docker-compose.yml": {5432},
    "apps/telemetry/stack/kafka/docker-compose.yml": {9092, 29092, 50051},
}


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

    def test_sensitive_ports_bind_to_loopback(self):
        for path, container_ports in LOOPBACK_ONLY.items():
            text = read(path)
            bound = {}
            for host_ip, _host_port, container_port in PUBLISHED_FULL.findall(text):
                bound[int(container_port)] = host_ip or ""
            for port in container_ports:
                with self.subTest(path=path, port=port):
                    self.assertIn(port, bound, f"{path}: port {port} is not published, so the test is stale")
                    self.assertEqual(
                        bound[port],
                        "127.0.0.1",
                        f"{path}: port {port} must publish on 127.0.0.1, not all interfaces",
                    )

    def test_gateway_url_is_not_logsync(self):
        gateway = url_port(re.compile(r"^QUERY_GATEWAY_URL=(\S+)", re.M), ".env.example")
        self.assertNotEqual(gateway, self.logsync_port)


if __name__ == "__main__":
    unittest.main()
