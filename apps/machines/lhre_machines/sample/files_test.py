"""Reads that somebody else can spoil: a service that hangs, and files in the folder of a user."""

import contextlib
import errno
import os
import socket
import sys
import threading
import time
import unittest
from unittest import mock

from lhre_machines.sample import files
from lhre_machines.sample.for_tests import FakeMachine


@unittest.skipUnless(sys.platform == "linux", "the collector reads Linux files")
class Files(unittest.TestCase):
    def setUp(self):
        self.machine = FakeMachine(self)
        self.folder = self.machine.root / "home"
        self.folder.mkdir()
        self.file = self.folder / "keys"

    def of_user(self, most=100):
        return files.read_of_user(str(self.file), os.getuid(), most)

    def test_a_real_file_up_to_its_limit(self):
        self.file.write_text("0123456789", encoding="utf-8")
        self.assertEqual((self.of_user(), self.of_user(most=4)), ("0123456789", "0123"))

    def test_a_link_a_pipe_a_folder_and_nothing(self):
        (self.folder / "secret").write_text("not yours", encoding="utf-8")
        for make in (lambda: self.file.symlink_to(self.folder / "secret"), lambda: os.mkfifo(self.file), self.file.mkdir):
            make()
            self.assertIsNone(self.of_user())
            self.file.rmdir() if self.file.is_dir() else self.file.unlink()
        self.assertIsNone(self.of_user())

    def test_a_file_of_another_user(self):
        self.file.write_text("x", encoding="utf-8")
        if os.getuid() == 0:
            os.chown(self.file, 12345, -1)
        self.assertIsNone(files.read_of_user(str(self.file), os.getuid() + 1, 100))

    def test_a_kernel_file_ends_at_the_limit(self):
        with self.file.open("wb") as file:
            file.truncate(2**40)  # 1 TB of nothing
        self.assertEqual(len(files.read(str(self.file))), 2**20)

    def test_a_value_that_is_not_there_now(self):
        self.file.write_text("x", encoding="utf-8")
        # A `threaded` control group gives this error, and each user can make one.
        with mock.patch.object(files.os, "read", side_effect=OSError(errno.EOPNOTSUPP, "Operation not supported")):
            self.assertIsNone(files.read(str(self.file)))
        with mock.patch.object(files.os, "open", side_effect=PermissionError), self.assertRaises(PermissionError):
            files.read(str(self.file))

    def test_an_address_cannot_hold_a_second_request(self):
        asked = []
        self.machine.serve("run/docker.sock", lambda url: asked.append(url) or (200, {}))
        for url in ("/a b", "/a\n", "/a\r\nX: y", "/a\0", "/a\x7f", "/\xe9", ""):
            with self.subTest(url), self.assertRaises(ValueError):
                files.ask(str(self.machine.root / "run/docker.sock"), "docker", url)
        self.assertEqual(asked, [])

    def raw(self, *parts, pause=0.0):
        """A service that sends these bytes, one part after the other."""
        path = self.folder / "raw.sock"
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(str(path))
        listener.listen()

        def run():
            with listener.accept()[0] as connection, contextlib.suppress(ConnectionError):
                connection.recv(1000)
                for part in parts:
                    connection.sendall(part)
                    time.sleep(pause)

        thread = threading.Thread(target=run)
        thread.start()
        self.addCleanup(listener.close)
        self.addCleanup(thread.join)
        return str(path)

    def test_a_service_that_sends_one_byte_at_a_time(self):
        path = self.raw(*[b"x"] * 30, pause=0.05)
        began = time.monotonic()
        with mock.patch.object(files, "ANSWER_TIME", 0.2), self.assertRaises(TimeoutError):
            files.ask(path, "docker", "/a")
        self.assertLess(time.monotonic() - began, 1)

    def test_a_service_that_sends_too_much_or_no_json(self):
        path = self.raw(b"HTTP/1.0 200 OK\r\n\r\n", b"x" * 5000)
        with mock.patch.object(files, "LARGEST_ANSWER", 4000), self.assertRaisesRegex(OSError, "more than 4000"):
            files.ask(path, "docker", "/a")
        os.unlink(path)
        with self.assertRaisesRegex(OSError, "no JSON"):
            files.ask(self.raw(b"HTTP/1.0 200 OK\r\n\r\n<html>"), "docker", "/a")

    def test_a_service_that_does_not_answer_gets_a_minute(self):
        now = [5]
        service = files.Service(str(self.machine.root / "run/docker.sock"), "docker", lambda: now[0])
        with self.assertRaises(OSError):
            service.ask("/a")
        asked = []
        self.machine.serve("run/docker.sock", lambda url: asked.append(now[0]) or (200, 7))
        for now[0] in (6, 64.9, 65):
            with contextlib.suppress(OSError):
                service.ask("/a")
        self.assertEqual(asked, [65])

    def test_a_name_from_somebody_else_is_one_line(self):
        self.assertEqual(files.plain("a\nb\x1b[31m\u202ec\udcff", 100), "a b [31m c ")
        self.assertEqual(files.plain("Größe ✓ 12345", 9), "Größe ✓ 1")


if __name__ == "__main__":
    unittest.main()
