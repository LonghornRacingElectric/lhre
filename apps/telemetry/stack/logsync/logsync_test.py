"""Runs the logsync server as its Dockerfile does and calls it over HTTP.

It needs no car, database or Docker. The database is a closed port. The car is
a folder: a stand-in for `ssh` runs the remote command there, so the real rsync
pulls from it, and the test can cut the link. README.md has the command.
"""

import asyncio
import dataclasses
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
import unittest.mock
import urllib.error
import urllib.request
import zipfile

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


# $CAR is the car's home folder. "offline" there is a car that is switched off.
# "drop" cuts the link of the next transfer after 200 kB.
SSH = r"""#!/bin/sh
if [ -e "$CAR/offline" ]; then echo "ssh: connect: No route to host" >&2; exit 255; fi
while case "$1" in -*) true ;; *) false ;; esac; do shift 2; done
shift
echo "$*" >> "$CAR/commands"
cd "$CAR" || exit 1
case "$*" in "rsync --server"*) transfer=1 ;; esac
if [ "$transfer" ] && mv drop dropped 2>/dev/null; then
  { sh -c "$*" <&0 & echo $! > "$CAR/pid"; wait; } | { head -c 200000; kill "$(cat "$CAR/pid")"; }
  exit 255
fi
exec sh -c "$*"
"""


