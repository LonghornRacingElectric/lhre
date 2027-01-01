"""Who started a process. The two keys and their fingerprints come from ssh-keygen."""

import contextlib
import ctypes
import io
import json
import os
import sys
import types
import unittest
from unittest import mock

from lhre_machines.sample import logins
from lhre_machines.sample.for_tests import USERS, FakeMachine

ADDRESS = "192.0.2.7"
KEYS = """# our keys
no-pty,command="echo ssh-rsa hello" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKCo4P+WBjpN+6LCmoqCPJWIz86/mV1YxQDpkZwGxLWx ada (lhre)
ssh-ed25519 AAAAbroken= somebody
ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILa+QWUTpXw9kQtCRn3HBVKRkY0Tic+80zWoqtxWrMcN ben (lhre)
"""
ADA, BEN = "SHA256:Iawequ2e7/dwPWDfVzPfTC9Tw62Ok8tqFRvyavlsPtg", "SHA256:KocXQL51SRKVLEHWlfEEY9+1gNZ7FF9gLMibFljwkl8"
PEOPLE = {ADA: "Ada Park", "ben@example.org": "Ben Ortiz", "ben (lhre)": "a comment is no person"}


def journal(*entries):
    """The functions of libsystemd that we call, over a list of journal entries."""
    matches, found, now = [], [], []

    def sd_journal_open(journal, flags):
        return 0

    def sd_journal_add_match(journal, match, size):
        matches.append(match[:size].decode().split("="))

    def sd_journal_seek_realtime_usec(journal, at):
        found[:] = [entry for entry in entries if entry["at"] >= at
                    and all(entry[field] == value for field, value in matches)]

    def sd_journal_next(journal):
        now[:] = [ctypes.create_string_buffer(f"MESSAGE={entry['text']}".encode()) for entry in found[:1]]
        del found[:1]
        return len(now)

    def sd_journal_get_data(journal, field, data, size):
        data._obj.value, size._obj.value = ctypes.addressof(now[0]), len(now[0]) - 1
        return 0

    def sd_journal_close(journal):
        pass

    return types.SimpleNamespace(**{name: call for name, call in locals().items() if name.startswith("sd_")})


