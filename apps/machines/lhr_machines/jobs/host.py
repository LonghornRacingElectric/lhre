"""A computer that people sit at (Beam): what its screens say, and what the jobs do then.

CONTRACT.md, "A computer that people sit at", has the states. The rule behind all of it: no job runs
without the notice on the screens. So silence counts as a person.
"""

import json

from lhr_machines.contract import QUEUED
from lhr_machines.jobs.filing import Refused, secret_in
from lhr_machines.jobs.store import write

STATES = ("used", "asking", "free", "hold")
SILENT_HOLD, SILENT_USED = 20, 60  # seconds without a word
CLOSE = 0.98  # of the memory. Above it, the kernel would soon end a process of its own choice
SAME = 0.02  # a smaller rise of the limit is not worth a call to systemd


class Host:
    """A part of Queue, for a machine with `yields`. `_host` is the last call."""

    def _read_host(self):
        """The last call from before a restart of agentd, so that a restart does not freeze the jobs."""
        kept = self._run_folder / "host.json"
        if kept.exists():
            return json.loads(kept.read_text(encoding="utf-8"))
        return {"state": "hold", "at": self._clock(), "max_memory": None}

    def host_state(self):
        """What counts now: one of STATES, or None on a machine without people."""
        if not self._yields:
            return None
        silent = self._clock() - self._host["at"]
        if silent >= SILENT_USED:
            return "used"
        return "hold" if silent >= SILENT_HOLD else self._host["state"]

    def _why_not_now(self):
        """Why nothing runs on this computer now, or None."""
        if self.host_state() in (None, "free"):
            return None
        if self._clock() - self._host["at"] >= SILENT_HOLD:
            return f"the program on the screens of {self.name} does not answer"
        return {"used": f"somebody uses {self.name}", "hold": f"somebody is at {self.name}",
                "asking": f"{self.name} asks if somebody still uses it"}[self._host["state"]]

    def _do_host(self, args, person, why, peer):
        if not self._yields:
            raise Refused(f"Nobody sits at {self.name}. This call is for a machine with `yields`.")
        if peer.uid != 0:
            raise Refused("Only root may say who is at the computer.")
        state, limit = args.get("state"), args.get("max_memory")
        if state not in STATES or not (limit is None or (type(limit) in (int, float) and limit > 0)):
            raise Refused(f"This says nothing about the computer: {args!r}")
        running = [job for job in self._jobs.values() if job.on]
        if state in ("hold", "used"):
            # Before any record, because a person waits for the computer.
            for job in running:
                if not job.ending:
                    self._systemd.freeze(job.own["cgroup"], True)
        self._host = {"state": state, "at": self._clock(), "max_memory": limit and int(limit)}
        write(self._run_folder / "host.json", json.dumps(self._host))
        self._fit_memory()
        self._obey_host()
        self._hold_jobs()
        self._schedule()
        running = [job for job in self._jobs.values() if job.on]
        used = [self._systemd.now(job.own["cgroup"]) for job in running]
        cpu, now = sum(seconds for seconds, _ in used), self._clock()
        before, self._host_cpu = self._host_cpu, (now, cpu)
        threads = (cpu - before[1]) / (now - before[0]) if before and now > before[0] else 0
        return {"jobs": [{name: job[name] for name in ("id", "title", "person", "end", "state")} for job in running],
                "waiting": sum(job["state"] == QUEUED for job in self._jobs.values()),
                "threads": round(max(0, threads), 1), "memory": sum(held for _, held in used)}

    def _obey_host(self):
        """While somebody uses the computer: stop all jobs."""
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
                self._give_way(newest, "lhr", f"{self.name} can spare {limit / 1e9:.0f} GB now, and this job came last")
        elif self._limit is None or not self._limit <= limit <= self._limit * (1 + SAME):
            self._systemd.limit_all(limit)
            self._limit = limit

    # The way back into the line

    def _again_file(self, number):
        return self._folder / "again" / f"{number}.json"

    def _keep_start(self, job, start):
        """Keep the start of a job on the disk, because the Linux environment is off while people work.

        Secrets never go there. The computer has one account for all people.
        """
        secret = secret_in(start["command"], start["env"])
        if secret:
            job.own["stays_away"] = f"{secret} looks like a secret, and lhr keeps no secrets on a disk"
            self._warnings.append(f"{secret} looks like a secret. Everybody at {self.name} can read it, because they share "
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
        start = json.loads(self._again_file(job.number).read_text(encoding="utf-8"))
        self._systemd.forget(job.number)
        self._systemd.file(job.number, job.own["uid"], job.own["gid"], {**start, "try": job.own["tries"]})
        job.start_over(self._systemd.boot_id)
        self._told_to_stop.discard(job.number)
        self._save(job)

    def _environment_was_off(self, job):
        """After a start of the Linux environment: True if this job goes on, in the line."""
        if not self._again_file(job.number).exists():
            return False
        if job.on:
            job.own["tries"] += 1
            self._act(job, "stop", "lhr", f"{self.name} switched its Linux environment off. The job is back in the line, "
                                          f"and starts from the beginning (try {job.own['tries']})")
            self._put_back(job)
        else:
            notes = job["notes"]
            self._put_back(job)
            job.record["notes"] = notes  # It did not start before, so it gave no way.
            self._save(job)
        return True
