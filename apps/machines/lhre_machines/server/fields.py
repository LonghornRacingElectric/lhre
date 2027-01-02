"""Each field of each record that a machine may send, with its type, its range and its length.

`clean` walks through a record with this table. A field that the table does not have is dropped, so
nothing gets past the check because somebody forgot it. A text that is too long is cut. A wrong type
or a missing value refuses the record.

A job is different. Its record says when it ends, and it does not come again after that. So only its
number, machine, state and time of filing can refuse it. Each other wrong value becomes null.
"""

import contextlib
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
# For how long the server keeps the samples as they come, the work and the events. An older record
# would only make work, and a machine could fill the database with it.
SAMPLES_KEPT, WORK_KEPT, EVENTS_KEPT = 2 * DAY, 7 * DAY, 365 * DAY
# In one sample, and in one row of the coarser load.
MOST_JOBS = 20
SIGNS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class Wrong(Exception):
    """A value that does not fit. `path` says where it is, from the record down."""

    def __init__(self, text):
        super().__init__(text)
        self.path = []


class OutOfRange(Wrong):
    pass


def number(low=0, high=LARGEST, whole=False):
    def rule(value, now):
        if isinstance(value, bool) or not isinstance(value, int if whole else (int, float)):
            raise Wrong("is not a whole number" if whole else "is not a number")
        if not low <= value <= high:
            raise OutOfRange(f"is not from {low:g} to {high:g}")
        return value
    return rule


def time(ahead=AHEAD, back=None):
    """A time up to `ahead` seconds after now, and at most `back` seconds before."""
    def rule(value, now):
        if number(-LARGEST)(value, now) < (0 if back is None else now - back):
            raise Wrong("is older than what the server keeps")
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


def many(rule, most):
    """A list. Of a longer one, the first entries stay."""
    def check(values, now):
        if not isinstance(values, list):
            raise Wrong("is not a list")
        return [_at(n, rule, value, now) for n, value in enumerate(values[:most])]
    return check


def named(rule, most):
    """An object with names that nobody knows before, such as the jobs in `by_job`."""
    def check(values, now):
        if not isinstance(values, dict):
            raise Wrong("is not an object")
        return {NAME(name, now): _at(name, rule, value, now) for name, value in list(values.items())[:most]}
    return check


def maybe(rule):
    """The value can be null or absent. A number out of its range is as good as unknown."""
    def check(value, now):
        try:
            return None if value is None else _walk(rule, value, now)
        except OutOfRange:
            return None
    check.maybe = True
    return check


def soft(rule, other=None):
    """A field of a job that cannot refuse it. A value that is absent or wrong becomes `other`."""
    def check(value, now):
        try:
            return _walk(rule, value, now)
        except Wrong:
            return other
    check.maybe = True
    return check


def filled(rule):
    """An object of a job. It always has each field, also when the whole object is wrong."""
    def check(value, now):
        return _walk(rule, value if isinstance(value, dict) else {}, now)
    check.maybe = True
    return check


def some(rule, most, last=False):
    """A list of a job. Wrong entries are left out. Of a longer one, the first or the last entries stay."""
    def check(values, now):
        found = []
        for value in (values[-most:] if last else values[:most]) if isinstance(values, list) else []:
            with contextlib.suppress(Wrong):
                found.append(_walk(rule, value, now))
        return found
    check.maybe = True
    return check


def reasons(value, now):
    """Why a value of a sample is null: a short text for some of the known names. A wrong one says nothing."""
    found = {}
    for name in ("cpu.pressure", "gpu.util", "gpu.mem_used", "gpu.temp", "temps.cpu"):
        with contextlib.suppress(Wrong):
            found[name] = _walk(text(200, needed=True), value.get(name) if isinstance(value, dict) else None, now)
    return found


reasons.maybe = True


def end(value, now):
    """The end of a job. Without a time that somebody can show, nobody knows it."""
    found = _walk(END, value if isinstance(value, dict) else {}, now)
    if found["high"] is None and found["kind"] != "indefinite":
        return dict(contract.UNKNOWN_END)
    return {**found, "low": found["high"] if found["low"] is None else found["low"]}


end.maybe = True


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
LOGIN = {"at": soft(began), "from": soft(NAME), "person": soft(NAME), "key": soft(text(200))}
SCHEMA = maybe(word(contract.SCHEMA))