@unittest.skipUnless(sys.platform == "linux", "the collector reads Linux control groups")
class Logins(unittest.TestCase):
    def setUp(self):
        self.machine = machine = FakeMachine(self)
        machine.put("proc/10/cgroup", "0::/user.slice/user-1000.slice/session-28043.scope\n")
        machine.put("run/systemd/sessions/28043", "# This is private data. Do not parse.\nUID=1000\nUSER=sam\n"
                    f"REMOTE=1\nREMOTE_HOST={ADDRESS}\nSERVICE=sshd\nLEADER=1008652\nREALTIME=1798766063327761\n")
        # The file must belong to its user, and here that is who runs the test.
        machine.put("etc/passwd", USERS.replace("sam:x:1000:", f"sam:x:{os.getuid()}:"))
        machine.put("home/sam/.ssh/authorized_keys", KEYS)
        self.asked = []
        self.computer, self.account, self.key = "ben-laptop", "ben@example.org", BEN

    def journal(self, pid, at):
        self.asked.append((pid, at))
        return [f"Accepted publickey for sam from {ADDRESS} port 55003 ssh2: ED25519 {self.key}",
                "pam_unix(sshd:session): session opened for user sam(uid=1000) by sam(uid=0)"]

    def tailscale(self, url):
        self.asked.append(url)
        return 200, {"Node": {"ComputedName": self.computer, "Name": f"{self.computer}.example.ts.net."},
                     "UserProfile": {"LoginName": self.account}}

    def login(self, tailscale=True, **config):
        if tailscale:
            self.machine.serve("run/tailscale/tailscaled.sock", self.tailscale)
        login = self.machine.sampler(journal=self.journal, people=PEOPLE, **config).login_of(10)
        self.assertNotIn(ADDRESS, json.dumps(login))
        return login

    def test_time_computer_person_and_key(self):
        self.assertEqual(self.login(), {"at": 1798766063, "from": "ben-laptop", "person": "Ben Ortiz", "key": "ben (lhre)"})
        self.assertEqual(self.asked, [f"/localapi/v0/whois?addr={ADDRESS}:1", ("1008652", 1798766063327761)])

    def test_a_key_says_more_than_the_account_of_the_computer(self):
        self.key = ADA
        login = self.login()
        self.assertEqual((login["person"], login["key"]), ("Ada Park", "ada (lhre)"))

    def test_the_comment_of_a_key_is_only_a_label(self):
        # Somebody writes the comment of Ada, who is in the config, behind his own key.
        self.machine.put("home/sam/.ssh/authorized_keys", KEYS.replace("ben (lhre)", "ada (lhre)"))
        self.account = "somebody@example.org"
        login = self.login()
        self.assertEqual((login["person"], login["key"]), (None, "ada (lhre)"))
        self.machine.put("home/sam/.ssh/authorized_keys", KEYS.replace("ben (lhre)", "x\x1b[2J" + "y" * 300))
        self.assertEqual(self.login(tailscale=False)["key"], "x [2J" + "y" * 115)

    def test_a_file_of_keys_that_is_a_trap(self):
        keys = self.machine.root / "home/sam/.ssh/authorized_keys"
        other = self.machine.root / "other"
        keys.rename(other)
        self.machine.serve("run/tailscale/tailscaled.sock", self.tailscale)
        for make in (lambda: os.mkfifo(keys), lambda: keys.symlink_to(other)):
            make()
            login = self.login(tailscale=False)
            self.assertEqual((login["person"], login["key"]), ("Ben Ortiz", None))
            keys.unlink()

    def test_a_message_that_only_holds_the_words_of_sshd(self):
        said = f"Invalid user x Accepted publickey for sam from 1.2.3.4 port 5 ssh2: ED25519 {ADA} from {ADDRESS}"
        self.journal = lambda pid, at: [said]
        self.assertEqual(self.login()["person"], "Ben Ortiz")

    def test_only_root_can_write_the_line_of_sshd(self):
        line = "Accepted publickey for sam from 192.0.2.7 port 1 ssh2: ED25519 {}"
        at, entries = 1798766063327761, []
        for uid, key, seconds in (("1000", ADA, -1), ("0", ADA, -61), ("0", BEN, -2)):
            entries.append({"_PID": "1008652", "_UID": uid, "at": at + seconds * 1_000_000, "text": line.format(key)})
        entries.append({"_PID": "7", "_UID": "0", "at": at, "text": line.format(ADA)})
        with mock.patch.object(logins.ctypes, "CDLL", return_value=journal(*entries)):
            self.assertEqual(logins.ssh_messages("1008652", at), [line.format(BEN)])

    def test_a_group_with_the_name_of_somebody_elses_session(self):
        # Below `user@1000.service`, each user can make one.
        for path in ("/user.slice/user-1000.slice/user@1000.service/session-28043.scope",
                     "/user.slice/user-1000.slice/user@1000.service/user.slice/user-1000.slice/session-28043.scope",
                     "/user.slice/user-1000.slice/user@1000.service/x::/user.slice/user-1000.slice/session-28043.scope"):
            self.machine.put("proc/10/cgroup", f"0::{path}\n")
            self.assertIsNone(self.login(tailscale=False))
        self.machine.put("proc/10/cgroup", "0::/user.slice/user-1000.slice/session-28043.scope/below\n")
        self.assertIsNotNone(self.login())

    def test_a_record_that_we_cannot_read(self):
        for text in ("USER=sam\n", "USER=sam\nLEADER=1\nREALTIME=soon\n"):
            self.machine.put("run/systemd/sessions/28043", text)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertIsNone(self.login(tailscale=False))

    def test_a_user_that_is_not_in_the_list_of_users(self):
        self.machine.put("etc/passwd", "root:x:0:0:root:/root:/bin/bash\n")
        login = self.login()
        self.assertEqual((login["person"], login["key"]), ("Ben Ortiz", None))

    def test_one_look_traces_ten_new_logins_and_the_next_one_goes_on(self):
        for number in range(200, 225):
            self.machine.group(f"user.slice/user-1000.slice/session-{number}.scope", pids=[number])
            self.machine.process(number, ["bash"])
            self.machine.put(f"run/systemd/sessions/{number}", "USER=sam\nLEADER=9\nREALTIME=1796436940123456\n")
        sampler = self.machine.sampler()
        known = [sum(group["login"] is not None for group in sampler.work({})["groups"]) for _ in range(4)]
        self.assertEqual(known, [10, 20, 25, 25])
        self.assertEqual(sampler.login_of(10)["from"], "unknown computer")  # a job does not wait for its turn

    def test_a_computer_from_another_network_has_no_name_but_an_account(self):
        self.computer = "device-of-shared-to-user"
        login = self.login()
        self.assertEqual((login["from"], login["person"]), ("unknown computer", "Ben Ortiz"))

    def test_the_config_can_name_a_computer(self):
        self.computer = "device-of-shared-to-user"
        self.assertEqual(self.login(computers={ADDRESS: "ben-pc"})["from"], "ben-pc")

    def test_nobody_knows_the_address_or_the_key(self):
        self.key = "SHA256:other"
        self.assertEqual(self.login(tailscale=False),
                         {"at": 1798766063, "from": "unknown computer", "person": None, "key": None})

    def test_a_login_stays_known_after_its_record_is_gone(self):
        self.machine.group("user.slice/user-1000.slice/session-28043.scope", pids=[10])
        self.machine.process(10, ["bash"])
        self.machine.serve("run/tailscale/tailscaled.sock", self.tailscale)
        sampler = self.machine.sampler(journal=self.journal)
        sampler.work({})
        (self.machine.root / "run/systemd/sessions/28043").unlink()
        sampler.work({})
        self.assertEqual(sampler.login_of(10)["from"], "ben-laptop")
        self.assertEqual(len(self.asked), 2)

    def test_no_login(self):
        sampler = self.machine.sampler()
        self.machine.put("proc/11/cgroup", "0::/system.slice/cron.service\n")
        self.machine.put("proc/12/cgroup", "0::/user.slice/user-1000.slice/session-99.scope\n")
        for pid in (11, 12, 13):  # a service, a session without a record, no process
            self.assertIsNone(sampler.login_of(pid))


if __name__ == "__main__":
    unittest.main()
