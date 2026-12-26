"""
Check that a C++ core still gives the outputs it gave before (ADR-020).

An adapter feeds one node's core from bag messages. The harness replays bags
through the core: every message in record order, and if the node has a timer,
ticks at simulated times between messages. ``record`` keeps every output, and
a later build's ``run`` compares its own outputs with them, field by field
within tolerances. Nothing depends on wall-clock time, so a run gives the
same answer every time.

An adapter is a class like this one::

    class Adapter:
        inputs = {'points': '/lhr/lidar/points'}  # input name: bag topic
        tick_period_ns = None                     # the node's timer, or None
        node_name = 'range_count'                 # picks its --params block
        optional_inputs = ()                      # inputs a bag may lack

        def __init__(self, params): ...           # the node's parameters
        def decode(self, name, msg): ...          # message to core input
        def core(self): ...                       # a fresh C++ core

A core has ``feed(name, data, stamp_ns)`` and, if the adapter has a timer,
``tick(stamp_ns)``, each returning that step's output or None. ``decode``
is Python, so the comparison covers the core, not the shell's message
decoding, which the shell's own tests cover. Outputs are plain data: dicts,
lists, tuples, numbers, strings, None and NumPy arrays.

A test can't keep every output of a run in git. ``fingerprint`` reduces them
to a sum for each few values and some hashes, and ``check_golden`` compares
those with a golden file.

Run it as ``ros2 run lhr_cpp parity``; ``--help`` lists the options.
"""

import argparse
import copy
import dataclasses
import hashlib
import importlib
import json
import math
import numbers
import os
import pathlib
import random
import re
import sys
import traceback
import typing

from lhr_cpp import bags
import numpy as np
import yaml


@dataclasses.dataclass(frozen=True)
class Tolerance:
    """How far two floats may differ: ``|old - new| <= absolute + relative * |old|``."""

    absolute: float = 0.0
    relative: float = 0.0

    def allows(self, reference, output):
        """Return whether ``output`` is close enough to ``reference``."""
        if math.isnan(reference) or math.isnan(output):
            return math.isnan(reference) and math.isnan(output)
        if math.isinf(reference) or math.isinf(output):
            return reference == output
        return abs(reference - output) <= self.absolute + self.relative * abs(reference)


def _normalize(path):
    """Turn list indices into ``[*]``, so one tolerance covers every element."""
    return re.sub(r'\[\d+\]', '[*]', path)


class Tolerances:
    """
    Float tolerances by output field, exact unless a package says otherwise.

    Field paths look like ``cones[*].x``: dict keys joined by dots and list
    indices written ``[*]``. A field takes the tolerance of the longest path
    that is it or contains it, else the default.
    """

    def __init__(self, default=None, fields=None):
        self.default = default if default is not None else Tolerance()
        self.fields = dict(fields or {})

    @classmethod
    def from_dict(cls, spec):
        """
        Build from ``{'default': {...}, 'fields': {path: {...}}}``.

        Each tolerance is ``{'abs': ..., 'rel': ...}``; a missing key is 0.
        """
        def tolerance(entry):
            unknown = set(entry) - {'abs', 'rel'}
            if unknown:
                raise ValueError(f'unknown tolerance keys {sorted(unknown)}; use abs and rel')
            return Tolerance(float(entry.get('abs', 0.0)), float(entry.get('rel', 0.0)))

        spec = spec or {}
        unknown = set(spec) - {'default', 'fields'}
        if unknown:
            raise ValueError(
                f'unknown tolerance sections {sorted(unknown)}; use default and fields')
        return cls(tolerance(spec.get('default') or {}),
                   {path: tolerance(entry) for path, entry in (spec.get('fields') or {}).items()})

    @classmethod
    def from_yaml(cls, path):
        """Read a tolerances file (the format of from_dict)."""
        return cls.from_dict(yaml.safe_load(pathlib.Path(path).read_text()))

    def for_path(self, path):
        """Return the tolerance for one field."""
        normalized = _normalize(path)
        best = None
        for key in self.fields:
            if normalized == key or normalized.startswith((key + '.', key + '[')):
                if best is None or len(key) > len(best):
                    best = key
        return self.fields[best] if best is not None else self.default


def _number(value):
    """Return a plain int or float for a number, None for anything else."""
    if isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, np.generic):
        value = value.item()
    return value if isinstance(value, numbers.Real) else None


