"""Who started a process: from its login session to the time, the computer and the person.

The record of a session disappears with its last process, so each login is read once, when the
collector first sees it. The address of the caller is never kept.
"""

import base64
import binascii
import ctypes
import hashlib
import re
import sys
import urllib.parse

from lhr_machines.sample.cgroups import session_of
from lhr_machines.sample.files import ask, read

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
        self._known = {}

    def of_process(self, pid):
        """The login that started a process, or None for a service, a container or a dead process."""
        session = session_of(read(f"{self._proc}/{pid}/cgroup") or "")
        return session and self.of_session(session)

    def of_session(self, session):
        """`at`, `from`, `person` and `key` of a login session, or None when it has no record."""
        if session not in self._known:
            text = read(f"{self._root}/run/systemd/sessions/{session}")
            if text is None:
                return None
            self._known[session] = self._trace(dict(re.findall(r"^(\w+)=(.*)$", text, re.M)))
        return self._known[session]

    def keep(self, sessions):
        """Forget all logins but these."""
        self._known = {name: login for name, login in self._known.items() if name in sessions}

    def _trace(self, record):
        at = int(record["REALTIME"])
        login = {"at": at // 1_000_000, "from": self._config["name"], "person": None, "key": None}
        address = record.get("REMOTE_HOST")
        if not address:
            return login
        login["from"], account = self._computer(address)
        accepted = map(_ACCEPTED.search, self._journal(record["LEADER"], at))
        if found := next(filter(None, accepted), None):
            login["key"] = self._comment(record["USER"], found[1])
        people = self._config.get("people", {})
        login["person"] = people.get(login["key"]) or people.get(account)
        return login

    def _computer(self, address):
        """The name of the computer at an address, and the Tailscale account that it belongs to."""
        name = self._config.get("computers", {}).get(address)
        try:
            answer = ask(f"{self._root}/run/tailscale/tailscaled.sock", "local-tailscaled.sock",
                         f"/localapi/v0/whois?addr={urllib.parse.quote(address)}:1")
        except OSError as error:  # not a Tailscale address, or no Tailscale
            print(f"no computer name for a login: {error}", file=sys.stderr)
            return name or UNKNOWN, None
        seen = answer["Node"]["ComputedName"]
        return name or (UNKNOWN if seen == _NO_NAME else seen), answer["UserProfile"]["LoginName"]

    def _comment(self, user, fingerprint):
        """The comment of the key with this fingerprint in the user's list of allowed keys."""
        users = (line.split(":") for line in (read(f"{self._root}/etc/passwd") or "").splitlines())
        home = next((fields[5] for fields in users if fields[0] == user), None)
        for line in (home and read(f"{self._root}{home}/.ssh/authorized_keys") or "").splitlines():
            if (found := _KEY.search(line)) and _fingerprint(found[1]) == fingerprint:
                return found[2].strip() or None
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
    match = f"_PID={pid}".encode()
    systemd.sd_journal_add_match(journal, match, len(match))
    systemd.sd_journal_seek_realtime_usec(journal, at - 60_000_000)
    # A session writes three lines. The limit is for a process number that was used again.
    while len(messages) < 20 and systemd.sd_journal_next(journal) > 0:
        data, length = pointer(), size()
        if systemd.sd_journal_get_data(journal, b"MESSAGE", ctypes.byref(data), ctypes.byref(length)) == 0:
            messages.append(ctypes.string_at(data, length.value).decode(errors="replace"))
    systemd.sd_journal_close(journal)
    return messages
