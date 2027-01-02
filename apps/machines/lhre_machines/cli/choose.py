"""The machine for `lhre run --on any`: where the job starts first. CONTRACT.md, "Any machine", has the rules.

This is a forecast from the last look at all machines. The queue there decides, as for each other job.
"""

from lhre_machines import contract
from lhre_machines.cli import text
from lhre_machines.cli.words import Refused

FRESH = 180  # seconds. The machine that answers can have an old look at the others


def choose(machines, jobs, needs):
    """(name, why) of the machine, or Refused with what each one lacks.

    `needs` is that of the job, with None where the person said nothing. Then it is a quarter of the machine,
    as in the queue.
    """
    newest = max((machine["sample"]["at"] for machine in machines if machine["sample"]), default=0)
    lacks, starts, waits = [], [], []
    for machine in machines:
        if not machine["takes_jobs"]:
            continue
        name = machine["name"]
        try:
            if missing := _lacks(machine, needs, newest):
                lacks.append(f"{name} {missing}")
                continue
            there = [job for job in jobs if job["machine"] == name]
            left = _left(machine, there, needs)
            if left is None:
                end = 0 if machine["free"]["text"] == "now" else machine["free"]["high"]
                waits.append((end is None, end or 0, -_size(machine)[0], name))
            else:
                starts.append((-left, name))
        except text.BAD:
            lacks.append(f"{name} has a wrong value in its record")
    if starts:
        left, name = min(starts)
        return name, f"it has {text.threads(-left)} free" + (", the most of all machines" if len(starts) > 1 else "")
    if waits:
        unknown, *_, name = min(waits)
        return name, "the job waits in line there. " + ("Nobody knows which machine is free first" if unknown else "No other machine is free earlier")
    raise Refused(f"No machine can take this job: {'; '.join(lacks) or 'none of them takes jobs'}.",
                  hint="`lhre free` shows all machines. --on MACHINE files the job on one of them.")


def _size(machine):
    """(threads, memory) for all jobs together."""
    caps = machine["caps"]
    return min(machine["threads"], caps["max_threads"] or machine["threads"]), min(machine["memory"], caps["max_memory"] or machine["memory"])


def _wants(machine, needs):
    threads, memory = _size(machine)
    return needs["threads"] or max(1, threads // 4), needs["memory"] or memory // 4


def _lacks(machine, needs, newest):
    """Why this machine cannot take the job, or None."""
    mark, caps, (threads, memory) = machine["mark"], machine["caps"], _size(machine)
    if machine["yields"]:
        return "belongs to the person who sits there"
    if caps["ask"]:
        return f"takes only jobs with {caps['ask']}"
    if machine.get("only_by_name") is not False:
        return "takes only jobs that name it" if machine.get("only_by_name") else "has an older tool, which does not say if it takes any job"
    if not machine["online"]:
        return "is offline"
    if machine["collector"] != "ok" or newest - machine["sample"]["at"] > FRESH:
        return "sends no data"
    if mark["state"] != "open" and not mark["job"]:
        return f"is {mark['state']} ({mark['person']}: {mark['reason']})"
    if (needs["threads"] or 0) > threads:
        return f"has only {text.threads(threads)}"
    if (needs["memory"] or 0) > memory:
        return f"has only {contract.size(memory)} of memory"
    if needs["gpu"] and not machine["gpu"]:
        return "has no GPU"
    if needs["exclusive"] and not caps["allow_exclusive"]:
        return "takes no exclusive jobs"
    return None


def _left(machine, jobs, needs):
    """The threads that are free for this job now, or None if it would wait. As `Queue._waits_for`."""
    threads, memory = _wants(machine, needs)
    runs = text.beside(jobs, needs["spare"])
    if machine["mark"]["job"] or runs is None or (needs["exclusive"] and runs):
        return None
    left = _size(machine)[0] - sum(job["needs"]["threads"] for job in runs)
    held = sum(job["needs"]["memory"] for job in text.beside(jobs, needs["spare"], frozen=True))
    return left if threads <= left and memory <= _size(machine)[1] - held else None
