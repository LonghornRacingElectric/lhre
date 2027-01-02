"""The queue of one machine: who waits, what runs, and what ends. CONTRACT.md has the rules.

It can stop between any two lines. Each change is first a record and then an act, and each tick
compares the record with what systemd says. `calls.py` has the requests of people.

Many people share one loop. So nothing here may take long because of one job or one person: each
look at a log, and each start of a job, has a share of a tick.
"""

import contextlib
import json
import logging
import os
import pathlib
import time

from lhre_machines import contract
from lhre_machines.contract import (ACTIVE, ENDED, FAILED, FINISHED, LOG_TAIL, LOST, PAUSED, QUEUED, RUNNING,
                                   STARTING, STOPPED, UNKNOWN_END)
from lhre_machines.jobs import door, estimate, filing, logs, marks, progress, untrusted
from lhre_machines.jobs.calls import ACTIONS, MOVE_TAKES, Calls
from lhre_machines.jobs.host import Host
from lhre_machines.jobs.job import Job
from lhre_machines.jobs.store import Store, load, write
from lhre_machines.jobs.systemd import KILL_AFTER, SystemdError

MEASURE, SEND = 10, 30  # seconds between two looks at the counters, and two records without news
PROGRESS = 5  # seconds between two records of a job that only print its progress
STALLED_AFTER, STALLED_THREADS = 900, 0.05
DISTURBED_THREADS = 2
GIVE_WAY = 300  # seconds between a claim of the machine and the stop
CI_LONGEST = 3600  # a CI job that did not say its end is over after this
DOCKER_LAG = 15
CREATE_TAKES = 10  # seconds that Docker can need to make a container on a full machine
CLOCKS_DIFFER = 60  # seconds between two machines
LATE_CONTAINERS = 120  # Docker can start a container a moment after its job ended
KEEP = 50  # ended jobs that stay in memory
YEAR = 366 * 86400  # No estimate is longer.
STARTS = 5  # in one tick
MOST_RUNNING = 50  # jobs of one Linux user. More only on a machine with more threads
LINES, LINES_OF_ONE = 2000, 500  # of progress in one tick, from all jobs and from one
UNKNOWN_NUMBERS = 20  # that we skip after a restart of the machine, so that no two jobs have one number
FAR_BEHIND = 20 * logs.PART  # A job that prints faster than we read: skip what is between
CATCH_UP = 30  # seconds to read the rest of a log when its job has ended
IN_DETAIL = 20  # jobs at the head of the line. Those behind them only know who is before them


