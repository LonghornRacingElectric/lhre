"""The nightly sizes, on real files of a known size."""

import os
import pathlib
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

from lhre_machines.sample import large_folders
from lhre_machines.sample.for_tests import BOOT, FakeMachine


@unittest.skipUnless(sys.platform == "linux", "the collector reads Linux files")
class LargeFolders(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = pathlib.Path(folder.name).resolve()

    def file(self, path, size):
        file = self.home / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(os.urandom(size))  # a file system can shrink zeros
        return file

    def measure(self, *parents):
        found = large_folders.measure([str(self.home / parent) for parent in parents], pause=lambda seconds: None)
        # A disk gives whole blocks, so a file can use some kB more than its length.
        return {pathlib.Path(one["path"]).relative_to(self.home).as_posix(): round(one["used"], -5) for one in found}

    def test_all_below_a_folder_counts_and_the_largest_is_first(self):
        self.file("a/one", 200_000)
        self.file("b/deep/two", 300_000)
        self.file("b/three", 400_000)
        self.file("loose", 900_000)
        self.assertEqual(list(self.measure(".").items()), [("b", 700_000), ("a", 200_000)])

    def test_a_file_with_two_names_is_shared_and_a_link_does_not_count(self):
        big = self.file("a/one", 800_000)
        os.link(big, self.home / "a/again")
        self.file("c/one", 600_000)
        os.link(self.home / "c/one", self.home / "loose")
        (self.home / "a/link").symlink_to(big)
        (self.home / "b").mkdir()
        (self.home / "b/folder").symlink_to(self.home / "a")
        self.assertEqual(self.measure("."), {"a": 800_000, "c": 300_000, "b": 0})

    def test_a_link_that_appears_while_we_walk_leads_nowhere(self):
        self.file("private/one", 900_000)
        self.file("a/b/one", 200_000)
        self.file("a/two", 300_000)
        real = large_folders._open

        def swap(name, parent=None):
            if name == "b":  # the user is quicker than we
                (self.home / "a/b").rename(self.home / "old")
                (self.home / "a/b").symlink_to(self.home / "private")
            return real(name, parent)

        with mock.patch.object(large_folders, "_open", swap):
            self.assertEqual(self.measure(".")["a"], 300_000)
        self.assertEqual(large_folders.measure([str(self.home / "a/b")]), [])

    def test_folders_inside_each_other_do_not_stop_the_night(self):
        self.file("deep/one", 200_000)
        self.file("other/one", 100_000)
        last = os.open(self.home / "deep", os.O_RDONLY)
        for _ in range(100):  # a path of 20000 characters
            os.mkdir("b" * 200, dir_fd=last)
            below = os.open("b" * 200, os.O_RDONLY, dir_fd=last)
            os.close(last)
            last = below
        file = os.open("too deep", os.O_CREAT | os.O_WRONLY, dir_fd=last)
        os.write(file, os.urandom(900_000))
        os.close(file)
        os.close(last)
        self.assertEqual(self.measure("."), {"deep": 200_000, "other": 100_000})

    def test_another_disk_below_a_folder_does_not_count(self):
        self.file("a/one", 300_000)
        self.file("a/mounted/one", 500_000)
        there, real = os.stat(self.home / "a/mounted").st_ino, os.fstat

        def fstat(file):
            found = real(file)
            return types.SimpleNamespace(st_dev=7) if found.st_ino == there else found

        with mock.patch.object(large_folders.os, "fstat", fstat):
            self.assertEqual(self.measure("."), {"a": 300_000})

    def test_files_without_an_end_do_not_take_the_whole_night(self):
        for number in range(30):
            self.file(f"many/{number}", 100_000)
        self.file("other/one", 100_000)
        with mock.patch.object(large_folders, "MOST_ENTRIES", 10):
            self.assertEqual(self.measure("."), {"many": 1_000_000, "other": 100_000})

    def test_a_folder_of_the_list_is_not_counted_twice(self):
        self.file("agents/tire/one", 300_000)
        self.file("agents/dds/one", 200_000)
        self.file("sweep/one", 100_000)
        self.file("work/deep/one", 400_000)
        self.file("work/loose", 500_000)
        self.assertEqual(self.measure(".", "agents", "work/deep"),
                         {"work": 500_000, "agents/tire": 300_000, "agents/dds": 200_000, "sweep": 100_000})

    def test_a_folder_that_does_not_exist(self):
        self.assertEqual(self.measure("gone"), {})

    def test_once_a_night_with_the_person_who_works_there(self):
        machine = FakeMachine(self)
        machine.group("user.slice/user-1000.slice/session-5.scope", pids=[10])
        machine.process(10, ["python", "sweep.py"], cwd="/home/sam/sweep/main")
        machine.put("run/systemd/sessions/5", "USER=sam\nLEADER=9\nREALTIME=1796436940123456\nREMOTE_HOST=192.0.2.7\n")
        machine.serve("run/tailscale/tailscaled.sock", lambda url: (200, {
            "Node": {"ComputedName": "ben-pc"}, "UserProfile": {"LoginName": "ben@example.org"}}))
        machine.uptime = 86400 - BOOT % 86400 + 8.9 * 3600  # 8:54 UTC on the next day
        machine.wait(0, 0)
        sampler = machine.sampler(folders=["/home/sam"], people={"ben@example.org": "Ben Ortiz"})
        found = [{"path": "/home/sam/sweep", "used": 7, "person": None}, {"path": "/home/sam/old", "used": 5, "person": None}]
        done = threading.Event()
        with mock.patch.object(large_folders, "measure", side_effect=lambda parents: done.wait(9) and found) as measure:
            self.assertNotIn("folders", sampler.work({}))
            measure.assert_not_called()
            machine.wait(0.2 * 3600, 0)
            self.assertNotIn("folders", sampler.work({}))
            done.set()
            for thread in threading.enumerate():
                if thread.name == "large-folders":
                    thread.join()
            self.assertEqual(sampler.work({})["folders"], [
                {"path": "~/sweep", "used": 7, "person": "Ben Ortiz"}, {"path": "~/old", "used": 5, "person": None}])
            machine.wait(23 * 3600, 0)
            self.assertNotIn("folders", sampler.work({}))
            measure.assert_called_once_with(["/home/sam"])


if __name__ == "__main__":
    unittest.main()