SAMPLE = {
    "schema": SCHEMA, "machine": ID, "at": time(back=SAMPLES_KEPT), "boot_id": maybe(NAME), "interval": number(0, DAY),
    "cpu": {
        "threads": number(1, 4096), "busy": number(-1, 4096),
        # The collector rounds each part, so one of them can be a little below 0.
        "by_owner": dict.fromkeys(contract.OWNERS, number(-1, 4096)),
        "by_job": named(number(0, 4096), MOST_JOBS), "pressure": maybe(number(0, 1000)), "load1": ANY,
    },
    "memory": {"total": number(), "used": number(), "by_owner": maybe(dict.fromkeys(contract.OWNERS, maybe(number(-LARGEST))))},
    "gpu": many({"name": maybe(NAME), "util": maybe(number(0, 1000)), "mem_used": ANY, "mem_total": ANY, "temp": maybe(number(-300, 1000))}, 16),
    "disks": many({"mount": text(200), "total": number(), "used": number(), "device": maybe(NAME)}, 32),
    "temps": named(maybe(number(-300, 1000)), 20),
    "power": maybe({"watts": ANY, "mode": maybe(NAME), "clocks": maybe(NAME)}), "idle_for": ANY, "missing": reasons,
}
GROUP = {
    "key": text(200), "owner": word(*contract.OWNERS), "job": maybe(ID), "title": maybe(text(300)),
    "cpu": maybe(number(-1, 4096)), "memory": ANY, "cpu_seconds": ANY, "started_at": maybe(began), "nice": maybe(number(-20, 19)),
    "folder": maybe(LINE), "login": maybe(LOGIN), "container": maybe({"name": maybe(text(200)), "image": maybe(LINE)}),
    "processes": many({"pid": ANY, "command": maybe(text(contract.COMMAND)), "cpu": maybe(number(-1, 4096)), "memory": ANY,
                       "started_at": maybe(began), "user": maybe(NAME)}, contract.PROCESSES),
}
WORK = {"schema": SCHEMA, "machine": ID, "at": time(back=WORK_KEPT), "groups": many(GROUP, 60),
        "folders": maybe(many({"path": LINE, "used": ANY, "person": maybe(NAME)}, 100))}
AMOUNT, TIME = soft(number()), soft(PAST)
CODE = soft(number(-1e9, 1e9, whole=True))
PART = {"name": soft(text(200), "unknown"), "started_at": TIME, "ended_at": TIME, "exit_code": CODE}
END = {"kind": soft(word(*contract.END_KINDS), "unknown"), "low": soft(PLAN), "high": soft(PLAN), "basis": soft(LINE)}
NO = soft(yes, False)
JOB = {
    # Only these can refuse a job.
    "id": ID, "machine": ID, "state": word(*contract.STATES), "filed_at": PAST,
    "schema": soft(word(contract.SCHEMA), contract.SCHEMA), "rev": soft(number(0, whole=True)), "boot_id": soft(NAME),
    "title": soft(text(300, needed=True), "unknown"), "person": soft(text(120, needed=True), "unknown"), "agent": soft(NAME), "tool": soft(NAME),
    "refs": some(text(40), 50), "personal": NO, "login": soft(LOGIN),
    "command": soft(text(contract.LOG_TAIL)), "folder": soft(PATH), "commit": soft(NAME), "image": soft(LINE),
    "needs": filled({"threads": AMOUNT, "memory": AMOUNT, "gpu": NO, "exclusive": NO, "spare": NO}),
    "after": some(ID, 50), "reason": soft(LINE), "notes": some(word(*contract.NOTES), 20), "started_at": TIME, "ended_at": TIME, "exit_code": CODE,
    "actions": some({"at": TIME, "what": soft(text(40), "unknown"), "person": soft(NAME), "reason": soft(LINE)}, 100, last=True),
    "steps": some(PART, 100, last=True),
    "units": soft({"total": AMOUNT, "done": AMOUNT, "failed": AMOUNT, "parallel": AMOUNT, "items": some(PART, 500, last=True)}),
    "end": end, "used": filled({"cpu_seconds": AMOUNT, "memory_peak": AMOUNT, "disk_written": AMOUNT}),
    "other_load": soft({"mean": AMOUNT, "max": AMOUNT, "jobs": some(ID, 50)}),
    "result": soft(LINE), "out": soft(LINE), "log_tail": soft(text(contract.LOG_TAIL, lines=True), ""), "kind": soft(text(200)),
}
MARK = {
    "schema": SCHEMA, "machine": ID, "state": word(*contract.MARKS), "person": maybe(text(300)), "reason": maybe(LINE), "from_at": time(),
    "until_at": maybe(PLAN), "until_kind": maybe(word(*contract.END_KINDS)), "job": maybe(ID), "via": maybe(word(*contract.VIA)),
}
EVENT = {"schema": SCHEMA, "machine": ID, "at": time(back=EVENTS_KEPT), "kind": word(*contract.EVENTS), "text": LINE}
# It comes once, and a wrong clock must not keep a machine here. So only its name can refuse it.
LEAVE = {"schema": soft(word(contract.SCHEMA)), "machine": ID, "at": TIME, "person": soft(NAME), "why": soft(LINE)}
PEOPLE = {"schema": SCHEMA, "machine": ID, "at": maybe(time()),
          "people": many({"id": text(40, needed=True), "name": text(120, needed=True), "email": maybe(text(320))}, 5000)}
RECORDS = {"sample": SAMPLE, "work": WORK, "job": JOB, "mark": MARK, "event": EVENT, "people": PEOPLE, "leave": LEAVE}
ABOUT = {
    "role": maybe(text(200)), "os": maybe(NAME), "cpu": maybe(text(200)), "threads": maybe(number(1, 4096)), "memory": ANY, "gpu": maybe(LINE),
    "takes_jobs": maybe(yes), "yields": maybe(yes), "only_by_name": maybe(yes), "version": maybe(NAME), "booted_at": maybe(time(back=10 * 366 * DAY)),
    "caps": maybe({"max_threads": ANY, "max_memory": ANY, "allow_exclusive": maybe(yes), "low_priority": maybe(yes), "ask": maybe(NAME)}),
}


def clean(what, rule, value, now):
    """The value with only the fields of the table, or Invalid. The text has no value from the record."""
    try:
        return _walk(rule, value, now)
    except Wrong as wrong:
        raise Invalid(f"{' '.join([what, '.'.join(wrong.path)]).strip()} {wrong}") from wrong
