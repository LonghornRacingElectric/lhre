"""What `lhre` prints for a person or an agent: the table of machines, and the lines about jobs."""

import re
import unicodedata

from lhre_machines import contract
from lhre_machines.cli import when

HEAVY = 4  # threads of unfiled work that a filer should know about


# What a record with a wrong value raises. One such record must not hide the others.
BAD = (KeyError, TypeError, ValueError, AttributeError, OverflowError)

# Colors, links and moves of a terminal: a whole sequence, so that no `[31m` stays.
_SEQUENCE = re.compile(r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]|(?:\x1b\]|\x9d)[^\x07\x1b\x9c\n]*(?:\x07|\x1b\\|\x9c)"
                       r"|\x1b[ -/]*[0-~]")


def plain_lines(text):
    """Text of another person for a terminal. Only line ends and tabs stay of what controls it."""
    text = _SEQUENCE.sub("", re.sub("\r\n?", "\n", text))
    # Cf has the characters that turn the direction of text or that nobody sees, Zl and Zp are line ends.
    return "".join(c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp"))


def plain(text):
    """As `plain_lines`, but one line, so that a name or a title cannot add lines of its own."""
    return re.sub(r"[\n\t]+", " ", plain_lines(str(text)))


def of(job):
    """Whose job it is: Ada Park (Claude Code, tire)"""
    more = ", ".join(part for part in (job["tool"], job["agent"]) if part)
    return f"{job['person']} ({more})" if more else job["person"]


def progress(job):
    """8 of 20 runs done, 1 failed"""
    units = job["units"]
    if not units:
        return ""
    return f"{units['done']} of {units['total']} runs done" + (f", {units['failed']} failed" if units["failed"] else "")


def threads(number):
    return f"{number} thread" if number == 1 else f"{number} threads"


def filed(job, now, notes=()):
    """The lines after `lhre run`, at most four with the warning."""
    end = when.end(job["end"], now)
    basis = f" (from {job['end']['basis']})" if job["end"]["kind"] == "estimate" and job["end"]["basis"] else ""
    if job["state"] == contract.QUEUED:
        state = f"waits: {job['reason'] or 'the machine is in use'}"
    elif job["state"] in (contract.STARTING, contract.RUNNING):
        state = "runs now"
    else:  # It failed at its start, or the machine froze it at once.
        state = f"{'is ' if job['state'] == contract.PAUSED else ''}{job['state']}: {job['reason'] or 'no reason is known'}"
    lines = [f"{job['id']} {state}. For {of(job)}. {end[0].upper()}{end[1:]}{basis}."]
    if job["command"]:
        needs = job["needs"]
        share = ", ".join(part for part in (
            threads(needs["threads"]) if needs["threads"] else "",
            contract.size(needs["memory"]) if needs["memory"] else "", "GPU" if needs["gpu"] else "",
            "nothing else may run" if needs["exclusive"] else "", "lowest priority" if needs["spare"] else "") if part)
        sent = "".join(f" {note}" for note in notes)
        lines.append(f"Command: {short(job['command'])} in {job['folder']} ({share}).{sent}")
    after = f"Wait for the end: lhre wait {job['id']}" if job["ended_at"] is None else f"Its log: lhre log {job['id']}"
    lines.append(f"Output: {job['out']} on {job['machine']}. {after}")
    return lines


def short(text, length=120):
    text = plain(text)  # first, because the cut must count what a person sees
    return text if len(text) <= length else f"{text[:length - 3]}..."


def unfiled(status, name):
    """A warning about work on this machine that nobody filed, or None."""
    sample = next((m["sample"] for m in status["machines"] if m["name"] == name), None)
    used = sample["cpu"]["by_owner"]["unfiled"] if sample else 0
    if used <= HEAVY:
        return None
    return f"Careful: work that nobody filed uses {used:.0f} of {sample['cpu']['threads']} threads now, so this can be slow."


def ended(job):
    """The lines after `lhre wait`."""
    line = f"{job['id']} {job['state']}"
    if job["started_at"] is not None:
        line += f" after {when.spent(job['ended_at'] - job['started_at'])}"
    if job["reason"]:
        line += f", {job['reason'].removeprefix(job['state'] + ' ')}"
    elif job["exit_code"]:
        line += f", exit {job['exit_code']}"
    line += "."
    if job["units"]:
        line += f" {progress(job)}."
    if job["result"]:
        line += f" Result: {job['result']}."
    lines = [line]
    bad = [unit for unit in (job["units"] or {"items": []})["items"] if unit["exit_code"]]
    if bad:
        names = ", ".join(f"{unit['name']} (exit {unit['exit_code']})" for unit in bad[:5])
        lines.append(f"Failed runs: {names}" + (f", and {len(bad) - 5} more" if len(bad) > 5 else "") + "."
                     + (" So lhre exits with 1. The job itself had 0." if job["exit_code"] == 0 else ""))
    if "disturbed" in job["notes"]:
        lines.append("Disturbed: work that nobody filed ran at the same time. Do not trust its timing.")
    if exit_code(job):
        lines.append(f"Log: lhre log {job['id']}   Files: {job['out']} on {job['machine']}")
    return lines


def exit_code(job):
    """0 only if all went well, so that `lhre wait ID && next` is safe."""
    good = job["state"] == contract.FINISHED and not (job["units"] and job["units"]["failed"])
    return 0 if good else job["exit_code"] or 1


def not_ended(job, now):
    """The one line of `lhre wait --for` when the time is over."""
    state = job["state"] if job["state"] != contract.QUEUED else f"queued, {job['reason'] or 'the machine is in use'}"
    done = progress(job)
    return f"{job['id']} is not done: {state}{done and ', '}{done}, {when.end(job['end'], now)}. Wait again: lhre wait {job['id']}"


def changed(job, what):
    """One line after stop, pause, resume and end."""
    line = f"{job['id']} {what}"
    return line + (f": {job['reason']}." if job["reason"] else ".")


def jobs(found, now):
    """One line for each job."""
    rows = [["JOB", "STATE", "PERSON", "WHY", "RUNS", "END"]]
    for job in found:
        try:
            rows.append(_job_row(job, now))
        except BAD:
            rows.append([job.get("id"), job.get("state"), "?", "this record has a wrong value", "?", "?"])
    return table(rows)


def _job_row(job, now):
    at = job["ended_at"] or job["started_at"] or job["filed_at"]
    ending = when.moment(at, now) if job["ended_at"] else when.end(job["end"], now)
    return [job["id"], job["state"], of(job), short(job["title"], 60), progress(job) or "-", ending]


def table(rows):
    rows = [[plain(cell) for cell in row] for row in rows]
    widths = [max(len(row[n]) for row in rows) for n in range(len(rows[0]))]
    return ["  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip() for row in rows]


def free(status, now):
    """One line for each machine: what can start there, what is idle, when it is free, and who has it."""
    rows = [["MACHINE", "STATE", "STARTS NOW", "IDLE", "MEMORY", "GPU", "DISK", "ALL FREE", "WHO"]]
    others = []
    for machine in status["machines"]:
        if not machine["takes_jobs"]:
            others.append(machine["name"])
            continue
        try:
            rows.append(_machine_row(machine, [job for job in status["jobs"] if job["machine"] == machine["name"]], now))
        except BAD:
            rows.append([machine["name"], *"???????", "its record has a wrong value"])
    lines = [*table(rows), "STARTS NOW is what a new job gets at once. It counts only filed jobs. IDLE is measured."]
    if others:
        lines.append(f"Take no jobs: {', '.join(others)}")
    return lines


def _machine_row(machine, jobs, now):
    sample = machine["sample"]
    # An old sample says nothing about now.
    if not machine["online"] or machine["collector"] != "ok":
        sample = None
    row = [machine["name"], machine["mark"]["state"] if machine["online"] else "offline", _room(machine, jobs),
           "?", "?", "?", "?"]
    if sample:
        cpu, memory = sample["cpu"], sample["memory"]
        disk = next((d for d in sample["disks"] if d["mount"] == "/"), sample["disks"][0])
        gpu = sample["gpu"][0] if sample["gpu"] else None
        row[3:] = [f"{max(0, round(cpu['threads'] - cpu['busy']))} of {cpu['threads']}",
                   contract.size(memory["total"] - memory["used"]),
                   "none" if not gpu else "?" if gpu["util"] is None else f"{gpu['util']:.0f}%",
                   contract.size(disk["total"] - disk["used"])]
    return [*row, _free_from(machine["free"], now), _who(machine, sample, jobs)]


def beside(jobs, spare=False, frozen=False):
    """The jobs that take room from a new job, or None if it must wait in line first.

    A spare job never makes another one wait, and passes the line itself. A frozen one uses memory and no threads.
    """
    active = [job for job in jobs if job["state"] in contract.ACTIVE and (spare or not job["needs"]["spare"])]
    if not spare and any(job["state"] == contract.QUEUED for job in active):
        return None
    return [job for job in active if job["state"] != contract.QUEUED and (frozen or job["state"] != contract.PAUSED)]


def _room(machine, jobs):
    """What a new job gets at once, by the rules of the queue (CONTRACT.md). Only filed jobs count."""
    mark, has = machine["mark"], machine["caps"]["max_threads"] or machine["threads"]
    if not machine["online"] or machine["collector"] != "ok":
        return "?"
    if mark["state"] == "reserved":
        return f"only {mark['person']}"
    if mark["state"] != "open":
        return "nothing"
    runs = beside(jobs)
    if runs is None:
        return "waits in line"
    try:
        left = has - sum(job["needs"]["threads"] for job in runs)
    except BAD:
        return "?"
    return f"up to {threads(left)}" if left > 0 else "waits in line"


def _free_from(free_, now):
    if free_["low"] is None or free_["text"] == "now":
        return free_["text"]
    return f"{when.span(free_['low'], free_['high'], now)}{free_['text'] and ', '}{free_['text']}"


def _who(machine, sample, jobs):
    mark, caps = machine["mark"], machine["caps"]
    parts = []
    if mark["state"] != "open" and not mark["job"]:
        parts.append(f"{mark['person']}: {mark['reason']}")
    parts += [f"{job['id']} {job['person']}{f"/{job['agent']}" if job['agent'] else ''}, {threads(job['needs']['threads'])}"
              for job in jobs if job["state"] in contract.ACTIVE and job["state"] != contract.QUEUED]
    waiting = sum(job["state"] == contract.QUEUED for job in jobs)
    if waiting:
        parts.append(f"{waiting} in line")
    owners = sample["cpu"]["by_owner"] if sample else {}
    for owner, name in (("ci", "CI"), ("unfiled", "not filed")):
        if owners.get(owner, 0) >= 1:
            parts.append(f"{name}: {threads(round(owners[owner]))}")
    if caps["ask"]:
        parts.append(f"only with {caps['ask']}")
    return "; ".join(parts) or "-"


def show(job, now):
    """All about one job, for `lhre show`."""
    lines = [f"{job['id']}  {job['title']}"]

    def line(name, text):
        if text:
            lines.append(f"{name + ':':<10}{text}")

    line("State", f"{job['state']}{', ' + job['reason'] if job['reason'] else ''}")
    line("Person", of(job) + (", personal" if job["personal"] else ""))
    line("Notes", ", ".join(job["notes"]))
    line("Command", job["command"])
    line("Folder", job["folder"] and f"{job['folder']}{' at ' + job['commit'] if job['commit'] else ''}")
    line("Output", f"{job['out']} on {job['machine']}")
    times = [f"filed {when.moment(job['filed_at'], now)}"]
    if job["started_at"]:
        times.append(f"started {when.moment(job['started_at'], now)}")
    times.append(f"ended {when.moment(job['ended_at'], now)}" if job["ended_at"] else when.end(job["end"], now))
    line("Times", ", ".join(times))
    line("Exit", "" if job["exit_code"] is None else str(job["exit_code"]))
    line("Runs", progress(job))
    line("Steps", ", ".join(f"{step['name']} {'runs' if step['ended_at'] is None else 'exit ' + str(step['exit_code'])}"
                            for step in job["steps"]))
    line("Result", job["result"])
    used = job["used"]
    if used["cpu_seconds"] is not None:
        line("Used", f"{used['cpu_seconds'] / 3600:.1f} thread-hours" +
             (f", at most {contract.size(used['memory_peak'])} of memory" if used["memory_peak"] else ""))
    if job["other_load"]:
        line("Others", f"{job['other_load']['mean']:.0f} threads of other work on average, at most "
                          f"{job['other_load']['max']:.0f}")
    for action in job["actions"]:
        line("Change", f"{action['what']} by {action['person']}, {when.moment(action['at'], now)}: {action['reason']}")
    return lines
