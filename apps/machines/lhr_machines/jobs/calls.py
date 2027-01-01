"""The requests of people to the queue, one method for each `op` of CONTRACT.md, "Socket calls".

Each gets (args, person, why, peer) and gives the result, or raises Refused.
"""

import json
import os
import re

from lhr_machines import contract
from lhr_machines.contract import ENDED, PAUSED, QUEUED, RUNNING, STOPPED
from lhr_machines.jobs import estimate, logs, marks
from lhr_machines.jobs.filing import Refused, check, declared_end, plain, refs, short
from lhr_machines.jobs.job import FRESH, Job
from lhr_machines.jobs.systemd import SystemdError

CAPS = {"max_threads": None, "max_memory": None, "allow_exclusive": True, "low_priority": False, "ask": None}
DAY = 86400


class Calls:
    """A part of Queue, which has all the state."""

    # Read

    def _do_get(self, args, person, why, peer):
        return self.job(args.get("id"))

    def _do_list(self, args, person, why, peer):
        states, limit = args.get("states") or contract.STATES, args.get("limit") or 50
        here = [job.record for _, job in sorted(self._jobs.items(), reverse=True)]
        known = {record["id"] for record in here}
        old = self._store.recent([state for state in states if state in ENDED], limit)
        return ([r for r in here if r["state"] in states] + [r for r in old if r["id"] not in known])[:limit]

    def _do_log(self, args, person, why, peer):
        record = self.job(args.get("id"))
        number = int(record["id"].rpartition("-")[2])
        job = self._jobs.get(number)
        own = job.own if job else self._store.get(number)[1]
        text, offset = logs.text(self._log(job) if job else own["log"], own["uid"], args.get("offset") or 0)
        return {"text": text, "next": offset, "ended": record["state"] in ENDED}

    def _do_status(self, args, person, why, peer):
        """The same form as /api/v1/now, with this machine as it is now."""
        now, kept = self._clock(), self._folder / "about.json"
        about = json.loads(kept.read_text(encoding="utf-8")) if kept.exists() else {}
        known = next((m for m in self._status["machines"] if m["name"] == self.name), {"measured": None, "spark": None})
        here = {**known, **about, "name": self.name, "online": True, "last_seen_at": now, "collector": "ok",
                "caps": {**CAPS, **self._caps}, "mark": self.mark(), "sample": self.sample, "free": self._free()}
        jobs = [job.record for _, job in sorted(self._jobs.items(), reverse=True)
                if not job["ended_at"] or now - job["ended_at"] < DAY]
        return {"machine": self.name, "at": now,
                "machines": [here, *(m for m in self._status["machines"] if m["name"] != self.name)],
                "jobs": [*jobs, *(job for job in self._status["jobs"] if job["machine"] != self.name)]}

    def _free(self):
        """When all filed work is over, as far as its ends say it."""
        mark = self.mark()
        if mark["state"] != "open" and not mark["job"]:
            until = mark["until_at"]
            return {"low": until, "high": until, "text": "" if until else "no end given"}
        jobs = [job for job in self._jobs.values() if job["state"] in contract.ACTIVE and not job.spare]
        if not jobs:
            return {"low": None, "high": None, "text": "now"}
        ends = [job["end"] for job in jobs]
        if any(end["low"] is None for end in ends):
            return {"low": None, "high": None, "text": "unknown"}
        line = sum(job["state"] == QUEUED for job in jobs)
        return {"low": max(end["low"] for end in ends), "high": max(end["high"] for end in ends),
                "text": f"after {line} in line" if line else ""}

    # File a job

    def _do_submit(self, args, person, why, peer):
        command, folder = args.get("command"), args.get("cwd") or ""
        if not command or not all(isinstance(word, str) and "\0" not in word for word in command):
            raise Refused("The command is missing.", "It comes after --.")
        if not os.path.isabs(folder):
            raise Refused(f"{folder!r} is not the full path of a folder.")
        if args.get("now") and not why:
            raise Refused("--now skips the line. Say why: the people who wait read it.", "Add --why TEXT.")
        after = [self.job(name)["id"] for name in args.get("after") or []]
        job = self._new(args, person, why, peer, command, folder)
        job.record["after"] = after
        if args.get("now"):
            self._skip(job, job["person"], why)
        name, home, shell = self._systemd.user(peer.uid)
        start = {"command": command, "cwd": folder, "env": args.get("env") or {}, "umask": self._systemd.umask(peer.pid),
                 "set": {"HOME": home, "USER": name, "LOGNAME": name, "SHELL": shell, **self._variables(job)}, "try": 1}
        self._systemd.file(job.number, peer.uid, peer.gid, start)
        if self._yields:
            self._keep_start(job, start)
        self._jobs[job.number] = job
        self._save(job)
        self._schedule()
        return job.record

    def _do_adopt(self, args, person, why, peer):
        """File work that runs already.

        The processes of a login move into the job, and do not notice it. A container and a service
        stay where they are, because Docker and systemd look for them there. The job then follows
        their control group, so load, stop and pause work in the same way.
        """
        container, process = None, self._systemd.process(args["pid"]) if args.get("pid") else None
        name = args.get("container")
        if process and (found := re.search(r"/docker-([0-9a-f]{64})\.scope", process["cgroup"])):
            name = found[1]
        if name:
            container = self._systemd.container(name)
            if not container or not container["process"]:
                raise Refused(f"There is no running container {name}.", "`docker ps` shows them.")
            process = container["process"]
        if not process:
            raise Refused(f"There is no process {args.get('pid')}.")
        if not container and peer.uid not in (0, process["uid"]):
            raise Refused(f"Process {args['pid']} belongs to another Linux user.", "Use sudo lhr adopt.")
        cgroup = process["cgroup"]
        unit = cgroup.rpartition("/")[2]
        for other in self._jobs.values():
            if other.on and f"/{other.own['unit']}" in cgroup:
                raise Refused(f"This is a part of {other['id']} already.")
        moves = "/user.slice/" in cgroup
        system = {"init.scope", *(f"{service}.service" for service in self._config.get("services", []))}
        if "/ci.slice/" in cgroup or unit in system:
            raise Refused(f"This runs in {unit}, which is a part of the machine and not a job.")
        job = self._new(args, person, why, peer, (container or process)["command"], process["folder"])
        job.record.update(started_at=int(process["started_at"]), notes=["adopted"])
        if container:
            job.record.update(image=container["image"], folder=None)
        if not moves:
            job.own.update(unit=unit, cgroup=cgroup, process=cgroup, container=container and container["id"])
        self._take(job, self._systemd.tree(args["pid"]) if moves else [])
        return job.record

    def _do_shell(self, args, person, why, peer):
        """Put the caller itself into a new job. What it starts from now on belongs to the job."""
        job = self._new(args, person, why, peer, None, args.get("cwd") or "")
        others = [other["id"] for other in self._jobs.values() if other.on and not other.spare]
        if reason := marks.why_not(self.mark(), job["person"]):
            raise Refused(f"A shell cannot wait in line, and {reason}.")
        if job.exclusive and others:
            raise Refused(f"A shell cannot wait in line, and {' and '.join(others)} runs.")
        job.record["started_at"] = int(self._clock())
        self._take(job, [peer.pid])
        self._systemd.folder(job.number, peer.uid, peer.gid)
        return {**job.record, "cgroup": job.own["cgroup"], "bin": str(self._systemd.run / "bin"),
                "env": {**self._variables(job), "LHR_RUN": str(self._systemd.run / "start" / str(job.number))}}

    def _take(self, job, pids):
        """A job from processes that run already. They move into it, if there are `pids`."""
        if pids:
            try:
                title = f"{job['id']} {job['title']}"
                job.own["process"] = self._systemd.hold(job.number, job.own["low"], pids, title)
            except SystemdError as error:
                raise Refused(f"systemd did not move it into a job: {error}") from None
        job.record["state"] = RUNNING
        self._jobs[job.number] = job
        self._save(job)
        self._has_machine(job)

    def _variables(self, job):
        return {"LHR_JOB_ID": job["id"], "LHR_OUT": os.path.dirname(job.own["log"]), "LHR_SLICE": job.own["unit"]}

    def _new(self, args, person, why, peer, command, folder):
        """Check what the jobs of all three ways have in common, and make the record."""
        title, login = plain(args.get("title") or "")[:200], self._login_of(peer.pid)
        person = plain(person or (login or {}).get("person") or "")
        needs = {name: (args.get("needs") or {}).get(name) for name in ("threads", "memory", "gpu", "exclusive", "spare")}
        check(args, title, person, needs, self._config, self._threads)
        now = self._clock()
        end = declared_end(args.get("end"), why, now)
        home = self._systemd.user(peer.uid)[1]
        self._last += 1
        while os.path.exists(f"{home}/lhr-jobs/{self._last}"):  # from a database that is gone
            self._last += 1
        self._store.keep_number(self._last)
        number, kind = self._last, plain(contract.kind_of(command)) if command else None
        past = self._store.same_kind(kind) if kind else []
        like = past[0] if past else {"needs": {"threads": None}, "used": {"memory_peak": None}}
        record = contract.new_job(
            id=f"{self.name}-{number}", machine=self.name, rev=0, boot_id=self._systemd.boot_id, title=title,
            person=person, login=login, agent=plain(args.get("agent") or "") or None,
            tool=plain(args.get("tool") or "") or None, refs=refs(title, args.get("refs")),
            personal=bool(args.get("personal")), folder=plain(short(folder, home)) or None, kind=kind,
            command=plain(contract.hide_secrets(command))[:contract.LOG_TAIL] if command else None, end=end,
            needs={"threads": needs["threads"] or like["needs"]["threads"] or max(1, self._threads // 4),
                   "memory": needs["memory"] or like["used"]["memory_peak"] or self._memory // 4,
                   "gpu": bool(needs["gpu"]), "exclusive": bool(needs["exclusive"]), "spare": bool(needs["spare"])},
            filed_at=int(now), out=f"~/lhr-jobs/{number}")
        low = bool(needs["spare"] or self._caps.get("low_priority"))
        return Job(number, record, {
            "uid": peer.uid, "gid": peer.gid, "low": low, "unit": self._systemd.slice(number, low),
            "cgroup": self._systemd.cgroup(number, low), "log": f"{home}/lhr-jobs/{number}/log.txt",
            "process": None, "container": None,  # only for work that we did not start
            "offset": 0, "history": estimate.earlier(past), "stop_at_end": bool(args.get("stop_at_end")), "busy_at": now,
            "tries": 1, "stays_away": "lhr did not start it",  # only for a machine that gives way to people
            **FRESH, "other": [0, 0, 0]})

    # Change a job. Rule 7: a name and a reason

    def _find(self, args):
        """A job that did not end."""
        record = self.job(args.get("id"))
        if record["state"] in ENDED:
            raise Refused(f"{record['id']} has ended already. It is {record['state']}.")
        return self._jobs[int(record["id"].rpartition("-")[2])]

    def _with_reason(self, args, person, why, verb):
        job = self._find(args)
        if not person:
            raise Refused(f"Who wants to {verb} {job['id']}? The team sees the name.", "Add --for NAME.")
        if not why:
            raise Refused(f"Say why you {verb} {job['id']}. {job['person']} and the team read it.", "Add --why TEXT.")
        return job

    def _skip(self, job, person, why):
        self._act(job, "skip", person, why)
        job.record["notes"] = list(dict.fromkeys([*job["notes"], "skipped_line"]))

    def _do_stop(self, args, person, why, peer):
        job = self._with_reason(args, person, why, "stop")
        self._act(job, "stop", person, why)
        if job["state"] == QUEUED:
            self._end(job, STOPPED, f"stopped by {person}: {why}")
        else:
            self._stop(job, f"stopped by {person}: {why}")
        return job.record

    def _do_pause(self, args, person, why, peer):
        job = self._with_reason(args, person, why, "pause")
        if job["state"] == QUEUED:
            raise Refused(f"{job['id']} did not start yet.", f"To take it out of the line: lhr stop {job['id']} --why TEXT")
        if job.ending:
            raise Refused(f"{job['id']} ends now.")
        self._act(job, "pause", person, why)
        self._pause(job, "person", f"paused by {person}: {why}")
        self._schedule()
        return job.record

    def _do_resume(self, args, person, why, peer):
        job = self._with_reason(args, person, why, "resume")
        if job["state"] != PAUSED:
            raise Refused(f"{job['id']} is not paused. It is {job['state']}.")
        if hold := self._must_hold(job):
            raise Refused(f"{job['id']} must wait: {hold[2]}.", "It goes on by itself after that.")
        self._act(job, "resume", person, why)
        self._resume(job)
        return job.record

    def _do_start_now(self, args, person, why, peer):
        job = self._with_reason(args, person, why, "start")
        if job["state"] != QUEUED:
            raise Refused(f"{job['id']} is not in the line. It is {job['state']}.")
        self._skip(job, person, why)
        self._save(job)
        self._schedule()
        return job.record

    def _do_set_end(self, args, person, why, peer):
        job = self._find(args)
        if not person:
            raise Refused(f"Who changes the end of {job['id']}?", "Add --for NAME.")
        if not why and person != job["person"]:
            raise Refused(f"{job['id']} belongs to {job['person']}. Say why you change its end.", "Add --why TEXT.")
        if not args.get("end"):
            raise Refused("The new end is missing.", 'Add --ends "Jan 4 18:00".')
        job.record["end"] = declared_end(args["end"], why, self._clock())
        job.own["stop_at_end"] = bool(args.get("stop_at_end"))
        job.record["notes"] = [note for note in job["notes"] if note != "past_end"]
        self._act(job, "end", person, why or "a new end from its owner")
        self._save(job)
        if job.on:
            self._has_machine(job)
        return job.record

    # Change the machine

    def _do_mark(self, args, person, why, peer):
        machine, state, until = args.get("machine") or self.name, args.get("state"), args.get("until_at")
        known = {self.name, *(m["name"] for m in self._status["machines"])}
        if machine not in known:
            raise Refused(f"There is no machine {machine}.", f"These are known here: {', '.join(sorted(known))}.")
        if state not in contract.MARKS:
            raise Refused(f"A machine cannot be {state!r}.", f"Use one of {', '.join(contract.MARKS)}.")
        if not person:
            raise Refused(f"Who changes {machine}? The team sees the name.", "Add --for NAME.")
        if not why:
            raise Refused(f"Say why {machine} is {state}. The team reads it.", "Add --why TEXT.")
        if until and until <= self._clock():
            raise Refused("This end is over already.")
        # The newest mark wins. A person here must win also against a mark with a wrong clock.
        from_at = max(self._clock(), (self._mark["from_at"] or 0) + 0.001) if machine == self.name else self._clock()
        mark = marks.new(machine, state, person=person, reason=why, from_at=from_at, until_at=until,
                         until_kind=args.get("until_kind"))
        self._marks_to_send.append(mark)
        if machine == self.name:
            self._set_mark(mark)
            self._hold_jobs()
            self._schedule()
        return mark
