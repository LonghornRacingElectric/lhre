"""The `work` record: what runs, whose it is and which processes it has."""

import errno
import json
import os
import sys
import threading
import unittest
from unittest import mock

from lhre_machines import contract
from lhre_machines.sample import processes
from lhre_machines.sample import sampler as sampler_module
from lhre_machines.sample.for_tests import BOOT, FakeMachine

USER = "user.slice/user-1000.slice"
LOGIN = f"{USER}/session-5.scope"
DOCKER = "system.slice/docker-aaaaaaaaaaaaffff.scope"


@unittest.skipUnless(sys.platform == "linux", "the collector reads Linux control groups")
class Work(unittest.TestCase):
    def setUp(self):
        self.machine = FakeMachine(self)

    def group(self, record, key):
        return next(group for group in record["groups"] if group["key"] == key)

    def titled(self, *commands, cwd="/home/sam", **config):
        """Title and folder of a login that runs these commands in a folder."""
        pids = range(90, 90 + len(commands))
        self.machine.group(LOGIN, pids=pids)
        for pid, command in zip(pids, commands, strict=True):
            self.machine.process(pid, command.split(), cwd=cwd)
        group = self.group(self.machine.sampler(**config).work({}), "login:5")
        return group["title"], group["folder"]

    def test_a_login_with_work_that_nobody_filed(self):
        machine = self.machine
        machine.group(LOGIN, usage=60, pids=[10, 11], memory=5000, cache=70_000)
        machine.process(10, ["bash", "night.sh", "44"], ticks=0, started=50_100, pages=10, cwd="/home/sam/sweep")
        machine.process(11, ["/usr/bin/python3", "judge.py", "--jobs", "44"], ticks=6000, started=50_200, nice=19,
                        pages=300, cwd="/home/sam/sweep/main/robot")
        machine.put("run/systemd/sessions/5", "UID=1000\nUSER=sam\nLEADER=9\nREALTIME=1796436940123456\n")
        sampler = machine.sampler()
        machine.wait(30, busy=70)
        machine.use(LOGIN, 60)
        machine.process(11, ["/usr/bin/python3", "judge.py", "--jobs", "44"], ticks=6000 + 4500, started=50_200,
                        nice=19, pages=300)
        record = sampler.work({})
        self.assertEqual((record["schema"], record["kind"], record["machine"], record["at"]), (1, "work", "hil", BOOT + 1030))
        group = self.group(record, "login:5")
        processes = group.pop("processes")
        self.assertEqual(group, {
            "key": "login:5", "owner": "unfiled", "job": None, "title": "~/sweep", "cpu": 2.0, "memory": 5000,
            "cpu_seconds": 120.0, "started_at": BOOT + 501, "nice": 19, "folder": "~/sweep/main/robot",
            "login": {"at": 1796436940, "from": "hil", "person": None, "key": None}, "container": None})
        self.assertEqual(processes[0], {"pid": 11, "command": "/usr/bin/python3 judge.py --jobs 44", "cpu": 1.5,
                                        "memory": 300 * 4096, "started_at": BOOT + 502, "user": "sam"})
        self.assertEqual([one["pid"] for one in processes], [11, 10])

    def test_a_job_shows_what_its_record_says(self):
        job = contract.new_job(id="hil-430", machine="hil", title="Tire sweep, #577", person="Ada Park", filed_at=1,
                               started_at=BOOT + 20, folder="~/agents/tire", login={"at": 5, "person": "Ada Park"})
        machine = self.machine
        # A job has its first process and its containers in groups below the slice.
        machine.group("lhre.slice/lhre-j430.slice/lhre-j430-main.service", pids=[10])
        machine.group("lhre.slice/lhre-j430.slice/docker-cccccccccccc.scope", pids=[11])
        machine.process(10, ["bash", "tire.sh"])
        machine.process(11, ["gz", "sim"], uid=12345)
        group = self.group(machine.sampler().work({"lhre-j430.slice": job}), "job:hil-430")
        self.assertEqual((group["owner"], group["job"], group["title"], group["folder"], group["started_at"]),
                         ("filed", "hil-430", "Tire sweep, #577", "~/agents/tire", BOOT + 20))
        self.assertEqual(group["login"], job["login"])
        self.assertEqual({(one["pid"], one["user"]) for one in group["processes"]}, {(10, "sam"), (11, "12345")})

    def test_the_lines_of_an_adopted_job_and_of_its_old_login(self):
        m, machine = 1_024_000, self.machine
        job = contract.new_job(id="hil-430", machine="hil", title="Tire sweep", person="Ada Park", filed_at=1, notes=["adopted"])
        machine.group("lhre.slice/lhre-j430.slice", pids=[10], memory=2 * m)
        machine.process(10, ["python", "sweep.py"], own=21 * m)
        # Login 5 began the job. Login 6 has a file of its own in /dev/shm, which no process has open.
        machine.group(LOGIN, pids=[20], memory=20 * m)
        machine.process(20, ["sleep", "9"], own=m)
        machine.group(f"{USER}/session-6.scope", pids=[30])
        machine.memory(f"{USER}/session-6.scope", 3 * m, shared=2 * m)
        machine.process(30, ["bash"], own=m)
        machine.memory("user.slice", 23 * m, shared=2 * m)
        groups = machine.sampler().work({"lhre-j430.slice": job})["groups"]
        self.assertEqual({group["key"]: group["memory"] for group in groups},
                         {"job:hil-430": 21 * m, "login:5": m, "login:6": 3 * m, "service:other": 15 * m})

    def test_a_slice_of_a_job_that_ended_is_still_filed(self):
        # Its number starts like the number of a job that runs.
        job = contract.new_job(id="hil-430", machine="hil", title="Tire sweep", person="Ada Park", filed_at=1)
        self.machine.group("lhre.slice/lhre-j430.slice", pids=[10])
        self.machine.group("lhre.slice/lhre-j43.slice/docker-cccccccccccc.scope", pids=[11])
        for pid in (10, 11):
            self.machine.process(pid, ["gz", "sim"])
        groups = self.machine.sampler().work({"lhre-j430.slice": job})["groups"]
        self.assertEqual({(group["key"], group["owner"]) for group in groups},
                         {("job:hil-430", "filed"), ("service:lhre-j43.slice", "filed"), ("service:other", "system")})

    def test_a_container_outside_a_job(self):
        asked = []

        def docker(url):
            asked.append(url)
            mounts = [{"Type": "tmpfs"}, {"Type": "volume", "Source": "/var/lib/docker/volumes/x"},
                      {"Type": "bind", "Source": "/home/sam/trial"}]
            return 200, [{"Names": ["/trial-7"], "Image": "lhr-dev:carviz", "Mounts": mounts}]

        self.machine.serve("run/docker.sock", docker)
        self.machine.group(DOCKER, pids=[10])
        self.machine.process(10, ["sleep", "9"], cwd="/ws")
        sampler = self.machine.sampler()
        sampler.sample({})
        group = self.group(sampler.work({}), "container:aaaaaaaaaaaa")
        self.assertEqual((group["owner"], group["title"], group["folder"], group["login"], group["container"]),
                         ("unfiled", "trial-7", "~/trial", None, {"name": "trial-7", "image": "lhr-dev:carviz"}))
        self.assertEqual(len(asked), 1)
        # The address of one container would also answer with its environment variables.
        self.assertTrue(asked[0].startswith("/containers/json?"), asked)

    def test_a_docker_that_does_not_answer(self):
        self.machine.group(DOCKER, pids=[10])
        self.machine.process(10, ["sleep", "9"])
        self.machine.serve("run/docker.sock", lambda url: (500, {"message": "busy"}))
        group = self.group(self.machine.sampler().work({}), "container:aaaaaaaaaaaa")
        self.assertEqual((group["title"], group["container"]), ("aaaaaaaaaaaa", {"name": "aaaaaaaaaaaa", "image": None}))

    def test_the_title_is_the_folder_that_names_the_work(self):
        for commands, cwd, title, folder in [
            (["python a.py"], "/home/sam/agents/tire/out/1", "~/agents/tire", "~/agents/tire/out/1"),
            (["python a.py"], "/mnt/data/runs/1", "/mnt/data", "/mnt/data/runs/1"),
            (["sleep 5", "bash /home/sam/.venv/bin/x /home/sam/sweep/run.sh"], "/home/sam", "~/sweep", "~"),
            (["python ~/late/run.py"], "/home/sam", "~/late", "~"),
            (["sleep 5"], "/home/sam", "~", "~"),
            (["sleep 5"], "/home/samuel", "/home/samuel", "/home/samuel"),
        ]:
            with self.subTest(commands, cwd=cwd):
                self.setUp()
                self.assertEqual(self.titled(*commands, cwd=cwd), (title, folder))

    def test_secrets_and_long_commands(self):
        self.machine.group(LOGIN, pids=[10])
        self.machine.process(10, ["curl", "--token", "abc123", *["xxx"] * 200])
        command = self.group(self.machine.sampler().work({}), "login:5")["processes"][0]["command"]
        self.assertTrue(command.startswith("curl --token *** xxx"), command)
        self.assertEqual(len(command), 400)

    def test_short_commands_do_not_open_the_command_line(self):
        self.machine.group(LOGIN, pids=[10])
        self.machine.process(10, ["/opt/ros/planner", "--ros-args"])
        cmdline = self.machine.root / "proc/10/cmdline"
        cmdline.unlink()
        cmdline.mkdir()  # to read it is now an error
        processes = self.group(self.machine.sampler(short_commands=True).work({}), "login:5")["processes"]
        self.assertEqual(processes[0]["command"], "planner")

    def test_a_process_that_is_new_or_that_we_did_not_look_at(self):
        machine = self.machine
        machine.group(LOGIN, pids=[10])
        machine.process(10, ["bash"], ticks=5)
        machine.group("system.slice/fwupd.service", pids=[20])
        machine.process(20, ["fwupd"], ticks=90_000, started=3000)
        sampler = machine.sampler()
        machine.wait(10, busy=30)
        machine.group(LOGIN, pids=[10, 11])
        machine.process(11, ["make"], ticks=400, started=100_300)
        machine.use("system.slice/fwupd.service", 20)
        record = sampler.work({})
        cpu = {one["command"]: one["cpu"] for one in self.group(record, "login:5")["processes"]}
        self.assertEqual(cpu, {"bash": 0, "make": 0.4})
        # It was small before, so nobody counted its processes. 900 s in 10 s would be wrong.
        self.assertIsNone(self.group(record, "service:fwupd")["processes"][0]["cpu"])

    def test_small_services_are_one_group_and_the_groups_add_up(self):
        machine = self.machine
        for name, memory in (("docker", 1000), ("cron", 499_000_000), ("db", 500_000_000)):
            machine.group(f"system.slice/{name}.service", pids=[10], memory=memory)
        machine.process(10, ["x"])
        machine.put("proc/meminfo", "MemTotal:  4000000 kB\nMemAvailable:  2000000 kB\n")
        sampler = machine.sampler()
        machine.wait(10, busy=100)
        machine.use("system.slice/docker.service", 0.5)
        machine.use("system.slice/cron.service", 0.4)
        groups = sampler.work({})["groups"]
        self.assertEqual([(group["key"], group["cpu"]) for group in groups],
                         [("service:other", 9.95), ("service:docker", 0.05), ("service:db", 0)])
        self.assertEqual(sum(group["memory"] for group in groups), 2_048_000_000)
        self.assertEqual({group["owner"] for group in groups}, {"system"})

    def test_at_most_12_processes(self):
        self.machine.group(LOGIN, pids=range(100, 120))
        for pid in range(100, 120):
            self.machine.process(pid, [f"p{pid}"], pages=pid)
        processes = self.group(self.machine.sampler().work({}), "login:5")["processes"]
        self.assertEqual([one["pid"] for one in processes], list(range(119, 107, -1)))

    def test_names_cannot_add_lines_or_escape_codes(self):
        folder = self.machine.root / "home/sam/a\nb"
        folder.mkdir(parents=True)
        self.machine.group(LOGIN, pids=[10, 11])
        self.machine.process(10, ["sh", "-c", "echo\n\x1b]0;x"], cwd="/home/sam/a\nb", pages=300)
        self.machine.process(11, [""], name="x\n\x1b[2J")
        group = self.group(self.machine.sampler().work({}), "login:5")
        self.assertEqual((group["title"], group["folder"]), ("~/a b", "~/a b"))
        self.assertEqual([one["command"] for one in group["processes"]], ["sh -c 'echo  ]0;x'", "x  [2J"])

    def deep(self, name, levels):
        """Folders below the control groups of a user, each in the one before, and the end of them."""
        top = self.machine.root / f"sys/fs/cgroup/{USER}/user@1000.service"
        top.mkdir(parents=True, exist_ok=True)
        ends = [os.open(top, os.O_RDONLY)]
        for _ in range(levels):
            os.mkdir(name, dir_fd=ends[-1])
            ends.append(os.open(name, os.O_RDONLY, dir_fd=ends[-1]))

        def remove():
            os.close(ends.pop())
            while ends:
                os.rmdir(name, dir_fd=ends[-1])
                os.close(ends.pop())

        self.addCleanup(remove)

    def test_control_groups_inside_each_other_do_not_stop_us(self):
        for name, levels in (("a", 900), ("b" * 250, 20)):  # many, and a path that is too long to open
            with self.subTest(levels):
                self.setUp()
                self.machine.group(f"{USER}/user@1000.service", usage=5, pids=[10], memory=600_000_000)
                self.machine.group(LOGIN, pids=[11])
                self.machine.process(10, ["make"])
                self.machine.process(11, ["python", "a.py"])
                self.deep(name, levels)
                limit = sys.getrecursionlimit()
                sys.setrecursionlimit(600)
                self.addCleanup(sys.setrecursionlimit, limit)
                record = self.machine.sampler().work({})
                self.assertEqual([one["command"] for one in self.group(record, "login:5")["processes"]], ["python a.py"])
                self.assertEqual([one["command"] for one in self.group(record, "service:user@1000")["processes"]], ["make"])

    def test_one_look_has_a_limit(self):
        self.machine.group(LOGIN, pids=range(100, 5100))
        for number in range(300):
            self.machine.group(f"{USER}/user@1000.service/g{number}", pids=[number + 6000])
        self.machine.process(100, ["bash"])
        with mock.patch.object(processes, "process", wraps=processes.process) as process:
            path = str(self.machine.root / f"sys/fs/cgroup/{USER}")
            processes.processes(str(self.machine.root / "proc"), f"{path}/session-5.scope")
            # None of these processes lives, so the first 1000 numbers do not fill the list.
            self.assertLessEqual(process.call_count, 1001)
            process.reset_mock()
            processes.processes(str(self.machine.root / "proc"), f"{path}/user@1000.service")
            self.assertEqual(process.call_count, 199)

    def test_a_process_that_holds_its_command_line(self):
        machine = self.machine
        machine.group(LOGIN, pids=[10, 11, 12])
        for pid in (10, 11, 12):
            machine.process(pid, [f"p{pid}", "--run"], pages=pid)
        pipe = machine.root / "proc/11/cmdline"
        pipe.unlink()
        os.mkfifo(pipe)  # who opens it waits, as for the lock of the process

        def let_go():
            for thread in threading.enumerate():
                if thread.name == "commands":
                    os.close(os.open(pipe, os.O_RDWR | os.O_NONBLOCK))
                    thread.join(5)

        self.addCleanup(let_go)
        sampler = machine.sampler()
        with mock.patch.object(processes, "PATIENCE", 0.1):
            commands = [[one["command"] for one in self.group(sampler.work({}), "login:5")["processes"]] for _ in range(2)]
            with mock.patch.object(processes, "MOST_STUCK", 1):
                commands.append([one["command"] for one in self.group(sampler.work({}), "login:5")["processes"]])
        # The first time, nobody knows yet who holds us, so p10 after it has only its name. With too
        # many threads that wait, nobody reads a command line.
        self.assertEqual(commands, [["p12 --run", "p11", "p10"], ["p12 --run", "p11", "p10 --run"], ["p12", "p11", "p10"]])

    def test_only_the_start_of_a_very_long_command_is_read(self):
        # Two megabytes of words would take the search for secrets some seconds.
        self.machine.group(LOGIN, pids=[10])
        self.machine.process(10, ["a=b"] * 500_000, name="long")
        with mock.patch.object(processes, "hide_secrets", wraps=processes.hide_secrets) as hide:
            self.assertEqual(len(self.group(self.machine.sampler().work({}), "login:5")["processes"][0]["command"]), 400)
        self.assertLessEqual(sum(map(len, hide.call_args[0][0])), 2048)

    def test_a_folder_with_a_path_that_is_too_long(self):
        self.machine.group(LOGIN, pids=[10])
        self.machine.process(10, ["sleep", "5"])
        with mock.patch.object(os, "readlink", side_effect=OSError(errno.ENAMETOOLONG, "File name too long")):
            self.assertEqual(self.group(self.machine.sampler().work({}), "login:5")["title"], "Login 5")

    def many(self, count, command="python"):
        """Logins 1 to `count`. Login n uses n/100 threads."""
        for number in range(1, count + 1):
            pids = range(number * 100, number * 100 + 12)
            self.machine.group(f"{USER}/session-{number}.scope", pids=pids)
            for pid in pids:
                self.machine.process(pid, [command])
        sampler = self.machine.sampler()
        self.machine.wait(10, busy=400)
        for number in range(1, count + 1):
            self.machine.use(f"{USER}/session-{number}.scope", number / 10)
        return sampler

    def test_somebody_who_logs_in_a_hundred_times(self):
        job = contract.new_job(id="hil-1", machine="hil", title="Tire sweep", person="Ada Park", filed_at=1)
        self.machine.group("lhre.slice/lhre-j1.slice", pids=[10])
        self.machine.process(10, ["gz"])
        groups = self.many(40).work({"lhre-j1.slice": job})["groups"]
        self.assertEqual(len(groups), 42)
        self.setUp()
        self.machine.group("lhre.slice/lhre-j1.slice", pids=[10])
        self.machine.process(10, ["gz"])
        groups = self.many(44 + 20).work({"lhre-j1.slice": job})["groups"]
        # 50 lines, one for the 15 logins with the least load, one for the system.
        self.assertEqual(len(groups), 52)
        self.assertIn("job:hil-1", [group["key"] for group in groups])
        more = next(group for group in groups if group["key"] == "service:more")
        self.assertEqual((more["owner"], more["title"], more["cpu"]), ("unfiled", "15 more logins and containers", 1.2))

    def test_one_look_reads_200_command_lines(self):
        record = self.many(50, command="c" * 30).work({})
        longest = [max(len(one["command"]) for one in self.group(record, f"login:{number}")["processes"]) for number in (50, 20)]
        self.assertEqual(longest, [30, 15])  # the kernel keeps 15 letters of a name

    def test_processes_above_the_limit_do_not_hide_a_login(self):
        with mock.patch.object(sampler_module, "MOST_LOOKED_AT", 24):
            groups = self.many(5).work({})["groups"]
        self.assertEqual({group["key"]: group["cpu"] for group in groups if group["owner"] == "unfiled"},
                         {"login:5": 0.05, "login:4": 0.04, "service:more": 0.06})

    def test_a_login_that_just_ended_has_no_line(self):
        self.machine.group(LOGIN)
        self.assertEqual([group["key"] for group in self.machine.sampler().work({})["groups"]], ["service:other"])

    def test_the_record_is_never_too_large_for_the_server(self):
        record = self.many(50, command="\U0001f600" * 400).work({})
        self.assertLess(len(json.dumps(record)), 512 * 1024)
        self.assertEqual([len(self.group(record, f"login:{number}")["processes"]) for number in (50, 1)], [12, 0])

    def test_a_fault_in_one_part_costs_only_that_part(self):
        self.machine.group(LOGIN, pids=[10])
        self.machine.process(10, ["bash"])
        (self.machine.root / "etc/passwd").unlink()
        with self.assertLogs(level="ERROR") as logs:
            sampler = self.machine.sampler()
            for _ in range(3):
                group = self.group(sampler.work({}), "login:5")
        self.assertEqual(group["processes"][0]["user"], "1000")
        self.assertEqual(len(logs.records), 1)  # not one for each look
        events = [event for event in sampler.events() if event["kind"] == "collector"]
        self.assertEqual(len(events), 1)
        self.assertTrue(events[0]["text"].startswith("users failed: "), events)

    def test_a_folder_of_users_with_another_name(self):
        self.machine.group("user.slice/user-night.slice/work.service", pids=[10], memory=600_000_000)
        self.machine.process(10, ["make"])
        self.assertEqual(self.group(self.machine.sampler().work({}), "service:work")["owner"], "unfiled")

    def test_a_process_that_ends_while_we_look(self):
        self.machine.group(LOGIN, pids=[10, 11])
        self.machine.process(10, ["bash"])
        self.assertEqual(len(self.group(self.machine.sampler().work({}), "login:5")["processes"]), 1)


if __name__ == "__main__":
    unittest.main()
