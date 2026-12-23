"""Run the real broker with its Compose settings. Check who can send what.

Nothing else stops a browser that has passed the sign-in, or a computer on the
tailnet: both go straight to the broker. So the listeners must hold their limits.
"""

import json
import queue
import subprocess
import unittest
from pathlib import Path

from paho.mqtt import client as mqtt

COMPOSE = Path(__file__).parent / "docker-compose.yml"
# The base of lhre/telemetry-mqtt, with the digest from MODULE.bazel.
IMAGE = "eclipse-mosquitto:2.0.18@sha256:d12c8f80dfc65b768bb9acecc7ef182b976f71fb681640b66358e5e0cf94e9e9"
# The ports on the server, as in the Compose file.
CAR, LOCAL, SEND, WATCH = 1883, 1885, 8080, 8081
PASSWORD = "only for $this test"
REFUSED = 5
DASH = ("lhre/dash/eventMode", "lhre/dash/layout")
OTHER = ("artemis/data", "config/car")


class MosquittoTest(unittest.TestCase):
    @classmethod
    def start(cls, password):
        config = ["docker", "compose", "-f", str(COMPOSE), "config", "--no-interpolate", "--format", "json"]
        service = json.loads(subprocess.check_output(config))["services"]["mosquitto"]
        # Bazel gives links to the files. Docker needs the files.
        mounts = [f"--volume={Path(v['source']).resolve()}:{v['target']}:ro" for v in service["volumes"]]
        cls.listeners = {int(port["published"]): port["target"] for port in service["ports"]}
        ports = [f"--publish=127.0.0.1::{port}" for port in cls.listeners.values()]
        command = [argument.replace("$$", "$") for argument in service["command"]]
        return subprocess.check_output(
            ["docker", "run", "--detach", f"--env=MQTT_CAR_PASSWORD={password}", *mounts, *ports, IMAGE, *command], text=True).strip()

    @staticmethod
    def remove(container):
        subprocess.run(["docker", "rm", "--force", "--volumes", container], stdout=subprocess.DEVNULL, check=True)

    @classmethod
    def setUpClass(cls):
        cls.container = cls.start(PASSWORD)
        cls.addClassCleanup(cls.remove, cls.container)

    def open(self, port, *login, container=None):
        """Connect. Return the client and the broker's answer. 0 is a yes."""
        listener = f"{self.listeners[port]}/tcp"
        published = subprocess.check_output(["docker", "port", container or self.container, listener], text=True)
        client = mqtt.Client(transport="websockets" if port in (SEND, WATCH) else "tcp")
        if login:
            client.username_pw_set(*login)
        client.got, answers, subscribed = queue.Queue(), queue.Queue(), queue.Queue()
        client.on_connect = lambda _client, _data, _flags, code: answers.put(code)
        client.on_subscribe = lambda *_: subscribed.put(True)
        client.on_message = lambda _client, _data, message: client.got.put((message.topic, message.payload.decode()))
        client.connect_async("127.0.0.1", int(published.rsplit(":", 1)[1]))
        client.reconnect_delay_set(1, 1)  # The broker may still be starting.
        client.loop_start()
        self.addCleanup(client.loop_stop)
        self.addCleanup(client.disconnect)
        answer = answers.get(timeout=20)
        if answer == 0:
            client.subscribe("#", 1)
            subscribed.get(timeout=20)
        return client, answer

    def connect(self, port, *login, container=None):
        client, answer = self.open(port, *login, container=container)
        self.assertEqual(answer, 0)
        return client

    def send(self, client, *topics, retain=False):
        # The broker confirms a message also when it refuses it.
        for topic in topics:
            client.publish(topic, "1", 1, retain).wait_for_publish(10)

    def received(self, client, server):
        """The topics that a client got before this call. The order of messages makes a wait for "nothing" unnecessary."""
        server.publish("lhre/dash/end", "end", 1).wait_for_publish(10)
        topics = []
        while (message := client.got.get(timeout=10)) != ("lhre/dash/end", "end"):
            topics.append(message[0])
        return topics

    def test_the_car_can_send_only_what_its_programs_send(self):
        server, car = self.connect(LOCAL), self.connect(CAR, "car", PASSWORD)
        allowed = ["artemis/data", "artemis/data/0123abcd", "lhre/dash/state", "lhre/dash/ack/layout"]
        self.send(car, *DASH, "config/car", *allowed)
        self.assertEqual(self.received(server, server), allowed)

    def test_the_car_reads_the_dash_topics_only(self):
        server, car = self.connect(LOCAL), self.connect(CAR, "car", PASSWORD)
        self.send(server, *OTHER, *DASH)
        self.assertEqual(self.received(car, server), list(DASH))

    def test_a_wrong_login_is_refused(self):
        for login in (("car", "wrong"), ("car", ""), ("somebody", PASSWORD)):
            with self.subTest(login):
                self.assertEqual(self.open(CAR, *login)[1], REFUSED)

    def test_the_car_still_works_without_a_login(self):
        # Only until the car sends its login (ADR-046).
        server, car = self.connect(LOCAL), self.connect(CAR)
        self.send(car, *OTHER, *DASH)
        self.assertEqual(self.received(server, server), [*OTHER, *DASH])

    def test_without_a_password_nobody_can_sign_in_as_the_car(self):
        container = self.start("")
        self.addCleanup(self.remove, container)
        self.assertEqual(self.open(CAR, container=container)[1], 0)
        for password in ("", PASSWORD):
            self.assertEqual(self.open(CAR, "car", password, container=container)[1], REFUSED)

    def test_the_team_can_send_to_the_dash_only(self):
        server, team = self.connect(LOCAL), self.connect(SEND)
        self.send(team, *OTHER, *DASH)
        self.assertEqual(self.received(server, server), list(DASH))

    def test_other_people_can_send_nothing(self):
        server, person = self.connect(LOCAL), self.connect(WATCH)
        for retain in (False, True):
            self.send(person, *OTHER, *DASH, retain=retain)
        self.assertEqual(self.received(server, server), [])

    def test_a_browser_reads_the_dash_topics_only(self):
        server = self.connect(LOCAL)
        people = [self.connect(SEND), self.connect(WATCH)]
        self.send(server, *OTHER, *DASH)
        for person in people:
            self.assertEqual(self.received(person, server), list(DASH))


if __name__ == "__main__":
    unittest.main()
