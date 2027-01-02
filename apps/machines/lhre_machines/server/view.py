"""The answers of the API, made from the store, the config and what Tailscale and GitHub say."""

import itertools

from ..contract import ACTIVE, ENDED, OWNERS, Invalid
from . import attention, marks
from .ingest import BOT
from .store import HANDS, Reader, busy_from, dump
from .use import Use

MINUTE, DAY = 60, 86400
NO_CAPS = {"max_threads": None, "max_memory": None, "allow_exclusive": True, "low_priority": False, "ask": None}
# After this time without data, the collector is not broken but gone, for example from the Orin on the car.
GONE = 7 * DAY
SPARK_STEP, SPARK_POINTS = 300, 144
STEPS = (20, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200, 10800, 21600, 43200, 86400)
SOURCES = {600: 365 * DAY, 60: 30 * DAY, 10: 2 * DAY}
JOBS_IN_LOAD = 20
# A rule needs the minutes of the last ten, and a computer that people sit at those of the last thirty.
IN_USE = HANDS
WEEK, WEEK_EVERY = 7 * DAY, 600
TIMELINE = 31 * DAY


NO_WEEK = {"online": None, "in_use": None, "load": None, "tracked_since": None}


class NotFound(Exception):
    pass


def _interval(sample):
    """Seconds between two samples. After a sleep of the machine, one sample says hours."""
    return min(sample["interval"], MINUTE)


def measured(sample, filed):
    """How busy the machine is, in one word. `filed` is true while a filed job runs."""
    cpu, memory = sample["cpu"], sample["memory"]
    # The Orin does not measure how long tasks wait. There, the load average is the next best sign.
    waits = (cpu["pressure"] >= 20 if cpu["pressure"] is not None else (cpu["load1"] or 0) > cpu["threads"])
    if waits or memory["used"] > 0.9 * memory["total"]:
        return "full"
    return "busy" if filed or cpu["busy"] >= busy_from(cpu["threads"]) else "idle"


def _free(text, low=None, high=None):
    return {"low": low, "high": high, "text": text}


def in_use(machine, now):
    """True if somebody uses a computer that people sit at. CONTRACT.md says what counts as use."""
    sample = machine["sample"]
    idle_for = sample.get("idle_for") if sample else None
    return (idle_for is not None and idle_for < IN_USE) or any(
        owners["unfiled"] > attention.UNFILED for at, owners, _ in machine["minutes"] if at >= now - IN_USE)


def free(machine, jobs, blocked, now):
    """When the machine is likely free: a time range, and words that say why or what comes next.

    `blocked` says why nobody knows, for example work that nobody filed.
    """
    mark = machine["mark"]
    if not machine["takes_jobs"]:
        return _free("takes no jobs")
    if mark["state"] != "open" and not mark["job"]:
        if mark["until_at"] is not None:
            return _free(f"{mark['state']} until then", mark["until_at"], mark["until_at"])
        if mark["state"] == "paused":
            return _free("unknown, the queue is paused")
        return _free(f"when {mark['person']} is off" if mark["state"] == "reserved" and mark["person"] else "no end given")
    if machine["online"] is False:
        return _free("unknown, offline")
    if machine["collector"] != "ok":
        return _free("unknown, no data")
    if blocked:
        return _free(f"unknown, {blocked}")
    # A spare job never makes another job wait.
    running = [j for j in jobs if j["state"] in ACTIVE and j["state"] != "queued" and not j["needs"]["spare"]]
    waiting = sorted((j for j in jobs if j["state"] == "queued" and not j["needs"]["spare"]), key=lambda j: j["filed_at"])
    for job in running:
        if job["end"]["kind"] in ("indefinite", "unknown") or job["end"]["high"] is None:
            return _free(f"unknown, {job['id']} gives no end")
        if job["end"]["high"] < now:
            return _free(f"unknown, {job['id']} is past its end")
    if mark["job"] and mark["job"] not in [job["id"] for job in running]:
        return _free(f"unknown, {mark['job']} has it alone")  # Its record did not come yet.
    if running:
        low, high = (max(max(j["end"][k] or j["end"]["high"] for j in running), now) for k in ("low", "high"))
        return _free(f"then {waiting[0]['id']}" if waiting else "no job waits", low, high)
    return _free(f"{waiting[0]['id']} is next") if waiting else _free("now", now, now)