def _same_kind(reference, output, kinds):
    return isinstance(reference, kinds) and isinstance(output, kinds)


class _Comparison:
    """One output pair, compared field by field."""

    def __init__(self, tolerances):
        self.tolerances = tolerances
        self.problems = []
        self.max_error = {}

    def _problem(self, path, detail, reference, output):
        self.problems.append((path or '(output)', detail, reference, output))

    def _error(self, path, error):
        key = _normalize(path) or '(output)'
        self.max_error[key] = max(self.max_error.get(key, 0.0), error)

    def compare(self, reference, output, path=''):
        if isinstance(reference, np.ndarray) or isinstance(output, np.ndarray):
            self._arrays(np.asarray(reference), np.asarray(output), path)
        elif isinstance(reference, dict) and isinstance(output, dict):
            if set(reference) != set(output):
                self._problem(path, f'keys differ: only the reference has '
                                    f'{sorted(set(reference) - set(output))}, only this run has '
                                    f'{sorted(set(output) - set(reference))}', reference, output)
                return
            for key in reference:
                self.compare(reference[key], output[key], f'{path}.{key}' if path else str(key))
        elif isinstance(reference, (list, tuple)) and isinstance(output, (list, tuple)):
            if len(reference) != len(output):
                self._problem(path, f'length {len(reference)} in the reference, '
                                    f'{len(output)} in this run', reference, output)
                return
            for index, (p, c) in enumerate(zip(reference, output, strict=True)):
                self.compare(p, c, f'{path}[{index}]')
        elif _number(reference) is not None and _number(output) is not None:
            self._numbers(_number(reference), _number(output), path)
        elif _same_kind(reference, output, (bool, np.bool_)) or _same_kind(reference, output, str):
            # An adapter can give NumPy's bool and str where the reference has
            # Python's: equal values of either kind match.
            if reference != output:
                self._problem(path, 'values differ', reference, output)
        elif type(reference) is not type(output) or reference != output:
            self._problem(path, 'values differ', reference, output)

    def _numbers(self, reference, output, path):
        if isinstance(reference, numbers.Integral) and isinstance(output, numbers.Integral):
            if reference != output:
                self._problem(path, 'integers differ', reference, output)
            return
        reference, output = float(reference), float(output)
        if math.isfinite(reference) and math.isfinite(output):
            self._error(path, abs(reference - output))
        tolerance = self.tolerances.for_path(path)
        if not tolerance.allows(reference, output):
            self._problem(path, f'differ by {abs(reference - output):.3g}, allowed '
                                f'{tolerance.absolute:.3g} + {tolerance.relative:.3g} relative',
                          reference, output)

    def _arrays(self, reference, output, path):
        # JSON keeps no shape for an array without elements.
        if not reference.size and not output.size:
            return
        if reference.shape != output.shape:
            self._problem(path, f'shape {reference.shape} in the reference, {output.shape} in '
                                'this run', reference, output)
            return
        if reference.dtype.kind in 'fc' or output.dtype.kind in 'fc':
            p, c = reference.astype(float), output.astype(float)
            finite = np.isfinite(p) & np.isfinite(c)
            if finite.any():
                self._error(path, float(np.max(np.abs(p[finite] - c[finite]))))
            tolerance = self.tolerances.for_path(path)
            close = np.isclose(c, p, rtol=tolerance.relative, atol=tolerance.absolute,
                               equal_nan=True)
            if not close.all():
                first = tuple(int(i) for i in np.argwhere(~close)[0])
                self._problem(f'{path}{list(first)}',
                              f'{int((~close).sum())} of {close.size} elements outside '
                              f'{tolerance.absolute:.3g} + {tolerance.relative:.3g} relative',
                              p[first], c[first])
        elif not np.array_equal(reference, output):
            self._problem(path, 'arrays differ', reference, output)


def compare(reference, output, tolerances=None):
    """
    Compare one output pair; return the problems as (path, detail, reference, output).

    For a package's own tests: ``assert not compare(reference, output)``.
    """
    comparison = _Comparison(tolerances or Tolerances())
    comparison.compare(reference, output)
    return comparison.problems


def _short(value, limit=200):
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + '...'


