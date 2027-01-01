"""What a machine may send: its token, the size of a batch and the fields that the server reads.

Each record is checked here, before it is stored. So a bad record from one machine cannot break
the answers about all the others.
"""

import hmac
import json
import re
import zlib

from .. import contract
from ..contract import Invalid

BODY = 4 << 20
UNPACKED = 8 << 20
RECORD = {"sample": 64 << 10, "work": 512 << 10, "job": 2 << 20, "mark": 16 << 10, "event": 16 << 10,
          "people": 1 << 20}
# A machine with a wrong clock must not put its records in the future, where they stay the newest.
AHEAD = 300
ABOUT = {"role": str, "os": str, "cpu": str, "threads": float, "memory": float, "gpu": str,
         "takes_jobs": bool, "yields": bool, "caps": dict, "version": str}


# The name of the Slack bot, which has a token like a machine.
BOT = "bot"


def machine_of(tokens, header):
    """The name that belongs to the token of an Authorization header, or None."""
    given, found = (header or "").removeprefix("Bearer ").encode(), None
    for name, token in tokens.items():
        # Compare with all tokens, so that the time says nothing about one of them.
        if hmac.compare_digest(token.encode(), given):
            found = name
    return found


def read_body(data):
    """The JSON object of a batch. A machine packs it with gzip, and the bot does not."""
    if data[:2] == b"\x1f\x8b":
        unpack = zlib.decompressobj(wbits=31)
        try:
            data = unpack.decompress(data, UNPACKED)
        except zlib.error as error:
            raise Invalid("the body is not gzip") from error
        if not unpack.eof:
            raise Invalid(f"the body is cut off, or has more than {UNPACKED} bytes")
    try:
        # Python writes NaN and Infinity, but no browser can read them. Such a value is not known.
        body = json.loads(data, parse_constant=lambda name: None)
    except (ValueError, RecursionError) as error:
        raise Invalid(f"the body is not JSON: {error}") from error
    if not isinstance(body, dict) or not isinstance(body.get("records"), list):
        raise Invalid("the body needs a list of records")
    if not isinstance(body.get("want", []), list):
        raise Invalid("`want` is not a list")
    return body


def _is(value, kind):
    if kind in (int, float):
        # Also false for infinity and for a number that SQLite cannot hold.
        return isinstance(value, (int, kind)) and not isinstance(value, bool) and abs(value) < 1e18
    return isinstance(value, kind)


def _nested(value, left):
    """True if lists and objects are inside each other more than `left` times."""
    if not isinstance(value, (dict, list)):
        return False
    return left == 0 or any(_nested(v, left - 1) for v in (value.values() if isinstance(value, dict) else value))


def _need(what, record, **fields):
    """Raise Invalid unless each field has its type. A tuple is a type that may also be null.

    Such a field that is absent becomes null, so the rest of the server can read each field.
    """
    if not isinstance(record, dict):
        raise Invalid(f"{what} is not an object")
    for name, kind in fields.items():
        value = record.setdefault(name, None)
        if not (value is None and isinstance(kind, tuple)) and not _is(value, kind[0] if isinstance(kind, tuple) else kind):
            raise Invalid(f"{what}: {name} has a wrong value")


NUMBER, TEXT = (float,), (str,)


def _sample(sample):
    _need("sample", sample, at=float, interval=float, cpu=dict, memory=dict, gpu=list, disks=list, temps=dict, idle_for=NUMBER)
    _need("sample", sample["cpu"], threads=float, busy=float, by_owner=dict, by_job=dict, pressure=NUMBER, load1=NUMBER)
    _need("sample", sample["cpu"]["by_owner"], **dict.fromkeys(contract.OWNERS, float))
    _need("sample", sample["cpu"]["by_job"], **dict.fromkeys(sample["cpu"]["by_job"], float))
    _need("sample", sample["memory"], total=float, used=float)
    _need("sample", sample["temps"], **dict.fromkeys(sample["temps"], NUMBER))
    for gpu in sample["gpu"]:
        _need("sample: gpu", gpu, name=TEXT, util=NUMBER)
    for disk in sample["disks"]:
        _need("sample: disk", disk, mount=str, total=float, used=float)
    contract.check_sample(sample)