class Car:
    def __init__(self, folder: pathlib.Path):
        self.home = folder / "car"
        self.logs = self.home / "logs"
        self.logs.mkdir(parents=True)
        self.bin = folder / "bin"
        self.bin.mkdir()
        (self.bin / "ssh").write_text(SSH, encoding="utf-8")
        (self.bin / "ssh").chmod(0o755)

    def env(self):
        return {"CAR": str(self.home), "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}

    def write(self, name, data: bytes, end_s):
        (self.logs / name).write_bytes(data)
        os.utime(self.logs / name, (end_s, end_s))

    def switch(self, flag, on=True):
        if on:
            (self.home / flag).touch()
        else:
            (self.home / flag).unlink(missing_ok=True)

    def transfers(self):
        """How many times rsync reached the car."""
        commands = self.home / "commands"
        lines = commands.read_text(encoding="utf-8").splitlines() if commands.exists() else []
        return sum(line.startswith("rsync --server") for line in lines)


def telemetry(size):
    """A log that has no repeated part, so a piece in the wrong place shows.

    A test that stops a transfer needs a log with seconds left to copy at the
    first progress. rsync writes blocks of 256 KiB and copies for about 0.5 s
    after SIGTERM, and a slow disk delays the worker. A short log ends first.
    """
    lines = (b"%d,%d\n" % (n, n * n) for n in range(size // 4))
    data = b"".join(lines)
    assert len(data) >= size
    return data[:size]


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        cls.store = root / "staging" / "_store"
        cls.store.mkdir(parents=True)
        (cls.store / LOG).write_text(CSV, encoding="utf-8")
        cls.car = Car(root)

        (root / "archives").mkdir()
        (root / "archives" / "april.zip").write_bytes(b"april")
        (root / "private.key").write_bytes(b"key")
        (root / "archives" / "link.zip").symlink_to(root / "private.key")

        port, closed = free_port(), free_port()
        env = {
            **os.environ,
            **cls.car.env(),
            "LOGSYNC_STAGING_DIR": str(root / "staging"),
            "LOGSYNC_ARCHIVES_DIR": str(root / "archives"),
            "LOGSYNC_STATE_DB": str(root / "state" / "logsync.db"),
            "LOGSYNC_PG_DSN": f"postgresql://nobody@127.0.0.1:{closed}/none",
            "LOGSYNC_RSYNC_RETRY_BACKOFF_S": "0.2",
            "LOGSYNC_MOTION_POLL_INTERVAL_S": "0.1",
            "BEVO_SSH_TARGET": "nobody@car",
            "BEVO_LOG_DIR": "logs",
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


class ServerTest(Server):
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

    def test_an_archive_downloads_and_a_file_outside_the_folder_does_not(self):
        self.assertEqual(self.call("/archives/april.zip"), (200, b"april"))
        for name in ("link.zip", "..%2Fprivate.key", "..", "none.zip"):
            with self.subTest(name):
                status, body = self.call(f"/archives/{name}")
                self.assertEqual(status, 404)
                self.assertNotIn(b"key", body)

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
        self.car.switch("offline")
        self.addCleanup(self.car.switch, "offline", False)
        self.assertEqual(self.call("/logs?from_ms=0&to_ms=1")[0], 502)

    def test_motion_reports_a_database_that_does_not_answer(self):
        status, body = self.call("/motion")
        motion = json.loads(body)
        self.assertEqual((status, motion["moving"]), (200, False))
        # Any other error means that the query or the driver call is wrong.
        self.assertRegex(motion["error"], "(?i)connect")


class TransferTest(Server):
    """A job from the request to the bytes on the disk of the server."""

    def job(self, start_ms, bwlimit_kbps=0):
        body = {"from_ms": start_ms, "to_ms": start_ms, "bwlimit_kbps": bwlimit_kbps}
        status, answer = self.call("/jobs", "POST", body)
        self.assertEqual(status, 200, answer)
        return json.loads(answer)["id"]

    def wait(self, job_id, what, done):
        """The job, when `done(job)` is true."""
        end = time.monotonic() + 30
        while time.monotonic() < end:
            job = json.loads(self.call(f"/jobs/{job_id}")[1])
            if done(job):
                return job
            time.sleep(0.05)
        raise AssertionError(f"The job never was {what}: {job}")

    def finish(self, job_id):
        job = self.wait(job_id, "at its end", lambda job: job["state"] in ("completed", "failed", "canceled"))
        self.assertEqual((job["state"], job["error"], job["percent"]), ("completed", None, 100.0))
        return job

    def test_a_job_pulls_each_log_of_its_window_and_no_other(self):
        logs = {
            "artemis_10000_dynamics.csv": telemetry(5000),
            "artemis_10000_pack.csv": b"",
            "artemis_14000_dynamics.csv": telemetry(300),  # starts in the window
        }
        for name, data in logs.items():
            self.car.write(name, data, end_s=15)
        self.car.write("artemis_1000_controls.csv", b"before", end_s=9)
        self.car.write("artemis_30000_dynamics.csv", b"after", end_s=40)
        self.car.write("artemis_notes.csv", b"not a log", end_s=12)

        answer = json.loads(self.call("/logs?from_ms=11000&to_ms=14000")[1])
        self.assertEqual({f["name"] for f in answer["files"]}, set(logs))
        self.assertEqual(answer["total_bytes"], 5300)
        status, body = self.call("/jobs", "POST", {"from_ms": 11000, "to_ms": 14000})
        self.assertEqual(status, 200)
        job = self.finish(json.loads(body)["id"])
        self.assertEqual(job["files_done"], 3)
        for name, data in logs.items():
            self.assertEqual((self.store / name).read_bytes(), data, name)
        self.assertFalse((self.store / "artemis_30000_dynamics.csv").exists())

        # The next job for the same window has everything on disk.
        before = self.car.transfers()
        self.finish(self.job(14000))
        self.assertEqual(self.car.transfers(), before)

    def test_a_link_that_drops_does_not_lose_or_repeat_a_byte(self):
        data = telemetry(900_000)
        self.car.write("artemis_100000_dynamics.csv", data, end_s=101)
        self.car.switch("drop")
        before = self.car.transfers()
        self.finish(self.job(100_500))
        self.assertTrue((self.car.home / "dropped").exists(), "the link never dropped")
        self.assertEqual(self.car.transfers() - before, 2)
        self.assertEqual((self.store / "artemis_100000_dynamics.csv").read_bytes(), data)

    def test_a_log_that_grew_is_completed(self):
        data = telemetry(50_000)
        name = "artemis_200000_dynamics.csv"
        self.car.write(name, data[:20_000], end_s=201)
        self.finish(self.job(200_500))
        self.car.write(name, data, end_s=202)
        self.finish(self.job(200_500))
        self.assertEqual((self.store / name).read_bytes(), data)

    def test_a_car_that_is_switched_off_is_waited_for(self):
        data = telemetry(6_000_000)
        self.car.write("artemis_300000_dynamics.csv", data, end_s=301)
        job_id = self.job(300_500, bwlimit_kbps=1000)
        self.wait(job_id, "part way", lambda job: 0 < job["transferred_bytes"] < len(data))
        self.assertEqual(self.call(f"/jobs/{job_id}/pause", "POST")[0], 200)
        self.wait(job_id, "paused", lambda job: job["state"] == "paused")
        self.car.switch("offline")
        self.addCleanup(self.car.switch, "offline", False)
        self.assertEqual(self.call(f"/jobs/{job_id}/resume", "POST")[0], 200)
        # More failures than LOGSYNC_RSYNC_MAX_RETRIES, and the job still waits.
        # Each new attempt clears the error until it fails too.
        job = self.wait(job_id, "at 7 attempts", lambda job: job["attempts"] >= 7 and job["error"])
        self.assertEqual(job["state"], "running")
        self.assertIn("car unreachable", job["error"])
        self.car.switch("offline", False)
        self.finish(job_id)
        self.assertEqual((self.store / "artemis_300000_dynamics.csv").read_bytes(), data)

    def test_a_canceled_job_stops_and_stays_canceled(self):
        size = 2_000_000
        self.car.write("artemis_400000_dynamics.csv", telemetry(size), end_s=401)
        job_id = self.job(400_500, bwlimit_kbps=100)
        self.wait(job_id, "part way", lambda job: job["transferred_bytes"] > 0)
        self.assertEqual(self.call(f"/jobs/{job_id}/cancel", "POST")[0], 200)
        job = self.wait(job_id, "canceled", lambda job: job["state"] == "canceled")
        self.assertLess(job["transferred_bytes"], size)
        for action in ("pause", "resume", "cancel"):
            self.assertEqual(self.call(f"/jobs/{job_id}/{action}", "POST")[0], 409, action)

    def test_a_window_with_no_log_is_refused(self):
        self.assertEqual(self.call("/jobs", "POST", {"from_ms": 1, "to_ms": 2})[0], 400)


class MovingCarTest(unittest.IsolatedAsyncioTestCase):
    """A transfer must not use the radio link while the car drives."""

    async def asyncSetUp(self):
        from app import manager, models, motion, rsync
        from app.config import config

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        self.car = Car(root)
        self.data = telemetry(3_000_000)
        self.car.write(LOG, self.data, end_s=2)
        fast = dataclasses.replace(
            config, staging_dir=str(root / "staging"), state_db=str(root / "state.db"), ssh_target="nobody@car",
            remote_log_dir="logs", motion_poll_interval_s=0.05, motion_resume_stable_s=0.3,
        )  # fmt: skip
        for patch in (
            unittest.mock.patch.dict(os.environ, self.car.env()),
            unittest.mock.patch.object(manager, "config", fast),
            unittest.mock.patch.object(rsync, "config", fast),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.moving = False

        async def read():
            return motion.Motion(moving=self.moving, speed_mps=None, sample_age_ms=0, recent=True)

        self.manager = manager.JobManager()
        self.manager.motion.read = read
        await self.manager.start()
        self.addAsyncCleanup(self.manager.stop)
        self.file = models.RemoteFile(name=LOG, start_ms=1000, end_ms=2000, size=len(self.data))
        self.stored = root / "staging" / "_store" / LOG

    async def until(self, job, done):
        for _ in range(400):
            if done():
                return
            await asyncio.sleep(0.02)
        raise AssertionError(f"The job is {job.state.value}: {job.error}")

    async def reach(self, job, state):
        await self.until(job, lambda: job.state.value == state)

    async def test_a_job_waits_until_the_car_stands_still(self):
        self.moving = True
        job = await self.manager.create_job(0, 1, [self.file], None)
        await self.reach(job, "paused_motion")
        await asyncio.sleep(0.5)
        self.assertEqual(self.car.transfers(), 0)
        self.moving = False
        await self.reach(job, "completed")
        self.assertEqual(self.stored.read_bytes(), self.data)

    async def test_a_running_transfer_stops_when_the_car_drives_off(self):
        job = await self.manager.create_job(0, 1, [self.file], 50)
        await self.until(job, lambda: job.transferred_bytes > 0)
        self.moving = True
        await self.reach(job, "paused_motion")
        size = self.stored.stat().st_size
        self.assertLess(size, len(self.data))
        await asyncio.sleep(0.5)
        self.assertEqual(self.stored.stat().st_size, size)


class MotionQueryTest(unittest.TestCase):
    def test_query_takes_its_arguments_in_postgres_order(self):
        """asyncpg takes $1, $2 and so on. SQLAlchemy writes them."""
        from app import motion

        # read() takes the time before it calls fetch(). With the real clock, a
        # sample from fetch() can be 1 ms in the future, and read() ignores it.
        now_s = 1_700_000_000.0
        calls = []

        class Pool:
            async def fetch(self, query, *args):
                calls.append((query, args))
                return [{"time_ms": now_s * 1000, "speed": 20.0, "gps": True}]

        monitor = motion.MotionMonitor()
        monitor._pool = Pool()
        with unittest.mock.patch.object(motion.time, "time", return_value=now_s):
            reading = asyncio.run(monitor.read())
        self.assertIsNone(reading.error)
        self.assertTrue(reading.moving)
        [(query, args)] = calls
        self.assertIn(f"${len(args)}", query)
        self.assertNotIn(f"${len(args) + 1}", query)


if __name__ == "__main__":
    unittest.main()
