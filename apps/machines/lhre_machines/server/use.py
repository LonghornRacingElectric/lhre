"""How much of the time the machines are online and in use. CONTRACT.md, "/use", has the definitions.

The samples say what a machine did. Tailscale says if it was there, also while our collector was silent
or while there is none. The time that neither of them knows counts nowhere, and least of all as idle.
"""

import datetime
import zoneinfo

from ..contract import OWNERS
from .fields import SAMPLES_KEPT

AUSTIN = zoneinfo.ZoneInfo("America/Chicago")
# The rows that stay for a year are this long. Hours and days in Austin begin at a multiple of it.
STEP = 600
HOUR = 3600
# What the samples of some time say: the seconds that they cover, those in use, and the thread-seconds of each owner.
NOTHING = (0,) * (2 + len(OWNERS))


def days(start, end):
    """(begin, end) of each day in Austin that has a part of the range. Two days of a year have 23 and 25 hours."""
    day = datetime.datetime.fromtimestamp(start, AUSTIN).date()
    begin = _midnight(day)
    while begin < end:
        day += datetime.timedelta(days=1)
        begin, before = _midnight(day), begin
        yield before, begin


def _midnight(day):
    return int(datetime.datetime(day.year, day.month, day.day, tzinfo=AUSTIN).timestamp())


def _presence(spans, covered, start, end):
    """(seconds online, seconds that somebody watched) between two times. `covered` has the samples of each ten minutes."""
    def told(begin, until):
        """Seconds online and seconds known, from Tailscale."""
        parts = [(max(0, min(until, last) - max(begin, first)), online) for first, last, online in spans]
        return sum(part for part, online in parts if online), sum(part for part, _ in parts)

    if not covered:
        return tuple(min(end - start, seconds) for seconds in told(start, end))
    online, watched = 0, 0
    for at in range(start, end, STEP):
        until = min(at + STEP, end)
        there, known = told(at, until)
        # Samples and Tailscale can each have a hole. The longer one of the two is nearest to the truth.
        sampled = covered.get(at, 0)
        online += min(until - at, max(there, sampled))
        watched += min(until - at, max(known, sampled))
    return online, watched


def _add(parts):
    return tuple(map(sum, zip(*parts, strict=True)))


def _shares(sums, threads):
    """The four values of the contract, each null if nobody measured it. None if nobody knows anything."""
    online, watched, covered, used, *work = sums
    if not watched:
        return None
    owners = {owner: round(max(0, part) / covered / threads, 4) for owner, part in zip(OWNERS, work, strict=True)} if covered and threads else None
    return {"online": round(online / watched, 4), "in_use": round(used / covered, 4) if covered else None,
            "load": owners and round(sum(owners.values()), 4), "by_owner": owners}


EMPTY = {"online": None, "in_use": None, "load": None, "by_owner": None}


def _mean(shares):
    """The mean over machines, weighted by their threads. `shares` has (threads, shares or None)."""
    def mean(value):
        known = [(threads, value(share)) for threads, share in shares if share and threads and value(share) is not None]
        return round(sum(t * v for t, v in known) / sum(t for t, _ in known), 4) if known else None

    found = {name: mean(lambda share, name=name: share[name]) for name in ("online", "in_use", "load")}
    owners = {owner: mean(lambda share, owner=owner: share["by_owner"] and share["by_owner"][owner]) for owner in OWNERS}
    return {**found, "by_owner": None if found["load"] is None else owners} if found["online"] is not None else None


class Use:
    def __init__(self):
        # {(machine, day, with hours): sums}. A day that is over for longer than a sample can be late never changes.
        self.past = {}

    def _day(self, reader, spans, machine, begin, until, now, hourly):
        """(sums of a day or a part of it, [(time, sums)] of its hours)"""
        key = (machine, begin, until, hourly)
        if key in self.past:
            return self.past[key]
        spans = [span for span in spans if span[0] < until and span[1] > begin]
        # Without hours, the day is one piece, which is much faster for a year.
        size = HOUR if hourly else 10**10
        measured, covered, pieces = reader.measured(machine, begin, until, size), None, []
        for at in range(begin // size * size, until, size):
            first, last, sums = max(at, begin), min(at + size, until), measured.get(at, NOTHING)
            if any(online and since <= first and last <= to for since, to, online in spans):
                presence = last - first, last - first
            else:
                if covered is None and sums[0]:
                    covered = reader.covered(machine, begin, until)
                presence = _presence(spans, covered, first, last)
            pieces.append((at, (*presence, *sums)))
        found = _add([sums for _, sums in pieces]), pieces
        if until < now - SAMPLES_KEPT - HOUR:
            if len(self.past) > 20_000:
                self.past.clear()
            self.past[key] = found
        return found

    def of(self, reader, machines, start, end, now, parts=True, hourly=False):
        """The answer of `/use` without `from` and `to`. `parts` is false for only the whole range."""
        start, end = int(start) // STEP * STEP, int(min(end, now))
        every_day, answers, threads = list(days(start, end)), [], []
        for machine in machines:
            spans, sums, hours = reader.seen(machine["name"], start, end), [], []
            for begin, until in every_day:
                day, its_hours = self._day(reader, spans, machine["name"], max(begin, start), min(until, end), now, hourly)
                sums.append(day)
                hours += its_hours
            threads.append(machine["threads"])
            answer = {"name": machine["name"], **(_shares(_add(sums), machine["threads"]) or EMPTY), "tracked_since": reader.tracked_since(machine["name"])}
            if parts:
                answer["days"] = [_at(begin, _shares(day, machine["threads"])) for (begin, _), day in zip(every_day, sums, strict=True)]
                answer["hours"] = [_at(at, _shares(hour, machine["threads"])) for at, hour in hours] if hourly else None
            answers.append(answer)
        if not parts:
            return {"machines": answers}
        counted = [(t, a) for t, a, m in zip(threads, answers, machines, strict=True) if m["takes_jobs"] or m["yields"]]

        def team(part, times):
            """For each day or hour, the mean over the machines."""
            return [_at(at, _mean([(t, a[part][n]) for t, a in counted])) for n, at in enumerate(times)]

        known = [a["tracked_since"] for _, a in counted if a["tracked_since"] is not None]
        return {"team": {**(_mean(counted) or EMPTY), "tracked_since": min(known, default=None), "days": team("days", [begin for begin, _ in every_day]),
                         "hours": team("hours", range(start // HOUR * HOUR, end, HOUR)) if hourly else None}, "machines": answers}


def _at(at, shares):
    return shares and {"at": at, **shares}
