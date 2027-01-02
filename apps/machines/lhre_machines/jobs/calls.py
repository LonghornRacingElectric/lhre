"""The requests of people to the queue, one method for each `op` of CONTRACT.md, "Socket calls".

Each gets (args, person, why, peer) and gives the result, or raises Refused. `door.py` has checked the
form of all but `peer`, which comes from the kernel. Here is what a request means.
"""

import json
import os
import re

from lhre_machines import contract
from lhre_machines.contract import ENDED, PAUSED, QUEUED, RUNNING, STARTING, STOPPED
from lhre_machines.jobs import estimate, filing, logs, marks
from lhre_machines.jobs.door import NAME, Refused, plain
from lhre_machines.jobs.job import FRESH, NOT_OURS, Job
from lhre_machines.jobs.store import brief, load
from lhre_machines.jobs.systemd import SystemdError

CAPS = {"max_threads": None, "max_memory": None, "allow_exclusive": True, "low_priority": False, "ask": None}
DAY = 86400
# For each Linux user. Many people can share one.
JOBS = 1000  # that wait or run
WAIT_WITH = 32 * 10**6  # bytes for the start of those that wait
LARGEST_START = 2 * 10**6  # bytes. Linux starts no command with more words and variables than this
ACTIONS = 200  # of one job. A record must stay small enough for the server
NUMBERS = 1000  # that we look at for a free one
MOVE_TAKES = 5  # seconds that systemd gets to move processes into a job


