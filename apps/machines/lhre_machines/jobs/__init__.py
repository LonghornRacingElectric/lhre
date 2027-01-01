"""The queue and the jobs of one machine. CONTRACT.md has the rules."""

from lhre_machines.jobs.queue import Queue
from lhre_machines.jobs.systemd import Systemd

__all__ = ["Queue", "Systemd"]
