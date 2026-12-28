"""
Sim time for messages read back from a bag, for the gate and fault scorers.

A bag stores when the recorder received each message, on its wall clock.
The sim runs at a fraction of real time (0.05 to 0.15x on the FMU plant), so
wall seconds are not sim seconds, and a stall in /clock delivery is wall time
the sim never ran. A message with a header carries its own sim time, and that
is used. One without (String, Bool, DiagnosticStatus) is placed between the
/clock samples received either side of it, and takes the last sample's value
past the end; nothing is ever carried forward by wall time.

Plain Python, like reference_lap.py: the node does not use it.
"""

import bisect

# A stamp this far outside the recorded clock is on another clock (a node
# that stamps wall time), so the message is placed by /clock instead.
STAMP_SLACK_S = 1.0

# In 519 gate and fault runs, the longest normal pause of /clock was 0.17 s. A slower
# computer had one of 0.34 s. The port lock fault of Fast DDS (#715) stopped it for 2 s.
MAX_CLOCK_PAUSE_S = 1.0


def _clock_samples(clock):
    """Return /clock as parallel wall and sim lists, both strictly ordered."""
    wall, sim = [], []
    for received, msg in sorted(clock, key=lambda sample: sample[0]):
        value = msg.clock.sec + msg.clock.nanosec * 1e-9
        if sim:
            # The scored timeline never runs backwards, even if /clock does.
            value = max(value, sim[-1])
            if received <= wall[-1]:
                sim[-1] = value
                continue
        wall.append(received)
        sim.append(value)
    return wall, sim


def clock_map(clock):
    """Return f(receive time) -> sim time from the recorded [(receive time, Clock)]."""
    if not clock:
        return lambda t: t
    return _interpolate(*_clock_samples(clock))


def _interpolate(wall, sim):
    def convert(t):
        i = bisect.bisect_right(wall, t)
        if i == 0:
            return sim[0]
        if i == len(wall):
            return sim[-1]
        share = (t - wall[i - 1]) / (wall[i] - wall[i - 1])
        return sim[i - 1] + share * (sim[i] - sim[i - 1])
    return convert


def clock_pause(topics):
    """
    Return the longest real time in s between two /clock messages from DRIVING on, or None.

    The topics have receive times, as read from the bag. None means that the bag has no
    /clock after DRIVING. A pause does not show in any sim time, but on the car it is real.
    """
    go = min((t for t, msg in topics.get('/lhr/mission/status', []) if msg.data == 'DRIVING'),
             default=None)
    if go is None:
        return None
    received = sorted(t for t, _ in topics.get('/clock', []))
    return max((b - a for a, b in zip(received, received[1:]) if b > go), default=None)


def header_stamp(msg):
    """Return msg's header stamp in seconds, or None if it has no header or a zero stamp."""
    stamp = getattr(getattr(msg, 'header', None), 'stamp', None)
    if stamp is None:
        return None
    seconds = stamp.sec + stamp.nanosec * 1e-9
    return seconds if seconds > 0.0 else None


def on_sim_time(topics):
    """
    Return {topic: [(sim time, msg)]} for a bag read as {topic: [(receive time, msg)]}.

    Each topic comes back in sim-time order. A bag without /clock has no sim
    time to put headers against, so it keeps its receive times throughout,
    one time base for every topic.
    """
    clock = topics.get('/clock', [])
    if not clock:
        return {topic: sorted(samples, key=lambda sample: sample[0])
                for topic, samples in topics.items()}
    wall, sim = _clock_samples(clock)
    to_sim = _interpolate(wall, sim)
    low, high = sim[0] - STAMP_SLACK_S, sim[-1] + STAMP_SLACK_S
    out = {}
    for topic, samples in topics.items():
        timed = []
        for received, msg in samples:
            stamp = header_stamp(msg)
            if stamp is None or not low <= stamp <= high:
                stamp = to_sim(received)
            timed.append((stamp, msg))
        out[topic] = sorted(timed, key=lambda sample: sample[0])
    return out
