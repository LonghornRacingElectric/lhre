"""The command as a person starts it."""

import contextlib
import gzip
import io
import json
import os
import pathlib
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
import urllib.error
import urllib.request

from lhre_machines.server.__main__ import development, main, site_of, tidy
from lhre_machines.server.access import Refused
from lhre_machines.server.for_tests import HERE

CONFIG = """
site = "https://jobs.example.org"
web = "127.0.0.1:0"
ingest = "127.0.0.1:0"
database = '{folder}/machines.sqlite'
[access]
team = "example"
audience = "0123456789abcdef"
[tokens]
hil = "token-of-hil"
[[machine]]
name = "red-mesa"
"""


class Development(unittest.TestCase):
    """The switch that turns the sign-in off must not work where the real server runs."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.marker = pathlib.Path(folder.name) / "marker"

    def test_it_needs_loopback_and_the_name_of_this_computer(self):
        with self.assertRaises(SystemExit):
            development("127.0.0.1", self.marker)
        self.marker.write_text("another-computer\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            development("127.0.0.1", self.marker)
        self.marker.write_text("", encoding="utf-8")
        with self.assertRaises(SystemExit):
            development("127.0.0.1", self.marker)
        self.marker.write_text(socket.gethostname() + "\n", encoding="utf-8")
        for host in ("0.0.0.0", "192.0.2.1", "::"):
            with self.subTest(host), self.assertRaises(SystemExit):
                development(host, self.marker)
        development("127.0.0.1", self.marker)

    def test_it_takes_no_request_from_a_tunnel_or_under_another_name(self):
        self.marker.write_text(socket.gethostname(), encoding="utf-8")
        who = development("127.0.0.1", self.marker)
        for host in ("localhost:8091", "127.0.0.1:8091"):
            who({"Host": host})
        for headers in ({"Host": "jobs.example.org"}, {"Host": "evil.example:8091"}, {},
                        {"Host": "localhost:8091", "X-Forwarded-For": "1.2.3.4"}, {"Host": "localhost:8091", "CF-Ray": "1"}):
            with self.subTest(headers), self.assertRaises(Refused):
                who(headers)


class Settings(unittest.TestCase):
    def test_the_address_of_the_site_is_what_a_browser_calls_its_origin(self):
        self.assertEqual(site_of({"site": "https://jobs.example.org"}), "https://jobs.example.org")
        for wrong in ({}, {"site": ""}, {"site": "https://"}, {"site": "https://jobs.example.org/"}, {"site": "http://jobs.example.org"},
                      {"site": "jobs.example.org"}, {"site": "https://Jobs.example.org"}, {"site": "https://jobs.example.org/now"}):
            with self.subTest(wrong), self.assertRaisesRegex(SystemExit, "address of the site"):
                site_of(wrong)

    def test_an_error_in_the_night_stops_nothing(self):
        class Store:
            done = []

            def drop_old(self, now):
                raise sqlite3.OperationalError("locked")

            def back_up(self, now):
                self.done.append(now)
                raise OSError("disk full")

        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            tidy(Store())
        self.assertEqual(len(Store.done), 1)
        self.assertEqual(log.getvalue(), "cannot drop old load: locked\ncannot make the backup: disk full\n")


class Command(unittest.TestCase):
    def folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return pathlib.Path(folder.name)

    def config(self, text=CONFIG):
        folder = self.folder()
        path = folder / "server.toml"
        path.write_text(text.format(folder=folder.as_posix()), encoding="utf-8")
        return path

    def test_a_token_is_long_and_new_and_fits_into_the_config(self):
        tokens = []
        for _ in range(2):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                main(["token", "jet-sone"])
            tokens.append(tomllib.loads(out.getvalue())["jet-sone"])
        self.assertNotEqual(*tokens)
        self.assertGreaterEqual(len(tokens[0]), 43)

    def test_machines_cannot_share_a_token_or_have_none(self):
        for more in ('jet-sone = "token-of-hil"', 'jet-sone = ""'):
            # A wrong address, so that the server does not start and hang the test if it takes the tokens.
            path = self.config(CONFIG.replace("127.0.0.1:0", "nowhere").replace("[tokens]", "[tokens]\n" + more))
            with self.subTest(more), self.assertRaisesRegex(SystemExit, "own token"):
                main(["serve", str(path)])

    @unittest.skipUnless(os.name == "posix", "the server runs on Linux, and Windows has no SIGTERM")
    def test_the_server_starts_checks_who_asks_and_takes_a_batch(self):
        path = self.config()
        # No network: GitHub is behind a proxy that does not exist, and `tailscale` is a script of the test.
        tailscale = path.parent / "bin" / "tailscale"
        tailscale.parent.mkdir()
        tailscale.write_text("""#!/bin/sh\necho '{"Self": {"DNSName": "red-mesa.x.", "Online": true}, "Peer": null}'\n""", encoding="utf-8")
        tailscale.chmod(0o755)
        env = {**os.environ, "PATH": str(tailscale.parent), "https_proxy": "http://127.0.0.1:1", "PYTHONPATH": str(HERE.parents[1])}
        process = subprocess.Popen([sys.executable, "-m", "lhre_machines.server", "serve", str(path)],
                                   stderr=subprocess.PIPE, text=True, env=env)
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        for line in process.stderr:
            if found := re.fullmatch(r"site on (\S+), machines on (\S+)\n", line):
                break
        web, door = found.groups()
        request = urllib.request.Request(f"http://{web}/api/v1/now", headers={"Cf-Access-Authenticated-User-Email": "ada@example.org"})
        with self.assertRaises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(refused.exception.code, 403)
        refused.exception.close()
        request = urllib.request.Request(f"http://{door}/ingest", gzip.compress(b'{"machine": "hil", "records": []}'),
                                         {"Authorization": "Bearer token-of-hil"})
        with urllib.request.urlopen(request, timeout=10) as answer:
            self.assertTrue(json.load(answer)["ok"])
        def looked():
            with contextlib.closing(sqlite3.connect(path.parent / "machines.sqlite")) as db:
                return db.execute("SELECT machine, online FROM seen").fetchall() == [("red-mesa", 1)]

        for what in (lambda: list((path.parent / "backup").glob("machines-*.sqlite")), looked):
            for _ in range(100):
                if what():
                    break
                time.sleep(0.1)
            else:
                self.fail("no backup, or no look at Tailscale")
        process.terminate()
        self.assertEqual(process.wait(timeout=10), 0)


if __name__ == "__main__":
    unittest.main()
