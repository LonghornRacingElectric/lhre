"""A ROS domain that no node uses, for the tests that start nodes."""

import contextlib
from pathlib import Path

import domain_coordinator
import pytest


@pytest.fixture
def new_domain(monkeypatch):
    """
    Give the node a domain with no ports, and return the numbers that its ports can have.

    A node opens a port that is there with the size that it has. The port can come from
    a node without the profile that still runs, or that somebody killed.
    """
    with contextlib.ExitStack() as reserved:
        ports = [None]
        while ports:
            domain = reserved.enter_context(domain_coordinator.domain_id())
            first = 7400 + 250 * domain  # The rule for port numbers in DDS.
            numbers = range(first, first + 250)
            ports = [port for port in numbers
                     if Path(f'/dev/shm/fastrtps_port{port}').exists()]
        monkeypatch.setenv('ROS_DOMAIN_ID', str(domain))
        yield numbers
