"""What people declared about a machine: open, reserved, exclusive, paused or closed."""

from lhre_machines.contract import SCHEMA


def new(machine, state="open", **fields):
    return {"schema": SCHEMA, "machine": machine, "state": state, "person": None, "reason": None,
            "from_at": None, "until_at": None, "until_kind": None, "job": None, "via": "lhre",
            "leaves": False, **fields}


def of_job(job, from_at):
    """The mark while an exclusive job has the machine."""
    return new(job["machine"], "exclusive", person=job["person"], reason=job["title"], from_at=from_at,
               until_at=job["end"]["high"], until_kind=job["end"]["kind"], job=job["id"])


def is_newer(mark, than):
    return (mark["from_at"] or 0) > (than["from_at"] or 0)


def is_over(mark, now):
    """An exact end ends the mark. "About Jan 4" waits for a person, because the thing may still run."""
    return mark["state"] != "open" and mark["until_kind"] == "declared" and now >= mark["until_at"]


def is_for(mark, person):
    """The bot writes `Ada Park and Ben Ortiz` for a claim of two people."""
    return person in (mark["person"] or "").split(" and ")


def why_not(mark, person):
    """Why nothing of this person may start now, or None."""
    machine, state = mark["machine"], mark["state"]
    if mark["job"]:
        return f"{mark['job']} has {machine} alone"
    if state == "open" or (state == "reserved" and is_for(mark, person)):
        return None
    text = {"reserved": f"{machine} is reserved for {mark['person']}", "closed": f"{mark['person']} closed {machine}",
            "exclusive": f"{mark['person']} has {machine} alone",
            "paused": f"{mark['person']} paused the queue of {machine}"}[state]
    return f"{text}: {mark['reason']}" if mark["reason"] else text
