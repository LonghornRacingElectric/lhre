"""Run the car's two MQTT programs against a socket. Read how they sign in to the broker."""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from lib.telemetry.contract import Manifest, release_plan

PUBLISHD, DASHD, CONTRACT = (Path(argument).resolve() for argument in sys.argv[1:4])
PASSWORD = "only-for-this-test"


def read_connect(connection):
    """The client ID, user and password of an MQTT CONNECT packet. None for no login."""
    stream = connection.makefile("rb")
    assert stream.read(1) == b"\x10"
    while stream.read(1)[0] & 0x80:  # The length of the packet. Each field has its own.
        pass

    def field():
        return stream.read(int.from_bytes(stream.read(2), "big")).decode()

    assert field() == "MQTT"
    _, flags = stream.read(2)
    stream.read(2)  # keep-alive
    return field(), field() if flags & 0x80 else None, field() if flags & 0x40 else None


class MqttLoginTest(unittest.TestCase):
    def connects(self, program, count, **settings):
        """Start the program, and return what it sends in its first connections."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        schema = Manifest(CONTRACT.read_bytes())
        metadata = {"format_version": 1, "schema_id": schema.schema_id, "projection_version": 2, "wire_format": "artemis_updates_v1"}
        Path(directory.name, "pi_core_manifest.json").write_text(json.dumps(metadata))
        Path(directory.name, "reconciliation.json").write_text(json.dumps(release_plan(metadata, schema, schema)))
        broker = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(broker.close)
        broker.settimeout(20)
        port = str(broker.getsockname()[1])
        process = subprocess.Popen([str(program)], env=dict(
            os.environ, BEVO_CORE_RELEASE_ROOT=directory.name,
            PUBLISHD_MQTT_HOST="127.0.0.1", PUBLISHD_MQTT_PORT=port,
            DASHD_MQTT_HOST="127.0.0.1", DASHD_MQTT_PORT=port, **settings))
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        result = []
        for _ in range(count):
            connection, _ = broker.accept()
            self.addCleanup(connection.close)
            connection.settimeout(20)
            result.append(read_connect(connection))
        return result

    # dashd has one connection to receive and one to send.
    PROGRAMS = ((PUBLISHD, 1), (DASHD, 2))

    def test_each_connection_uses_the_login_and_lets_the_broker_pick_the_id(self):
        for program, count in self.PROGRAMS:
            with self.subTest(program.name):
                self.assertEqual(self.connects(program, count, BEVO_MQTT_PASSWORD=PASSWORD), [("", "car", PASSWORD)] * count)
                self.doCleanups()

    def test_no_password_means_no_login(self):
        for program, count in self.PROGRAMS:
            with self.subTest(program.name):
                self.assertEqual(self.connects(program, count, BEVO_MQTT_PASSWORD=""), [("", None, None)] * count)
                self.doCleanups()

    def test_only_the_car_itself_can_open_the_dash_feed(self):
        self.connects(DASHD, 2)
        deadline = time.monotonic() + 20
        while True:
            try:
                socket.create_connection(("127.0.0.1", 8001), 1).close()
                break
            except ConnectionRefusedError:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)
        # A program that listens on every address also answers on this one.
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.2", 8001), 1).close()


if __name__ == "__main__":
    unittest.main(argv=sys.argv[:1])
