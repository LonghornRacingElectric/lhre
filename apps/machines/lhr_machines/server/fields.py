"""Each field of each record that a machine may send, with its type, its range and its length.

`clean` walks through a record with this table. A field that the table does not have is dropped, so
nothing gets past the check because somebody forgot it. A text that is too long is cut. A wrong type,
a missing value or a number out of its range refuses the record.
"""

import re

from .. import contract
from ..contract import Invalid

DAY = 86400
# The clock of a machine can be a little ahead. A record from the far future would stay the newest for ever.
AHEAD = 300
# For a planned end. Nobody plans longer, and a date in the year 9999 breaks the programs that show it.
PLANNED = 2 * 366 * DAY
# JavaScript counts exactly to 9e15, and a larger number in JSON can become infinity.
LARGEST = 1e15
SIGNS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class Wrong(Exception):
    """A value that does not fit. `path` says where it is, from the record down."""

    def __init__(self, text):
        super().__init__(text)
        self.path = []


def number(low=0, high=LARGEST, whole=False):
    def rule(value, now):
        if isinstance(value, bool) or not isinstance(value, int if whole else (int, float)):
            raise Wrong("is not a whole number" if whole else "is not a number")
        if not low <= value <= high:
            raise Wrong(f"is not from {low:g} to {high:g}")
        return value
    return rule


def time(ahead=AHEAD):
    def rule(value, now):
        number()(value, now)
        if value > now + ahead:
            raise Wrong("is more than 2 years away" if ahead == PLANNED else
                        f"is {value - now:.0f} s ahead of the server. Check the clock of the machine")
        return value
    return rule


def began(value, now):
    """When a process or a login began. A wrong one must not cost the whole record, so it becomes null."""
    return value if number(-LARGEST)(value, now) >= 0 and value <= now + DAY else None


def text(most, needed=False, lines=False):
    """One line. With `lines` a log, of which the end counts."""
    def rule(value, now):
        if not isinstance(value, str):
            raise Wrong("is not a text")
        if not value.isascii():
            # The name of a process can have bytes that are not text. They become question marks.
            value = value.encode(errors="replace").decode()
        if lines:
            return value[-most:]
        # A terminal that shows the text would obey these signs.
        value = SIGNS.sub(" ", value)
        if needed and not value.strip():
            raise Wrong("is empty")
        return value if len(value) <= most else value[:most - 1] + "…"
    return rule


def word(*words):
    def rule(value, now):
        if value not in words or isinstance(value, bool):
            raise Wrong(f"is not {' or '.join(map(str, words))}")
        return value
    return rule


def yes(value, now):
    if not isinstance(value, bool):
        raise Wrong("is not true or false")
    return value


def many(rule, most, last=False):
    """A list. Of a longer one, the first or the last entries stay."""
    def check(values, now):
        if not isinstance(values, list):
            raise Wrong("is not a list")
        return [_at(n, rule, value, now) for n, value in enumerate(values[-most:] if last else values[:most])]
    return check


def named(rule, most):
    """An object with names that nobody knows before, such as the jobs in `by_job`."""
    def check(values, now):
        if not isinstance(values, dict):
            raise Wrong("is not an object")
        return {NAME(name, now): _at(name, rule, value, now) for name, value in list(values.items())[:most]}
    return check


def maybe(rule):
    """The value can be null or absent."""
    def check(value, now):
        return None if value is None else _walk(rule, value, now)
    check.maybe = True
    return check


def _at(name, rule, value, now):
    try:
        return _walk(rule, value, now)
    except Wrong as wrong:
        wrong.path.insert(0, str(name)[:40])
        raise


def _walk(rule, value, now):
    if isinstance(value, (int, float)) and not abs(value) <= LARGEST:
        value = None  # JSON cannot carry it to a browser, so nobody knows it.
    if value is None and not getattr(rule, "maybe", False):
        raise Wrong("is missing")
    if not isinstance(rule, dict):
        return rule(value, now)
    if not isinstance(value, dict):
        raise Wrong("is not an object")
    return {name: _at(name, part, value.get(name), now) for name, part in rule.items()}


NAME, LINE, PATH = text(120), text(400), text(1000)
ID = text(80, needed=True)
ANY = maybe(number())
# A job runs for long, and it must not be lost because a clock is some minutes ahead.
PAST, PLAN = time(DAY), time(PLANNED)
LOGIN = {"at": maybe(began), "from": maybe(NAME), "person": maybe(NAME), "key": maybe(text(200))}
PART = {"name": text(200), "started_at": maybe(PAST), "ended_at": maybe(PAST), "exit_code": maybe(number(-1e9, 1e9, whole=True))}
SCHEMA = maybe(word(contract.SCHEMA))

