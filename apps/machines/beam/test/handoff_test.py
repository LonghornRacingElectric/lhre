"""The Windows program and the real server: do they understand each other?

    python beam/test/handoff_test.py        from apps/machines, on Windows

It compiles the program into a temporary folder. The server runs on the loopback address.
"""

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from lhre_machines.server import ingest  # noqa: E402 - the path above comes first
from lhre_machines.server.for_tests import CONFIG, NOW, TOKENS, Running, mark  # noqa: E402

BEAM = {"name": "beam-machine", "role": "Office", "os": "Windows 11", "takes_jobs": True, "yields": True}


def build(folder):
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE.parent / "build.ps1"),
                           "-Out", folder, "-Version", "test", "-Test"], capture_output=True, text=True, check=False)
    if done.returncode:
        raise RuntimeError(done.stdout + done.stderr)
    return pathlib.Path(folder) / "beam-test.exe"


@unittest.skipUnless(sys.platform == "win32", "the compiler and the program need Windows")
class Handoff(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.exe = build(folder.name)

    def test_the_server_takes_each_record(self):
        with tempfile.TemporaryDirectory() as folder:
            file = pathlib.Path(folder) / "records.json"
            subprocess.run([self.exe, "records", file], check=True)
            entries = json.loads(file.read_text(encoding="utf-8"))
        kinds = [ingest.check(entry, "beam-machine", {"beam-machine": True}, 1000)[0] for entry in entries]
        self.assertEqual({kind: kinds.count(kind) for kind in kinds}, {"sample": 4, "work": 4, "mark": 3, "event": 1})
        for entry in entries:
            if entry["kind"] == "work":
                for group in entry["record"]["groups"]:
                    for process in group["processes"]:
                        # A name like `solver.exe`, never a folder or an option.
                        self.assertNotRegex(process["command"], r"[\\/]|\s-")

    def talk(self, line):
        """One command to the program, and what it knows after it."""
        self.program.stdin.write(line + "\n")
        self.program.stdin.flush()
        return json.loads(self.program.stdout.readline())

    def server_mark(self):
        machines = self.running.get("/api/v1/now")[1]["machines"]
        found = next(m for m in machines if m["name"] == "beam-machine")["mark"]
        return found["state"], found["person"], found["via"]

    def test_claims_go_both_ways(self):
        self.running = Running(self, config={**CONFIG, "machine": [*CONFIG["machine"], BEAM]})
        self.running.send("people", {"machine": "bot", "people": [{"id": "U1", "name": "Ada Park", "email": "ada@example.org"}]},
                          sender="bot")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        address = f"http://127.0.0.1:{self.running.door.server_port}"
        self.program = subprocess.Popen([self.exe, "talk", address, TOKENS["beam-machine"], folder.name, str(NOW)],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
        self.addCleanup(self.program.wait, 10)
        self.addCleanup(self.program.stdout.close)
        self.addCleanup(self.program.stdin.close)

        # An email never reaches the computer, so `people` has only names.
        self.assertEqual(self.talk("wait 30"), {"state": "used", "person": None, "people": ["Ada Park"]})
        sample = self.running.get("/api/v1/machines/beam-machine")[1]["sample"]
        self.assertEqual(sample["cpu"]["by_owner"]["unfiled"], 2.5)
        self.assertEqual((sample["gpu"][0]["temp"], sample["temps"]["gpu"]), (38, 38))
        self.assertEqual(sample["missing"], {"temps.cpu": "Windows does not give it"})

        self.talk("claim Dee Ito")
        self.assertEqual(self.server_mark(), ("reserved", "Dee Ito", "computer"))

        # A claim in Slack, from a clock that is 100 s ahead.
        self.running.send("mark", mark("beam-machine", "reserved", NOW + 130, person="Ben Ortiz", via="slack"), sender="bot")
        self.assertEqual(self.talk("wait 30")["person"], "Ben Ortiz")

        # "I'm done" must win against that clock.
        self.talk("done")
        self.assertEqual(self.server_mark(), ("open", None, "computer"))
        self.assertEqual(self.talk("wait 70"), {"state": "free", "person": None, "people": ["Ada Park"]})


if __name__ == "__main__":
    unittest.main()
