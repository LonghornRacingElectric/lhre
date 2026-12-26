"""What the page of the operator sends, checked before the car sees it. No ROS."""

import json
import math
from typing import NamedTuple, Optional

# 30 years. A larger time does not fit in a ROS stamp.
MAX_TIME_MS = 1e12


class Message(NamedTuple):
    """One message of the page. Without a command, it only shows that the page is there."""

    time_ms: float  # on the clock of the page, which has its own zero
    speed: Optional[float] = None  # m/s
    steer: Optional[float] = None  # rad, positive is left


def _number(value) -> bool:
    # A bool is an int in Python, and json reads NaN and Infinity.
    return type(value) in (int, float) and math.isfinite(value)


def parse(text) -> Optional[Message]:
    """Return the message, or None for a text that is not one."""
    try:
        fields = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(fields, dict):
        return None
    time_ms = fields.get('t')
    if not _number(time_ms) or not 0 <= time_ms < MAX_TIME_MS:
        return None
    if 'speed' not in fields and 'steer' not in fields:
        return Message(time_ms)
    speed, steer = fields.get('speed'), fields.get('steer')
    # Half a command is no command.
    if not _number(speed) or not _number(steer):
        return None
    return Message(time_ms, float(speed), float(steer))
