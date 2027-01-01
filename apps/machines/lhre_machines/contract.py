"""Names, states and checks that all parts share. CONTRACT.md explains each field."""

import re
import shlex

SCHEMA = 1

OWNERS = ("filed", "ci", "unfiled", "system")
QUEUED, STARTING, RUNNING, PAUSED = "queued", "starting", "running", "paused"
FINISHED, FAILED, STOPPED, LOST = "finished", "failed", "stopped", "lost"
ACTIVE = (QUEUED, STARTING, RUNNING, PAUSED)
ENDED = (FINISHED, FAILED, STOPPED, LOST)
STATES = ACTIVE + ENDED
NOTES = ("stalled", "past_end", "disturbed", "skipped_line", "adopted", "gave_way")
MARKS = ("open", "reserved", "exclusive", "paused", "closed")
END_KINDS = ("declared", "approximate", "indefinite", "estimate", "unknown")
KINDS = ("sample", "work", "job", "mark", "event", "people", "leave")
VIA = ("lhre", "slack", "site", "computer", "timeout")
EVENTS = ("boot", "disk", "service", "collector")

LOG_TAIL = 64 * 1024
COMMAND = 400
PROCESSES = 12

MB, GB, TB = 1 << 20, 1 << 30, 1 << 40  # as `free`, `df -h`, Docker and systemd count, and as people buy memory

UNKNOWN_END = {"kind": "unknown", "low": None, "high": None, "basis": None}

_JOB = {
    "schema": SCHEMA, "id": None, "machine": None, "rev": 1, "boot_id": None,
    "title": None, "person": None, "agent": None, "tool": None, "refs": [], "personal": False,
    "login": None, "command": None, "folder": None, "commit": None, "image": None,
    "needs": {"threads": None, "memory": None, "gpu": False, "exclusive": False, "spare": False},
    "after": [], "state": QUEUED, "reason": None, "notes": [],
    "filed_at": None, "started_at": None, "ended_at": None, "exit_code": None,
    "actions": [], "steps": [], "units": None, "end": UNKNOWN_END,
    "used": {"cpu_seconds": None, "memory_peak": None, "disk_written": None},
    "other_load": None, "result": None, "out": None, "log_tail": "", "kind": None,
}


class Invalid(ValueError):
    """A record or a request that breaks the contract. The text goes to the person."""


