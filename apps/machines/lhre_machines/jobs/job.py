"""One job in the memory of agentd."""

from lhre_machines.contract import PAUSED, QUEUED, RUNNING, STARTING, UNKNOWN_END, new_job


class Job:
    """A record, and in `own` what only this machine needs to know. Both are plain JSON."""

    def __init__(self, number, record, own):
        # A job can be older than this agentd, and then it does not have the newest fields.
        self.number, self.record, self.own = number, record, {**NOT_OURS, **FRESH, **own}

    def __getitem__(self, name):
        return self.record[name]

    @property
    def on(self):
        """It has processes now."""
        return self["state"] in (STARTING, RUNNING, PAUSED)

    @property
    def ending(self):
        """A stop is on its way, or the main process is gone. Never freeze it now: it could not end."""
        return bool(self.own["stop"] or self.own["over"])

    @property
    def followed(self):
        """It stays where somebody else started it: a container or a service."""
        return self.own["instance"] is not None

    @property
    def can_freeze(self):
        """False for the service of somebody else. `Systemd.freeze` says why."""
        return not self.own["cgroup"].endswith(".service")

    @property
    def exclusive(self):
        return self["needs"]["exclusive"]

    @property
    def spare(self):
        return self["needs"]["spare"]

    def start_over(self, boot_id):
        """Back in the line, as if it had never started. The log goes on, so its place in `own` stays."""
        fresh = new_job()
        self.record.update({name: fresh[name] for name in (
            "started_at", "ended_at", "exit_code", "steps", "units", "used", "other_load", "result", "reason")})
        notes = dict.fromkeys([*(note for note in self["notes"] if note != "stalled"), "gave_way"])
        self.record.update(state=QUEUED, boot_id=boot_id, notes=list(notes))
        if self["end"]["kind"] == "estimate":
            self.record["end"] = dict(UNKNOWN_END)
        self.own.update(FRESH, other=[0, 0, 0])


# What `own` says about work that ran before `lhre` knew it.
NOT_OURS = dict.fromkeys(("process", "container", "instance", "moves", "shell"))
# What `own` says about one run of a job. Its times are seconds since the start of the machine
# (`Queue._ticks`), because somebody can set the clock while a job runs.
FRESH = {"in_line": False, "held": None, "give_way_at": None, "paused_at": None, "paused": 0, "parallel": None, "stop": None,
         "began": None, "mark_at": None,
         "again": False, "gone_at": None, "over": None, "cpu": None, "other": [0, 0, 0], "out_of_memory": 0}
