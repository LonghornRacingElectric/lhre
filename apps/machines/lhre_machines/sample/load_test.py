"""The `sample` record: who uses the CPU and the memory. Each expected value is a sum by hand."""

import shutil
import sys
import unittest
from unittest import mock

from lhre_machines import contract
from lhre_machines.sample.for_tests import BOOT, FakeMachine

USER = "user.slice/user-1000.slice"
LOGIN = f"{USER}/session-5.scope"
DOCKER = "system.slice/docker-{}ffff.scope"
JOB = contract.new_job(id="hil-430", machine="hil", title="Tire sweep", person="Ada Park", filed_at=1)
ACTIVE = {"lhre-j430.slice": JOB}
M = 1_024_000


@unittest.skipUnless(sys.platform == "linux", "the collector reads Linux control groups")
class Load(unittest.TestCase):
    def setUp(self):
        self.machine = FakeMachine(self)

    def owners(self, sampler, active=ACTIVE):
        cpu = contract.check_sample(sampler.sample(active))["cpu"]
        self.assertAlmostEqual(sum(cpu["by_owner"].values()), cpu["busy"], places=6)
        return cpu

    def test_each_part_of_the_tree_has_its_owner(self):
        machine = self.machine
        for path in ("lhre.slice/lhre-j430.slice", "ci.slice", LOGIN, f"{USER}/user@1000.service",
                     "user.slice/user-60579.slice/session-c2.scope", "system.slice/docker.service", "init.scope",
                     "machine.slice/vm.scope", DOCKER.format("aaaaaaaaaaaa"), DOCKER.format("bbbbbbbbbbbb")):
            machine.group(path, usage=100)
        names = {"aaaaaaaaaaaa": "kafka", "bbbbbbbbbbbb": "trial"}

        def docker(url):
            key = next(key for key in names if key in url)
            return 200, [{"Names": [f"/{names[key]}"], "Image": "some:dev", "Mounts": []}]

        machine.serve("run/docker.sock", docker)
        sampler = machine.sampler(services=["kafka"])
        machine.wait(10, busy=300)
        machine.use("lhre.slice/lhre-j430.slice", 100)
        machine.use("ci.slice", 50)
        machine.use(LOGIN, 20)
        machine.use(f"{USER}/user@1000.service", 4)
        machine.use("machine.slice/vm.scope", 3)
        machine.use(DOCKER.format("bbbbbbbbbbbb"), 2)
        machine.use(DOCKER.format("aaaaaaaaaaaa"), 30)
        machine.use("user.slice/user-60579.slice/session-c2.scope", 1)
        machine.use("system.slice/docker.service", 6)
        cpu = self.owners(sampler)
        self.assertEqual(cpu["busy"], 30.0)
        # System: 30 + 1 + 6 in groups, and 84 thread-seconds of the kernel, which no group has.
        self.assertEqual(cpu["by_owner"], {"filed": 10.0, "ci": 5.0, "unfiled": 2.9, "system": 12.1})
        self.assertEqual(cpu["by_job"], {"hil-430": 10.0})
        self.assertEqual((cpu["threads"], cpu["load1"]), (48, 44.35))

    def test_the_load_is_since_the_last_sample(self):
        machine = self.machine
        machine.group(LOGIN, usage=7000)
        sampler = machine.sampler()
        for used in (30, 120):
            machine.wait(10, busy=used)
            machine.use(LOGIN, used)
            sampler.work({})  # has its own last time
            self.assertEqual(self.owners(sampler)["by_owner"]["unfiled"], used / 10)

    def test_a_login_that_ended_still_counts(self):
        machine = self.machine
        machine.group(LOGIN, usage=5)
        sampler = machine.sampler()
        machine.wait(10, busy=80)
        machine.use(LOGIN, 80)
        machine.end(LOGIN)
        self.assertEqual(self.owners(sampler)["by_owner"], {"filed": 0, "ci": 0, "unfiled": 8.0, "system": 0})

    def test_the_last_seconds_of_a_container_count_as_the_container_did(self):
        machine = self.machine
        machine.group(DOCKER.format("bbbbbbbbbbbb"), usage=5)
        machine.group(DOCKER.format("aaaaaaaaaaaa"), usage=5)  # this one goes on
        machine.group("system.slice/cron.service", usage=5)
        sampler = machine.sampler()
        machine.wait(10, busy=60)
        machine.use(DOCKER.format("bbbbbbbbbbbb"), 40)
        machine.use("system.slice/cron.service", 20)
        machine.end(DOCKER.format("bbbbbbbbbbbb"))
        self.assertEqual(self.owners(sampler)["by_owner"], {"filed": 0, "ci": 0, "unfiled": 4.0, "system": 2.0})
        machine.wait(10, busy=30)
        machine.use("system.slice/cron.service", 30)
        machine.end("system.slice/cron.service")
        self.assertEqual(self.owners(sampler)["by_owner"]["system"], 3.0)

    def test_parts_above_the_total_shrink_by_one_factor(self):
        machine = self.machine
        machine.group("lhre.slice/lhre-j430.slice")
        machine.group(LOGIN)
        sampler = machine.sampler()
        machine.wait(10, busy=400)
        machine.use("lhre.slice/lhre-j430.slice", 375)
        machine.use(LOGIN, 125)
        cpu = self.owners(sampler)
        self.assertEqual(cpu["by_owner"], {"filed": 30.0, "ci": 0, "unfiled": 10.0, "system": 0})
        self.assertEqual(cpu["by_job"], {"hil-430": 30.0})

    def test_never_more_busy_threads_than_threads(self):
        sampler = self.machine.sampler()
        self.machine.wait(10, busy=490)
        self.assertEqual(self.owners(sampler)["busy"], 48.0)

    def test_a_service_that_started_again_has_a_new_counter(self):
        machine = self.machine
        machine.group("ci.slice", usage=900)
        sampler = machine.sampler()
        machine.wait(10, busy=50)
        machine.end("ci.slice")
        machine.group("ci.slice", usage=20)
        self.assertEqual(self.owners(sampler)["by_owner"]["ci"], 2.0)

    def test_a_job_can_be_in_each_place(self):
        machine = self.machine
        jobs = {name: {**JOB, "id": job} for name, job in [
            ("lhrespare-j7.slice", "hil-7"), ("lhre-spare-j8.slice", "hil-8"), ("session-5.scope", "hil-9"),
            ("docker-aaaaaaaaaaaaffff.scope", "hil-10")]}
        paths = ["lhrespare.slice/lhrespare-j7.slice", "lhre.slice/lhre-spare.slice/lhre-spare-j8.slice", LOGIN,
                 DOCKER.format("aaaaaaaaaaaa")]
        for path in paths:
            machine.group(path)
        sampler = machine.sampler()
        machine.wait(10, busy=150)
        for path, used in zip(paths, (10, 20, 40, 70), strict=True):
            machine.use(path, used)
        cpu = self.owners(sampler, jobs)
        self.assertEqual(cpu["by_job"], {"hil-7": 1.0, "hil-8": 2.0, "hil-9": 4.0, "hil-10": 7.0})
        self.assertEqual(cpu["by_owner"], {"filed": 14.0, "ci": 0, "unfiled": 0, "system": 1.0})

    def test_a_program_in_a_login_can_be_a_service(self):
        machine = self.machine
        machine.group(LOGIN, pids=[70, 71])
        machine.process(70, ["PM2 v6.0.13: God Daemon (/home/sam/.pm2)"], name="PM2 v6.0.13: Go")
        machine.process(71, ["next-server"])
        machine.group(f"{USER}/session-6.scope", pids=[72])
        machine.process(72, ["docker", "run", "x"])
        sampler = machine.sampler(services=["docker", "login:PM2*"])
        machine.wait(10, busy=30)
        machine.use(LOGIN, 20)
        machine.use(f"{USER}/session-6.scope", 10)
        # A person who types `docker run` does not become the service `docker`.
        self.assertEqual(self.owners(sampler)["by_owner"], {"filed": 0, "ci": 0, "unfiled": 1.0, "system": 2.0})
        titles = {group["key"]: group["title"] for group in sampler.work({})["groups"]}
        self.assertEqual(titles["login:5"], "PM2")

    def test_memory_leaves_out_the_file_cache_and_adds_up(self):
        machine = self.machine
        machine.group("lhre.slice", memory=9_000_000, cache=50_000_000)
        machine.group("user.slice", memory=12_000_000, cache=7_000_001)
        machine.group("user.slice/user-121.slice/session-c1.scope", memory=2_000_000)
        machine.group("system.slice", memory=99_000_000)
        machine.group(DOCKER.format("bbbbbbbbbbbb"), memory=4_000_000, cache=1000)
        memory = machine.sampler().sample(ACTIVE)["memory"]
        self.assertEqual((memory["total"], memory["used"]), (65_536_000, 40_960_000))
        self.assertEqual(memory["by_owner"], {"filed": 9_000_000, "ci": 0, "unfiled": 14_000_000, "system": 17_960_000})

    def adopted(self, own=(12, 8), shared=1):
        """Job hil-430, whose two processes came from login 5. It holds 21 M, and the kernel counts 19.5 M of it there."""
        machine = self.machine
        machine.group("lhre.slice/lhre-j430.slice", pids=[10, 11], memory=3 * M // 2)
        machine.memory("lhre.slice", 3 * M // 2)
        machine.process(10, ["python", "sweep.py"], own=own[0] * M, shared=shared * M)
        machine.process(11, ["python", "sweep.py"], own=own[1] * M)
        machine.group(LOGIN, pids=[20], memory=20 * M)
        machine.memory("user.slice", 20 * M, shared=M)
        machine.process(20, ["bash"], own=M // 2)
        return {"lhre-j430.slice": {**JOB, "notes": ["adopted"]}}

    def test_the_memory_of_an_adopted_job_belongs_to_the_job(self):
        active = self.adopted()
        sampler = self.machine.sampler()
        expected = {"filed": 21 * M, "ci": 0, "unfiled": M // 2, "system": 37 * M // 2}
        self.assertEqual(sampler.sample(active)["memory"]["by_owner"], expected)
        sampler.work(active)
        self.assertEqual(sampler.sample(active)["memory"]["by_owner"], expected)
        # When the job ends, its memory is free, and nobody gets it.
        self.machine.end("lhre.slice/lhre-j430.slice")
        self.machine.memory("lhre.slice", 0)
        self.machine.memory("user.slice", M // 2)
        self.assertEqual(sampler.sample({})["memory"]["by_owner"]["filed"], 0)

    def test_a_part_that_two_processes_share_does_not_count_twice_without_a_limit(self):
        # Each process began as a copy of one. Together they say 31 M, but the logins miss only 19.5 M.
        active = self.adopted(own=(15, 15))
        by_owner = self.machine.sampler().sample(active)["memory"]["by_owner"]
        self.assertEqual((by_owner["filed"], by_owner["unfiled"]), (21 * M, M // 2))

    def test_a_file_in_memory_of_somebody_else_is_not_of_the_job(self):
        # 31 M in /dev/shm that no process has open.
        active = self.adopted()
        self.machine.memory("user.slice", 51 * M, shared=32 * M)
        self.machine.put("proc/meminfo", "MemTotal:  200000 kB\nMemAvailable:  100000 kB\n")
        by_owner = self.machine.sampler().sample(active)["memory"]["by_owner"]
        self.assertEqual((by_owner["filed"], by_owner["unfiled"]), (21 * M, 63 * M // 2))

    def test_two_adopted_jobs_do_not_take_the_same_memory(self):
        active = {}
        for number in (430, 431):
            self.machine.group(f"lhre.slice/lhre-j{number}.slice", pids=[number])
            self.machine.process(number, ["python"], own=12 * M)
            active[f"lhre-j{number}.slice"] = {**JOB, "id": f"hil-{number}", "notes": ["adopted"]}
        self.machine.memory("user.slice", 15 * M)
        by_owner = self.machine.sampler().sample(active)["memory"]["by_owner"]
        self.assertEqual((by_owner["filed"], by_owner["unfiled"]), (15 * M, 0))

    def test_a_job_that_did_not_come_from_a_login_keeps_its_own_count(self):
        self.adopted()
        by_owner = self.machine.sampler().sample(ACTIVE)["memory"]["by_owner"]  # without the note
        self.assertEqual((by_owner["filed"], by_owner["unfiled"]), (3 * M // 2, 20 * M))

    def test_an_adopted_container_keeps_its_own_count(self):
        self.adopted()
        scope = DOCKER.format("aaaaaaaaaaaa")
        self.machine.group(scope, pids=[30], memory=2 * M)
        self.machine.process(30, ["gz"], own=9 * M)
        job = {**JOB, "notes": ["adopted"]}
        by_owner = self.machine.sampler().sample({scope.rpartition("/")[2]: job})["memory"]["by_owner"]
        self.assertEqual((by_owner["filed"], by_owner["unfiled"]), (7 * M // 2, 20 * M))

    def test_the_pressure_is_the_share_of_time_that_a_task_waited(self):
        sampler = self.machine.sampler()
        self.machine.wait(10, busy=1, waited=1.25)
        self.assertEqual(sampler.sample({})["cpu"]["pressure"], 12.5)

    def test_a_kernel_without_the_pressure_counter_gives_null(self):
        (self.machine.root / "proc/pressure/cpu").unlink()
        sampler = self.machine.sampler()
        self.assertIsNone(sampler.sample({})["cpu"]["pressure"])

    def test_unfiled_is_the_mean_of_the_last_minute(self):
        machine = self.machine
        machine.group(LOGIN)
        sampler = machine.sampler()
        self.assertIsNone(sampler.unfiled())
        for seconds, threads in ((10, 40), (30, 6), (30, 2)):
            machine.wait(seconds, busy=seconds * 45)
            machine.use(LOGIN, seconds * threads)
            sampler.sample({})
        self.assertEqual(sampler.unfiled(), 4.0)

    def test_the_time_and_the_start_of_the_machine(self):
        sampler = self.machine.sampler()
        self.machine.wait(10.04, busy=1)
        record = sampler.sample({})
        self.assertEqual((record["at"], record["boot_id"], record["interval"]), (BOOT + 1010, "b1", 10.0))


@unittest.skipUnless(sys.platform == "linux", "the collector reads Linux control groups")
class DisksAndEvents(unittest.TestCase):
    MOUNTS = ("sysfs /sys sysfs rw 0 0\n/dev/sdb2 / ext4 rw,relatime 0 0\n/dev/loop3 /snap/core24/2124 squashfs ro 0 0\n"
              "/dev/sdb1 /boot/efi vfat rw 0 0\n/dev/sdb2 /var/lib/docker/volumes/db/_data ext4 rw 0 0\n")
    FSTAB = ("# /old was on /dev/sda1\n/dev/sdb2 / ext4 defaults 0 1\n/swap.img none swap sw 0 0\n"
             "UUID=d0 /data ext4 defaults,nofail 0 2\nUUID=d1 /backup ext4 noauto 0 2\n")

    def setUp(self):
        self.machine = FakeMachine(self)
        self.machine.put("proc/mounts", self.MOUNTS)
        self.machine.put("etc/fstab", self.FSTAB)

    def test_each_real_disk_once_with_the_space_that_people_get(self):
        space = shutil._ntuple_diskusage(total=1000, used=540, free=400)  # 60 are for root
        with mock.patch.object(shutil, "disk_usage", return_value=space):
            disks = self.machine.sampler().sample({})["disks"]
        self.assertEqual(disks, [{"mount": "/", "total": 940, "used": 540, "device": "/dev/sdb2"}])

    def test_a_file_system_of_a_user_is_no_disk(self):
        # With FUSE, a user chooses the name of the device.
        self.machine.put("proc/mounts", "/dev/sda1 /home/sam/mine fuse.sshfs rw,user_id=1000 0 0\n" + self.MOUNTS + "/dev/sd")
        with mock.patch.object(shutil, "disk_usage", return_value=shutil._ntuple_diskusage(9, 5, 4)):
            disks = self.machine.sampler().sample({})["disks"]
        self.assertEqual([disk["mount"] for disk in disks], ["/"])

    def test_a_folder_name_cannot_add_a_row_to_the_mounts(self):
        # The kernel writes `\040` for a space and `\012` for a line end, but not for these signs, which
        # Python also takes for a line end and for spaces.
        folder = "/home/sam/x\u2028/dev/fake\u2003/data\u2003ext4\u2003rw"
        self.machine.put("proc/mounts", self.MOUNTS + f"mine {folder} fuse.sshfs rw 0 0\n")
        with mock.patch.object(shutil, "disk_usage", return_value=shutil._ntuple_diskusage(9, 5, 4)):
            sampler = self.machine.sampler()
            self.assertEqual([disk["mount"] for disk in sampler.sample({})["disks"]], ["/"])
        self.assertEqual([event["text"] for event in sampler.events()], ["Disk /data failed to mount"])

    def test_a_disk_with_a_space_in_its_name_and_one_that_does_not_answer(self):
        self.machine.put("proc/mounts", self.MOUNTS + "/dev/sdc1 /media/My\\040Disk ext4 rw 0 0\n/dev/sdd1 /gone ext4 rw 0 0\n")
        self.machine.put("etc/fstab", "/dev/sdc1 /media/My\\040Disk ext4 defaults 0 2\n/dev/sde1 /a\\040b ext4 defaults 0 2\n")

        def usage(path):
            if path.endswith("gone"):
                raise OSError(5, "Input/output error")
            return shutil._ntuple_diskusage(9, 5, 4)

        with mock.patch.object(shutil, "disk_usage", usage):
            sampler = self.machine.sampler()
            disks = sampler.sample({})["disks"]
        self.assertEqual([disk["mount"] for disk in disks], ["/", "/media/My Disk"])
        self.assertEqual([event["text"] for event in sampler.events()], ["Disk /a b failed to mount"])

    def test_a_disk_that_did_not_mount_is_told_once_and_again_when_it_is_back(self):
        sampler = self.machine.sampler()
        self.assertEqual(sampler.events(), [{"schema": 1, "machine": "hil", "at": BOOT + 1000, "kind": "disk",
                                             "text": "Disk /data failed to mount"}])
        sampler.work({})
        self.assertEqual(sampler.events(), [])
        self.machine.put("proc/mounts", self.MOUNTS + "/dev/sda1 /data ext4 rw 0 0\n")
        sampler.work({})
        self.assertEqual([event["text"] for event in sampler.events()], ["Disk /data is mounted again"])

    def test_a_service_that_stops_and_comes_back(self):
        self.machine.put("etc/fstab", "")
        self.machine.group("system.slice/docker.service")
        self.machine.group("system.slice/cron.service")
        sampler = self.machine.sampler(services=["docker", "tailscaled"])
        self.machine.end("system.slice/docker.service")
        self.machine.end("system.slice/cron.service")
        sampler.work({})
        self.assertEqual([(e["kind"], e["text"]) for e in sampler.events()], [("service", "docker stopped")])
        self.machine.group("system.slice/docker.service")
        sampler.work({})
        self.assertEqual([e["text"] for e in sampler.events()], ["docker runs"])

    def test_a_machine_that_just_started(self):
        self.machine.put("etc/fstab", "")
        for uptime, told in ((599, [(BOOT, "boot", "hil started")]), (600, [])):
            self.machine.uptime = uptime
            self.machine.wait(0, 0)
            events = self.machine.sampler().events()
            self.assertEqual([(e["at"], e["kind"], e["text"]) for e in events], told)


if __name__ == "__main__":
    unittest.main()
