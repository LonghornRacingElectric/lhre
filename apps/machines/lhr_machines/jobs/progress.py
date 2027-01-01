"""Reads the lines that a job prints about its progress. CONTRACT.md, "In a job", has the forms."""

import re

LINE = re.compile(r"=== (?:\[(?P<n>\d+)/(?P<total>\d+)\] (?P<unit>.+?)|step (?P<step>.+?))(?: exit (?P<exit>\d+))?\s*")
PARALLEL = re.compile(r"=== parallel (\d+)\s*")
RESULT = re.compile(r"=== result (.+?)\s*")
NAME, ITEMS = 120, 500


def read(job, line, now, parallel=None):
    """Put one printed line into the job record. Returns how many units run at a time, as far as known."""
    if match := PARALLEL.fullmatch(line):
        parallel = int(match[1])
        if job["units"]:
            job["units"]["parallel"] = parallel
    elif match := RESULT.fullmatch(line):
        job["result"] = match[1][:400]
    elif match := LINE.fullmatch(line):
        code = None if match["exit"] is None else int(match["exit"])
        if match["step"]:
            _step(job["steps"], match["step"][:NAME], code, now)
        else:
            if job["units"] is None:
                job["units"] = {"total": None, "done": 0, "failed": 0, "parallel": parallel, "items": []}
            _unit(job["units"], int(match["n"]), int(match["total"]), match["unit"][:NAME], code, now)
    return parallel


def _step(steps, name, code, now):
    last = steps[-1] if steps else None
    if last and last["ended_at"] is None:
        # A step that starts ends the one before it, also without an `exit` line.
        last["ended_at"] = now
        if code is not None and last["name"] == name:
            last["exit_code"] = code
            return
    steps.append({"name": name, "started_at": now if code is None else None,
                  "ended_at": None if code is None else now, "exit_code": code})


def _unit(units, n, total, name, code, now):
    items = units["items"]
    units["total"] = total
    running = [item for item in items if item["ended_at"] is None]
    if code is not None:
        if not any(item["exit_code"] is not None for item in items):
            # The first `exit` line. This job says when a unit ends, so none of them ended before.
            for item in items:
                item["ended_at"] = None
            running = list(items)
            units["done"] = 0
            units["parallel"] = units["parallel"] or max(1, len(items))
        item = next((item for item in running if item["name"] == name), None)
        if item is None:
            item = {"name": name, "started_at": None}
            items.append(item)
        item.update(ended_at=now, exit_code=code)
        units["done"] += 1
        units["failed"] += code != 0
    else:
        items.append({"name": name, "started_at": now, "ended_at": None, "exit_code": None})
        if all(item["exit_code"] is None for item in items):
            # Without `exit` lines, a unit that starts takes the place of the oldest one.
            places = units["parallel"] or 1
            for item in running[:max(0, len(running) + 1 - places)]:
                item["ended_at"] = now
            units["done"] = max(0, n - places)
        else:
            units["parallel"] = max(units["parallel"], len(running) + 1)
    del items[:-ITEMS]


def end(job, now):
    """The job is over: nothing in it runs any more."""
    for part in [*job["steps"], *(job["units"] or {"items": []})["items"]]:
        if part["ended_at"] is None:
            part["ended_at"] = now
    found = job["units"]
    if found and job["state"] == "finished" and found["items"] and all(i["exit_code"] is None for i in found["items"]):
        found["done"] = found["total"]