@dataclasses.dataclass
class Report:
    """What a comparison covered and what differed."""

    bags: list
    messages: int = 0
    ticks: int = 0
    outputs: int = 0
    mismatched: int = 0
    skipped: int = 0
    problems: list = dataclasses.field(default_factory=list)
    skips: list = dataclasses.field(default_factory=list)
    max_error: dict = dataclasses.field(default_factory=dict)

    @property
    def passed(self):
        """Whether something was compared and nothing differed."""
        return self.outputs > 0 and self.mismatched == 0

    def summary(self):
        """Return a few lines for a terminal or a PR."""
        verdict = 'PASS' if self.passed else 'FAIL'
        lines = [f'{verdict}: {self.outputs} outputs compared from {self.messages} messages'
                 f' and {self.ticks} timer ticks in {len(self.bags)} bag(s),'
                 f' {self.mismatched} differ']
        if self.outputs == 0:
            lines.append('  nothing was compared: neither run produced an output')
        if self.skipped:
            first = self.skips[0]
            lines.append(f'  {self.skipped} messages skipped, refused by the decoder as the'
                         f" node would; first {first['source']} at {first['stamp_ns']} ns in"
                         f" {first['bag']}: {first['reason']}")
        for path, error in sorted(self.max_error.items()):
            lines.append(f'  max |reference - output| {path}: {error:.3g}')
        for problem in self.problems:
            lines.append(f"  output {problem['number']} ({problem['source']} at"
                         f" {problem['stamp_ns']} ns in {problem['bag']}): {problem['path']}"
                         f" {problem['detail']}; reference {problem['reference']}, this run"
                         f" {problem['output']}")
        if self.mismatched > len(self.problems):
            lines.append(f'  ...and {self.mismatched - len(self.problems)} more differing outputs')
        return '\n'.join(lines)

    def to_dict(self):
        """Return the report as JSON-ready data."""
        data = dataclasses.asdict(self)
        data['passed'] = self.passed
        return data


def _compare_step(report, tolerances, step, reference, output, max_problems):
    report.outputs += 1
    if reference is None or output is None:
        who = 'the reference' if output is None else 'this run'
        problems = [('(output)', f'only {who} produced an output', reference, output)]
    else:
        comparison = _Comparison(tolerances)
        comparison.compare(reference, output)
        problems = comparison.problems
        for path, error in comparison.max_error.items():
            report.max_error[path] = max(report.max_error.get(path, 0.0), error)
    if not problems:
        return
    report.mismatched += 1
    for path, detail, expected, actual in problems[:3]:
        if len(report.problems) < max_problems:
            report.problems.append({
                'bag': report.bags[step.bag], 'number': report.outputs, 'source': step.source,
                'stamp_ns': step.stamp_ns, 'path': path, 'detail': detail,
                'reference': _short(expected), 'output': _short(actual)})


# The input name the harness reads /clock under in sim-time runs.
_CLOCK = '_clock'


class _Timer:
    """A node timer's deadlines: the first one period after it starts."""

    def __init__(self, period_ns):
        self.period = period_ns
        self.next = None

    def due(self, time_ns):
        """Return the deadlines up to ``time_ns`` not yet returned."""
        if not self.period:
            return []
        if self.next is None:
            self.next = time_ns + self.period
        deadlines = []
        while self.next <= time_ns:
            deadlines.append(self.next)
            self.next += self.period
        return deadlines


def replay_events(adapter, bag, sim_time=False, budget=None):
    """
    Yield one bag's steps in the order a node would see them.

    Each step is ``('tick', stamp_ns)`` or ``('feed', name, msg, stamp_ns)``,
    with the message undecoded. By default time is the bag's record time: a
    timer first ticks one period after the bag's first message and keeps
    ticking up to its last message. With ``sim_time``, as for a node with
    use_sim_time on a gate bag, time is the bag's /clock: each message is
    stamped with the latest clock, and a timer first ticks one period after
    the first clock and then whenever the clock passes its next deadline.
    ``budget`` caps the messages fed. The parity and timing harnesses both
    replay through this, so they see the same steps. Raises ValueError if the
    bag lacks the topic of an input not in the adapter's ``optional_inputs``,
    or /clock.
    """
    timer = _Timer(getattr(adapter, 'tick_period_ns', None))
    topics = dict(adapter.inputs)
    if sim_time:
        topics[_CLOCK] = '/clock'
    now = 0
    fed = 0
    optional = getattr(adapter, 'optional_inputs', ())
    for name, msg, stamp in bags.read_topics(bag, topics, optional):
        if name == _CLOCK:
            now = msg.clock.sec * 1_000_000_000 + msg.clock.nanosec
            for deadline in timer.due(now):
                yield ('tick', deadline)
            continue
        if budget is not None and fed >= budget:
            return
        if sim_time:
            stamp = now
        else:
            for deadline in timer.due(stamp):
                yield ('tick', deadline)
        fed += 1
        yield ('feed', name, msg, stamp)


