"""The layer over systemd: what it writes, what it asks systemd for, and how it reads the answers.

The texts of the kernel and of systemd are from hil (systemd 259, kernel 7.0). Here systemctl and the
others only write down how somebody called them.
"""

import http.server
import json
import os
import pathlib
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
from unittest import mock

if sys.platform != "linux":
    raise unittest.SkipTest("systemd runs on Linux")

from lhr_machines.jobs.systemd import Systemd, SystemdError

COUNTERS = {
    "cpu.stat": "usage_usec 820860\nuser_usec 512000\nsystem_usec 308860\nnice_usec 0\n",
    "memory.events": "low 0\nhigh 0\nmax 0\noom 1\noom_kill 2\noom_group_kill 0\n",
    "io.stat": "8:16 rbytes=8192 wbytes=4096 rios=2 wios=1 dbytes=0 dios=0\n8:0 rbytes=0 wbytes=100 rios=0 wios=1 dbytes=0 dios=0\n",
    "memory.peak": "56827904\n",
    "cgroup.events": "populated 1\nfrozen 0\n",
    "cgroup.freeze": "0\n", "cgroup.kill": "",
}


class Layer(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        self.calls = self.root / "calls"
        for name in ("systemctl", "systemd-run", "busctl", "docker"):
            program = self.root / "bin" / name
            program.parent.mkdir(exist_ok=True)
            program.write_text(f'#!/bin/sh\nprintf "%s\\n" "{name} $*" >> {self.calls}\n[ -z "$SAYS" ] || {{ echo "$SAYS" >&2; exit 1; }}\n'
                               f'case "$*" in *ExecMainCode*) printf "$SHOWS";; esac\n')
            program.chmod(0o755)
        path = mock.patch.dict(os.environ, {"PATH": f"{self.root}/bin:{os.environ['PATH']}"})
        path.start()
        self.addCleanup(path.stop)
        (self.root / "run/lhr").mkdir(parents=True)
        self.systemd = Systemd(self.root / "run/lhr", cgroups=str(self.root / "cg"), docker=str(self.root / "no.sock"))
        self.uid, self.gid = os.getuid(), os.getgid()

    def called(self):
        text = self.calls.read_text(encoding="utf-8") if self.calls.exists() else ""
        self.calls.unlink(missing_ok=True)
        return text

    def group(self, path):
        folder = self.root / "cg" / path
        folder.mkdir(parents=True)
        for name, text in COUNTERS.items():
            (folder / name).write_text(text, encoding="ascii")
        return folder

    def test_names_and_places(self):
        self.assertEqual(self.systemd.cgroup(430, False), f"{self.root}/cg/lhr.slice/lhr-j430.slice")
        self.assertEqual(self.systemd.cgroup(430, True), f"{self.root}/cg/lhrspare.slice/lhrspare-j430.slice")
        # On a computer with people, one limit holds for all, so all are in one slice.
        beam = Systemd(self.root, cgroups="/cg", together=True)
        self.assertEqual([beam.cgroup(1, False), beam.cgroup(2, True)],
                         ["/cg/lhr.slice/lhr-j1.slice", "/cg/lhr.slice/lhr-spare.slice/lhr-spare-j2.slice"])
        beam.limit_all(3e10)
        self.assertEqual(self.called(), "systemctl set-property --runtime lhr.slice MemoryMax=30000000000 MemorySwapMax=0\n")
        # systemd puts a-b-c.slice into a-b.slice
        test = Systemd(self.root, prefix="lhrtest-b", cgroups="/cg")
        self.assertEqual(test.cgroup(1, True), "/cg/lhrtestspare.slice/lhrtestspare-b.slice/lhrtestspare-b-j1.slice")

    def test_the_size_of_this_machine(self):
        memory = int(pathlib.Path("/proc/meminfo").read_text(encoding="ascii").split()[1]) * 1024
        self.assertEqual((self.systemd.threads, self.systemd.memory), (os.cpu_count(), memory))

    def test_spare_work_gets_the_lowest_weight_and_the_caps_are_hard_limits(self):
        self.systemd.prepare({})
        self.assertEqual(self.called(), "systemctl set-property --runtime lhrspare.slice CPUWeight=idle IOWeight=1\n")
        self.systemd.prepare({"max_threads": 12, "max_memory": 16 * 10**9})
        call = self.called()
        for name in ("lhrspare.slice", "lhr.slice"):
            self.assertRegex(call, rf" {name}.* CPUQuota=1200% MemoryMax=16000000000 MemorySwapMax=0")
        for name in ("bin/docker", "lib/job-start"):
            self.assertTrue(os.access(self.root / "run/lhr" / name, os.X_OK), name)

    def test_the_call_that_starts_a_job(self):
        self.systemd.start(430, 1000, 1001, False, "hil-430 Gate laps")
        call = self.called()
        for part in ("--unit=lhr-j430-main.service", "--slice=lhr-j430.slice", "--uid=1000", "--gid=1001", "--service-type=exec",
                     "RemainAfterExit=yes", "IgnoreSIGPIPE=no", "OOMPolicy=continue", "TimeoutStopSec=30", "--description=hil-430 Gate laps"):
            self.assertIn(part, call)
        # systemd must keep the exit code, and never start a process in a group that can be frozen.
        self.assertNotRegex(call, "--collect|ExecStop|ExecReload|ExecStartPost")
        self.assertNotIn("IOSchedulingClass", call)
        self.systemd.start(431, 1000, 1001, True, "x")
        self.assertIn("IOSchedulingClass=idle", self.called())

    def test_what_systemd_refuses_comes_back_in_its_words(self):
        with mock.patch.dict(os.environ, {"SAYS": "Failed to start transient service unit: Unit was already loaded"}), \
                self.assertRaisesRegex(SystemdError, "already loaded"):
            self.systemd.start(430, 1, 1, False, "x")
        with mock.patch.dict(os.environ, {"SAYS": "Failed to stop lhr-j1.slice: Unit lhr-j1.slice not loaded."}):
            self.systemd.stop("lhr-j1.slice")  # it is gone already
        with mock.patch.dict(os.environ, {"SAYS": "Failed to connect to bus"}), self.assertRaises(SystemdError):
            self.systemd.stop("lhr-j1.slice")

    def test_the_start_file_is_private_and_a_link_from_before_is_gone(self):
        self.systemd.prepare({})
        victim = self.root / "victim"
        victim.write_text("keep")
        old = self.root / "run/lhr/start/430"
        old.mkdir()
        (old / "start.json").symlink_to(victim)
        self.systemd.file(430, self.uid, self.gid, {"command": ["true"], "env": {"KEY": "v"}, "set": {"HOME": "/h"}})
        file = old / "start.json"
        self.assertEqual((victim.read_text(), file.is_symlink(), oct(file.stat().st_mode & 0o777), oct(old.stat().st_mode & 0o777)),
                         ("keep", False, "0o600", "0o700"))
        start = json.loads(file.read_text(encoding="utf-8"))
        self.assertEqual((start["set"], start["bin"]), ({"HOME": "/h", "LHR_RUN": str(old)}, f"{self.root}/run/lhr/bin"))
        self.assertTrue(self.systemd.can_start(430))
        self.systemd.forget(430)
        self.assertFalse(self.systemd.can_start(430))

    def test_the_person_cannot_make_us_read_another_file(self):
        folder = self.root / "run/lhr/start/430"
        folder.mkdir(parents=True)
        (self.root / "secret").write_text("0123456789abcdef")
        (folder / "commit").symlink_to(self.root / "secret")
        self.assertIsNone(self.systemd.commit(430, self.uid))
        (folder / "commit").unlink()
        os.mkfifo(folder / "commit")
        self.assertIsNone(self.systemd.commit(430, self.uid))
        (folder / "commit").unlink()
        (folder / "commit").write_text("3e79a24b")
        self.assertEqual(self.systemd.commit(430, self.uid), "3e79a24b")
        self.assertIsNone(self.systemd.commit(430, self.uid + 1))

    def test_the_main_process_is_gone_when_its_number_is_not_in_our_slice(self):
        folder = self.root / "run/lhr/start/430"
        folder.mkdir(parents=True)
        self.assertFalse(self.systemd.main_is_gone(430, self.uid))  # it did not start yet
        (folder / "pid").write_text("77")
        proc = self.root / "proc/77"
        proc.mkdir(parents=True)
        self.systemd._proc = str(self.root / "proc")
        (proc / "cgroup").write_text("0::/lhr.slice/lhr-j430.slice/lhr-j430-main.service\n")
        self.assertFalse(self.systemd.main_is_gone(430, self.uid))
        (proc / "cgroup").write_text("0::/user.slice/user-1000.slice/session-5.scope\n")  # a new process
        self.assertTrue(self.systemd.main_is_gone(430, self.uid))
        (proc / "cgroup").unlink()
        self.assertTrue(self.systemd.main_is_gone(430, self.uid))

    def test_the_counters(self):
        group = self.group("lhr.slice/lhr-j430.slice")
        self.assertEqual(self.systemd.usage(str(group)), {"cpu_seconds": 0.82086, "memory_peak": 56827904, "disk_written": 4196, "out_of_memory": 2})
        self.assertIsNone(self.systemd.usage(str(group) + "x"))
        (group / "memory.peak").unlink()  # the kernel of WSL can be older
        (group / "memory.current").write_text("7000")
        self.assertEqual(self.systemd.usage(str(group))["memory_peak"], 7000)
        self.assertEqual([self.systemd.alive(str(group)), self.systemd.alive("/gone")], [True, False])
        self.systemd.freeze(str(group), True)
        self.systemd.kill(str(group))
        self.assertEqual(((group / "cgroup.freeze").read_text(), (group / "cgroup.kill").read_text()), ("1", "1"))
        self.systemd.freeze("/gone", True)

    def test_the_end_as_systemd_says_it(self):
        for code, status, exit_code, name in [(1, 0, 0, None), (1, 125, 125, None), (2, 15, 143, "SIGTERM"), (3, 11, 139, "SIGSEGV"), (2, 40, 168, "signal 40")]:
            with self.subTest(status), mock.patch.dict(os.environ, {
                    "SHOWS": f"ExecMainExitTimestamp=@1798483436\\nExecMainCode={code}\\nExecMainStatus={status}\\n"}):
                self.assertEqual(self.systemd.ended(430), {"at": 1798483436, "exit_code": exit_code, "signal": name})
                self.assertIn(" lhr-j430-main.service ", self.called())
        with mock.patch.dict(os.environ, {"SHOWS": "ExecMainExitTimestamp=\\nExecMainCode=0\\nExecMainStatus=0\\n"}):
            self.assertIsNone(self.systemd.ended(430))  # it runs, or nobody knows it

    def test_containers_that_docker_is_not_done_with(self):
        answers = {"list": [], "AutoRemove": True}

        class Docker(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                answers["asked"] = urllib.parse.unquote(self.path)
                body = answers["list"] if "/containers/json" in self.path else {"HostConfig": {"AutoRemove": answers["AutoRemove"]}}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *_):
                pass

        class Server(socketserver.UnixStreamServer):
            def get_request(self):
                return super().get_request()[0], ("local", 0)
        with Server(str(self.root / "no.sock"), Docker) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            self.assertFalse(self.systemd.docker_has("hil-430"))
            self.assertIn('"label": ["lhr.job=hil-430"]', answers["asked"])
            for state in ("running", "paused", "removing", "created"):
                self.assertIn(f'"{state}"', answers["asked"])
            answers["list"] = [{"Id": "aa", "State": "removing"}]
            self.assertTrue(self.systemd.docker_has("hil-430"))
            self.assertEqual(self.called(), "")
            answers["list"] = [{"Id": "bb", "State": "created"}]
            self.assertTrue(self.systemd.docker_has("hil-430"))
            self.assertEqual(self.called(), "docker rm bb\n")
            answers["AutoRemove"] = False  # somebody wants to keep it
            self.assertFalse(self.systemd.docker_has("hil-430"))
            self.assertEqual(self.called(), "")
            server.shutdown()
        self.assertFalse(self.systemd.docker_has("hil-430"))  # no Docker

    def test_when_a_job_asked_for_its_last_container(self):
        self.assertEqual(self.systemd.docker_called_at(430), 0)
        file = self.root / "run/lhr/start/430/docker"
        file.parent.mkdir(parents=True)
        file.touch()
        os.utime(file, (5, 1798483436))
        self.assertEqual(self.systemd.docker_called_at(430), 1798483436)

    def test_moving_processes_into_a_job(self):
        self.group("lhrspare.slice/lhrspare-j430.slice/lhr-j430-main.scope")
        scope = self.systemd.hold(430, True, [7, 8], "hil-430 Sweep")
        self.assertEqual(scope, f"{self.root}/cg/lhrspare.slice/lhrspare-j430.slice/lhr-j430-main.scope")
        self.assertIn("StartTransientUnit ssa(sv)a(sa(sv)) lhr-j430-main.scope fail 6 Slice s lhrspare-j430.slice PIDs au 2 7 8 ", self.called())

    def test_a_process_and_its_children(self):
        with subprocess.Popen(["sh", "-c", "sleep 60 & echo $!; wait"], stdout=subprocess.PIPE, text=True) as parent:
            child = int(parent.stdout.readline())
            try:
                self.assertEqual(self.systemd.tree(parent.pid), [parent.pid, child])
                found = self.systemd.process(parent.pid)
                self.assertEqual((found["uid"], found["command"][:2], found["folder"]), (self.uid, ["sh", "-c"], os.getcwd()))
            finally:
                os.kill(child, 9)
        self.assertIsNone(self.systemd.process(parent.pid))


if __name__ == "__main__":
    unittest.main()
