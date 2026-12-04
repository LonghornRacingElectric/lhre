"""
Fake port adapters for the parity harness tests.

Each "implementation" is plain Python, so the tests exercise the harness
itself: lockstep replay, timer ticks, tolerances and the command line.
"""


class _Doubler:
    """Outputs twice each value, plus an offset, as one would-be port."""

    def __init__(self, offset=0.0, skip_every=0):
        self.offset = offset
        self.skip_every = skip_every
        self.fed = 0
        self.stamps = []

    def feed(self, name, data, stamp_ns):
        self.fed += 1
        self.stamps.append(stamp_ns)
        if self.skip_every and self.fed % self.skip_every == 0:
            return None
        return {'value': 2.0 * data + self.offset, 'count': self.fed}


class Doubling:
    """Python and C++ agree to ``offset`` (a parameter, default exact)."""

    inputs = {'value': '/value'}
    tick_period_ns = None

    def __init__(self, params):
        self.offset = float(params.get('offset', 0.0))
        self.skip_every = int(params.get('skip_every', 0))
        self.made = []

    def decode(self, name, msg):
        return msg.data

    def python(self):
        self.made.append(_Doubler())
        return self.made[-1]

    def cpp(self):
        self.made.append(_Doubler(self.offset, self.skip_every))
        return self.made[-1]


class Picky(Doubling):
    """Decodes like a node that skips negative values, as one skips bad clouds."""

    def decode(self, name, msg):
        if msg.data < 0:
            raise ValueError(f'negative value {msg.data}')
        return msg.data


class NamedDoubling(Doubling):
    """Doubling for a node called ``doubling``, so --params picks its block."""

    node_name = 'doubling'


class _Broken:
    def feed(self, name, data, stamp_ns):
        raise TypeError('a core bug')


class Crashing(Doubling):
    """A C++ side that raises something no harness error list expects."""

    def cpp(self):
        return _Broken()


class _Accumulator:
    """Sums what it is fed and reports the sum on each tick, like a timed node."""

    def __init__(self, scale=1.0):
        self.scale = scale
        self.total = 0.0
        self.ticks = []
        self.totals_at_ticks = []

    def feed(self, name, data, stamp_ns):
        self.total += data
        return None

    def tick(self, stamp_ns):
        self.ticks.append(stamp_ns)
        self.totals_at_ticks.append(self.total)
        return {'total': self.total * self.scale, 'stamp_ns': stamp_ns}


class Ticking:
    """A timer-driven node with a 100 ms period; ``scale`` breaks the C++ side."""

    inputs = {'value': '/value'}
    tick_period_ns = 100_000_000

    def __init__(self, params):
        self.scale = float(params.get('scale', 1.0))
        self.made = []

    def decode(self, name, msg):
        return msg.data

    def python(self):
        self.made.append(_Accumulator())
        return self.made[-1]

    def cpp(self):
        self.made.append(_Accumulator(self.scale))
        return self.made[-1]