class Calls:
    """A part of Queue, which has all the state."""

    # Read

    def _do_get(self, args, person, why, peer):
        return self.job(args["id"])

    def _do_list(self, args, person, why, peer):
        states, limit = args["states"] or contract.STATES, args["limit"] or 50
        here = [job.record for _, job in sorted(self._jobs.items(), reverse=True)]
        known = {record["id"] for record in here}
        found = [brief(record) for record in here if record["state"] in states]
        old = self._store.recent([state for state in states if state in ENDED], limit)
        return [*found, *(record for record in old if record["id"] not in known)][:limit]

    def _do_log(self, args, person, why, peer):
        record = self.job(args["id"])
        number = int(record["id"].rpartition("-")[2])
        job = self._jobs.get(number)
        own = job.own if job else self._store.get(number)[1]
        text, offset = logs.text(self._log(job) if job else own["log"], own["uid"], args["offset"] or 0)
        return {"text": text, "next": offset, "ended": record["state"] in ENDED}

    def _do_status(self, args, person, why, peer):
        """The same form as /api/v1/now, with this machine as it is now."""
        now, about = self._clock(), load(self._folder / "about.json") or {}
        known = next((m for m in self._status["machines"] if m["name"] == self.name), {"measured": None, "spark": None})
        here = {**known, **about, "name": self.name, "online": True, "last_seen_at": now, "collector": "ok",
                "caps": {**CAPS, **self._caps}, "takes_jobs": bool(self._config.get("takes_jobs")), "mark": self.mark(), "sample": self.sample, "free": self._free()}
        jobs = [brief(job.record) for _, job in sorted(self._jobs.items(), reverse=True)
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
        command, folder, env = args["command"], args["cwd"], args["env"] or {}
        if not command:
            raise Refused("The command is missing.", "It comes after --.")
        if not folder:
            raise Refused("args.cwd is missing.")
        if args["now"] and not why:
            raise Refused("--now skips the line. Say why: the people who wait read it.", "Add --why TEXT.")
        after = [self.job(name)["id"] for name in args["after"] or []]
        size = len(json.dumps([command, env]))
        waits = sum(job.own["size"] for job in self._jobs.values() if job["state"] == QUEUED and job.own["uid"] == peer.uid)
        if size > LARGEST_START:
            raise Refused(f"The command and the variables have {size / 1e6:.1f} MB. Linux starts nothing above 2 MB.",
                          "Put the data into a file.")
        if waits + size > WAIT_WITH:
            raise Refused(f"Your jobs in the line hold {waits / 1e6:.0f} MB for their start already.", "Let some of them end first.")
        job = self._new(args, person, why, peer, command, folder)
        job.own["size"] = size
        job.record["after"] = after
        if args["now"]:
            self._skip(job, job["person"], why)
        name, home, shell = self._systemd.user(peer.uid)
        start = {"command": command, "cwd": folder, "env": env, "umask": self._systemd.umask(peer.pid),
                 "set": {"HOME": home, "USER": name, "LOGNAME": name, "SHELL": shell, **self._variables(job)}, "try": 1}
        self._systemd.file(job.number, peer.uid, peer.gid, start)
        self._keep_start(job, start)
        self._jobs[job.number] = job
        self._save(job)
        self._line_is_old = True
        self._schedule()
        return job.record

    def _do_adopt(self, args, person, why, peer):
        """File work that runs already.

        The processes of a login move into the job, and do not notice it. A container and a service
        stay where they are, because Docker and systemd look for them there. The job then follows
        their control group, so load and stop work in the same way. `pause` too, but not for a service.
        """
        pid, name = args["pid"], args["container"]
        if not pid and not name:
            raise Refused("args.pid or args.container is missing.")
        process = self._systemd.process(pid) if pid else None
        if pid and process is None:
            raise Refused(f"There is no process {pid} that runs.")
        if process and (found := re.search(r"/docker-([0-9a-f]{64})\.scope$", process["cgroup"])):
            name = found[1]
        if name:
            return self._adopt_container(name, args, person, why, peer)
        if peer.uid or self._systemd.in_a_login(process["cgroup"], 0):
            self._refuse_what_is_not_theirs({pid: process}, peer)  # before a look at all processes of the machine
            try:
                tree = self._systemd.tree(pid)
            except SystemdError as error:
                raise Refused(f"This does not fit in one job: {error}.") from None
            self._refuse_what_is_not_theirs({pid: process, **tree}, peer)
            job = self._new(args, person, why, peer, process["command"], process["folder"])
            return self._adopted(job, process, list(tree), peer)
        unit = process["cgroup"].rpartition("/")[2]
        system = {"init.scope", *(f"{service}.service" for service in self._config.get("services", []))}
        if "/ci.slice/" in process["cgroup"] or unit in system or not unit.endswith((".service", ".scope")):
            raise Refused(f"This runs in {unit}, which is a part of the machine and not a job.")
        if unit.endswith(".service") and (args["needs"] or {}).get("spare"):
            raise Refused("A service cannot be spare, because lhre never freezes one.", "Leave out --spare.")
        job = self._new(args, person, why, peer, process["command"], process["folder"])
        return self._follow(job, process, None, peer)

    def _adopt_container(self, name, args, person, why, peer):
        # Who may use Docker can do all with a container already, so this gives nobody more rights.
        if not self._systemd.may_use_docker(peer.uid):
            raise Refused("Only a member of the group `docker` can file a container.", "Use sudo lhre adopt.")
        container = self._systemd.container(name)
        process = container and container["process"]
        if not process or not process["cgroup"].endswith(f"/docker-{container['id']}.scope"):
            raise Refused(f"There is no running container {name}.", "`docker ps` shows them.")
        job = self._new(args, person, why, peer, container["command"], "")
        job.record["image"] = plain(container["image"], 200)
        return self._follow(job, process, container["id"], peer)

    def _follow(self, job, process, container, peer):
        """File a control group as it is, in its place."""
        cgroup = process["cgroup"]
        for other in self._jobs.values():
            if other.on and f"/{other.own['unit']}" in cgroup:
                raise Refused(f"This is a part of {other['id']} already.")
        job.own.update(unit=cgroup.rpartition("/")[2], cgroup=cgroup, process=cgroup, container=container,
                       instance=self._systemd.instance(cgroup))
        if not job.followed:
            raise Refused("It has ended.")
        return self._adopted(job, process, [], peer)

    def _adopted(self, job, process, pids, peer):
        job.record.update(started_at=int(process["started_at"]), notes=["adopted"])
        job.own["began"] = self._ticks() - max(0, self._clock() - process["started_at"])
        self._take(job, pids, peer)
        return job.record

    def _do_shell(self, args, person, why, peer):
        """Put the caller itself into a new job. What it starts from now on belongs to the job."""
        process = self._systemd.process(peer.pid)
        self._refuse_what_is_not_theirs({peer.pid: process}, peer)
        job = self._new(args, person, why, peer, None, args["cwd"] or "")
        others = [other["id"] for other in self._jobs.values() if other.on and not other.spare]
        if reason := marks.why_not(self.mark(), job["person"]):
            raise Refused(f"A shell cannot wait in line, and {reason}.")
        if job.exclusive and others:
            raise Refused(f"A shell cannot wait in line, and {' and '.join(others)} runs.")
        job.record["started_at"], job.own["began"] = int(self._clock()), self._ticks()
        job.own["shell"] = [peer.pid, process["start"]]
        self._take(job, [peer.pid], peer)
        self._systemd.folder(job.number, peer.uid, peer.gid)
        return {**job.record, "cgroup": job.own["cgroup"], "bin": self._systemd.bin,
                "env": {**self._variables(job), "LHRE_RUN": str(self._systemd.run / "start" / str(job.number))}}

    def _refuse_what_is_not_theirs(self, processes, peer):
        """A person may put only their own processes into a job, because anybody may stop a job.

        `processes` has pid -> what `Systemd.process` says. Root may take all, out of any login.
        """
        running = [job for job in self._jobs.values() if job.on]
        for pid, process in processes.items():
            if process is None:
                raise Refused(f"There is no process {pid} that runs.")
            if peer.uid not in (0, process["uid"]):
                raise Refused(f"Process {pid} belongs to another Linux user.", "Use sudo lhre adopt.")
            for job in running:
                if f"/{job.own['unit']}" in process["cgroup"]:
                    raise Refused(f"Process {pid} is a part of {job['id']} already.")
            if not self._systemd.in_a_login(process["cgroup"], peer.uid):
                raise Refused(f"Process {pid} does not run in a login of yours, but in {process['cgroup'].rpartition('/')[2]}.",
                              "Only root can file that.")

    def _take(self, job, pids, peer):
        """A job from processes that run already. They move into it, if there are `pids`.

        systemd does that a moment after its answer, so the next ticks look if all of them are there.
        """
        if self._runs_many(peer.uid, [other for other in self._jobs.values() if other.on]):
            raise Refused(f"{self._most_running} jobs of your Linux user run already, and more do not fit.")
        if pids:
            try:
                title = f"{job['id']} {job['title']}"
                job.own["process"] = self._systemd.hold(job.number, job.own["low"], pids, title)
            except SystemdError as error:
                raise Refused(f"systemd did not move it into a job: {error}") from None
            job.own["moves"] = {"pids": pids, "until": self._ticks() + MOVE_TAKES}
        job.record["state"] = STARTING if pids else RUNNING
        self._jobs[job.number] = job
        self._line_is_old = True
        self._save(job)
        if not pids:
            self._has_machine(job)

    def _variables(self, job):
        return {"LHRE_JOB_ID": job["id"], "LHRE_OUT": os.path.dirname(job.own["log"]), "LHRE_SLICE": job.own["unit"]}

    def _login(self, peer):
        """The login of the caller, or None."""
        login = self._login_of(peer.pid)
        # The comment of an ssh key is in it, and that is a text of the person too.
        return login and {name: plain(value, 200) if isinstance(value, str) else value for name, value in login.items()}

    def _who(self, person, peer, question):
        """Who asks: the name that the caller gives, else the person of the login."""
        person = person or plain((self._login(peer) or {}).get("person") or "", NAME)
        if not person:
            raise Refused(f"{question} The team sees the name.", "Add --for NAME.")
        return person

    def _new(self, args, person, why, peer, command, folder):
        """Check what the jobs of all three ways have in common, and make the record."""
        if self._mark["leaves"]:
            raise Refused(f"{self.name} leaves the team's machines: {self._mark['reason']}", "`lhre free` shows the others.")
        login = self._login(peer)
        title, person = args["title"], person or (login or {}).get("person")
        filing.check(args, person, self._config, self._threads)
        needs = args["needs"] or dict.fromkeys(("threads", "memory", "gpu", "exclusive", "spare"))
        now = self._clock()
        end = filing.declared_end(args["end"], why, now)
        account = self._systemd.user(peer.uid)
        if account is None:
            raise Refused(f"The Linux user {peer.uid} has no account on {self.name}.")
        if sum(job["state"] in contract.ACTIVE and job.own["uid"] == peer.uid for job in self._jobs.values()) >= JOBS:
            raise Refused(f"{JOBS} jobs of your Linux user wait or run on {self.name}. More do not fit.",
                          "For many short runs, use one job with a loop.")
        try:
            self._systemd.keep_files_of(peer.uid)
        except SystemdError as error:
            self._warnings.append(f"Your files in /dev/shm can vanish at your last logout: {error}.")
        home, number = account[1], self._last + 1
        while os.path.exists(f"{home}/lhre-jobs/{number}"):  # from a database that is gone
            number += 1
            if number > self._last + NUMBERS:
                raise Refused(f"~/lhre-jobs has a folder for each of the next {NUMBERS} numbers.", "Move the folders away.")
        self._last = number
        self._store.keep_number(number)
        text, kind = filing.shown(command) if command else (None, None)
        past = list(self._store.same_kind(kind)) if kind else []
        like = past[0] if past else {"needs": {"threads": None}, "used": {"memory_peak": None}}
        record = contract.new_job(
            id=f"{self.name}-{number}", machine=self.name, rev=0, boot_id=self._systemd.boot_id, title=title,
            person=person, login=login, agent=args["agent"], tool=args["tool"], refs=filing.refs(title, args["refs"]),
            personal=bool(args["personal"]), folder=plain(filing.short(folder, home), 1000) or None, kind=kind,
            command=text, end=end,
            needs={"threads": needs["threads"] or like["needs"]["threads"] or max(1, self._threads // 4),
                   "memory": needs["memory"] or like["used"]["memory_peak"] or self._memory // 4,
                   "gpu": bool(needs["gpu"]), "exclusive": bool(needs["exclusive"]), "spare": bool(needs["spare"])},
            filed_at=int(now), out=f"~/lhre-jobs/{number}")
        low = bool(needs["spare"] or self._caps.get("low_priority"))
        return Job(number, record, {
            "uid": peer.uid, "gid": peer.gid, "low": low, "unit": self._systemd.slice(number, low),
            "cgroup": self._systemd.cgroup(number, low), "log": f"{home}/lhre-jobs/{number}/log.txt",
            "offset": 0, "history": estimate.earlier(past), "stop_at_end": bool(args["stop_at_end"]),
            "busy_at": self._ticks(), "size": 0,
            "tries": 1, "stays_away": "lhre did not start it",  # only for a machine that gives way to people
            **NOT_OURS, **FRESH, "other": [0, 0, 0]})

    # Change a job. Rule 7: a name and a reason

    def _find(self, args):
        """A job that did not end."""
        record = self.job(args["id"])
        if record["state"] in ENDED:
            raise Refused(f"{record['id']} has ended already. It is {record['state']}.")
        return self._jobs[int(record["id"].rpartition("-")[2])]

    def _with_reason(self, args, person, why, verb, peer):
        """The job and the person, if this person may change it and says why."""
        job = self._find(args)
        person = self._who(person, peer, f"Who wants to {verb} {job['id']}?")
        if not why:
            raise Refused(f"Say why you {verb} {job['id']}. {job['person']} and the team read it.", "Add --why TEXT.")
        if verb != "stop":
            self._refuse_too_many(job)
        return job, person

    def _refuse_too_many(self, job):
        if len(job["actions"]) >= ACTIONS:
            raise Refused(f"{job['id']} was changed {ACTIONS} times. Now you can only stop it.")

    def _skip(self, job, person, why):
        self._act(job, "skip", person, why)
        job.record["notes"] = list(dict.fromkeys([*job["notes"], "skipped_line"]))
        self._line_is_old = True

    def _do_stop(self, args, person, why, peer):
        job, person = self._with_reason(args, person, why, "stop", peer)
        self._act(job, "stop", person, why)
        if job["state"] == QUEUED:
            self._end(job, STOPPED, f"stopped by {person}: {why}")
        else:
            self._stop(job, f"stopped by {person}: {why}")
        return job.record

    def _do_pause(self, args, person, why, peer):
        job, person = self._with_reason(args, person, why, "pause", peer)
        if job["state"] == QUEUED:
            raise Refused(f"{job['id']} did not start yet.", f"To take it out of the line: lhre stop {job['id']} --why TEXT")
        if job.ending:
            raise Refused(f"{job['id']} ends now.")
        if not job.can_freeze:
            raise Refused(f"{job['id']} is a service, and lhre never freezes one: systemd could hang.",
                          f"To end it: lhre stop {job['id']} --why TEXT")
        self._act(job, "pause", person, why)
        self._pause(job, "person", f"paused by {person}: {why}")
        self._schedule()
        return job.record

    def _do_resume(self, args, person, why, peer):
        job, person = self._with_reason(args, person, why, "resume", peer)
        if job["state"] != PAUSED:
            raise Refused(f"{job['id']} is not paused. It is {job['state']}.")
        if hold := self._must_hold(job):
            raise Refused(f"{job['id']} must wait: {hold[2]}.", "It goes on by itself after that.")
        self._act(job, "resume", person, why)
        self._resume(job)
        return job.record

    def _do_start_now(self, args, person, why, peer):
        job, person = self._with_reason(args, person, why, "start", peer)
        if job["state"] != QUEUED:
            raise Refused(f"{job['id']} is not in the line. It is {job['state']}.")
        self._skip(job, person, why)
        self._save(job)
        self._schedule()
        return job.record

    def _do_set_end(self, args, person, why, peer):
        job = self._find(args)
        person = self._who(person, peer, f"Who changes the end of {job['id']}?")
        if not why and person != job["person"]:
            raise Refused(f"{job['id']} belongs to {job['person']}. Say why you change its end.", "Add --why TEXT.")
        if not args["end"]:
            raise Refused("The new end is missing.", 'Add --ends "Jan 4 18:00".')
        self._refuse_too_many(job)
        job.record["end"] = filing.declared_end(args["end"], why, self._clock())
        job.own["stop_at_end"] = bool(args["stop_at_end"])
        job.record["notes"] = [note for note in job["notes"] if note != "past_end"]
        self._act(job, "end", person, why or "a new end from its owner")
        self._save(job)
        if job.on:
            self._has_machine(job)
        return job.record

    # Change the machine

    def _do_mark(self, args, person, why, peer):
        machine, state, until, kind = args["machine"] or self.name, args["state"], args["until_at"], args["until_kind"]
        known = {self.name, *(m["name"] for m in self._status["machines"])}
        if machine not in known:
            raise Refused(f"There is no machine {machine}.", f"These are known here: {', '.join(sorted(known))}.")
        person = self._who(person, peer, f"Who changes {machine}?")
        if not why:
            raise Refused(f"Say why {machine} is {state}. The team reads it.", "Add --why TEXT.")
        if machine == self.name and self._left:
            raise Refused(f"{self.name} has left, and the server takes nothing from it any more.",
                          f"Finish it with `lhre leave --why TEXT`. Then `deploy.py {self.name} --join` brings it back.")
        if (until is None) == (kind in ("declared", "approximate")):
            raise Refused("args.until_at and args.until_kind do not fit together.", "Only `declared` and `approximate` have a time.")
        if until is not None:
            filing.until(until, self._clock())
        mark = marks.new(machine, state, person=person, reason=why, until_at=until, until_kind=kind,
                         from_at=self._newest_mark() if machine == self.name else self._clock())
        if machine == self.name:
            self._set_mark(mark, send=True)
            self._hold_jobs()
            self._schedule()
        else:
            self._marks_to_send.append(mark)
        return mark

    def _do_leave(self, args, person, why, peer):
        """Close this machine for good, and say which jobs still run. When none does, root can send the last record.

        The record `leave` ends the token of this machine on the server, and only a person with root there can
        undo that. So another Linux user gets no more from this call than from `mark` and `stop`.
        """
        if self._yields:
            raise Refused(f"People sit at {self.name}, so this call does not remove it.", "apps/machines/beam/README.md says how.")
        if args["now"] or not self._mark["leaves"]:
            if not why:
                raise Refused(f"Say why {self.name} leaves. The team reads it.", "Add --why TEXT.")
            person = self._who(person, peer, f"Who says that {self.name} leaves?")
        if not self._mark["leaves"]:
            self._set_mark(marks.new(self.name, "closed", person=person, reason=why, until_kind="indefinite",
                                     from_at=self._newest_mark(), leaves=True), send=True)
        self._empty_line()
        running = [job for job in self._jobs.values() if job.on]
        if args["now"]:
            for job in [job for job in running if not job.ending]:
                self._act(job, "stop", person, why)
                self._stop(job, f"{self.name} leaves: {why}")
        if not running and not self._left and peer.uid == 0:
            self._left = True
            self._goodbye.append({"schema": contract.SCHEMA, "machine": self.name, "at": self._clock(),
                                  "person": self._mark["person"], "why": self._mark["reason"]})
            self._set_mark(self._mark)  # on the disk, so that a restart sends it only once
        return {"mark": self._mark, "runs": [job["id"] for job in running], "left": self._left}