def _work(work):
    _need("work", work, at=float, groups=list)
    for group in work["groups"]:
        _need("work: group", group, owner=str, title=TEXT, cpu=NUMBER, login=(dict,))
    if work.get("folders") is not None:
        _need("work", work, folders=list)


def _job(job):
    _need("job", job, id=str, rev=int, title=str, person=str, filed_at=float, started_at=NUMBER, ended_at=NUMBER,
          state=str, reason=TEXT, notes=list, refs=list, needs=dict, end=dict, units=(dict,), log_tail=str)
    contract.check_job(job)
    if not re.fullmatch(re.escape(job["machine"]) + r"-\d{1,12}", job["id"]):
        raise Invalid(f"job {job['id']!r}: the number does not belong to {job['machine']}")
    _need(f"job {job['id']}", job["end"], low=NUMBER, high=NUMBER)
    _need(f"job {job['id']}", job["needs"], exclusive=bool, spare=bool)
    if job["units"]:
        _need(f"job {job['id']}: units", job["units"], total=NUMBER, done=NUMBER, failed=NUMBER, items=list)
        for item in job["units"]["items"]:
            _need(f"job {job['id']}: unit", item, name=str, exit_code=NUMBER)


def _mark(mark):
    _need("mark", mark, state=str, person=TEXT, reason=TEXT, from_at=float, until_at=NUMBER, until_kind=TEXT, job=TEXT, via=TEXT)
    if mark["state"] not in contract.MARKS:
        raise Invalid(f"mark: unknown state {mark['state']!r}")
    if mark["via"] not in (None, *contract.VIA):
        raise Invalid(f"mark: unknown way {mark['via']!r}")


def _event(event):
    _need("event", event, at=float, kind=str, text=str)
    if event["kind"] not in contract.EVENTS:
        raise Invalid(f"event: unknown kind {event['kind']!r}")


def _people(record):
    # No text from here can go into an error, because an email must not get into the log.
    _need("people", record, people=list)
    for person in record["people"]:
        _need("people: a person", person, id=str, name=str, email=TEXT)


CHECKS = {"sample": _sample, "work": _work, "job": _job, "mark": _mark, "event": _event, "people": _people}


def check_about(about):
    """What a machine says about itself, if each field has its type."""
    if about is None:
        return None
    _need("about", about, **{name: (kind,) for name, kind in ABOUT.items()})
    if len(json.dumps(about)) > RECORD["event"]:
        raise Invalid("about: too long")
    return about


def check(entry, sender, machines, now):
    """(kind, record) of one entry, or Invalid.

    `machines` has the names that a mark may use, each with True if people sit at that machine.
    """
    try:
        return _check(entry, sender, machines, now)
    except (AttributeError, KeyError, TypeError) as error:
        raise Invalid(f"a field is missing or has a wrong type: {error!r}") from error


def _check(entry, sender, machines, now):
    kind, record = entry["kind"], entry["record"]
    if kind not in CHECKS:
        raise Invalid(f"unknown kind {kind!r}")
    machine = record["machine"]
    if kind == "mark":
        if machine not in machines:
            raise Invalid(f"mark: no machine has the name {machine!r}")
        if machines.get(sender) and machine != sender:
            # Anybody who sits at that computer can read its token.
            raise Invalid(f"mark: {sender} can mark only itself")
    elif machine != sender:
        raise Invalid(f"{kind}: {sender} cannot send a record of {machine!r}")
    if kind == "people" and sender != BOT:
        raise Invalid(f"people: only {BOT} can send them")
    if _nested(record, 8):
        raise Invalid(f"{kind}: too many lists inside each other")
    # The name of a process can have bytes that are not text. They become question marks.
    text = json.dumps(record, ensure_ascii=False).encode(errors="replace")
    if len(text) > RECORD[kind]:
        raise Invalid(f"{kind}: {len(text)} bytes are more than the limit of {RECORD[kind]}")
    record = json.loads(text)
    CHECKS[kind](record)
    at = {"sample": "at", "work": "at", "event": "at", "mark": "from_at"}.get(kind)
    if at and record[at] > now + AHEAD:
        raise Invalid(f"{kind}: its time is {record[at] - now:.0f} s ahead of the server. Check the clock of {sender}.")
    return kind, record
