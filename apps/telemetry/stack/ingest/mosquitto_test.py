"""Run the real broker with its Compose settings. Check who can send what.

Nothing else stops a browser that has passed the sign-in: the MQTT WebSocket
goes straight to the broker. So the two browser listeners must hold their limits.
"""

import json
import subprocess
import threading
import unittest
from pathlib import Path

from paho.mqtt import client as mqtt

COMPOSE = Path(__file__).parent / "docker-compose.yml"
# The base of lhre/telemetry-mqtt, with the digest from MODULE.bazel.
IMAGE = "eclipse-mosquitto:2.0.18@sha256:d12c8f80dfc65b768bb9acecc7ef182b976f71fb681640b66358e5e0cf94e9e9"
CAR, SEND, WATCH = 1883, 8080, 8081
TOPICS = ("lhre/dash/eventMode", "artemis/data", "config/car")


class MosquittoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        config = ["docker", "compose", "-f", str(COMPOSE), "config", "--no-interpolate", "--format", "json"]
        service = json.loads(subprocess.check_output(config))["services"]["mosquitto"]
        # Bazel gives links to the files. Docker needs the files.
        mounts = [f"--volume={Path(v['source']).resolve()}:{v['target']}:ro" for v in service["volumes"]]
        ports = [f"--publish=127.0.0.1::{port}" for port in (CAR, SEND, WATCH)]
        cls.container = subprocess.check_output(["docker", "run", "--detach", *mounts, *ports, IMAGE], text=True).strip()
        cls.addClassCleanup(subprocess.run, ["docker", "rm", "--force", "--volumes", cls.container], stdout=subprocess.DEVNULL)

    def connect(self, port):
        """Connect, subscribe to every topic, and return the client. It collects what it gets."""
        published = subprocess.check_output(["docker", "port", self.container, f"{port}/tcp"], text=True)
        client = mqtt.Client(transport="tcp" if port == CAR else "websockets")
        client.got, client.end, ready = [], threading.Event(), threading.Event()
        client.on_connect = lambda *_: client.subscribe("#", 1)
        client.on_subscribe = lambda *_: ready.set()

        def on_message(_client, _data, message):
            client.got.append((message.topic, message.payload.decode()))
            if message.payload == b"end":
                client.end.set()

        client.on_message = on_message
        client.connect_async("127.0.0.1", int(published.rsplit(":", 1)[1]))
        client.reconnect_delay_set(1, 1)  # The broker may still be starting.
        client.loop_start()
        self.addCleanup(client.loop_stop)
        self.addCleanup(client.disconnect)
        self.assertTrue(ready.wait(20), f"no connection on {port}")
        return client

    def send(self, client, topic, payload, retain=False):
        # The broker confirms a message also when it refuses it.
        client.publish(topic, payload, 1, retain).wait_for_publish(10)

    def received(self, client, sender):
        """What a client got before this call. The order of messages makes a wait for "nothing" unnecessary."""
        self.send(sender, "lhre/dash/test", "end")
        self.assertTrue(client.end.wait(10))
        client.end.clear()
        got, client.got[:] = [m for m in client.got if m[1] != "end"], []
        return got

    def test_the_team_can_send_to_the_dash_only(self):
        car, team = self.connect(CAR), self.connect(SEND)
        for topic in TOPICS:
            self.send(team, topic, "1")
        self.assertEqual(self.received(car, car), [("lhre/dash/eventMode", "1")])

    def test_other_people_can_send_nothing(self):
        car, person = self.connect(CAR), self.connect(WATCH)
        for topic in TOPICS:
            for retain in (False, True):
                self.send(person, topic, "1", retain)
        self.assertEqual(self.received(car, car), [])

    def test_a_browser_reads_the_dash_topics_only(self):
        car = self.connect(CAR)
        people = [self.connect(SEND), self.connect(WATCH)]
        for topic in ("artemis/data", "config/car", "lhre/dash/state"):
            self.send(car, topic, "1")
        for person in people:
            self.assertEqual(self.received(person, car), [("lhre/dash/state", "1")])


if __name__ == "__main__":
    unittest.main()