def check_name(name):
    """Raise Invalid if a new machine cannot have this name."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", name):
        raise Invalid(f"{name!r} is not a name for a machine. Use letters, digits and dashes")
    if name in ("any", "bot"):  # `lhre run --on any`, and the name of the Slack bot for the server
        raise Invalid(f"no machine can have the name {name}, because it means something else here")
    if re.search(r"-[0-9]+$", name):
        raise Invalid(f"{name} looks like a job of {name.rpartition('-')[0]}. Use a name without a number at its end")


def size(number):
    """1.2 TB, 34 GB, 4.7 GB or 500 MB"""
    for unit, name in ((TB, "TB"), (GB, "GB")):
        if number >= unit:
            return f"{number / unit:.{1 if unit == TB or number < 9.95 * unit else 0}f} {name}"
    return f"{max(1, number / MB):.0f} MB"


def new_job(**fields):
    """A job record with each field of the contract."""
    unknown = set(fields) - set(_JOB)
    if unknown:
        raise Invalid(f"unknown job fields: {', '.join(sorted(unknown))}")
    # Copies, because a caller changes the lists of its own job.
    job = {k: (v.copy() if isinstance(v, (list, dict)) else v) for k, v in _JOB.items()}
    job.update(fields)
    return job


def check_job(job):
    """Raise Invalid if a job record breaks the contract."""
    missing = set(_JOB) - set(job)
    if missing:
        raise Invalid(f"job {job.get('id')}: missing {', '.join(sorted(missing))}")
    for field in ("id", "machine", "title", "person", "filed_at"):
        if not job[field]:
            raise Invalid(f"job {job['id']}: {field} is empty")
    if job["state"] not in STATES:
        raise Invalid(f"job {job['id']}: unknown state {job['state']!r}")
    if job["end"]["kind"] not in END_KINDS:
        raise Invalid(f"job {job['id']}: unknown end {job['end']['kind']!r}")
    if (job["state"] in ENDED) != (job["ended_at"] is not None):
        raise Invalid(f"job {job['id']}: state {job['state']} and ended_at do not agree")
    bad = set(job["notes"]) - set(NOTES)
    if bad:
        raise Invalid(f"job {job['id']}: unknown notes {', '.join(sorted(bad))}")
    return job


def check_sample(sample):
    """Raise Invalid if a load sample breaks the contract."""
    for field in ("machine", "at", "cpu", "memory", "gpu", "disks", "temps"):
        if field not in sample:
            raise Invalid(f"sample: missing {field}")
    owners = sample["cpu"]["by_owner"]
    if set(owners) != set(OWNERS):
        raise Invalid(f"sample: by_owner needs {', '.join(OWNERS)}")
    if abs(sum(owners.values()) - sample["cpu"]["busy"]) > 0.5:
        raise Invalid("sample: by_owner does not add up to busy")
    return sample


# `pass` alone is also in PGPASS, and not in `--passes 3`. `key` counts only as a whole word: SSH_KEY, --key.
_NAME = (r"(?:[\w-]*(?:pass(?:w|phrase|code|(?![a-z]))|token|secret|api[-_]?key|credential)[\w-]*"
         r"|(?:[\w-]*[-_])?key(?![\w-]))")
# One word of a shell, also with quotes inside it. An & in the middle is from a web address, and not the end of
# a command. The last two are for a text that was cut inside quotes.
_VALUE = r"""(?:(?:'[^']*'|"(?:\\.|[^"\\])*"|\\.|&(?![&\s]|$)|[^\s'"\\;&|)}\]])+|'[^']*$|"[^"]*$)"""
_HIDDEN = [re.compile(rf"(?i){pattern}{_VALUE}") for pattern in (
    r"""(\bauthorization["']?\s*[:=]\s*(?:\w+\s+)?)""",
    r"(\bbearer\s+)",
    rf"""((?<![\w-]){_NAME}["']?\s*[=:]\s*)""",
    rf"((?:^|\s)--?{_NAME}\s+)(?!--)",
    r"""((?:^|\s)(?:-u|--user|--proxy-user)[\s=]*["']?(?!\d+:\d+(?:\s|$))[^\s:'"]{1,100}:)""",
    r"(\bsshpass\s+-p\s*)",
)] + [re.compile(r"(://[^\s/:@]*:)[^\s/@]+(?=@)"), re.compile(r"(://)[^\s/:@]{20,}(?=@)")]
_OPTION = re.compile(rf"(?i)--?{_NAME}")
_SET = re.compile(rf"(?is)((?:--?)?{_NAME}=).+")
_INSIDE = re.compile(rf"""(?i)((?<![\w-]){_NAME}["']?[=:])\S+""")
# Any user can start a process with a very long word, and the search for a name takes much longer
# with each letter of a word. One such process stopped the collector of hil for 32 s.
_LONG = re.compile(r"[\w-]{200,}")
LETTERS, WORDS = 20_000, 2_000  # what lies after them is cut, so that the search has an end


def _cut(text):
    """Keep both ends of a very long word. The name of a secret can be at its end."""
    text = text if len(text) <= LETTERS else f"{text[:LETTERS]}..."
    return _LONG.sub(lambda word: f"{word[0][:80]}...{word[0][-80:]}", text)


def _hide(text):
    for pattern in _HIDDEN:
        text = pattern.sub(r"\1***", text)
    return text


def _hide_words(words):
    """Hide in each word before it gets quotes, because quotes inside quotes hide the value from a search."""
    before, sshpass = "", any(str(word).endswith("sshpass") for word in words[:WORDS])
    for word in map(_cut, map(str, words[:WORDS])):
        if _OPTION.fullmatch(before) or before == "-p" and sshpass:
            hidden = "***"
        elif sshpass and word.startswith("-p"):
            hidden = "-p" if word == "-p" else "-p***"
        elif before in ("-u", "--user", "--proxy-user"):
            user, colon, password = word.partition(":")
            hidden = f"{user}:***" if colon and not (user + password).isdecimal() else word
        elif found := _SET.fullmatch(word):
            hidden = f"{found[1]}***"
        elif not re.search(r"\s", word):
            hidden = _hide(_INSIDE.sub(r"\1***", word))  # No shell reads this word again, so a & is a part of it.
        else:
            hidden = _hide(word)
        before = word
        yield hidden if re.fullmatch(r"[\w@%+=:,./*~-]*\*\*\*[\w@%+=:,./*~-]*", hidden) else shlex.quote(hidden)


def hide_secrets(command):
    """One line of text from a command, without the values of secrets that it can know by their name.

    It hides the value in `--token X`, `TOKEN=X`, `password: X`, `{"password": "X"}`, `Authorization: X`,
    `Bearer X`, `://user:X@host`, `curl -u user:X` and `sshpass -p X`. A command as a list is safer than
    as a text, because a list says where each word ends.
    """
    return " ".join(_hide_words(command)) if isinstance(command, (list, tuple)) else _hide(_cut(command))


def kind_of(command):
    """The name for jobs that do the same work: the command without numbers and folders."""
    # Of each path, the last name stays.
    text = re.sub(r"[\w.~/-]+", lambda path: path[0][:-1].rpartition("/")[2] + path[0][-1], hide_secrets(command))
    return " ".join(re.sub(r"\d+", "#", text).split())[:160]
