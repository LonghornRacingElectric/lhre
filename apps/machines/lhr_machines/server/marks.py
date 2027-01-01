"""The mark that holds for a machine, and how somebody who signed in claims a computer on the site."""

KEYS = ("machine", "state", "person", "reason", "from_at", "until_at", "until_kind", "job", "via")


class Taken(Exception):
    """Another person has the computer, or nobody has. `person` is who."""

    def __init__(self, text, person):
        super().__init__(text)
        self.person = person


def current(marks, machine, now, ended_at):
    """The mark that holds, from the newest ones. `ended_at` says when a job ended, or None.

    A declared end is exact, so that mark ends by itself. But a job goes on past its end. So the mark
    of a job ends with the job, and not before. A job that nobody here knows can still run.
    """
    mark = marks[0] if marks else {"state": "open"}
    if mark["state"] != "open":
        if mark["job"]:
            over = ended_at(mark["job"])
        else:
            over = mark["until_at"] if mark["until_kind"] == "declared" else None
        if over is not None and over <= now:
            mark = {"state": "open", "from_at": over}
    return {**dict.fromkeys(KEYS), **{key: mark[key] for key in KEYS if key in mark}, "machine": machine}


def _new(marks, machine, now, **fields):
    # The newest `from_at` wins everywhere, and the clock of a machine can be a little ahead of ours.
    from_at = max(now, marks[0]["from_at"] + 0.001) if marks else now
    return {"schema": 1, **dict.fromkeys(KEYS), "machine": machine, "from_at": from_at, "via": "site", **fields}


def _is_mine(mark, names):
    """Two people can claim together in Slack. Then the mark says `Ada Park and Ben Ortiz`."""
    return any(name in names for name in (mark["person"] or "").split(" and "))


def claim(marks, machine, names, now, ended_at):
    """(the new mark, the answer) for a person with these names. The first name is the one to show."""
    mark = current(marks, machine, now, ended_at)
    mine = _is_mine(mark, names)
    # An exclusive job and a paused queue keep nobody away: this computer belongs to who sits at it.
    held = mark["state"] in ("reserved", "closed") or (mark["state"] == "exclusive" and not mark["job"])
    if held and not mine:
        does = "closed" if mark["state"] == "closed" else "has"
        raise Taken(f"{mark['person'] or 'Somebody'} {does} {machine}", mark["person"])
    person = mark["person"] if mine and mark["state"] == "reserved" else names[0]
    new = _new(marks, machine, now, state="reserved", person=person, until_kind="unknown")
    return new, {key: new[key] for key in KEYS}


def release(marks, machine, names, now, ended_at):
    """(the new mark, the mark that ended)"""
    mark = current(marks, machine, now, ended_at)
    if mark["state"] != "reserved":
        raise Taken(f"nobody has claimed {machine}", None)
    if not _is_mine(mark, names):
        raise Taken(f"{mark['person'] or 'Somebody'} has {machine}", mark["person"])
    return _new(marks, machine, now, state="open"), mark