class Step(typing.NamedTuple):
    """One replay step that gave an output. ``index`` counts every step of the run."""

    index: int
    bag: int
    source: str
    stamp_ns: int
    output: object


@dataclasses.dataclass
class Recording:
    """The outputs of one replay, and what it was fed."""

    bags: list
    messages: int = 0
    ticks: int = 0
    skipped: int = 0
    skips: list = dataclasses.field(default_factory=list)
    steps: list = dataclasses.field(default_factory=list)

    def outputs(self):
        """Return the outputs alone, in order."""
        return [step.output for step in self.steps]

    def save(self, path):
        """Write the recording as JSON. Floats keep every bit."""
        pathlib.Path(path).write_text(json.dumps(
            {**vars(self), 'steps': [step._asdict() for step in self.steps]}, default=_plain))

    @classmethod
    def load(cls, path):
        """Read what ``save`` wrote."""
        data = json.loads(pathlib.Path(path).read_text())
        try:
            return cls(**{**data, 'steps': [Step(**step) for step in data['steps']]})
        except (KeyError, TypeError):
            raise ValueError(f'{path} is not a recording from --record') from None


def _plain(value):
    """Turn NumPy values into what JSON can hold."""
    if isinstance(value, (np.ndarray, np.generic)):
        return value.tolist()
    raise TypeError(f'an output holds a {type(value).__name__}, which is not plain data')


def _text_keys(value):
    """Give each dict key the text that ``save`` gives it, such as "7" for a cone id."""
    if isinstance(value, dict):
        return {key if isinstance(key, str) else json.dumps(key): _text_keys(held)
                for key, held in value.items()}
    if isinstance(value, (list, tuple)):
        return [_text_keys(held) for held in value]
    return value


def record(adapter, bag_paths, limit=None, max_skips=20, sim_time=False):
    """
    Replay bags through an adapter's core and return its outputs.

    Each bag starts a fresh core, as a node restart would; the steps and
    their times are replay_events'. ``limit`` caps the messages read across
    all bags. Raises ValueError if a bag lacks a required input topic, or
    /clock with ``sim_time``.
    """
    recording = Recording(bags=[str(path) for path in bag_paths])
    index = 0
    for bag_index, bag in enumerate(bag_paths):
        core = adapter.core()
        budget = None if limit is None else limit - recording.messages
        for index, step in enumerate(replay_events(adapter, bag, sim_time, budget), index + 1):
            if step[0] == 'tick':
                source, stamp = step
                recording.ticks += 1
                output = core.tick(stamp)
            else:
                _, source, msg, stamp = step
                recording.messages += 1
                try:
                    data = adapter.decode(source, msg)
                except ValueError as error:
                    # The adapter rejects this input before the core sees it.
                    recording.skipped += 1
                    if len(recording.skips) < max_skips:
                        recording.skips.append({'bag': str(bag), 'source': source,
                                                'stamp_ns': stamp, 'reason': str(error)})
                    continue
                output = core.feed(source, data, stamp)
            if output is not None:
                # A core may reuse what it returns, so keep a copy.
                recording.steps.append(
                    Step(index, bag_index, source, stamp, copy.deepcopy(output)))
    return recording


def run(adapter, bag_paths, reference, tolerances=None, limit=None, max_problems=20,
        sim_time=False):
    """
    Replay bags through an adapter's core and compare with an earlier recording.

    ``reference`` is the Recording of the same bags, parameters and options.
    Raises ValueError if it was fed other steps, because its outputs then say
    nothing about this core, and for the same reasons as ``record``.
    """
    new = record(adapter, bag_paths, limit, max_problems, sim_time)
    fed = (len(reference.bags), reference.messages, reference.ticks)
    if fed != (len(new.bags), new.messages, new.ticks):
        raise ValueError(
            f'the reference has {fed[0]} bag(s), {fed[1]} messages and {fed[2]} ticks, and this '
            f'run {len(new.bags)}, {new.messages} and {new.ticks}: record it from the same bags, '
            'parameters and options')
    report = Report(bags=new.bags, messages=new.messages, ticks=new.ticks, skipped=new.skipped,
                    skips=new.skips)
    before = {step.index: step for step in reference.steps}
    after = {step.index: step for step in new.steps}
    for index in sorted(before.keys() | after.keys()):
        old, now = before.get(index), after.get(index)
        _compare_step(report, tolerances or Tolerances(), now or old,
                      old and _text_keys(old.output), now and _text_keys(now.output), max_problems)
    return report


