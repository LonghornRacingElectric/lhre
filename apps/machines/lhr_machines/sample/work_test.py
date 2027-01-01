"""The `work` record: what runs, whose it is and which processes it has."""

import sys
import unittest

from lhr_machines import contract
from lhr_machines.sample.containers import Containers
from lhr_machines.sample.for_tests import BOOT, FakeMachine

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
        machine.group("lhr.slice/lhr-j430.slice/lhr-j430-main.service", pids=[10])
        machine.group("lhr.slice/lhr-j430.slice/docker-cccccccccccc.scope", pids=[11])
        machine.process(10, ["bash", "tire.sh"])
        machine.process(11, ["gz", "sim"], uid=12345)
        group = self.group(machine.sampler().work({"lhr-j430.slice": job}), "job:hil-430")
        self.assertEqual((group["owner"], group["job"], group["title"], group["folder"], group["started_at"]),
                         ("filed", "hil-430", "Tire sweep, #577", "~/agents/tire", BOOT + 20))
        self.assertEqual(group["login"], job["login"])
        self.assertEqual({(one["pid"], one["user"]) for one in group["processes"]}, {(10, "sam"), (11, "12345")})

    def test_a_slice_of_a_job_that_ended_is_still_filed(self):
        # Its number starts like the number of a job that runs.
        job = contract.new_job(id="hil-430", machine="hil", title="Tire sweep", person="Ada Park", filed_at=1)
        self.machine.group("lhr.slice/lhr-j430.slice", pids=[10])
        self.machine.group("lhr.slice/lhr-j43.slice/docker-cccccccccccc.scope", pids=[11])
        for pid in (10, 11):
            self.machine.process(pid, ["gz", "sim"])
        groups = self.machine.sampler().work({"lhr-j430.slice": job})["groups"]
        self.assertEqual({(group["key"], group["owner"]) for group in groups},
                         {("job:hil-430", "filed"), ("service:lhr-j43.slice", "filed"), ("service:other", "system")})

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

    def test_a_docker_that_failed_gets_a_minute(self):
        answers, now = [(500, {}), (200, [{"Names": ["/trial"], "Image": "x", "Mounts": []}])], [0]
        self.machine.serve("run/docker.sock", lambda url: answers.pop(0))
        containers = Containers(str(self.machine.root), lambda: now[0])
        names = []
        for now[0] in (5, 64, 65, 66):
            names.append(containers.get("aaaaaaaaaaaa")["name"])
        self.assertEqual(names, ["aaaaaaaaaaaa", "aaaaaaaaaaaa", "trial", "trial"])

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

    def test_a_process_that_ends_while_we_look(self):
        self.machine.group(LOGIN, pids=[10, 11])
        self.machine.process(10, ["bash"])
        self.assertEqual(len(self.group(self.machine.sampler().work({}), "login:5")["processes"]), 1)


if __name__ == "__main__":
    unittest.main()