class Queue(Calls, Host):
    def __init__(self, root, config, systemd, login_of, unfiled, clock=time.time, ticks=time.monotonic):
        root = pathlib.Path(root)
        self._folder, self._run_folder = root / "var/lib/lhre", root / "run/lhre"
        self._config, self._systemd = config, systemd
        self._login_of, self._unfiled = login_of, unfiled
        # The time of day is for people. Somebody can set it, so `_ticks` measures how long something takes.
        self._clock, self._ticks = clock, ticks
        self.name, self._caps = config["name"], config.get("caps", {})
        # A cap makes the machine smaller.
        self._threads = min(systemd.threads, self._caps.get("max_threads") or systemd.threads)
        self._memory = self._whole_memory = min(systemd.memory, self._caps.get("max_memory") or systemd.memory)
        self._most_running = max(MOST_RUNNING, self._threads)
        self._yields = bool(config.get("yields"))  # people sit at this computer
        self._store = Store(self._folder / "jobs.sqlite", self._run_folder / "jobs", clock)
        self._status, self._status_is = {"machines": [], "jobs": []}, None
        self._faults = {}  # number: the last fault with this job
        self._marks_to_send, self._to_send = [], set()
        self._goodbye = []  # the record `leave`, until it is sent
        self._told_to_stop = set()  # since the start of agentd, so a stop is sent again after a crash
        self._late = {}  # number: (job, until when we look for late containers)
        self._ci = None
        self._measured_at = self._sent_at = self._saved_progress_at = ticks()
        self._progressed = set()  # numbers of jobs that printed something since the last record
        self._lines, self._turn = LINES, 0  # what is left of this tick
        self._line_is_old, self._line_was = True, None
        self._machine_stops = False
        self._cleared = None  # (who, why) after `clear`
        self.sample = None  # the last one, for `status`
        kept = load(self._folder / "mark.json") or {}
        self._mark = untrusted.mark(kept.get("mark"), self.name, clock())
        # Only this file says that the machine leaves, and never a mark that came from the server.
        self._mark["leaves"] = (kept.get("mark") or {}).get("leaves") is True
        self._left = kept.get("left") is True  # the server knows it, or will soon
        self._from_server = kept.get("from_server")  # its last mark for this machine, so that it counts once
        self._jobs = {number: Job(number, *kept) for number, kept in self._store.jobs().items()}
        self._host, self._host_cpu, self._limit = self._read_host(), None, None
        self._warnings = []
        self._marked_at = max([self._mark["from_at"] or 0, *(job.own["mark_at"] or 0 for job in self._jobs.values())])
        self._go_on()
        self._last = self._store.last_number()
        if load(self._folder / "last-boot") not in (None, self._systemd.boot_id):
            # If the power went away, the disk does not have the last seconds. The server can know more jobs than we do.
            self._last += UNKNOWN_NUMBERS
            self._store.keep_number(self._last)
        with contextlib.suppress(OSError):
            write(self._folder / "last-boot", json.dumps(self._systemd.boot_id))

    def _go_on(self):
        """After a start of agentd: bring back what a crash can have left half done."""
        self._to_send = set(self._jobs)  # the last change is perhaps not in the outbox
        for job in self._jobs.values():
            if job["state"] in ACTIVE and job["boot_id"] != self._systemd.boot_id:
                if self._environment_was_off(job):
                    continue
                why = "" if job.on else f" before it started, and {job.own['stays_away'] or 'its start is gone'}. File it again"
                self._end(job, LOST, f"{self.name} restarted{why}")
            elif job.on:
                job.record["log_tail"] = self._tail(job)
                if not job.ending:
                    self._systemd.freeze(job.own["cgroup"], job["state"] == PAUSED)

    # For agentd

    def active(self):
        """The name of the control group of each job that runs -> its record."""
        return {job.own["unit"]: job.record for job in self._jobs.values() if job.on}

    def changed(self):
        """(kind, record) pairs to send since the last call."""
        if not self._to_send and not self._marks_to_send and not self._goodbye:
            return []
        found = [("job", self._jobs[number].record) for number in sorted(self._to_send)]
        found += [("mark", mark) for mark in self._marks_to_send]
        found += [("leave", leave) for leave in self._goodbye]  # After it, the server takes nothing any more.
        self._to_send, self._marks_to_send, self._goodbye = set(), [], []
        ended = sorted(number for number, job in self._jobs.items() if job["state"] in ENDED)
        for number in ended[:-KEEP]:
            del self._jobs[number]
        return found

    def close(self):
        self._store.close()

    def news(self):
        """Texts about the queue itself since the last call, for example a broken database."""
        found, self._store.news = self._store.news, []
        return found

    def tick(self):
        """Compare each record with the machine. Call it each second."""
        if self._machine_stops:
            return  # systemd ends all jobs now. After the start, they are lost, and not failed.
        now, ticks = self._clock(), self._ticks()
        self._read_status()
        running = [job for job in self._jobs.values() if job.on]
        # Each tick begins with another job, so that one that prints much does not take the time of the others.
        self._lines, self._turn = LINES, self._turn + 1
        first = self._turn % len(running) if running else 0
        for job in running[first:] + running[:first]:
            self._guard(job, self._watch)
        if marks.is_over(self._mark, now):
            self._set_mark(marks.new(self.name, from_at=self._newest_mark()), send=True)
        self._obey_host()
        self._empty_line()
        self._hold_jobs()
        self._schedule()
        if ticks - self._measured_at >= MEASURE:
            self._measure(ticks)
            self._store.flush()
        if ticks - self._saved_progress_at >= PROGRESS:
            self._saved_progress_at = ticks
            for number in list(self._progressed):
                self._save(self._jobs[number])
        self._stop_late_containers(ticks)

    def _guard(self, job, do):
        """A fault with one job must not hold the others."""
        try:
            do(job)
            self._faults.pop(job.number, None)
        except Exception as error:
            if self._faults.get(job.number) != repr(error):
                self._faults[job.number] = repr(error)
                logging.exception("a fault with %s", job["id"])
                self._store.news.append(f"agentd has a fault with {job['id']}: {error!r}")

    # CI

    def ci_start(self, args):
        """True: go. False: an exclusive job has the machine or is the next one. Ask again."""
        next_ = any(job.exclusive and job["state"] == QUEUED and job.own["in_line"] for job in self._jobs.values())
        if next_ or self.mark()["state"] in ("exclusive", "closed"):
            return False
        self._ci = {**args, "at": self._ticks()}
        return True

    def ci_end(self):
        self._ci = None
        self._schedule()

    def _ci_runs(self):
        return self._ci is not None and self._ticks() - self._ci["at"] < CI_LONGEST

    # The line

    def mark(self):
        """What holds for this machine now: an exclusive job, or what a person declared."""
        alone = self._alone()
        if alone and not self._claimed(alone):
            return marks.of_job(alone.record, alone.own["mark_at"] or alone["started_at"])
        return self._mark

    def _newest_mark(self):
        """A time for a mark of this machine. The newest mark wins everywhere, so it is later than all before it."""
        self._marked_at = max(self._clock(), self._marked_at + 0.001)
        return self._marked_at

    def _alone(self):
        return next((job for job in self._jobs.values() if job.exclusive and job.on), None)

    def _claimed(self, job):
        """True if the machine belongs to somebody who wants it back from this job."""
        return (self._yields and self._mark["state"] == "reserved"
                and not marks.is_for(self._mark, job["person"]))

    def _schedule(self):
        """Start what may start, in order, and write down why the others wait."""
        situation = (self._mark["from_at"], self._mark["state"], self.host_state(), self._why_not_now(), self._ci_runs(), self._memory)
        if self._machine_stops or not (self._line_is_old or situation != self._line_was):
            return  # A thousand jobs can wait, and a look at all of them each second costs too much.
        self._line_is_old, self._line_was = False, situation
        waiting = sorted((job for job in self._jobs.values() if job["state"] == QUEUED),
                         key=lambda job: ("skipped_line" not in job["notes"], job.number))
        mark, closed, running = self.mark(), self._why_not_now(), [job for job in self._jobs.values() if job.on]
        first = before = None  # the first job that waits for a place, which nobody passes, and the last one seen
        starts = 0
        for n, job in enumerate(waiting):
            shut = marks.why_not(mark, job["person"]) or closed
            reason, in_line = self._waits_for(job, shut, running, first)
            if reason is None and self._runs_many(job.own["uid"], running):
                reason, in_line = f"{self._most_running} jobs of its Linux user run already", False
            if reason is None and starts < STARTS:
                starts += 1
                self._start(job)
                if self._machine_stops:
                    return
                mark, running = self.mark(), [job for job in self._jobs.values() if job.on]
                continue
            if reason is None:
                reason, self._line_is_old = "starts in a moment", True
            elif in_line and first is None:
                first = job
            elif before and (reason == "in line" or n >= IN_DETAIL and not reason.startswith("after ")):
                # Only the job before it. With more, each start would change the records of all that wait.
                reason = f"in line after {before['id']}"
            before = job
            if (reason, in_line) != (job["reason"], job.own["in_line"]):
                job.record["reason"] = reason
                job.own["in_line"] = in_line
                self._save(job)
        self._expect(waiting)

    def _empty_line(self):
        """Nothing starts any more on a machine that leaves, so nobody waits for it."""
        if self._mark["leaves"]:
            for job in [job for job in self._jobs.values() if job["state"] == QUEUED]:
                self._act(job, "stop", self._mark["person"], self._mark["reason"])
                self._end(job, STOPPED, f"{self.name} leaves: {self._mark['reason']}")

    def _runs_many(self, uid, running):
        """True if this Linux user has so many jobs with processes that no other one may start, also with --now."""
        return sum(job.own["uid"] == uid for job in running) >= self._most_running

    def _waits_for(self, job, shut, running, first):
        """(why the job cannot start now, or None; whether the jobs behind it wait for it)

        `shut` says why nothing of this person may start, `first` is the first job that waits for a place.
        """
        needs, now = job["needs"], "skipped_line" in job["notes"]
        # A job that is not in memory has ended long ago.
        before = [name for name in job["after"] if (other := self._jobs.get(int(name.rpartition("-")[2]))) and other["state"] in ACTIVE]
        if before:
            return f"after {' and '.join(before[:5])}", False
        if shut:
            return shut, False
        if first and not job.spare and not now:
            return "in line", True
        others = [other for other in running if job.spare or not other.spare]
        if job.exclusive:
            names = [other["id"] for other in others if other["state"] != PAUSED]
            names += ["a CI job"] if self._ci_runs() else []
            return (f"needs {self.name} alone, after {_names(names)}" if names else None), True
        if now or not others:
            return None, True
        # A frozen job uses no threads, and keeps its memory.
        threads = max(0, self._threads - sum(o["needs"]["threads"] for o in others if o["state"] != PAUSED))
        memory = max(0, self._memory - sum(o["needs"]["memory"] for o in others))
        beside = _names([other["id"] for other in others])
        if needs["threads"] > threads:
            return f"needs {needs['threads']} threads, {threads} are free beside {beside}", not job.spare
        if needs["memory"] > memory:
            return f"needs {contract.size(needs['memory'])} of memory, {contract.size(memory)} are free beside {beside}", not job.spare
        return None, True

    def _start(self, job):
        job.record.update(state=STARTING, reason=None, started_at=int(self._clock()))
        job.own.update(in_line=False, busy_at=self._ticks(), began=self._ticks())
        if job["end"]["kind"] == "estimate":
            job.record["end"] = dict(UNKNOWN_END)
        self._line_is_old = True
        self._save(job)
        self._launch(job)

    def _launch(self, job):
        own = job.own
        try:
            self._systemd.start(job.number, own["uid"], own["gid"], own["low"], f"{job['id']} {job['title']}")
        except SystemdError as error:
            if "already" in str(error):
                return  # A start from before a crash is on its way, and the next tick sees it.
            if self._is_shutdown():
                job.record.update(state=QUEUED, started_at=None, reason=f"{self.name} shuts down")
                self._save(job)
                return
            self._end(job, FAILED, door.plain(f"systemd did not start it: {error}", door.REASON))
            return
        if not self._yields:
            self._again_file(job.number).unlink(missing_ok=True)  # It never starts a second time.
        job.record["state"] = RUNNING
        self._guess(job)
        self._save(job)
        self._has_machine(job)

    def _is_shutdown(self):
        """Ask only when something ended or did not start: each question is a program that runs."""
        self._machine_stops = self._machine_stops or self._systemd.is_stopping()
        return self._machine_stops

    def _has_machine(self, job):
        """Say that an exclusive job has the machine, and freeze the spare jobs."""
        if job.exclusive:
            if (self._unfiled() or 0) > DISTURBED_THREADS:
                self._note(job, "disturbed", True)
            self._send_mark_of(job)
            self._hold_jobs()

    def _send_mark_of(self, job):
        job.own["mark_at"] = self._newest_mark()
        self._marks_to_send.append(marks.of_job(job.record, job.own["mark_at"]))
        self._save(job)

    # Jobs that give way

    def _must_hold(self, job, alone=None):
        """Who freezes this job now: ("claim", "host" or "alone", person, reason), or None."""
        if self._claimed(job):
            return "claim", self._mark["person"], f"{self._mark['person']} has {self.name}"
        if reason := self._why_not_now():
            return "host", None, reason
        alone = alone or self._alone()
        if alone and job.spare:
            return "alone", alone["person"], f"{alone['id']} has {self.name} alone"
        return None

    def _hold_jobs(self):
        """Freeze what must give way, and let it go on when the reason is over."""
        ticks, alone = self._ticks(), self._alone()
        for job in [job for job in self._jobs.values() if job["state"] in (RUNNING, PAUSED) and not job.ending]:
            kind, person, reason = self._must_hold(job, alone) or (None, None, None)
            if kind != "claim":
                job.own["give_way_at"] = None
            elif job.own["give_way_at"] is None:
                job.own["give_way_at"] = ticks + GIVE_WAY
            if kind and job["state"] == RUNNING and job.can_freeze:
                if person:  # A hand on the mouse is often a mistake, and no news for the team.
                    self._act(job, "pause", person, reason)
                self._pause(job, kind, reason)
            elif kind == "claim" and ticks >= job.own["give_way_at"]:
                self._act(job, "stop", person, f"gave way to {person}")
                self._stop(job, f"gave way to {person}")
            elif not kind and job.own["held"] in ("claim", "alone", "host"):
                if job.own["held"] != "host":
                    self._act(job, "resume", job["person"], f"{self.name} is free again")
                self._resume(job)

    def _pause(self, job, held, reason):
        job.own["held"], self._line_is_old = held, True
        if job["state"] != PAUSED:
            job.own["paused_at"] = self._ticks()
        job.record.update(state=PAUSED, reason=reason)
        self._save(job)
        self._systemd.freeze(job.own["cgroup"], True)

    def _resume(self, job):
        ticks, self._line_is_old = self._ticks(), True
        job.own["paused"] += ticks - job.own["paused_at"]
        job.own.update(held=None, paused_at=None, busy_at=ticks)
        job.record.update(state=RUNNING, reason=None)
        self._save(job)
        self._systemd.freeze(job.own["cgroup"], False)

    # From the start to the end

    def _watch(self, job):
        """Has it started, has it ended, is all of it gone?"""
        ticks, own = self._ticks(), job.own
        if own["moves"]:
            self._look_at_move(job)
            return
        alive = self._is_alive(job)
        if job["state"] == STARTING:
            if not alive and self._systemd.can_start(job.number):
                self._launch(job)
                return
            job.record["state"] = RUNNING
            self._save(job)
            self._has_machine(job)
        more = self._read_progress(job)
        if own["over"] is None:
            self._look_for_end(job, alive)
            if job["state"] in ENDED:
                return
        if (own["stop"] or own["over"]) and job.number not in self._told_to_stop:
            self._send_stop(job)
        if own["over"] and not alive:
            gone = ticks - own["gone_at"]
            # Docker is done a few seconds later. Until then, the next job cannot use the same names.
            busy = self._systemd.docker_has(job["id"]) or (
                own["stop"] and self._clock() - self._systemd.docker_called_at(job.number) < CREATE_TAKES)
            if more and gone > CATCH_UP:
                # It printed more than we can read in time. Its last lines say how it ended.
                own["offset"] = untrusted.size(self._log(job))
                self._use_progress(job, logs.last_progress(self._log(job), own["uid"], LINES_OF_ONE))
                more = False
            if not more and (not busy or gone > KILL_AFTER + DOCKER_LAG):
                self._finish(job)
            return
        since = [at for at in (own["stop"] and own["stop"]["at"], own["gone_at"]) if at is not None]
        if not since:
            self._check_end(job, self._clock())
        elif ticks - min(since) > KILL_AFTER:
            self._kill(job)

    def _is_alive(self, job):
        """True while a process of it runs.

        Docker and systemd can start a container or a service again in the same place. That is not this job any more.
        """
        own = job.own
        if job.followed and (own["over"] or self._systemd.instance(own["cgroup"]) != own["instance"]):
            return False
        return self._systemd.alive(own["cgroup"])

    def _look_at_move(self, job):
        """Are the processes of `adopt` or `shell` in the job now, and does each belong to its person?"""
        own = job.own
        users = self._systemd.moved(own["moves"]["pids"], own["process"])
        if users is None:
            if self._ticks() > own["moves"]["until"]:
                self._refuse_move(job, f"systemd did not move its processes into the job in {MOVE_TAKES} s")
            return
        # A number can go to a process of somebody else between the check of `adopt` and the move.
        if own["uid"] and users - {own["uid"]}:
            self._refuse_move(job, "a process of another Linux user came in between. Try again")
            return
        own["moves"] = None
        self._told_to_stop.discard(job.number)  # A stop from before this moment reached nobody.
        if job["state"] == STARTING:  # and not frozen in this moment
            job.record["state"] = RUNNING
        self._save(job)
        self._has_machine(job)

    def _refuse_move(self, job, reason):
        self._systemd.let_go(job.number, job.own["process"])
        self._end(job, FAILED, reason)

    def _look_for_end(self, job, alive):
        """Write down how the main process ended. Then the rest of the job must end too."""
        own = job.own
        if own["process"]:
            # A shell ends with its first process. What it left in the background must not hold the machine.
            goes_on = alive and self._systemd.alive(own["process"]) and (not own["shell"] or self._systemd.runs(*own["shell"]))
        else:
            goes_on = alive and not self._systemd.main_is_gone(job.number, own["uid"])
        if goes_on or (not own["stop"] and self._is_shutdown()):
            return
        if own["process"]:  # It ran before we knew it, so systemd has no exit code.
            container = self._systemd.container(own["container"]) if own["container"] else None
            code = container["exit_code"] if container and not container["running"] else None
            own["over"] = {"at": self._clock(), "exit_code": code, "signal": None}
        else:
            own["over"] = self._systemd.ended(job.number)
            if own["over"] is None and alive:
                return  # systemd sees it in a moment.
            if own["over"] is None and not own["stop"]:
                self._end(job, LOST, "it is gone, and left no exit code")
                return
            # After a stop, systemd forgets the job and its exit code at once.
            own["over"] = own["over"] or {"at": self._clock(), "exit_code": None, "signal": None}
        own["over"]["usage"] = None if job.followed else self._systemd.usage(own["cgroup"])
        own["gone_at"] = self._ticks()
        self._save(job)
        self._send_stop(job)

    def _stop(self, job, reason, again=False):
        """Write down that it stops, and send TERM. `_watch` does the rest, also after a crash.

        With `again`, the job goes back into the line afterwards.
        """
        if job.own["stop"] is None or (job.own["again"] and not again):
            job.own["stop"] = {"at": (job.own["stop"] or {"at": self._ticks()})["at"], "reason": reason}
            job.own["again"] = again
            job.record["reason"] = reason
            # The counters of work that we did not start are gone when it ends.
            if usage := self._systemd.usage(job.own["cgroup"]):
                self._use(job, usage)
        self._save(job)
        self._send_stop(job)

    def _send_stop(self, job):
        self._told_to_stop.add(job.number)
        if job.followed and not self._is_alive(job):
            return  # systemd knows only the name, and the next start has the same one.
        # First this. What systemd starts for the stop must be able to run, and a frozen process hears no TERM.
        self._systemd.freeze(job.own["cgroup"], False)
        self._systemd.end_containers(job["id"])
        self._systemd.stop(job.own["unit"])

    def _kill(self, job):
        self._systemd.end_containers(job["id"])  # once more, for those that came after the first time
        self._systemd.kill(job.own["cgroup"])

    def _finish(self, job):
        """All of it is gone. Say how it ended."""
        own, over = job.own, job.own["over"]
        if own["again"]:
            self._put_back(job)
            return
        if over["usage"]:
            self._use(job, over["usage"])
        bad = next((step for step in job["steps"] if step["exit_code"]), None)
        job.record["exit_code"] = code = over["exit_code"]
        if own["stop"]:
            state, reason = STOPPED, own["stop"]["reason"]
        elif own["out_of_memory"]:
            state, reason = FAILED, f"memory ran out, and the system ended {own['out_of_memory']} of its processes"
        elif code:
            state, reason = FAILED, f"killed by {over['signal']}" if over["signal"] else f"exit {code}"
        elif bad:
            state, reason = FAILED, f"step {bad['name']} exited {bad['exit_code']}"
        else:
            state, reason = FINISHED, None
            if code is None and "adopted" in job["notes"]:
                reason = "lhre did not start it, so nobody knows its exit code"
        self._end(job, state, reason, over["at"])

    def _end(self, job, state, reason, at=None):
        was_on, self._line_is_old = job.on, True
        job.record.update(state=state, reason=reason, ended_at=int(at or self._clock()),
                          commit=job["commit"] or self._systemd.commit(job.number, job.own["uid"]))
        if job["end"]["kind"] == "estimate":
            job.record["end"] = dict(UNKNOWN_END)
        if was_on:
            progress.end(job.record, job["ended_at"])
            job.record["log_tail"] = self._tail(job)
            if not job.own["process"]:  # What comes later to work that we did not start is not ours.
                self._late[job.number] = (job, self._ticks() + LATE_CONTAINERS)
        self._save(job)
        self._systemd.forget(job.number, was_on)
        self._again_file(job.number).unlink(missing_ok=True)
        if was_on and job.exclusive:
            # What a person declared before counts again.
            self._set_mark({**self._mark, "from_at": self._newest_mark()}, send=True)

    def _stop_late_containers(self, ticks):
        for number, (job, until) in list(self._late.items()):
            if self._systemd.alive(job.own["cgroup"]):
                self._systemd.stop(job.own["unit"])
                self._kill(job)
            elif ticks > until:
                self._systemd.docker_has(job["id"])  # It removes a container that came late and never started.
                del self._late[number]

    def _check_end(self, job, now):
        """A job past its end goes on, and its person hears about it."""
        end = job["end"]
        if end["kind"] not in ("declared", "approximate", "indefinite") or now < end["high"]:
            return
        if end["kind"] == "indefinite":
            self._act(job, "ask", "lhre", f"it runs without an end. Is it still needed? Use lhre end {job['id']} or "
                                         f"lhre stop {job['id']}")
            job.record["end"] = {**end, "high": int(now) + filing.ASK_AGAIN}
            self._save(job)
        elif job.own["stop_at_end"]:
            self._act(job, "stop", job["person"], "its end, with --stop-at-end")
            self._stop(job, "stopped at its end, as its person asked")
            return
        self._note(job, "past_end", True)

    # Counters

    def _measure(self, ticks):
        seconds, self._measured_at = min(ticks - self._measured_at, 2 * MEASURE), ticks
        running = [job for job in self._jobs.values() if job.on]
        threads = {}
        for job in running:
            usage = self._systemd.usage(job.own["cgroup"])
            if usage is None:
                continue
            before, job.own["cpu"] = job.own["cpu"], [ticks, usage["cpu_seconds"]]
            if before and ticks > before[0]:
                threads[job.number] = (usage["cpu_seconds"] - before[1]) / (ticks - before[0])
            self._use(job, usage)
            job.record["commit"] = job["commit"] or self._systemd.commit(job.number, job.own["uid"])
            job.record["image"] = job["image"] or self._systemd.image(job.own["cgroup"])
        unfiled = self._unfiled() or 0
        for job in running:
            if job.exclusive and job["state"] == RUNNING and unfiled > DISTURBED_THREADS:
                self._note(job, "disturbed", True)
        send = ticks - self._sent_at >= SEND
        for job in running:
            if job.number in threads and job["state"] == RUNNING:
                self._beside(job, seconds, unfiled, threads, ticks)
            self._guess(job)
            if send:
                job.record["log_tail"] = self._tail(job)
                self._save(job)
        if send:
            self._sent_at = ticks
            self._expect(sorted((job for job in self._jobs.values() if job["state"] == QUEUED),
                                key=lambda job: ("skipped_line" not in job["notes"], job.number)))

    def _use(self, job, usage):
        # Without memory.peak, the counters give the memory of now.
        peak = max(usage["memory_peak"], job["used"]["memory_peak"] or 0)
        job.record["used"] = {"cpu_seconds": usage["cpu_seconds"], "memory_peak": peak, "disk_written": usage["disk_written"]}
        job.own["out_of_memory"] = usage["out_of_memory"]

    def _beside(self, job, seconds, unfiled, threads, ticks):
        """The load of others while it runs, and whether it does anything itself."""
        others = {number: used for number, used in threads.items() if number != job.number}
        other = unfiled + sum(others.values())
        total, time_, most = job.own["other"]
        total, time_, most = job.own["other"] = [total + other * seconds, time_ + seconds, max(most, other)]
        names = [*(job["other_load"] or {"jobs": []})["jobs"],
                 *(self._jobs[number]["id"] for number, used in others.items() if used >= 0.1)]
        job.record["other_load"] = {"mean": round(total / time_, 1), "max": round(most, 1), "jobs": list(dict.fromkeys(names))[:50]}
        if threads[job.number] >= STALLED_THREADS:
            job.own["busy_at"] = ticks
        self._note(job, "stalled", ticks - job.own["busy_at"] >= STALLED_AFTER)

    def _note(self, job, name, on):
        if on == (name in job["notes"]):
            return
        job.record["notes"] = [*job["notes"], name] if on else [note for note in job["notes"] if note != name]
        self._save(job)

    # Ends that nobody declared

    def _guess(self, job):
        """A new estimate for a job that runs."""
        if job["end"]["kind"] not in ("estimate", "unknown"):
            return
        now, own = self._clock(), job.own
        ran = self._ticks() - own["began"] - own["paused"] - (self._ticks() - own["paused_at"] if own["paused_at"] else 0)
        found, start = estimate.duration(own["history"], job["units"], ran), now - ran
        if not found or start + found[1] <= now or found[1] > YEAR or "stalled" in job["notes"]:
            job.record["end"] = dict(UNKNOWN_END)
        else:
            job.record["end"] = {"kind": "estimate", "low": int(max(now, start + found[0])),
                                 "high": int(start + found[1]), "basis": found[2]}

    def _expect(self, waiting):
        """Estimates for the first jobs in the line: when the jobs before them end, and then their own time."""
        ends = [job["end"] for job in self._jobs.values() if job.on and not job.spare]
        known = bool(ends) and all(end["low"] is not None for end in ends)
        low, high = (max(end["low"] for end in ends), max(end["high"] for end in ends)) if known else (None, None)
        for job in waiting[:IN_DETAIL]:
            end = job["end"]
            if end["kind"] in ("estimate", "unknown"):
                start, latest = low, high
                if job["after"]:
                    others = [other["end"] for name in job["after"]
                              if (other := self._jobs.get(int(name.rpartition("-")[2]))) and other["state"] in ACTIVE]
                    known = bool(others) and all(other["low"] is not None for other in others)
                    start, latest = (max(o["low"] for o in others), max(o["high"] for o in others)) if known else (None, None)
                found = estimate.duration(job.own["history"], None, 0)
                if not found or start is None or latest + found[1] > self._clock() + YEAR:
                    end = dict(UNKNOWN_END)
                else:
                    end = {"kind": "estimate", "low": int(start + found[0]), "high": int(latest + found[1]), "basis": found[2]}
                # A minute more or less is no news.
                if end["kind"] != job["end"]["kind"] or end["low"] and max(
                        abs(end["low"] - job["end"]["low"]), abs(end["high"] - job["end"]["high"])) >= 60:
                    job.record["end"] = end
                    self._save(job)
            if not job.spare:
                low, high = job["end"]["low"], job["end"]["high"]

    # Records and files

    def _act(self, job, what, person, why):
        if what == "stop" or len(job["actions"]) < 2 * ACTIONS:
            job["actions"].append({"at": int(self._clock()), "what": what, "person": person, "reason": why})

    def _save(self, job):
        job.record["rev"] += 1
        self._progressed.discard(job.number)
        self._store.save(job.number, job.record, job.own)
        self._to_send.add(job.number)

    def _set_mark(self, mark, send=False):
        self._mark = mark
        self._marked_at = max(self._marked_at, mark["from_at"] or 0)
        try:
            write(self._folder / "mark.json", json.dumps({"mark": mark, "from_server": self._from_server, "left": self._left}))
        except OSError as error:
            self._store.news.append(f"The mark of {self.name} is not on the disk, and a restart forgets it: {error}")
        if send:
            self._marks_to_send.append(mark)
        alone = self._alone()
        if alone and not self._claimed(alone):
            self._send_mark_of(alone)  # It still has the machine, and on the site the newest mark wins.

    def _read_status(self):
        """The last answer of the server. It can have a newer mark for this machine."""
        file = self._folder / "inbox/status.json"
        try:
            about = os.lstat(file)
        except FileNotFoundError:
            return
        if (about.st_ino, about.st_mtime_ns) == self._status_is:
            return
        self._status_is = about.st_ino, about.st_mtime_ns
        now = self._clock()
        found = untrusted.status(file, now)
        if found is None:
            self._store.news.append("The last answer of the server is not valid, so the one before it counts")
            return
        self._status = found
        mark = next((m["mark"] for m in self._status["machines"] if m["name"] == self.name), None)
        # A mark with a job comes from here, so we know more about it than the server.
        if not mark or mark["job"] or mark == self._from_server or self._left:
            return
        self._from_server = mark
        late = (mark["from_at"] or 0) - now
        if late > CLOCKS_DIFFER:
            # Our clock is slow. Each mark counts once, and from now on, so that it does not win for ever.
            self._store.news.append(f"The clock of {self.name} is {late:.0f} s behind the clock of the server")
            self._set_mark({**mark, "from_at": self._newest_mark()})
        elif marks.is_newer(mark, self._mark):
            self._set_mark(mark)

    def _log(self, job):
        """Where the log is. On a full disk it is in memory."""
        in_memory = self._systemd.log_in_memory(job.number)
        return in_memory if os.path.exists(in_memory) else job.own["log"]

    def _tail(self, job):
        return logs.tail(self._log(job), job.own["uid"], LOG_TAIL)

    def _read_progress(self, job):
        """Read the next lines of the log. True if there are more, which the next tick reads."""
        own, path = job.own, self._log(job)
        if not self._lines:
            return True
        size = untrusted.size(path)
        if size < own["offset"]:
            own["offset"] = 0  # A log in memory begins again when it is full.
        if size - own["offset"] > FAR_BEHIND:
            own["offset"] = size - logs.PART
        lines, offset, more = logs.progress(path, own["uid"], own["offset"], min(self._lines, LINES_OF_ONE))
        if offset != own["offset"]:
            own.update(offset=offset, busy_at=self._ticks())
        if lines:
            self._lines -= len(lines)
            self._use_progress(job, lines)
        return more

    def _use_progress(self, job, lines):
        # Each line counts from now, and not from after the end.
        now = int(job.own["over"]["at"] if job.own["over"] else self._clock())
        for line in lines:
            job.own["parallel"] = progress.read(job.record, line, now, job.own["parallel"])
        self._guess(job)
        self._progressed.add(job.number)

    def job(self, name):
        """The record of a job, or Refused."""
        machine, _, number = name.rpartition("-")
        if machine != self.name:
            raise door.Refused(f"{name} is not a job of {self.name}.", "`lhre jobs --all` shows the jobs.")
        known = self._jobs.get(int(number))
        record = known.record if known else self._store.get(int(number))[0]
        if record is None:
            raise door.Refused(f"There is no job {name}.", "`lhre jobs --all` shows the jobs.")
        return record

    def handle(self, request, peer):
        """Do one `door.Request`. `peer` has pid, uid and gid of the caller."""
        self._warnings = []
        try:
            result = getattr(self, f"_do_{request.op}")(request.args, request.person, request.why, peer)
        except contract.Invalid as error:
            return door.refusal(error)
        if self._store.problem:
            self._warnings.append(f"The disk of {self.name} has no record of this: {self._store.problem}")
        return {"ok": True, "result": result, **({"warning": " ".join(self._warnings)} if self._warnings else {})}


def _names(names):
    """`hil-1 and hil-2`. A reason must stay short, also beside a hundred jobs."""
    return " and ".join(names) if len(names) <= 4 else f"{' and '.join(names[:3])} and {len(names) - 3} more"
