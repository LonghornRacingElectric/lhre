"""Runs the logsync server as its Dockerfile does and calls it over HTTP.

This finds a package update that breaks the server. It needs no car, database
or Docker: both point at a closed port on this machine. README.md has the
command.
"""

import asyncio
import io
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
LOG = "artemis_1000_dynamics.csv"
CSV = "time,speed,soc\n1,10,90\n2,20,89\n"
JOB = {
    "id": "job1",
    "from_ms": 0,
    "to_ms": 5000,
    "state": "completed",
    "created_ms": 1,
    "updated_ms": 1,
    "total_bytes": len(CSV),
    "transferred_bytes": len(CSV),
    "files": [{"name": LOG, "size": len(CSV), "transferred": len(CSV), "done": True}],
}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        store = root / "staging" / "_store"
        store.mkdir(parents=True)
        (store / LOG).write_text(CSV, encoding="utf-8")

        port, closed = free_port(), free_port()
        env = {
            **os.environ,
            "LOGSYNC_STAGING_DIR": str(root / "staging"),
            "LOGSYNC_STATE_DB": str(root / "state" / "logsync.db"),
            "LOGSYNC_PG_DSN": f"postgresql://nobody@127.0.0.1:{closed}/none",
            "BEVO_SSH_TARGET": "nobody@127.0.0.1",
            "BEVO_SSH_OPTS": f"-p {closed} -o BatchMode=yes -o ConnectTimeout=2",
        }
        seed = (
            "import json, sys; from app.store import Store; from app.config import config;"
            "Store(config.state_db).upsert(Store._deserialize(sys.argv[1]))"
        )
        subprocess.run([sys.executable, "-c", seed, json.dumps(JOB)], cwd=HERE, env=env, check=True)

        cls.log = open(root / "server.log", "w+", encoding="utf-8")
        cls.addClassCleanup(cls.log.close)
        cls.base = f"http://127.0.0.1:{port}"
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=HERE, env=env, stdout=cls.log, stderr=subprocess.STDOUT,
        )
        cls.addClassCleanup(server.wait)
        cls.addClassCleanup(server.kill)
        for _ in range(150):
            try:
                urllib.request.urlopen(cls.base + "/health", timeout=5).close()
                return
            except OSError:
                if server.poll() is not None:
                    break
                time.sleep(0.2)
        cls.log.seek(0)
        raise AssertionError("logsync did not start:\n" + cls.log.read())

    def call(self, path, method="GET", body=None):
        """The status and body of one request."""
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.base + path, data=data, method=method, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read()

    def test_session_keeps_fields_that_the_model_does_not_name(self):
        status, _ = self.call("/sessions", "POST", {"id": "s1", "name": "Run 1", "targetLaps": 22})
        self.assertEqual(status, 200)
        status, body = self.call("/sessions/s1")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["targetLaps"], 22)

    def test_session_without_an_id_is_refused(self):
        self.assertEqual(self.call("/sessions", "POST", {"name": "Run 1"})[0], 422)

    def test_annotation_is_saved_and_a_bad_quality_is_refused(self):
        self.assertEqual(self.call(f"/annotations/{LOG}", "PUT", {"notes": "wet", "quality": "good"})[0], 200)
        self.assertEqual(json.loads(self.call(f"/annotations/{LOG}")[1])["notes"], "wet")
        self.assertEqual(self.call(f"/annotations/{LOG}", "PUT", {"quality": "great"})[0], 422)

    def test_download_with_columns_returns_only_those_columns(self):
        status, body = self.call(f"/jobs/job1/files/{LOG}?cols=soc,time")
        self.assertEqual((status, body), (200, b"soc,time\r\n90,1\r\n89,2\r\n"))

    def test_download_of_the_whole_file(self):
        self.assertEqual(self.call(f"/jobs/job1/files/{LOG}"), (200, CSV.encode()))

    def test_file_outside_the_job_is_refused(self):
        self.assertEqual(self.call("/jobs/job1/files/other.csv")[0], 404)

    def test_archive_holds_the_files_of_the_job(self):
        status, body = self.call("/jobs/job1/archive")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            self.assertEqual(archive.read(LOG), CSV.encode())

    def test_event_stream_starts_with_the_jobs(self):
        with urllib.request.urlopen(self.base + "/events", timeout=30) as events:
            self.assertEqual(events.readline(), b"event: snapshot\n")
            self.assertIn(b'"job1"', events.readline())

    def test_car_that_does_not_answer_is_a_502(self):
        self.assertEqual(self.call("/logs?from_ms=0&to_ms=1")[0], 502)

    def test_motion_reports_a_database_that_does_not_answer(self):
        status, body = self.call("/motion")
        motion = json.loads(body)
        self.assertEqual((status, motion["moving"]), (200, False))
        # Any other error means that the query or the driver call is wrong.
        self.assertRegex(motion["error"], "(?i)connect")


class MotionQueryTest(unittest.TestCase):
    def test_query_takes_its_arguments_in_postgres_order(self):
        """asyncpg takes $1, $2 and so on. SQLAlchemy writes them."""
        from app import motion

        # A fixed clock. With the real one, a sample that is 1 ms newer than the
        # start of read() counts as not recent, and the test fails at random.
        now_s = 1_700_000_000.0
        calls = []

        class Pool:
            async def fetch(self, query, *args):
                calls.append((query, args))
                return [{"time_ms": now_s * 1000, "speed": 20.0, "gps": True}]

        monitor = motion.MotionMonitor()
        monitor._pool = Pool()
        with mock.patch.object(motion.time, "time", return_value=now_s):
            reading = asyncio.run(monitor.read())
        self.assertIsNone(reading.error)
        self.assertTrue(reading.moving)
        [(query, args)] = calls
        self.assertIn(f"${len(args)}", query)
        self.assertNotIn(f"${len(args) + 1}", query)


if __name__ == "__main__":
    unittest.main()
