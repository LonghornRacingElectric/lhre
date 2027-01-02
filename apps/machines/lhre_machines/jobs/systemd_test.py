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
import time
import unittest
import urllib.parse
from unittest import mock

if sys.platform != "linux":
    raise unittest.SkipTest("systemd runs on Linux")

from lhre_machines.agentd import Peer
from lhre_machines.jobs.for_tests import ask
from lhre_machines.jobs.queue import Queue
from lhre_machines.jobs.systemd import Systemd, SystemdError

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
        for name in ("systemctl", "systemd-run", "busctl", "docker", "loginctl"):
            program = self.root / "bin" / name
            program.parent.mkdir(exist_ok=True)
            program.write_text(f'#!/bin/sh\nprintf "%s\\n" "{name} $*" >> {self.calls}\n[ -z "$SAYS" ] || {{ echo "$SAYS" >&2; exit 1; }}\n'
                               f'case "$*" in *ExecMainCode*|*is-system-running*) printf "$SHOWS";; esac\n')
            program.chmod(0o755)
        path = mock.patch.dict(os.environ, {"PATH": f"{self.root}/bin:{os.environ['PATH']}"})
        path.start()
        self.addCleanup(path.stop)
        (self.root / "run/lhre").mkdir(parents=True)
        self.systemd = Systemd(self.root / "run/lhre", self.root / "var", cgroups=str(self.root / "cg"), docker=str(self.root / "no.sock"))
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
        self.assertEqual(self.systemd.cgroup(430, False), f"{self.root}/cg/lhre.slice/lhre-j430.slice")
        self.assertEqual(self.systemd.cgroup(430, True), f"{self.root}/cg/lhrespare.slice/lhrespare-j430.slice")
        # On a computer with people, one limit holds for all, so all are in one slice.
        beam = Systemd(self.root, self.root, cgroups="/cg", together=True)
        self.assertEqual([beam.cgroup(1, False), beam.cgroup(2, True)],
                         ["/cg/lhre.slice/lhre-j1.slice", "/cg/lhre.slice/lhre-spare.slice/lhre-spare-j2.slice"])
        beam.limit_all(3e10)
        self.assertEqual(self.called(), "systemctl set-property --runtime lhre.slice MemoryMax=30000000000 MemorySwapMax=0\n")
        # systemd puts a-b-c.slice into a-b.slice
        test = Systemd(self.root, self.root, prefix="lhretest-b", cgroups="/cg")
        self.assertEqual(test.cgroup(1, True), "/cg/lhretestspare.slice/lhretestspare-b.slice/lhretestspare-b-j1.slice")

    def test_an_environment_that_comes_back_in_the_same_kernel_is_a_new_start(self):
        ids = []
        for start in (300, 300, 9100):
            for name, text in (("sys/kernel/random/boot_id", "b1\n"), ("1/stat", f"1 (systemd) S {'0 ' * 18}{start} 0 0\n")):
                path = self.root / "proc" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="ascii")
            ids.append([Systemd(self.root, self.root, proc=str(self.root / "proc"), together=together).boot_id for together in (True, False)])
        self.assertEqual(ids, [["b1-300", "b1"], ["b1-300", "b1"], ["b1-9100", "b1"]])

    def test_the_size_of_this_machine(self):
        memory = int(pathlib.Path("/proc/meminfo").read_text(encoding="ascii").split()[1]) * 1024
        self.assertEqual((self.systemd.threads, self.systemd.memory), (os.cpu_count(), memory))

    def test_spare_work_gets_the_lowest_weight_and_the_caps_are_hard_limits(self):
        self.systemd.prepare({})
        self.assertEqual(self.called(), "systemctl set-property --runtime lhrespare.slice CPUWeight=idle IOWeight=1\n")
        self.systemd.prepare({"max_threads": 12, "max_memory": 16 * 10**9})
        call = self.called()
        for name in ("lhrespare.slice", "lhre.slice"):
            self.assertRegex(call, rf" {name}.* CPUQuota=1200% MemoryMax=16000000000 MemorySwapMax=0")
        # Ubuntu 24.04 starts no program from /run.
        for name in ("bin/docker", "lib/job-start"):
            self.assertTrue(os.access(self.root / "var" / name, os.X_OK), name)

    def test_the_call_that_starts_a_job(self):
        self.systemd.start(430, 1000, 1001, False, "hil-430 Gate laps")
        call = self.called()
        for part in ("--unit=lhre-j430-main.service", "--slice=lhre-j430.slice", "--uid=1000", "--gid=1001", "--service-type=exec",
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
        with mock.patch.dict(os.environ, {"SAYS": "Failed to stop lhre-j1.slice: Unit lhre-j1.slice not loaded."}):
            self.systemd.stop("lhre-j1.slice")  # it is gone already
        with mock.patch.dict(os.environ, {"SAYS": "Failed to connect to bus"}), self.assertRaises(SystemdError):
            self.systemd.stop("lhre-j1.slice")

    def test_the_start_file_is_private_and_a_link_from_before_is_gone(self):
        self.systemd.prepare({})
        victim = self.root / "victim"
        victim.write_text("keep")
        old = self.root / "run/lhre/start/430"
        old.mkdir()
        (old / "start.json").symlink_to(victim)
        self.systemd.file(430, self.uid, self.gid, {"command": ["true"], "env": {"KEY": "v"}, "set": {"HOME": "/h"}})
        file = old / "start.json"
        self.assertEqual((victim.read_text(), file.is_symlink(), oct(file.stat().st_mode & 0o777), oct(old.stat().st_mode & 0o777)),
                         ("keep", False, "0o600", "0o700"))
        start = json.loads(file.read_text(encoding="utf-8"))
        self.assertEqual((start["set"], start["bin"]), ({"HOME": "/h", "LHRE_RUN": str(old)}, f"{self.root}/var/bin"))
        self.assertTrue(self.systemd.can_start(430))
        self.systemd.forget(430)
        self.assertFalse(self.systemd.can_start(430))

    def test_the_person_cannot_make_us_read_another_file(self):
        folder = self.root / "run/lhre/start/430"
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
        folder = self.root / "run/lhre/start/430"
        folder.mkdir(parents=True)
        self.assertFalse(self.systemd.main_is_gone(430, self.uid))  # it did not start yet
        (folder / "pid").write_text("77")
        proc = self.root / "proc/77"
        proc.mkdir(parents=True)
        self.systemd._proc = str(self.root / "proc")
        (proc / "cgroup").write_text("0::/lhre.slice/lhre-j430.slice/lhre-j430-main.service\n")
        self.assertFalse(self.systemd.main_is_gone(430, self.uid))
        (proc / "cgroup").write_text("0::/user.slice/user-1000.slice/session-5.scope\n")  # a new process
        self.assertTrue(self.systemd.main_is_gone(430, self.uid))
        (proc / "cgroup").unlink()
        self.assertTrue(self.systemd.main_is_gone(430, self.uid))

    def test_the_counters(self):
        group = self.group("lhre.slice/lhre-j430.slice")
        self.assertEqual(self.systemd.usage(str(group)), {"cpu_seconds": 0.82086, "memory_peak": 56827904, "disk_written": 4196, "out_of_memory": 2})
        self.assertIsNone(self.systemd.usage(str(group) + "x"))
        (group / "memory.peak").unlink()  # the kernel of WSL can be older
        (group / "memory.current").write_text("7000")
        self.assertEqual(self.systemd.usage(str(group))["memory_peak"], 7000)
        self.assertEqual([self.systemd.alive(str(group)), self.systemd.alive("/gone")], [True, False])
        self.systemd.freeze(str(group), True)
        self.systemd.kill(str(group))
        self.assertEqual(((group / "cgroup.freeze").read_text().strip(), (group / "cgroup.kill").read_text()), ("1", "1"))
        self.systemd.freeze("/gone", True)

    def test_docker_builds(self):
        """The names are the ones of Docker 29 with the systemd driver. A container of a person is no build."""
        self.assertEqual(self.systemd.builds(), {})
        for name in ("docker.service", "system.slice:docker:w98aaaqvqi8coztxevn45jr2w", "docker-4f2a.scope", "ssh.service"):
            self.group(f"system.slice/{name}")
        self.assertEqual(self.systemd.builds(), {"docker.service": 0.82086, "system.slice:docker:w98aaaqvqi8coztxevn45jr2w": 0.82086})

    def test_a_control_group_that_ends_at_this_moment_is_no_error(self):
        group = self.group("lhre.slice/lhre-j430.slice")
        with mock.patch("os.write", side_effect=OSError(19, "No such device")):  # what the kernel said in 3 of 40 stops
            self.systemd.freeze(str(group), False)
        with mock.patch("os.write", side_effect=OSError(5, "Input/output error")), self.assertRaises(OSError):
            self.systemd.freeze(str(group), False)

    def test_root_writes_only_into_files_that_the_kernel_made(self):
        (self.root / "home").mkdir()
        self.systemd.freeze(str(self.root / "home"), True)
        self.assertEqual(list((self.root / "home").iterdir()), [])
        (self.root / "victim").write_text("keep")
        (self.root / "home/cgroup.freeze").symlink_to(self.root / "victim")
        with self.assertRaises(OSError):
            self.systemd.freeze(str(self.root / "home"), True)
        self.assertEqual((self.root / "victim").read_text(), "keep")

    def make_process(self, pid, cgroup, uids="1000 1000 1000 1000", parent=1):
        folder = self.root / "proc" / str(pid)
        folder.mkdir(parents=True)
        (self.root / "proc/stat").write_text("cpu 1\nbtime 1798400000\n")
        (folder / "stat").write_text(f"{pid} (a) b) S {parent} " + "0 " * 17 + "500 0\n")
        (folder / "status").write_text(f"Name:\tx\nUid:\t{chr(9).join(uids.split())}\nGid:\t1\t1\t1\t1\n")
        (folder / "cmdline").write_bytes(b"python\0sweep.py\0")
        (folder / "cgroup").write_text(f"0::{cgroup}\n")
        (folder / "cwd").symlink_to("/work")
        self.systemd._proc = str(self.root / "proc")

    def test_a_process_and_its_owner(self):
        self.group("user.slice/user-1000.slice/session-5.scope")
        self.make_process(77, "/user.slice/user-1000.slice/session-5.scope")
        self.make_process(78, "/user.slice/user-1000.slice/session-5.scope", "1000 0 0 0", parent=77)
        found = self.systemd.process(77)
        self.assertEqual((found["uid"], found["command"], found["folder"], found["cgroup"]),
                         (1000, ["python", "sweep.py"], "/work", f"{self.root}/cg/user.slice/user-1000.slice/session-5.scope"))
        self.assertEqual({pid: one["uid"] for pid, one in self.systemd.tree(77).items()}, {77: 1000, 78: None})  # sudo
        self.assertTrue(self.systemd.in_a_login(found["cgroup"], 1000))
        self.assertTrue(self.systemd.in_a_login(found["cgroup"], 0))
        self.assertFalse(self.systemd.in_a_login(found["cgroup"], 100))
        self.assertFalse(self.systemd.in_a_login(f"{self.root}/cg/system.slice/docker.service", 0))
        with mock.patch("lhre_machines.jobs.systemd.PROCESSES", 1), self.assertRaisesRegex(SystemdError, "more than 1 processes"):
            self.systemd.tree(77)

    def test_who_may_use_docker(self):
        for gid, mine in [(self.gid, True), (2**31, False)]:
            with mock.patch("grp.getgrnam", lambda name, gid=gid: mock.Mock(gr_gid=gid)):
                self.assertEqual((self.systemd.may_use_docker(self.uid), self.systemd.may_use_docker(0)), (mine, True))

    def test_a_control_group_outside_the_tree_of_the_kernel_is_none(self):
        (self.root / "victim").mkdir()
        self.group("a.slice")
        for pid, cgroup in enumerate(["/a.slice/../../victim", "/gone.slice", "", "/../victim"], 80):
            self.make_process(pid, cgroup)
            self.assertIsNone(self.systemd.process(pid), cgroup)

    def test_files_in_shared_memory_stay_after_a_logout(self):
        name = self.systemd.user(self.uid)[0]
        with mock.patch("lhre_machines.jobs.systemd.LINGER", str(self.root)), mock.patch.object(
                self.systemd, "user", lambda uid: (name, "/h", "/bin/sh")):
            self.systemd.keep_files_of(1000)
            self.assertEqual(self.called(), f"loginctl enable-linger {name}\n")
            (self.root / name).touch()
            self.systemd.keep_files_of(1000)
            (self.root / name).unlink()
            self.systemd.keep_files_of(0)  # Ubuntu never deletes the files of a system user
            self.assertEqual(self.called(), "")

    def test_the_programs_of_jobs_survive_a_full_disk(self):
        self.systemd.prepare({})
        with mock.patch("lhre_machines.jobs.systemd.write", side_effect=OSError(28, "No space left on device")):
            self.systemd.prepare({})  # they are there already, so there is nothing to write

    def test_the_machine_shuts_down(self):
        with mock.patch.dict(os.environ, {"SHOWS": "stopping\\n"}):
            self.assertTrue(self.systemd.is_stopping())
        with mock.patch.dict(os.environ, {"SHOWS": "degraded\\n"}):
            self.assertFalse(self.systemd.is_stopping())

    def test_the_end_as_systemd_says_it(self):
        for code, status, exit_code, name in [(1, 0, 0, None), (1, 125, 125, None), (2, 15, 143, "SIGTERM"), (3, 11, 139, "SIGSEGV"), (2, 40, 168, "signal 40")]:
            with self.subTest(status), mock.patch.dict(os.environ, {
                    "SHOWS": f"ExecMainExitTimestamp=@1798483436\\nExecMainCode={code}\\nExecMainStatus={status}\\n"}):
                self.assertEqual(self.systemd.ended(430), {"at": 1798483436, "exit_code": exit_code, "signal": name})
                self.assertIn(" lhre-j430-main.service ", self.called())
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
            self.assertIn('"label": ["lhre.job=hil-430"]', answers["asked"])
            for state in ("running", "restarting", "paused", "removing", "created"):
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

    def test_docker_stop_for_the_containers_of_a_job(self):
        orders, free = [], threading.Event()
        when = {"aa": int(time.time()), "bb": 5, "cc": time.time() + 60}  # cc belongs to the next start of the job

        class Docker(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                asked = urllib.parse.unquote(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps([{"Id": name, "Created": when[name]} for name in when if '"lhre.job=hil-430"' in asked and '"restarting"' in asked]).encode())
                orders.append("list")

            def do_POST(self):
                orders.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                if "aa/stop" in self.path:
                    free.wait(20)  # a container that does not hear TERM
                self.send_response(500 if orders.count(orders[-1]) == 1 and "bb/update" in self.path else 200)
                self.end_headers()

            def log_message(self, *_):
                pass

        class Server(socketserver.ThreadingUnixStreamServer):
            def get_request(self):
                return super().get_request()[0], ("local", 0)

            def handle_error(self, *_):
                pass  # We do not wait for the answer.
        with self.assertNoLogs(level="ERROR"):
            self.systemd.end_containers("hil-429")  # There is no Docker yet, and this is no fault.
            time.sleep(0.3)
        with Server(str(self.root / "no.sock"), Docker) as server, mock.patch("lhre_machines.jobs.systemd.DOCKER_STARTS", 0.2):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            start = time.monotonic()
            for job in ("hil-430", "hil-431"):
                self.systemd.end_containers(job)
            self.assertLess(time.monotonic() - start, 0.1)  # It does not hold the loop.
            while orders.count("list") < 2 and time.monotonic() < start + 10:
                time.sleep(0.02)
            free.set()
            server.shutdown()
        never = {"RestartPolicy": {"Name": "no"}}
        self.assertEqual(orders, ["list", ("/containers/aa/stop?t=30", {}), ("/containers/bb/stop?t=30", {}), ("/containers/aa/update", never),
                                  ("/containers/bb/update", never), ("/containers/bb/update", never), "list"])

    def test_a_process_is_the_same_one_until_it_ends(self):
        self.group("a.slice")
        self.make_process(7, "/a.slice")
        start = self.systemd.process(7)["start"]
        self.assertEqual([self.systemd.runs(7, start), self.systemd.runs(7, start + 1), self.systemd.runs(8, start)], [True, False, False])
        (self.root / "proc/7/status").write_text("State:\tZ (zombie)\nUid:\t1\t1\t1\t1\n")
        self.assertFalse(self.systemd.runs(7, start))

    def test_when_a_job_asked_for_its_last_container(self):
        self.assertEqual(self.systemd.docker_called_at(430), 0)
        file = self.root / "run/lhre/start/430/docker"
        file.parent.mkdir(parents=True)
        file.touch()
        os.utime(file, (5, 1798483436))
        self.assertEqual(self.systemd.docker_called_at(430), 1798483436)

    def test_moving_processes_into_a_job(self):
        # systemd answers before it moves them. We do not wait for it, because all people wait with us.
        scope = self.systemd.hold(430, True, [7, 8], "hil-430 Sweep")
        self.assertEqual(scope, f"{self.root}/cg/lhrespare.slice/lhrespare-j430.slice/lhre-j430-main.scope")
        self.assertIn("StartTransientUnit ssa(sv)a(sa(sv)) lhre-j430-main.scope fail 6 Slice s lhrespare-j430.slice PIDs au 2 7 8 ", self.called())

    def test_a_move_is_done_when_each_process_is_there(self):
        """systemd moves one after the other. So a look at the first ones says nothing about the last ones."""
        scope, place = self.group("lhre.slice/lhre-j430.slice/lhre-j430-main.scope"), "/lhre.slice/lhre-j430.slice/lhre-j430-main.scope"
        self.group("user.slice/user-1000.slice/session-5.scope")
        self.make_process(7, place)
        self.make_process(8, "/user.slice/user-1000.slice/session-5.scope", "33 33 33 33")
        (scope / "cgroup.procs").write_text("7\n")
        self.assertIsNone(self.systemd.moved([7, 8], str(scope)))
        (self.root / "proc/8/cgroup").write_text(f"0::{place}\n")
        (scope / "cgroup.procs").write_text("7\n8\n")
        self.assertEqual(self.systemd.moved([7, 8], str(scope)), {1000, 33})
        self.assertEqual(self.systemd.moved([7, 9], str(scope)), {1000, 33})  # 9 has ended, and 8 is a child from after the look
        self.assertEqual(self.systemd.moved([9], f"{scope}x"), set())

    def test_an_empty_scope_ends_and_one_with_processes_stays(self):
        scope = self.group("lhre.slice/lhre-j430.slice/lhre-j430-main.scope")
        self.systemd.let_go(430, str(scope))
        self.assertEqual(self.called(), "")
        (scope / "cgroup.events").write_text("populated 0\nfrozen 0\n")
        self.systemd.let_go(430, str(scope))
        self.assertEqual(self.called(), "systemctl --no-block stop lhre-j430-main.scope\n")

    def test_each_start_in_the_same_place_has_its_own_number(self):
        group = self.group("system.slice/render.service")
        before = self.systemd.instance(str(group))
        self.assertEqual(before, self.systemd.instance(str(group)))
        group.rename(self.root / "old")
        self.assertIsNone(self.systemd.instance(str(group)))
        group.mkdir()
        self.assertNotIn(self.systemd.instance(str(group)), (None, before))

    def test_a_service_is_never_frozen(self):
        group = self.group("system.slice/render.service")
        with self.assertRaisesRegex(SystemdError, "never freezes"):
            self.systemd.freeze(str(group), True)
        self.assertEqual((group / "cgroup.freeze").read_text(), "0\n")
        self.systemd.freeze(str(group), False)

    def test_a_process_that_ended_and_that_nobody_asked_about(self):
        """It is in the list (state Z), and no one can move it."""
        self.systemd._cgroups = "/sys/fs/cgroup"
        with subprocess.Popen(["true"]) as ended:
            stat = pathlib.Path(f"/proc/{ended.pid}/stat")
            while stat.read_text(encoding="ascii").rpartition(")")[2].split()[0] != "Z":
                time.sleep(0.01)
            self.assertIsNone(self.systemd.process(ended.pid))
            self.assertNotIn(ended.pid, self.systemd.tree(os.getpid()))

    def test_a_process_and_its_children(self):
        with subprocess.Popen(["sh", "-c", "sleep 60 & echo $!; wait"], stdout=subprocess.PIPE, text=True) as parent:
            child = int(parent.stdout.readline())
            self.systemd._cgroups = "/sys/fs/cgroup"
            try:
                self.assertEqual(list(self.systemd.tree(parent.pid)), [parent.pid, child])
                self.assertEqual({one["uid"] for one in self.systemd.tree(parent.pid).values()}, {self.uid})
                found = self.systemd.process(parent.pid)
                self.assertEqual((found["uid"], found["command"][:2], found["folder"]), (self.uid, ["sh", "-c"], os.getcwd()))
            finally:
                os.kill(child, 9)
        self.assertIsNone(self.systemd.process(parent.pid))


class Attack(Layer):
    """A person gives agentd a path in place of a process. Each of these worked before."""

    def test_a_path_is_no_pid(self):
        evil, victim = self.root / "home/evil", self.root / "victim"
        for folder in (evil, victim):
            folder.mkdir(parents=True)
        self.make_process(1, "/")
        for file in (self.root / "proc/1").iterdir():
            if not file.is_symlink():
                (evil / file.name).write_bytes(file.read_bytes())
        (evil / "cwd").symlink_to("/")
        (self.root / "secret").write_text("root only")
        (evil / "cmdline").unlink()
        (evil / "cmdline").symlink_to(self.root / "secret")
        (evil / "cgroup").write_text("0::/../victim\n")
        queue = Queue(self.root / "state", {"name": "hil", "takes_jobs": True}, self.systemd, lambda pid: None, lambda: 0)
        self.addCleanup(queue.close)
        peer = Peer(1, self.uid, self.gid)
        answers = [ask(queue, {"op": "adopt", "args": {"pid": "../home/evil", "title": "x"}, "person": "Ada Park", "why": "x"}, peer)]
        for op in ("pause", "resume", "stop"):
            answers.append(ask(queue, {"op": op, "args": {"id": "hil-1"}, "person": "Ada Park", "why": "x"}, peer))
        self.assertNotIn("root only", json.dumps(answers))
        self.assertEqual(list(victim.iterdir()), [])
        self.assertFalse(any(answer["ok"] for answer in answers))


if __name__ == "__main__":
    unittest.main()
