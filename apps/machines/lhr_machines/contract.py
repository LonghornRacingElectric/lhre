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
KINDS = ("sample", "work", "job", "mark", "event", "people")
VIA = ("lhr", "slack", "site", "computer", "timeout")
EVENTS = ("boot", "disk", "service", "collector")

LOG_TAIL = 64 * 1024
COMMAND = 400
PROCESSES = 12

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


_NAME = r"[\w-]*(?:pass(?:wd|word)?|token|secret|api[-_]?key|credential)[\w-]*"
_VALUE = r"""(?:'[^']*'|"[^"]*"|[^\s'"]+)"""
_ASSIGNED = re.compile(rf"(?i)((?<![\w-]){_NAME}\s*[=:]\s*){_VALUE}")
_OPTION = re.compile(rf"(?i)((?:^|\s)--?{_NAME}\s+)(?!-){_VALUE}")
_BEARER = re.compile(rf"(?i)(\bbearer\s+){_VALUE}")
_ADDRESS = re.compile(r"(://[^\s/:@]*:)[^\s/@]+(?=@)")
_SSHPASS = re.compile(rf"(\bsshpass\s+-p\s*){_VALUE}")
# Any user can start a process with a very long word, and the search for a name takes much longer
# with each letter of a word. One such process stopped the collector of hil for 32 s.
_LONG = re.compile(r"[\w-]{200,}")


def _cut(text):
    """Keep both ends of a very long word. The name of a secret can be at its end."""
    return _LONG.sub(lambda word: f"{word[0][:80]}...{word[0][-80:]}", text)


def hide_secrets(command):
    """One line of text from a command, without the values of secrets.

    It hides the value in `--token X`, `--token=X`, `TOKEN=X`, `password: X`, `Bearer X`,
    `://user:X@host` and `sshpass -p X`.
    """
    if isinstance(command, (list, tuple)):
        # In one word, all after the sign is the value, also when it has spaces.
        words = [re.sub(rf"(?is)^({_NAME}=).*", r"\1***", _cut(str(word))) for word in command]
        command = " ".join(word if word.endswith("=***") else shlex.quote(word) for word in words)
    command = _cut(command)
    for pattern in (_BEARER, _ASSIGNED, _OPTION, _ADDRESS, _SSHPASS):
        command = pattern.sub(r"\1***", command)
    return command


def kind_of(command):
    """The name for jobs that do the same work: the command without numbers and folders."""
    # Of each path, the last name stays.
    text = re.sub(r"[\w.~/-]+", lambda path: path[0][:-1].rpartition("/")[2] + path[0][-1], hide_secrets(command))
    return " ".join(re.sub(r"\d+", "#", text).split())[:160]