SAMPLE = {
    "schema": SCHEMA, "machine": ID, "at": time(), "boot_id": maybe(NAME), "interval": number(0, DAY),
    "cpu": {
        "threads": number(1, 4096), "busy": number(-1, 4096),
        # The collector rounds each part, so one of them can be a little below 0.
        "by_owner": dict.fromkeys(contract.OWNERS, number(-1, 4096)),
        "by_job": named(number(0, 4096), 20), "pressure": maybe(number(0, 1000)), "load1": ANY,
    },
    "memory": {"total": number(), "used": number(), "by_owner": maybe(dict.fromkeys(contract.OWNERS, maybe(number(-LARGEST))))},
    "gpu": many({"name": maybe(NAME), "util": maybe(number(0, 1000)), "mem_used": ANY, "mem_total": ANY, "temp": maybe(number(-300, 1000))}, 16),
    "disks": many({"mount": text(200), "total": number(), "used": number(), "device": maybe(NAME)}, 32),
    "temps": named(maybe(number(-300, 1000)), 20),
    "power": maybe({"watts": ANY, "mode": maybe(NAME), "clocks": maybe(NAME)}), "idle_for": ANY,
}
GROUP = {
    "key": text(200), "owner": word(*contract.OWNERS), "job": maybe(ID), "title": maybe(text(300)),
    "cpu": maybe(number(-1, 4096)), "memory": ANY, "cpu_seconds": ANY, "started_at": maybe(began), "nice": maybe(number(-20, 19)),
    "folder": maybe(LINE), "login": maybe(LOGIN), "container": maybe({"name": maybe(text(200)), "image": maybe(LINE)}),
    "processes": many({"pid": ANY, "command": maybe(text(contract.COMMAND)), "cpu": maybe(number(-1, 4096)), "memory": ANY,
                       "started_at": maybe(began), "user": maybe(NAME)}, contract.PROCESSES),
}
WORK = {"schema": SCHEMA, "machine": ID, "at": time(), "groups": many(GROUP, 60),
        "folders": maybe(many({"path": LINE, "used": ANY, "person": maybe(NAME)}, 100))}
JOB = {
    "schema": SCHEMA, "id": ID, "machine": ID, "rev": number(0, whole=True), "boot_id": maybe(NAME),
    "title": text(300, needed=True), "person": text(120, needed=True), "agent": maybe(NAME), "tool": maybe(NAME),
    "refs": many(text(40), 50), "personal": yes, "login": maybe(LOGIN),
    "command": maybe(text(contract.LOG_TAIL)), "folder": maybe(PATH), "commit": maybe(NAME), "image": maybe(LINE),
    "needs": {"threads": ANY, "memory": ANY, "gpu": yes, "exclusive": yes, "spare": yes},
    "after": many(ID, 50), "state": word(*contract.STATES), "reason": maybe(LINE), "notes": many(word(*contract.NOTES), 20),
    "filed_at": PAST, "started_at": maybe(PAST), "ended_at": maybe(PAST), "exit_code": PART["exit_code"],
    "actions": many({"at": PAST, "what": text(40), "person": maybe(NAME), "reason": maybe(LINE)}, 100, last=True),
    "steps": many(PART, 100, last=True),
    "units": maybe({"total": ANY, "done": ANY, "failed": ANY, "parallel": ANY, "items": many(PART, 500, last=True)}),
    "end": {"kind": word(*contract.END_KINDS), "low": maybe(PLAN), "high": maybe(PLAN), "basis": maybe(LINE)},
    "used": {"cpu_seconds": ANY, "memory_peak": ANY, "disk_written": ANY},
    "other_load": maybe({"mean": ANY, "max": ANY, "jobs": many(ID, 50)}),
    "result": maybe(LINE), "out": maybe(LINE), "log_tail": text(contract.LOG_TAIL, lines=True), "kind": maybe(text(200)),
}
MARK = {
    "schema": SCHEMA, "machine": ID, "state": word(*contract.MARKS), "person": maybe(text(300)), "reason": maybe(LINE), "from_at": time(),
    "until_at": maybe(PLAN), "until_kind": maybe(word(*contract.END_KINDS)), "job": maybe(ID), "via": maybe(word(*contract.VIA)),
}
EVENT = {"schema": SCHEMA, "machine": ID, "at": time(), "kind": word(*contract.EVENTS), "text": LINE}
PEOPLE = {"schema": SCHEMA, "machine": ID, "at": maybe(time()),
          "people": many({"id": text(40, needed=True), "name": text(120, needed=True), "email": maybe(text(320))}, 5000)}
RECORDS = {"sample": SAMPLE, "work": WORK, "job": JOB, "mark": MARK, "event": EVENT, "people": PEOPLE}
ABOUT = {
    "role": maybe(text(200)), "os": maybe(NAME), "cpu": maybe(text(200)), "threads": maybe(number(1, 4096)), "memory": ANY, "gpu": maybe(LINE),
    "takes_jobs": maybe(yes), "yields": maybe(yes), "version": maybe(NAME),
    "caps": maybe({"max_threads": ANY, "max_memory": ANY, "allow_exclusive": maybe(yes), "low_priority": maybe(yes), "ask": maybe(NAME)}),
}


def clean(what, rule, value, now):
    """The value with only the fields of the table, or Invalid. The text has no value from the record."""
    try:
        return _walk(rule, value, now)
    except Wrong as wrong:
        raise Invalid(f"{' '.join([what, '.'.join(wrong.path)]).strip()} {wrong}") from wrong
