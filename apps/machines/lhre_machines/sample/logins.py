"""Who started a process: from its login session to the time, the computer and the person.

The record of a session disappears with its last process, so each login is read once, when the
collector first sees it. The address of the caller is never kept.

The person comes from the fingerprint of the key that sshd accepted, or from the account of the
computer in Tailscale. The comment of a key is only a label, because each user of a Linux account can
change it. README.md says what a user can still fake.
"""

import base64
import binascii
import ctypes
import hashlib
import re
import sys
import urllib.parse

from lhre_machines.sample.cgroups import session_of
from lhre_machines.sample.files import Service, plain, read, read_of_user

LONGEST_NAME = 120
LONGEST_KEYS = 256 * 1024  # bytes of authorized_keys, about 2000 keys
NEW_LOGINS = 10  # that one look at the work traces. Each needs about 10 ms
UNKNOWN = "unknown computer"
# Tailscale gives this name to a computer of another network when this machine is shared into it.
_NO_NAME = "device-of-shared-to-user"
_ACCEPTED = re.compile(r"Accepted publickey for \S+ from \S+ port \d+ ssh2: \S+ (SHA256:\S+)")
# The text starts with the options of the key, and an option can hold spaces in quotes.
_KEY = re.compile(r"(?:^|\s)(?:ssh|ecdsa|sk)-\S+\s+(AAAA\S+)[ \t]*(.*)$")


class Logins:
    def __init__(self, config, proc="/proc", root="/", journal=None):
        self._config = config
        self._proc = proc
        self._root = root.rstrip("/")
        self._journal = journal or ssh_messages
        self._tailscale = Service(f"{self._root}/run/tailscale/tailscaled.sock", "local-tailscaled.sock")
        self._known = {}
        self._left = NEW_LOGINS

    def of_process(self, pid):
        """The login that started a process, or None for a service, a container or a dead process."""
        # `0::/user.slice/...`. The name of a group can hold `::` too, so only the first one counts.
        session = session_of((read(f"{self._proc}/{pid}/cgroup") or "").partition("::")[2].rstrip("\n"))
        return session and self._of(session)

    def of_session(self, session):
        """`at`, `from`, `person` and `key` of a login session, or None when it has no record.

        Somebody can log in a thousand times. So one look traces only some new logins, and the next
        look continues.
        """
        if session not in self._known:
            if not self._left:
                return None
            self._left -= 1
        return self._of(session)

    def keep(self, sessions):
        """Forget all logins but these, and begin the next look."""
        self._known = {name: login for name, login in self._known.items() if name in sessions}
        self._left = NEW_LOGINS

    def _of(self, session):
        if session not in self._known:
            text = read(f"{self._root}/run/systemd/sessions/{session}")
            if text is None:
                return None
            try:
                self._known[session] = self._trace(dict(re.findall(r"^(\w+)=(.*)$", text, re.M)))
            except (OSError, LookupError, TypeError, ValueError) as error:
                print(f"login {session} has no source: {error!r}", file=sys.stderr)
                self._known[session] = None
        return self._known[session]

    def _trace(self, record):
        at = int(record["REALTIME"])
        login = {"at": at // 1_000_000, "from": self._config["name"], "person": None, "key": None}
        address = record.get("REMOTE_HOST")
        if not address:
            return login
        login["from"], account = self._computer(address)
        accepted = map(_ACCEPTED.match, self._journal(record["LEADER"], at))
        found = next(filter(None, accepted), None)
        people = self._config.get("people", {})
        login["person"] = people.get(found and found[1]) or people.get(account)
        login["key"] = found and self._comment(record["USER"], found[1])
        return login

    def _computer(self, address):
        """The name of the computer at an address, and the Tailscale account that it belongs to."""
        name = self._config.get("computers", {}).get(address)
        try:
            answer = self._tailscale.ask(f"/localapi/v0/whois?addr={urllib.parse.quote(address)}:1")
        except OSError as error:  # not a Tailscale address, or no Tailscale
            print(f"no computer name for a login: {error}", file=sys.stderr)
            return name or UNKNOWN, None
        seen = answer["Node"]["ComputedName"]
        return name or (UNKNOWN if seen == _NO_NAME else plain(seen, LONGEST_NAME)), answer["UserProfile"]["LoginName"]

    def _comment(self, user, fingerprint):
        """The comment of the key with this fingerprint in the user's list of allowed keys."""
        users = (line.split(":") for line in read(f"{self._root}/etc/passwd").split("\n"))
        fields = next((fields for fields in users if fields[0] == user), None)
        if not fields:
            return None
        text = read_of_user(f"{self._root}{fields[5]}/.ssh/authorized_keys", int(fields[2]), LONGEST_KEYS)
        for line in (text or "").splitlines():
            if (found := _KEY.search(line)) and _fingerprint(found[1]) == fingerprint:
                return plain(found[2], LONGEST_NAME).strip() or None
        return None


def _fingerprint(key):
    try:
        digest = hashlib.sha256(base64.b64decode(key)).digest()
    except binascii.Error:  # a broken line, which sshd skips too
        return None
    return "SHA256:" + base64.b64encode(digest).decode().rstrip("=")


def ssh_messages(pid, at):
    """What process `pid` wrote to the journal from a minute before `at` (microseconds)."""
    # The library of systemd, because the collector starts no programs.
    systemd = ctypes.CDLL("libsystemd.so.0")
    pointer, size = ctypes.c_void_p, ctypes.c_size_t
    systemd.sd_journal_add_match.argtypes = [pointer, ctypes.c_char_p, size]
    systemd.sd_journal_seek_realtime_usec.argtypes = [pointer, ctypes.c_uint64]
    systemd.sd_journal_next.argtypes = systemd.sd_journal_close.argtypes = [pointer]
    systemd.sd_journal_get_data.argtypes = [
        pointer, ctypes.c_char_p, ctypes.POINTER(pointer), ctypes.POINTER(size)]
    journal, messages = pointer(), []
    if systemd.sd_journal_open(ctypes.byref(journal), 1) < 0:  # 1: of this machine only
        print("cannot open the journal: logins have no key", file=sys.stderr)
        return messages
    # Each user can write to the journal. But journald itself adds these two, so this is a process of root.
    for match in (f"_PID={pid}".encode(), b"_UID=0"):
        systemd.sd_journal_add_match(journal, match, len(match))
    systemd.sd_journal_seek_realtime_usec(journal, at - 60_000_000)
    # A session writes three lines. The limit is for a process number that was used again.
    while len(messages) < 20 and systemd.sd_journal_next(journal) > 0:
        data, length = pointer(), size()
        if systemd.sd_journal_get_data(journal, b"MESSAGE", ctypes.byref(data), ctypes.byref(length)) == 0:
            messages.append(ctypes.string_at(data, length.value).decode(errors="replace").removeprefix("MESSAGE="))
    systemd.sd_journal_close(journal)
    return messages
