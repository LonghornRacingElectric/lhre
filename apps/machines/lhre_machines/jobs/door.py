"""Checks each request before anything else in agentd sees it.

agentd is root, and any Linux user of the machine can write to its socket. So `OPS` has each call
with each of its fields: the type, the range and the length. A field that is not there, or that has
another form, is refused by its name. The code behind this door gets only a `Request`, in which each
field exists and has its type, or is None.

A text that people read (a title, a name, a reason) is cut and cleaned, and not refused.
"""

import json
import re
from typing import NamedTuple

from lhre_machines import contract

FAR = 2 * 366 * 86400  # seconds. No end is further away than this, or longer ago
TITLE, NAME, REASON, SHORT = 200, 80, 400, 40  # letters
JOB_ID = r"[\w][\w.-]{0,63}-[0-9]{1,9}"
MACHINE = r"[\w][\w.-]{0,63}"
CONTAINER = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}"  # as Docker allows it

# Signs that change what a terminal or a page shows, and letters that are no letters.
_HIDDEN = re.compile("[\x00-\x1f\x7f-\x9f\xad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb"
                     "\U000e0000-\U000e007f]")
_BROKEN = re.compile("[\ud800-\udfff]")


class Refused(contract.Invalid):
    """A request that we do not do. Both texts go to the person."""

    def __init__(self, error, hint=None):
        super().__init__(error)
        self.hint = hint


class Request(NamedTuple):
    op: str
    args: dict  # each field of `OPS`, None if it was not given
    person: str | None
    why: str | None


def plain(text, longest=contract.LOG_TAIL):
    """One line that a terminal, a page, SQLite and systemd can take."""
    text = _BROKEN.sub("?", _HIDDEN.sub(" ", str(text)[:4 * longest]))
    return " ".join(text.split())[:longest].rstrip()


def _no(path, must, value):
    # Only a short text or number of the value: a list can be nested so deep that it has no text.
    if isinstance(value, str):
        was = repr(value[:40])
    else:
        was = repr(value)[:40] if isinstance(value, (int, float, type(None))) else f"a {type(value).__name__}"
    raise Refused(f"{path} must be {must}. It is {plain(was)}.")


def _text(longest):
    def check(value, path):
        if not isinstance(value, str):
            _no(path, "a text", value)
        return plain(value, longest) or None
    return check


def _word(pattern, must):
    def check(value, path):
        if not isinstance(value, str) or not re.fullmatch(pattern, value, re.ASCII):
            _no(path, must, value)
        return value
    return check


def _choice(names):
    def check(value, path):
        if not isinstance(value, str) or value not in names:
            _no(path, f"one of {', '.join(names)}", value)
        return value
    return check


def _flag(value, path):
    if not isinstance(value, bool):
        _no(path, "true or false", value)
    return value


def _whole(low, high):
    def check(value, path):
        if type(value) is not int or not low <= value <= high:
            _no(path, f"a whole number from {low} to {high}", value)
        return value
    return check


def _number(low, high):
    def check(value, path):
        # No comparison is true for NaN, and a whole number of any size compares with all others.
        if type(value) not in (int, float) or not low <= value <= high:
            _no(path, f"a number from {low} to {high}", value)
        return value
    return check


def _list(item, most):
    def check(value, path):
        if not isinstance(value, list) or len(value) > most:
            _no(path, f"a list of at most {most}", value)
        return [item(one, f"{path}[{n}]") for n, one in enumerate(value)]
    return check


def _raw(value, path):
    """A word of a command or a value of a variable. It goes to the job as it is."""
    if not isinstance(value, str) or "\0" in value:
        _no(path, "a text without zero bytes", value)
    return value


def _variables(value, path):
    if not isinstance(value, dict):
        _no(path, "an object", value)
    for name, text in value.items():
        if not name or "=" in name or "\0" in name:
            _no(f"a name in {path}", "a name of a variable", name)
        _raw(text, f"{path}.{name[:40]}")
    return value


