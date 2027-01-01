"""A computer that people sit at (Beam): what its screens say, and what the jobs do then.

CONTRACT.md, "A computer that people sit at", has the states. The rule behind all of it: no job runs
without the notice on the screens. So silence counts as a person.
"""

import json

from lhre_machines import contract
from lhre_machines.contract import QUEUED
from lhre_machines.jobs import untrusted
from lhre_machines.jobs.door import Refused
from lhre_machines.jobs.filing import not_for_a_disk
from lhre_machines.jobs.store import load, write

SILENT_HOLD, SILENT_USED = 20, 60  # seconds without a word
CLOSE = 0.98  # of the memory. Above it, the kernel would soon end a process of its own choice
SAME = 0.02  # a smaller rise of the limit is not worth a call to systemd


class Host:
    """A part of Queue, for a machine with `yields`. `_host` is the last call."""

    def _read_host(self):
        """The last call from before a restart of agentd, so that a restart does not freeze the jobs."""
        return load(self._run_folder / "host.json") or {"state": "hold", "at": self._ticks(), "max_memory": None}

    def host_state(self):
        """What counts now: `used`, `asking`, `free` or `hold`. None on a machine without people."""
        if not self._yields:
            return None
        silent = self._ticks() - self._host["at"]
        if silent >= SILENT_USED:
            return "used"
        return "hold" if silent >= SILENT_HOLD else self._host["state"]

    def _why_not_now(self):
        """Why nothing runs on this computer now, or None."""
        if self._cleared:
            return self._cleared[1]
        if self.host_state() in (None, "free"):
            return None
        if self._ticks() - self._host["at"] >= SILENT_HOLD:
            return f"the program on the screens of {self.name} does not answer"
        return {"used": f"somebody uses {self.name}", "hold": f"somebody is at {self.name}",
                "asking": f"{self.name} asks if somebody still uses it"}[self._host["state"]]

    def _do_host(self, args, person, why, peer):
        if not self._yields:
            raise Refused(f"Nobody sits at {self.name}. This call is for a machine with `yields`.")
        if peer.uid != 0:
            raise Refused("Only root may say who is at the computer.")
        state, limit = args["state"], args["max_memory"]
        running = [job for job in self._jobs.values() if job.on]
        if state in ("hold", "used"):
            # Before any record, because a person waits for the computer.
            for job in running:
                if not job.ending and job.can_freeze:
                    self._systemd.freeze(job.own["cgroup"], True)
        self._host = {"state": state, "at": self._ticks(), "max_memory": limit and int(limit)}
        write(self._run_folder / "host.json", json.dumps(self._host))
        self._fit_memory()
        self._obey_host()
        self._hold_jobs()
        self._schedule()
        running = [job for job in self._jobs.values() if job.on]
        used = {job.own["cgroup"]: self._systemd.now(job.own["cgroup"]) for job in running}
        # Docker builds count as ours while a job of ours runs. Their groups are read also without one, because
        # Docker's service has the time of weeks when a job starts.
        threads = self._busy_threads({group: seconds for group, (seconds, _) in used.items()} | self._systemd.builds())
        return {"jobs": [{name: job[name] for name in ("id", "title", "person", "end", "state")} for job in running],
                "waiting": sum(job["state"] == QUEUED for job in self._jobs.values()),
                "threads": round(threads, 1) if running else 0.0, "memory": sum(held for _, held in used.values())}

    def _busy_threads(self, cpu):
        """The busy threads since the last call. Each group counts for itself, because a job or a build can come or go."""
        now = self._ticks()
        before, self._host_cpu = self._host_cpu, (now, cpu)
        if not before or now <= before[0]:
            return 0
        return sum(max(0, seconds - before[1].get(group, 0)) for group, seconds in cpu.items()) / (now - before[0])

    def clear(self, who, reason):
        """Something more important needs this computer. Stop all jobs, and start none until agentd starts again."""
        self._cleared = who, reason
        self._obey_host()

    def is_clear(self):
        return not any(job.on for job in self._jobs.values())

    def _obey_host(self):
        """While somebody uses the computer: stop all jobs."""
        if self._cleared and not self._yields:
            who, reason = self._cleared
            for job in [job for job in self._jobs.values() if job.on and not job.ending]:
                self._act(job, "stop", who, reason)
                # Its start, with the variables of the person, is on no disk. So it cannot come back by itself.
                self._stop(job, f"{reason}. File it again")
            return
        if self.host_state() != "used":
            return
        reserved = self._mark["state"] == "reserved"
        for job in [job for job in self._jobs.values() if job.on and not job.ending]:
            self._give_way(job, self._mark["person"] if reserved else "Somebody at the computer", self._why_not_now())

    def _give_way(self, job, who, reason):
        """Stop a job that did nothing wrong. It waits in the line again and starts from the beginning."""
        stays_away = job.own["stays_away"]
        if stays_away:
            reason += f". It does not come back by itself, because {stays_away}. File it again"
        else:
            job.own["tries"] += 1
            reason += f". The job is back in the line, and starts from the beginning (try {job.own['tries']})"
        self._act(job, "stop", who, reason)
        self._stop(job, reason, again=not stays_away)

    def _fit_memory(self):
        """Keep all jobs together below what the computer can spare."""
        limit = self._host["max_memory"]
        self._memory = min(self._whole_memory, limit or self._whole_memory)
        running = sorted((job for job in self._jobs.values() if job.on), key=lambda job: (job["started_at"], job.number))
        if limit is None:
            return
        if running and self._systemd.memory_of_all() > CLOSE * limit:
            # The limit stays as it is until the newest job is gone. Else the kernel ends the largest process.
            if not any(job.ending for job in running):
                newest = running[-1]
                # With its old number, it would start again at once, and stop again.
                newest["needs"]["memory"] = max(newest["needs"]["memory"], self._systemd.now(newest.own["cgroup"])[1])
                self._give_way(newest, "lhre", f"{self.name} can spare {contract.size(limit)} now, and this job came last")
        elif self._limit is None or not self._limit <= limit <= self._limit * (1 + SAME):
            self._systemd.limit_all(limit)
            self._limit = limit

    # The way back into the line

    def _again_file(self, number):
        return self._folder / "again" / f"{number}.json"

    def _keep_start(self, job, start):
        """Keep the start of a waiting job on the disk, so that it waits on after a restart of the machine.

        Secrets never go there. A computer that people sit at has one account for all of them, and its Linux
        environment is off while they work. So there, the start stays until the job has ended.
        """
        name = not_for_a_disk(start["command"], start["env"])
        if name:
            job.own["stays_away"] = f"{name} looks like a secret, and lhre keeps no secrets on a disk"
            if self._yields:
                self._warnings.append(f"{name} looks like a secret. Everybody at {self.name} can read it, because they share "
                                  "one account. And when somebody uses the computer, this job does not come back by itself.")
            return
        try:
            self._again_file(job.number).parent.mkdir(mode=0o700, exist_ok=True)
            write(self._again_file(job.number), json.dumps(start), 0o600)
            job.own["stays_away"] = None
        except OSError as error:
            job.own["stays_away"] = f"its start is not on the disk ({error})"

    def _put_back(self, job):
        """Ready to start one more time, with its number as the place in the line."""
        start = load(self._again_file(job.number))
        self._systemd.forget(job.number)
        self._systemd.file(job.number, job.own["uid"], job.own["gid"], {**start, "try": job.own["tries"]})
        job.start_over(self._systemd.boot_id)
        job.own["offset"] = untrusted.size(self._log(job))  # The next try counts for itself.
        self._line_is_old = True
        self._told_to_stop.discard(job.number)
        self._save(job)

    def _environment_was_off(self, job):
        """After a start of the machine or of the Linux environment: True if this job goes on, in the line.

        What ran on a machine without people is lost. Half of its work is done, and only its owner knows which half.
        """
        if (job.on and not self._yields) or load(self._again_file(job.number)) is None:
            return False
        if job.on:
            job.own["tries"] += 1
            self._act(job, "stop", "lhre", f"{self.name} switched its Linux environment off. The job is back in the line, "
                                          f"and starts from the beginning (try {job.own['tries']})")
            self._put_back(job)
        else:
            notes = job["notes"]
            self._put_back(job)
            job.record["notes"] = notes  # It did not start before, so it gave no way.
            self._save(job)
        return True