# A golden file keeps one weighted sum for each block of this many values.
BLOCK = 32


def _signed_weights(count=1024):
    """
    Return random weights from 0.5 to 1 in size, half of them negative.

    In a plain sum, two swapped values would cancel, and so would an error that
    has the opposite sign on the other side of a circle.
    """
    draw = random.Random(382)
    values = [draw.random() for _ in range(count)]
    return np.array([0.5 + value if value < 0.5 else -value for value in values])


_WEIGHTS = _signed_weights()


class _Field:
    """What a fingerprint keeps of one field."""

    def __init__(self):
        self.count = 0
        self.places, self.floats, self.outputs = [], [], []
        self.exact = hashlib.sha256()

    def add(self, value, output=0):
        """Add the next value of the field, which output number ``output`` holds."""
        number = _number(value)
        if number is None or isinstance(number, numbers.Integral) or not math.isfinite(number):
            if isinstance(value, (bool, np.bool_)):
                number = bool(value)
            self.exact.update(f'{self.count}:{value if number is None else number};'.encode())
        else:
            self.places.append(self.count)
            self.floats.append(number)
            self.outputs.append(output)
        self.count += 1

    def blocks(self, tolerance=None):
        """Return each block's sum, and how far it may move if each value may by tolerance."""
        places, values = np.array(self.places), np.array(self.floats)
        weights, block = _WEIGHTS[places % len(_WEIGHTS)], places // BLOCK
        size = (self.count - 1) // BLOCK + 1
        sums = np.bincount(block, weights * values, size)
        if tolerance is None:
            return sums, None
        room = tolerance.absolute + tolerance.relative * np.abs(values)
        return sums, np.bincount(block, np.abs(weights) * room, size)

    def summary(self):
        entry = {'count': self.count}
        if self.floats:
            entry['sums'] = [float(f'{value:.13g}') for value in self.blocks()[0]]
        if len(self.floats) < self.count:
            entry['exact'] = self.exact.hexdigest()[:16]
        return entry

    def moved(self, reference, tolerance):
        """Say which blocks are not the ones of a golden file, or return None."""
        sums, room = self.blocks(tolerance)
        reference = np.array(reference)
        # The golden file rounds its sums to 13 digits.
        outside = np.flatnonzero(np.abs(sums - reference) > room + 1e-12 * np.abs(reference))
        if not outside.size:
            return None
        first = int(outside[0])
        places = np.array(self.places)
        held = np.flatnonzero(places // BLOCK == first)
        outputs = f'{self.outputs[held[0]]} to {self.outputs[held[-1]]}' if held.size else 'none'
        return (f'{outside.size} of {len(sums)} blocks moved. The first has the values from '
                f'{first * BLOCK} on, of outputs {outputs}, and may move by {room[first]:.3g}',
                float(reference[first]), float(sums[first]))


def _fields(outputs):
    """Return a _Field for each field of a run's outputs, named as in Tolerances."""
    fields = {}

    def add(value, path, output):
        if isinstance(value, np.ndarray):
            value = value.tolist()
        if isinstance(value, dict):
            held(f'{path}.keys' if path else 'keys').add(
                ','.join(sorted(str(key) for key in value)), output)
            for key in value:
                add(value[key], f'{path}.{key}' if path else str(key), output)
        elif isinstance(value, (list, tuple)):
            held(f'{path}.length').add(len(value), output)
            for item in value:
                add(item, f'{path}[*]', output)
        else:
            held(path or '(output)').add(value, output)

    def held(path):
        return fields.setdefault(path, _Field())

    for index, output in enumerate(outputs):
        add(output, '', index)
    return dict(sorted(fields.items()))


def fingerprint(outputs):
    """
    Reduce a run's outputs to some numbers for each field.

    Every field, named as in Tolerances, gets its number of values. Floats
    give a weighted sum for each BLOCK of them, in the order of the run, so
    a wrong value moves the sum of its block and no other value hides it.
    Everything else gives a hash. A list also gives its lengths, as
    ``path.length``, and a dict its keys, as ``path.keys``.
    """
    return {path: field.summary() for path, field in _fields(outputs).items()}


# Goldens are recorded on one machine and checked on others, whose math
# library can round sin or atan2 the other way in the last bit.
GOLDEN_TOLERANCE = Tolerance(absolute=1e-9, relative=1e-9)

# To write the golden files and not check them, set this to the code that
# runs: its language or name, and its commit.
RECORD_GOLDEN = 'LHR_RECORD_GOLDEN'


def _write_golden(path, name, fields):
    """Write one entry of a golden file, with one line for each field."""
    recorded = os.environ[RECORD_GOLDEN]
    if not re.search(r'\b[0-9a-f]{8,40}\b', recorded):
        raise ValueError(f'{RECORD_GOLDEN}={recorded} names no commit: say which code gives these '
                         'outputs, such as "C++ at 1234abcd"')
    golden = json.loads(path.read_text()) if path.exists() else {}
    golden[name] = {'recorded': recorded, 'fields': fields}
    entries = []
    for key, entry in sorted(golden.items()):
        lines = ',\n'.join(f'   {json.dumps(field)}: {json.dumps(held)}'
                           for field, held in entry['fields'].items())
        entries.append(f' {json.dumps(key)}: {{\n  "recorded": {json.dumps(entry["recorded"])},\n'
                       f'  "fields": {{\n{lines}\n  }}\n }}')
    path.write_text('{\n' + ',\n'.join(entries) + '\n}\n')


def check_golden(path, name, outputs, tolerances=None):
    """
    Compare a run's fingerprint with entry ``name`` of a golden file.

    Returns the problems, as ``compare`` does. ``tolerances`` hold for each
    value, and GOLDEN_TOLERANCE is the least that any float gets. A single
    value that is wrong by more than twice BLOCK times its tolerance always
    shows.
    """
    path = pathlib.Path(path)
    actual = _fields(outputs)
    found = {field: held.summary() for field, held in actual.items()}
    if os.environ.get(RECORD_GOLDEN):
        _write_golden(path, name, found)
        return []
    golden = json.loads(path.read_text())
    if name not in golden:
        raise ValueError(f'{path} has no entry {name}; record it with {RECORD_GOLDEN}')
    golden = golden[name]['fields']
    tolerances = tolerances or Tolerances()

    def without_sums(fields):
        # A field that got or lost all its floats still differs in its keys.
        return {field: {key: held.get(key) if key != 'sums' else len(held['sums'])
                        for key in held} for field, held in fields.items()}

    problems = compare(without_sums(golden), without_sums(found))
    for field in golden.keys() & found.keys():
        if len(golden[field].get('sums', ())) != len(found[field].get('sums', ())):
            continue  # the comparison above says so
        if 'sums' in found[field]:
            tolerance = tolerances.for_path(field)
            moved = actual[field].moved(golden[field]['sums'], Tolerance(
                max(tolerance.absolute, GOLDEN_TOLERANCE.absolute),
                max(tolerance.relative, GOLDEN_TOLERANCE.relative)))
            if moved:
                problems.append((f'{field}.sums', *moved))
    return problems


def load_adapter(spec):
    """Import an adapter class from ``module:Class``."""
    module_name, _, class_name = spec.partition(':')
    if not class_name:
        raise ValueError(f'--adapter {spec}: use module:Class')
    return getattr(importlib.import_module(module_name), class_name)


def load_params(path, node_name=None):
    """
    Read node parameters from YAML, plain or in ROS parameter-file form.

    ``{ros__parameters: {...}}`` is unwrapped. In ``{node: {ros__parameters:
    {...}}}`` form, ``/**`` applies to every node and merges under the node's
    own block. With ``node_name`` (an adapter's ``node_name``) the block for
    that node is used, under any namespace, so a whole stack's file works; a
    file with blocks for other nodes but none for it raises ValueError.
    Without it, a file with blocks for several nodes raises. Running on
    another node's values, or on defaults, could pass on the wrong
    configuration.
    """
    if path is None:
        return {}
    data = yaml.safe_load(pathlib.Path(path).read_text()) or {}
    if 'ros__parameters' in data:
        return data['ros__parameters']
    wrapped = {key: value['ros__parameters'] for key, value in data.items()
               if isinstance(value, dict) and 'ros__parameters' in value}
    if not wrapped:
        return data
    if len(wrapped) != len(data):
        plain = sorted(set(data) - set(wrapped))
        raise ValueError(f'{path} mixes plain parameters ({", ".join(plain)}) with '
                         'ROS parameter blocks; use one form')
    params = dict(wrapped.pop('/**', None) or {})
    if node_name is not None:
        mine = [key for key in wrapped if key.rstrip('/').split('/')[-1] == node_name]
        if len(mine) > 1:
            raise ValueError(f'{path} has {len(mine)} blocks for {node_name}: '
                             f'{", ".join(sorted(mine))}')
        if wrapped and not mine:
            raise ValueError(f'{path} has no parameters for {node_name}, only for '
                             f'{", ".join(sorted(wrapped))}')
        wrapped = {key: wrapped[key] for key in mine}
    elif len(wrapped) > 1:
        raise ValueError(f'{path} has parameters for {", ".join(sorted(wrapped))}; '
                         "pass a file for this node only, or set the adapter's node_name")
    for node_params in wrapped.values():
        params.update(node_params or {})
    return params


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        prog='parity',
        description='Replay bags through a node core and compare every output with a '
                    'recording of an earlier build (ADR-020).')
    parser.add_argument('--adapter', required=True, help='the adapter, as module:Class')
    result = parser.add_mutually_exclusive_group(required=True)
    result.add_argument('--record', metavar='FILE', help='write the outputs here as JSON')
    result.add_argument('--reference', metavar='FILE',
                        help='compare the outputs with this file from --record')
    parser.add_argument('--bag', action='append', required=True,
                        help='a bag directory or .mcap file; repeat for more bags')
    parser.add_argument('--tolerances', help='YAML of float tolerances (default: exact)')
    parser.add_argument('--params', help="YAML of the node's parameters")
    parser.add_argument('--topic', action='append', default=[], metavar='NAME=TOPIC',
                        help='read input NAME from TOPIC instead of the adapter default')
    parser.add_argument('--sim-time', action='store_true',
                        help="use the bag's /clock as time, as a node with use_sim_time "
                             'would on a gate bag (default: record time)')
    parser.add_argument('--limit', type=int, help='stop after this many messages')
    parser.add_argument('--report', help='also write the full report here as JSON')
    return parser.parse_args(argv)


