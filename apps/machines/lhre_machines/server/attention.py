"""What needs a look, as one list of rules.

Each rule gives an item for as long as its cause lasts. A measured cause begins at one limit and
ends at a lower one, so that an item does not come and go while a value moves around the limit.
`shown` has the keys of the items that are there now, with the time at which each one began.
"""

import re

from lhre_machines import contract

MINUTE = 60
SILENT = 2 * MINUTE
UNFILED = 4
OTHER = 2


def _item(level, key, text, at=None, detail=None, job=None):
    return {"key": key, "level": level, "machine": None, "job": job, "text": text, "detail": detail, "at": at}


def _units_failed(job):
    units = job["units"]
    return f"{units['failed']} of {units['total']} runs failed" if units and units["failed"] else None


def bad_end(job, failed, shown, now):
    """A job failed or was lost."""
    if job["state"] in ("failed", "lost"):
        yield _item("bad", f"end:{job['id']}", f"{job['state'].capitalize()}: {job['reason'] or 'no reason known'}",
                    job["ended_at"], _units_failed(job), job["id"])


def failed_units(job, failed, shown, now):
    """Some runs of a job failed. A job that failed itself already says so."""
    text = _units_failed(job)
    if text and job["state"] not in ("failed", "lost"):
        more = (job["units"]["failed"] or 0) - 1
        detail = failed[0] + (f", and {more} more" if more > 0 else "") if failed else None
        yield _item("look", f"units:{job['id']}", text, job["ended_at"], detail, job["id"])


def notes(job, failed, shown, now):
    if job["ended_at"] is not None:
        return
    if "stalled" in job["notes"]:
        yield _item("look", f"stalled:{job['id']}", "Stalled: no output and nearly no CPU work", job=job["id"])
    if "past_end" in job["notes"]:
        yield _item("look", f"past_end:{job['id']}", "Past its end, and still running", job["end"]["high"], job=job["id"])


def unfiled(machine, shown, now):
    """Work that nobody filed, for 8 of the last 10 minutes. It ends when 2 or fewer of them have it."""
    if machine["yields"]:
        return  # People sit at this computer, and nobody files what they do.
    key = f"unfiled:{machine['name']}"
    if machine["mark"]["state"] in ("reserved", "exclusive", "closed") and not machine["mark"]["job"]:
        return  # One person has this machine, so nobody files work on it.
    load = [owners["unfiled"] for at, owners, _ in machine["minutes"] if at >= now - 10 * MINUTE]
    over = sum(threads > UNFILED for threads in load)
    if over >= (3 if key in shown else 8):
        groups = [g for g in (machine["work"] or {"groups": []})["groups"] if g["owner"] == "unfiled" and (g["cpu"] or 0) >= 1]
        # Sorted by name, because the order by load changes all the time.
        names = sorted({f"{g['title']} from {g['login']['from']}" if g["login"] and g["login"].get("from")
                        else str(g["title"]) for g in groups})
        yield _item("look", key, f"{sum(load) / len(load):.0f} threads of work that nobody filed",
                    detail=", ".join(names[:3]) or None)


def disturbed(machine, shown, now):
    """Other load beside an exclusive job, for 2 minutes."""
    key, job = f"disturbed:{machine['name']}", machine["mark"]["job"]
    if machine["mark"]["state"] != "exclusive" or not job:
        return
    other = [sum(owners.values()) - owners["system"] - own for at, owners, own in machine["minutes"]
             if at >= max(now - 4 * MINUTE, machine["mark"]["from_at"] or 0)]
    if sum(threads > OTHER for threads in other) >= (1 if key in shown else 2):
        yield _item("look", key, f"{job} asked to be alone, but {sum(other) / len(other):.0f} threads of other work run",
                    job=job)


def disks(machine, shown, now):
    for disk in (machine["sample"] or {"disks": []})["disks"]:
        key = f"disk:{machine['name']}:{disk['mount']}"
        used = 100 * disk["used"] / disk["total"] if disk["total"] else 0
        if used > (89 if key in shown else 90):
            yield _item("look", key, f"Disk {disk['mount']} is {used:.0f}% full",
                        detail=f"{contract.size(disk['total'] - disk['used'])} left")


def silent(machine, shown, now):
    if machine["collector"] == "silent" and machine["online"] is not False:
        yield _item("look", f"silent:{machine['name']}", "The machine is online, but its collector sends nothing",
                    machine["sample"]["at"])


def mounts(machine, shown, now):
    """A disk that did not mount, until it is there or the machine starts again without the fault."""
    known = {disk["mount"] for disk in (machine["sample"] or {"disks": []})["disks"]}
    for event in machine["events"]:  # Newest first, and the newest one of each disk counts.
        if event["kind"] == "boot":
            return
        found = re.fullmatch(r"Disk (.+) (failed to mount|is mounted again)", event["text"])
        if found and found[1] not in known:
            known.add(found[1])
            if found[2] == "failed to mount":
                key = f"mount:{machine['name']}:{found[1]}"
                # The collector says it again each time that it starts.
                yield _item("look", key, event["text"], shown.get(key, event["at"]))


# A machine with very many faults must not fill the answer about all the others.
MOST = 50
JOB_RULES = (bad_end, failed_units, notes)
MACHINE_RULES = (unfiled, disturbed, disks, silent, mounts)


def items(machines, jobs, shown, now):
    """All items, the worst first and then the newest.

    `jobs` has (job, its first failed units) for the active jobs and those that ended in the last day.
    """
    found = []
    for job, failed in jobs:
        for rule in JOB_RULES:
            found += [{**item, "machine": job["machine"]} for item in rule(job, failed, shown, now)]
    for machine in machines:
        for rule in MACHINE_RULES:
            found += [{**item, "machine": machine["name"]} for item in rule(machine, shown, now)]
    for item in found:
        if item["at"] is None:
            item["at"] = shown.get(item["key"], now)
    def worst(item):
        return item["level"] != "bad", -item["at"]

    kept, number = [], {}
    for item in sorted(found, key=worst):
        number[item["machine"]] = number.get(item["machine"], 0) + 1
        if number[item["machine"]] <= MOST:
            kept.append(item)
    for machine, all_of_it in number.items():
        if all_of_it > MOST:
            key = f"more:{machine}"
            kept.append({**_item("look", key, f"{all_of_it - MOST} more things need a look", shown.get(key, now)), "machine": machine})
    return sorted(kept, key=worst)
