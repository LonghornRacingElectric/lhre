"""Who started a process. The two keys and their fingerprints come from ssh-keygen."""

import json
import sys
import unittest

from lhr_machines.sample.for_tests import FakeMachine

ADDRESS = "192.0.2.7"
KEYS = """# our keys
no-pty,command="echo ssh-rsa hello" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKCo4P+WBjpN+6LCmoqCPJWIz86/mV1YxQDpkZwGxLWx ada (lhr)
ssh-ed25519 AAAAbroken= somebody
ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILa+QWUTpXw9kQtCRn3HBVKRkY0Tic+80zWoqtxWrMcN ben (lhr)
"""
ADA, BEN = "SHA256:Iawequ2e7/dwPWDfVzPfTC9Tw62Ok8tqFRvyavlsPtg", "SHA256:KocXQL51SRKVLEHWlfEEY9+1gNZ7FF9gLMibFljwkl8"
PEOPLE = {"ada (lhr)": "Ada Park", "ben@example.org": "Ben Ortiz"}


@unittest.skipUnless(sys.platform == "linux", "the collector reads Linux control groups")
class Logins(unittest.TestCase):
    def setUp(self):
        self.machine = machine = FakeMachine(self)
        machine.put("proc/10/cgroup", "0::/user.slice/user-1000.slice/session-28043.scope\n")
        machine.put("run/systemd/sessions/28043", "# This is private data. Do not parse.\nUID=1000\nUSER=sam\n"
                    f"REMOTE=1\nREMOTE_HOST={ADDRESS}\nSERVICE=sshd\nLEADER=1008652\nREALTIME=1798766063327761\n")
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
        self.assertEqual(self.login(), {"at": 1798766063, "from": "ben-laptop", "person": "Ben Ortiz", "key": "ben (lhr)"})
        self.assertEqual(self.asked, [f"/localapi/v0/whois?addr={ADDRESS}:1", ("1008652", 1798766063327761)])

    def test_a_key_says_more_than_the_account_of_the_computer(self):
        self.key = ADA
        login = self.login()
        self.assertEqual((login["person"], login["key"]), ("Ada Park", "ada (lhr)"))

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