def main(argv=None):
    """Run the parity command line; return its exit code."""
    args = _parse_args(argv)
    try:
        adapter_class = load_adapter(args.adapter)
        adapter = adapter_class(
            load_params(args.params, getattr(adapter_class, 'node_name', None)))
        inputs = dict(adapter.inputs)
        for override in args.topic:
            name, _, topic = override.partition('=')
            if name not in inputs or not topic:
                raise ValueError(f'--topic {override}: inputs are {", ".join(inputs)}')
            inputs[name] = topic
        adapter.inputs = inputs
        tolerances = Tolerances.from_yaml(args.tolerances) if args.tolerances else None
        if args.record:
            recording = record(adapter, args.bag, args.limit, sim_time=args.sim_time)
            if not recording.steps:
                raise ValueError('the core produced no output, so there is nothing to record')
            recording.save(args.record)
            print(f'recorded {len(recording.steps)} outputs from {recording.messages} messages '
                  f'and {recording.ticks} timer ticks in {args.record}')
            return 0
        report = run(adapter, args.bag, Recording.load(args.reference), tolerances, args.limit,
                     sim_time=args.sim_time)
    # rosbag2 raises RuntimeError for a bag it can't open. Exit 1 means a
    # mismatch, so every error that isn't one exits 2.
    except (ValueError, ImportError, AttributeError, OSError, RuntimeError) as error:
        print(f'parity: {error}', file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 - a crash in a core or adapter is an error, not a mismatch
        traceback.print_exc()
        print('parity: the run crashed (exit 2: an error, not a mismatch)', file=sys.stderr)
        return 2
    print(report.summary())
    if args.report:
        pathlib.Path(args.report).write_text(json.dumps(report.to_dict(), indent=2))
    return 0 if report.passed else 1


if __name__ == '__main__':
    sys.exit(main())
