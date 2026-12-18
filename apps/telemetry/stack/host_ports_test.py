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

# Container ports with no off-box client: they publish only on loopback (host
# IP 127.0.0.1). 9092 is the in-network Kafka listener (advertised as
# kafka:9092) and 50051 is the gRPC source; both serve the stack on the same
# host. The MQTT ports (1883, 8080) are left off this list on purpose: the car
# and trackside reach the broker over the tailnet, so the broker uses an ACL
# instead (see ingest/mosquitto.conf).
LOOPBACK_ONLY = {
    "apps/telemetry/stack/kafka/docker-compose.yml": {9092, 50051},
}

# Container ports that off-box clients do use: Postgres (the viewer MoTeC
# export and remote analysis) and the Kafka EXTERNAL listener. They must not
# publish on all interfaces. They bind through TELEMETRY_EXTERNAL_BIND, which
# defaults to loopback so an unconfigured host stays closed; prod sets it to
# the box's non-public (tailnet or LAN) interface.
BIND_VAR = "TELEMETRY_EXTERNAL_BIND"
EXTERNAL_BIND = {
    "apps/telemetry/stack/ingest/docker-compose.yml": {5432},
    "apps/telemetry/stack/kafka/docker-compose.yml": {29092},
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

    def test_external_ports_bind_loopback_plus_configurable_interface(self):
        for path, container_ports in EXTERNAL_BIND.items():
            text = read(path)
            for port in container_ports:
                with self.subTest(path=path, port=port):
                    # A fixed loopback publish keeps on-box clients working when
                    # the variable points 5432/29092 at an external interface.
                    self.assertRegex(
                        text,
                        r'"127\.0\.0\.1:' + f"{port}:{port}" + r'"',
                        f"{path}: port {port} must keep a 127.0.0.1 publish for "
                        "on-box clients (logsync, the viewer, the bridge)",
                    )
                    # A second publish through the variable reaches off-box
                    # clients. Its default must be loopback (127.*), so an
                    # unconfigured host stays closed and avoids a duplicate bind.
                    match = re.search(
                        r'"\$\{' + re.escape(BIND_VAR) + r':-([0-9.]+)\}:'
                        + f"{port}:{port}" + r'"',
                        text,
                    )
                    self.assertIsNotNone(
                        match,
                        f"{path}: port {port} must also bind through "
                        f"${{{BIND_VAR}:-...}}, so prod can set the interface",
                    )
                    self.assertTrue(
                        match.group(1).startswith("127."),
                        f"{path}: port {port} variable default must be loopback "
                        f"(127.*), got {match.group(1)}",
                    )
                    # No entry may publish on all interfaces.
                    for host_ip, _host_port, container_port in PUBLISHED_FULL.findall(text):
                        if int(container_port) == port:
                            self.assertNotEqual(
                                host_ip or "",
                                "0.0.0.0",
                                f"{path}: port {port} must not publish on all interfaces",
                            )
                            self.assertNotEqual(
                                host_ip or "",
                                "",
                                f"{path}: port {port} must not publish without a host IP",
                            )

    def test_gateway_url_is_not_logsync(self):
        gateway = url_port(re.compile(r"^QUERY_GATEWAY_URL=(\S+)", re.M), ".env.example")
        self.assertNotEqual(gateway, self.logsync_port)


if __name__ == "__main__":
    unittest.main()