class View:
    def __init__(self, store, config, tailnet, ci, clock):
        self.store, self.tailnet, self.ci, self.clock = store, tailnet, ci, clock
        # The charts and the lists read over a connection of their own, so that they never hold up `now`.
        self.charts = Reader(store.path)
        self.uses, self.week, self.week_at = Use(), {}, None
        self.people = {email.lower(): name for email, name in config.get("people", {}).items()}
        self.config = {machine["name"]: machine for machine in config.get("machine", [])}
        # Only the config says this. What a machine says about itself gives nobody any rights.
        self.yields = {name for name, machine in self.config.items() if machine.get("yields")}
        # After a pause of the server, give the machines time to send before one counts as silent.
        self.started_at = clock()

    def close(self):
        self.charts.close()

    def _here(self, sent):
        """The names of all machines: those of the config, and those that sent something. Without those that left."""
        members = self.store.members()
        return [name for name in dict.fromkeys([*self.config, *sorted(sent)]) if members.get(name, True)]

    def known(self):
        """{name: if people sit at it} of each machine that a mark may name."""
        members = self.store.members()
        return {name: name in self.yields for name in (*self.config, *members) if members.get(name, True) and name != BOT}

    def _collector(self, sample, now):
        """`ok`, `silent` or `none`, from the last sample."""
        if not sample or now - sample["at"] >= GONE:
            return "none"
        quiet = now - max(sample["at"], self.started_at)
        return "silent" if quiet > max(attention.SILENT, 3 * _interval(sample)) else "ok"

    def look(self):
        """Keep who is online now. Call it after Tailscale answered."""
        now, sent, states = self.clock(), self.store.machines(), {}
        for name in self._here(sent):
            online, _ = self.tailnet.state(self.config.get(name, {}).get("tailscale", name))
            if online is None:  # Tailscale does not know this name, so its samples are all that we have.
                online = {"ok": True, "silent": False, "none": None}[self._collector((sent.get(name) or {}).get("sample"), now)]
            if online is not None:
                states[name] = online
        self.store.look(states, now)

    def _machine(self, name, sent, now):
        """A machine without `free` and `spark`, which need its jobs and its load."""
        config, about, sample = self.config.get(name, {}), sent.get("about") or {}, sent.get("sample")
        facts = {**config, **{k: v for k, v in about.items() if v is not None}}
        collector = self._collector(sample, now)
        if collector == "none":
            sample = None
        online, seen_at = self.tailnet.state(config.get("tailscale", name))
        if sample:
            facts.setdefault("threads", sample["cpu"]["threads"])
            facts.setdefault("memory", sample["memory"]["total"])
            online = True if collector == "ok" else online
            seen_at = max(sample["at"], seen_at or 0)
        return {
            "name": name,
            **{k: facts.get(k) for k in ("role", "os", "cpu", "threads", "memory", "gpu", "version")},
            "online": online, "last_seen_at": seen_at, "collector": collector,
            "takes_jobs": bool(facts.get("takes_jobs")), "yields": name in self.yields,
            "only_by_name": facts.get("only_by_name"),  # Null if its tool is too old to say it.
            "mark": marks.current(self.store.marks(name, 1), name, now, self.store.ended_at),
            "sample": sample, "caps": self._caps(config, about),
        }

    @staticmethod
    def _caps(config, about):
        """On the Beam machine, Windows describes the computer and does not know the limits of the queue."""
        known = [(caps or {}).items() for caps in (config.get("caps"), about.get("caps"))]
        return {**NO_CAPS, **{k: v for items in known for k, v in items if v is not None}}

    def _spark(self, name, now):
        first = (int(now) // SPARK_STEP - SPARK_POINTS + 1) * SPARK_STEP
        rows, _ = self.store.load(name, 60, SPARK_STEP, first, int(now) + 1)
        points = [dict(zip(OWNERS, (round(v, 1) for v in rows[at][1:5]), strict=True)) if at in rows else None
                  for at in range(first, first + SPARK_POINTS * SPARK_STEP, SPARK_STEP)]
        return {"from_at": first, "step": SPARK_STEP, "points": points}

    def now(self):
        now = self.clock()
        sent = self.store.machines()
        recent, left = self.store.recent_jobs(now - DAY)
        machines = [self._machine(name, sent.get(name, {}), now) for name in self._here(sent)]
        shown = self.store.attention()
        known = [{
            **machine, "work": (sent.get(machine["name"]) or {}).get("work"),
            "minutes": self.store.minutes(machine["name"], now - IN_USE - MINUTE, machine["mark"]["job"]),
            "events": self.store.events(machine["name"], 50, ("disk", "boot")),
        } for machine in machines]
        items = attention.items(known, recent, shown, now)
        keys = {item["key"]: item["at"] for item in items}
        if keys != shown:
            self.store.keep_attention(keys)
        if self.week_at is None or not 0 <= now - self.week_at < WEEK_EVERY:
            self.week_at, found = now, self.uses.of(self.store, machines, now - WEEK, now, now, parts=False)
            self.week = {use["name"]: {key: use[key] for key in ("online", "in_use", "load", "tracked_since")} for use in found["machines"]}
        for machine, more in zip(machines, known, strict=True):
            name, sample = machine["name"], machine["sample"]
            own = [job for job, _ in recent if job["machine"] == name]
            runs = any(job["state"] in ("starting", "running") for job in own)
            machine["measured"] = measured(sample, runs) if machine["collector"] == "ok" else None
            blocked = "work is unfiled" if f"unfiled:{name}" in keys else "somebody uses it" if (
                machine["yields"] and in_use(more, now)) else None
            machine["free"] = free(machine, own, blocked, now)
            machine["spark"] = self._spark(name, now) if sample else None
            machine["more"] = left.get(name, 0)
            machine["week"] = self.week.get(name, NO_WEEK)
        return {"schema": 1, "at": now, "machines": machines, "jobs": _in_order([job for job, _ in recent]),
                "attention": items, "ci": self.ci.state()}

    def machine(self, name, overview, at=None):
        """One machine. `overview` is the last answer of `now`. `at` asks what ran at another time."""
        machine = next((m for m in overview["machines"] if m["name"] == name), None)
        if machine is None:
            raise NotFound(f"no machine has the name {name}")
        sent = self.charts.machines().get(name, {})
        return {**machine, "work": sent.get("work") if at is None else self.charts.work(name, at),
                "events": self.charts.events(name, 50), "marks": self.charts.marks(name, 50),
                "folders": sent.get("folders") or [],
                "jobs": [job for job in overview["jobs"] if job["machine"] == name]}

    def load(self, name, start=None, end=None, points=300, job=None):
        now = self.clock()
        end = min(now if end is None else end, now)
        start = end - DAY if start is None else start
        sent = self.charts.machines().get(name)
        if not sent and name not in self.config and job is None:
            raise NotFound(f"no machine has the name {name}")
        if not start < end or not 1 <= points <= 2000:
            raise Invalid("`from` must be before `to` and before now, and `points` from 1 to 2000")
        interval = _interval(sent["sample"]) if sent and sent["sample"] else 10
        source, step = pick_step(start, end, points, interval, now)
        first = int(start) // step * step
        times = range(first, int(-(-end // step)) * step, step)
        rows, jobs = self.charts.load(name, source, step, first, times.stop)
        totals, found = {}, {}
        for number, at, total, most in jobs:
            # The mean over all samples of the step, also over those before the job started.
            found.setdefault(number, {})[at] = (round(total / rows[at][0], 2), round(most, 2))
            totals[number] = totals.get(number, 0) + total
        shown = sorted(found, key=lambda number: (number != job, -totals[number]))[:JOBS_IN_LOAD]

        def of_jobs(part):
            return {number: [None if at not in rows else found[number].get(at, (0, 0))[part] for at in times] for number in shown}

        def column(number, digits):
            return [None if at not in rows or rows[at][number] is None else round(rows[at][number], digits) for at in times]

        owners = {owner: column(number, 2) for number, owner in enumerate(OWNERS, 1)}
        return {
            "machine": name, "from": start, "to": end, "step": step, "t": list(times),
            # From the rounded parts, so that the stack in the chart ends at this line.
            "busy": [None if at not in rows else round(sum(owners[o][i] for o in OWNERS), 2) for i, at in enumerate(times)],
            "by_owner": owners,
            "by_job": of_jobs(0), "by_job_max": of_jobs(1),
            "busy_max": column(5, 2), "memory": column(6, None), "memory_max": column(7, None),
            "gpu": column(8, 0), "temp": column(9, 0),
        }

    def timeline(self, overview, start=None, end=None, points=300):
        """What the time axis of the first page shows, as a JSON text. `overview` is the last answer of `now`."""
        now = self.clock()
        end = min(now if end is None else end, now)
        start = end - DAY if start is None else start
        if not 0 < end - start <= TIMELINE or not 1 <= points <= 400:
            raise Invalid("`from` must be before `to` and before now, the range at most 31 days, and `points` from 1 to 400")
        source, step = pick_step(start, end, points, 10, now)
        times = range(int(start) // step * step, int(-(-end // step)) * step, step)
        machines = []
        for machine in overview["machines"]:
            name, sample = machine["name"], machine["sample"]
            rows = self.charts.owners(name, source, step, times.start, times.stop)
            values = _without_holes([rows.get(at) for at in times], 2 * _interval(sample) // step if sample else 0)
            machines.append({
                "name": name, "threads": machine["threads"],
                "by_owner": {owner: [row and round(row[n], 2) for row in values] for n, owner in enumerate(OWNERS)},
                "marks": marks.between(self.charts.marks_between(name, start, end), start, now, self.charts.ended_at),
            })
        jobs, more = self.charts.jobs_between(start, end, now)
        answer = dump({"from": start, "to": end, "step": step, "t": list(times), "machines": machines, "more": more})
        # The jobs are JSON already. To read and write hundreds of them again would take most of the time.
        return f'{answer[:-1]},"jobs":[{",".join(jobs)}]}}'

    def use(self, overview, start=None, end=None):
        """How much of the time the machines are online and in use. `overview` is the last answer of `now`."""
        now = self.clock()
        end = min(now if end is None else end, now)
        start = end - WEEK if start is None else start
        if not 0 < end - start <= 366 * DAY:
            raise Invalid("`from` must be before `to` and before now, and the range at most 366 days")
        answer = self.uses.of(self.charts, overview["machines"], start, end, now, hourly=end - start <= WEEK)
        for use, machine in zip(answer["machines"], overview["machines"], strict=True):
            use["up_since"] = None if machine["online"] is False else self.charts.up_since(use["name"])
        return {"from": start, "to": end, **answer}

    def jobs(self, state=None, person=None, machine=None, q=None, start=None, end=None, before=None, limit=50):
        states = state.split(",") if state else []
        unknown = set(states) - set(ACTIVE + ENDED)
        if unknown or not 1 <= limit <= 500:
            raise Invalid("`state` takes job states with commas between them, and `limit` is from 1 to 500")
        if before is not None:
            filed_at, _, number = before.partition("~")
            try:
                before = (float(filed_at), number)
            except ValueError as error:
                raise Invalid("`before` takes the value from the last answer") from error
        jobs, more = self.charts.jobs(states, person, machine, (q or "").split(), start, end, before, limit)
        return {"jobs": jobs, "before": f"{jobs[-1]['filed_at']}~{jobs[-1]['id']}" if more else None}

    def job(self, number):
        job = self.charts.job(number)
        if job is None:
            raise NotFound(f"no job has the number {number}")
        now, load = self.clock(), None
        if job["started_at"] is not None and job["started_at"] < min(job["ended_at"] or now, now):
            load = self.load(job["machine"], job["started_at"], job["ended_at"], 300, job["id"])
        return {**job, "load": load}

    def _known(self, email):
        """The names that we know for an email, the one from the config first. Slack can have another one."""
        email = (email or "").lower()
        return [name for name in dict.fromkeys((self.people.get(email), self.store.name_of(email))) if name]

    def _names(self, email):
        """Each name that a claim of this person can carry. The first one is the one for a new claim."""
        return self._known(email) or [name for name in [(email or "").partition("@")[0]] if name]

    def me(self, email):
        return {"email": email, "person": next(iter(self._known(email)), None), "names": self._names(email)}

    def claim(self, name, email):
        """The person claims a computer. The answer is the new mark."""
        return self._mark(name, email, marks.claim)

    def release(self, name, email):
        """The person gives the computer back. The answer is the mark that ended."""
        return self._mark(name, email, marks.release)

    def _mark(self, name, email, change):
        if name not in self.yields:
            raise NotFound(f"no computer with the name {name} can be claimed")
        if not email:
            raise Invalid("only a person can claim a computer")
        names = self._names(email)
        return self.store.change_mark(name, lambda newest: change(newest, name, names, self.clock(), self.store.ended_at))


def _without_holes(values, reach):
    """Give a step without a sample the value of the next one, if that is at most `reach` steps away.

    The Orin sends each 60 s. In shorter steps, each of its samples also says what was before it.
    """
    found, following, distance = [], None, 0
    for value in reversed(values):
        following, distance = (value, 0) if value is not None else (following, distance + 1)
        found.append(following if distance <= reach else None)
    return found[::-1]


def _in_order(jobs):
    """What runs, then the line in its order, then what ended, newest first."""
    queued = sorted((j for j in jobs if j["state"] == "queued"), key=lambda j: j["filed_at"])
    runs = sorted((j for j in jobs if j["state"] in ACTIVE and j["state"] != "queued"), key=lambda j: -(j["started_at"] or 0))
    return [*runs, *queued, *sorted((j for j in jobs if j["state"] in ENDED), key=lambda j: -j["ended_at"])]


def pick_step(start, end, points, interval, now):
    """(length of the rows to read, step of the answer) in seconds, for at most `points` steps.

    A step has at least two samples. With one, a sample that comes a second late looks like a gap.
    """
    for step in itertools.chain(STEPS, (DAY * 2**n for n in itertools.count(1))):
        source = next(s for s in SOURCES if step >= s)
        count = -(-end // step) - start // step
        if count <= points and step >= 2 * interval and (start >= now - SOURCES[source] or source == 600):
            return source, step