def _fields(**known):
    def check(value, path):
        if not isinstance(value, dict):
            _no(path, "an object", value)
        if unknown := [name for name in value if name not in known]:
            raise Refused(f"{path} has no field {unknown[0][:40]!r}.", f"It has {', '.join(known) or 'no fields'}.")
        return {name: None if value.get(name) is None else one(value[name], f"{path}.{name}") for name, one in known.items()}
    return check


_TIME = _number(0, 1e11)
_ID = _word(JOB_ID, "a job, such as hil-430")
_FOLDER = _word(r"/[^\0]{0,4095}", "the full path of a folder")
_END = _fields(kind=_choice(contract.END_KINDS), low=_TIME, high=_TIME, basis=_text(REASON))
_FILING = {
    "title": _text(TITLE), "agent": _text(SHORT), "tool": _text(SHORT), "refs": _list(_text(SHORT), 50),
    "personal": _flag, "production": _flag, "stop_at_end": _flag, "end": _END,
    "needs": _fields(threads=_whole(1, 100_000), memory=_whole(1, 10**15), gpu=_flag, exclusive=_flag, spare=_flag),
}


def _run(value, path):
    """The number of a run on GitHub, which a shell script gives as a text."""
    return _whole(0, 2**62)(value, path) if type(value) is int else _word(r"[0-9]{1,18}", "the number of a run")(value, path)


_CI = _fields(**{name: _text(TITLE) for name in ("job", "ref", "actor", "conclusion")}, run=_run)

OPS = {
    "submit": _fields(**_FILING, command=_list(_raw, 1_000_000), cwd=_FOLDER, env=_variables, after=_list(_ID, 50), now=_flag),
    "adopt": _fields(**_FILING, pid=_whole(1, 2**22), container=_word(CONTAINER, "the name of a container")),
    "shell": _fields(**_FILING, cwd=_FOLDER),
    "list": _fields(states=_list(_choice(contract.STATES), len(contract.STATES)), limit=_whole(1, 100)),
    "wait": _fields(id=_ID, timeout=_number(0, 10**6)),
    "log": _fields(id=_ID, offset=_whole(-2**62, 2**62)),
    **{op: _fields(id=_ID) for op in ("get", "stop", "pause", "resume", "start_now")},
    "set_end": _fields(id=_ID, end=_END, stop_at_end=_flag),
    "mark": _fields(machine=_word(MACHINE, "the name of a machine"), state=_choice(contract.MARKS), until_at=_TIME,
                    until_kind=_choice(contract.END_KINDS)),
    "leave": _fields(now=_flag),
    "status": _fields(),
    "host": _fields(state=_choice(("used", "asking", "free", "hold")), max_memory=_number(1, 1e15)),
    "ci_start": _CI,
    "ci_end": _CI,
}
_NEEDED = {"wait": "id", "log": "id", "get": "id", "stop": "id", "pause": "id", "resume": "id", "start_now": "id",
           "set_end": "id", "mark": "state", "host": "state"}


def check(line):
    """The `Request` in one line from a socket, or Refused."""
    try:
        request = json.loads(line)
    except (ValueError, RecursionError):
        raise Refused("The request is not JSON.") from None
    if not isinstance(request, dict):
        _no("The request", "an object", request)
    if unknown := [name for name in request if name not in ("op", "args", "person", "why")]:
        raise Refused(f"A request has no field {unknown[0][:40]!r}.", "It has op, args, person, why.")
    op = _choice(tuple(OPS))(request.get("op"), "op")
    args = OPS[op]({} if request.get("args") is None else request["args"], "args")
    if op in _NEEDED and args[_NEEDED[op]] is None:
        raise Refused(f"args.{_NEEDED[op]} is missing.")
    person, why = (None if request.get(name) is None else _text(longest)(request[name], name)
                   for name, longest in (("person", NAME), ("why", REASON)))
    return Request(op, args, person, why)


def refusal(error):
    """The answer for a request that we refuse."""
    return {"ok": False, "error": str(error), "hint": getattr(error, "hint", None)}
