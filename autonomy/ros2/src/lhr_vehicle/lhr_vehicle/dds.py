"""Repair three faults of Fast DDS in the processes of a launch (README.md, "DDS port locks")."""

import os
from pathlib import Path

from ament_index_python.packages import get_package_prefix
from launch.actions import SetEnvironmentVariable


def keep_port_locks():
    """
    Return the launch action that repairs each process that starts after it.

    Without it, a node that crashes can block the nodes that send to it, for 2 s or for good.
    """
    library = Path(get_package_prefix('lhr_vehicle')) / 'lib' / 'liblhr_dds_port_lock.so'
    if not library.is_file():
        # The loader only prints a line for a missing library, and the nodes run without it.
        raise FileNotFoundError(f'{library} is missing: build lhr_vehicle again')
    others = os.environ.get('LD_PRELOAD')
    return SetEnvironmentVariable(
        'LD_PRELOAD', f'{library}:{others}' if others else str(library))
