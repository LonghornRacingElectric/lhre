"""
Check that a C++ core matches its Python node on recorded data (ADR-020).

An adapter feeds one node's core from bag messages, in the node's Python
version and in its C++ port. The harness replays bags through both in
lockstep: every message goes to both in record order, and if the node has a
timer, both tick at the same simulated times between messages. Each pair of
outputs is compared field by field within tolerances. Nothing depends on
wall-clock time, so a run gives the same answer every time.

An adapter is a class like this one::

    class Adapter:
        inputs = {'points': '/lhr/lidar/points'}  # input name: bag topic
        tick_period_ns = None                     # the node's timer, or None
        node_name = 'range_count'                 # picks its --params block
        optional_inputs = ()                      # inputs a bag may lack

        def __init__(self, params): ...           # the node's parameters
        def decode(self, name, msg): ...          # message to core input
        def python(self): ...                     # Python implementation
        def cpp(self): ...                        # C++ implementation

An implementation has ``feed(name, data, stamp_ns)`` and, if the adapter has
a timer, ``tick(stamp_ns)``, each returning that step's output or None.
``decode`` is shared, so the comparison covers the cores, not message
decoding, which the shell's own tests cover. Outputs are plain data: dicts,
lists, tuples, numbers, strings, None and NumPy arrays.

Run it as ``ros2 run lhr_cpp parity``; ``--help`` lists the options.
"""

import argparse
import copy
import dataclasses
import importlib
import json
import math
import numbers
import pathlib
import re
import sys
import traceback

from lhr_cpp import bags
import numpy as np
import yaml


@dataclasses.dataclass(frozen=True)
class Tolerance:
    """How far two floats may differ: ``|python - cpp| <= absolute + relative * |python|``."""

    absolute: float = 0.0
    relative: float = 0.0

    def allows(self, python, cpp):
        """Return whether ``cpp`` is close enough to ``python``."""
        if math.isnan(python) or math.isnan(cpp):
            return math.isnan(python) and math.isnan(cpp)
        if math.isinf(python) or math.isinf(cpp):
            return python == cpp
        return abs(python - cpp) <= self.absolute + self.relative * abs(python)


def _normalize(path):
    """Turn list indices into ``[*]``, so one tolerance covers every element."""
    return re.sub(r'\[\d+\]', '[*]', path)


class Tolerances:
    """
    Float tolerances by output field, exact unless a port says otherwise.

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


def _same_kind(python, cpp, kinds):
    return isinstance(python, kinds) and isinstance(cpp, kinds)


class _Comparison:
    """One output pair, compared field by field."""

    def __init__(self, tolerances):
        self.tolerances = tolerances
        self.problems = []
        self.max_error = {}

    def _problem(self, path, detail, python, cpp):
        self.problems.append((path or '(output)', detail, python, cpp))

    def _error(self, path, error):
        key = _normalize(path) or '(output)'
        self.max_error[key] = max(self.max_error.get(key, 0.0), error)

    def compare(self, python, cpp, path=''):
        if isinstance(python, np.ndarray) or isinstance(cpp, np.ndarray):
            self._arrays(np.asarray(python), np.asarray(cpp), path)
        elif isinstance(python, dict) and isinstance(cpp, dict):
            if set(python) != set(cpp):
                self._problem(path, f'keys differ: only Python {sorted(set(python) - set(cpp))},'
                                    f' only C++ {sorted(set(cpp) - set(python))}', python, cpp)
                return
            for key in python:
                self.compare(python[key], cpp[key], f'{path}.{key}' if path else str(key))
        elif isinstance(python, (list, tuple)) and isinstance(cpp, (list, tuple)):
            if len(python) != len(cpp):
                self._problem(path, f'length {len(python)} in Python, {len(cpp)} in C++',
                              python, cpp)
                return
            for index, (p, c) in enumerate(zip(python, cpp, strict=True)):
                self.compare(p, c, f'{path}[{index}]')
        elif _number(python) is not None and _number(cpp) is not None:
            self._numbers(_number(python), _number(cpp), path)
        elif _same_kind(python, cpp, (bool, np.bool_)) or _same_kind(python, cpp, str):
            # NumPy's bool and str come out of a Python core where the binding
            # gives Python's: equal values of either kind match.
            if python != cpp:
                self._problem(path, 'values differ', python, cpp)
        elif type(python) is not type(cpp) or python != cpp:
            self._problem(path, 'values differ', python, cpp)

    def _numbers(self, python, cpp, path):
        if isinstance(python, numbers.Integral) and isinstance(cpp, numbers.Integral):
            if python != cpp:
                self._problem(path, 'integers differ', python, cpp)
            return
        python, cpp = float(python), float(cpp)
        if math.isfinite(python) and math.isfinite(cpp):
            self._error(path, abs(python - cpp))
        tolerance = self.tolerances.for_path(path)
        if not tolerance.allows(python, cpp):
            self._problem(path, f'differ by {abs(python - cpp):.3g}, allowed '
                                f'{tolerance.absolute:.3g} + {tolerance.relative:.3g} relative',
                          python, cpp)

    def _arrays(self, python, cpp, path):
        if python.shape != cpp.shape:
            self._problem(path, f'shape {python.shape} in Python, {cpp.shape} in C++',
                          python, cpp)
            return
        if python.dtype.kind in 'fc' or cpp.dtype.kind in 'fc':
            p, c = python.astype(float), cpp.astype(float)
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
        elif not np.array_equal(python, cpp):
            self._problem(path, 'arrays differ', python, cpp)


def compare(python, cpp, tolerances=None):
    """
    Compare one output pair; return the problems as (path, detail, python, cpp).

    For a port's own parity tests: ``assert not compare(py_out, cpp_out)``.
    """
    comparison = _Comparison(tolerances or Tolerances())
    comparison.compare(python, cpp)
    return comparison.problems


def _short(value, limit=200):
    text = repr(value)
    return text if len(text) <= limit else text[:limit] + '...'


@dataclasses.dataclass
class Report:
    """What a parity run compared and what differed."""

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
            lines.append('  nothing was compared: no implementation produced an output')
        if self.skipped:
            first = self.skips[0]
            lines.append(f'  {self.skipped} messages skipped, refused by the decoder as both'
                         f" nodes would; first {first['source']} at {first['stamp_ns']} ns in"
                         f" {first['bag']}: {first['reason']}")
        for path, error in sorted(self.max_error.items()):
            lines.append(f'  max |python - cpp| {path}: {error:.3g}')
        for problem in self.problems:
            lines.append(f"  output {problem['output']} ({problem['source']} at"
                         f" {problem['stamp_ns']} ns in {problem['bag']}): {problem['path']}"
                         f" {problem['detail']}; Python {problem['python']}, C++ {problem['cpp']}")
        if self.mismatched > len(self.problems):
            lines.append(f'  ...and {self.mismatched - len(self.problems)} more differing outputs')
        return '\n'.join(lines)

    def to_dict(self):
        """Return the report as JSON-ready data."""
        data = dataclasses.asdict(self)
        data['passed'] = self.passed
        return data


def _step(report, tolerances, bag, source, stamp, python_out, cpp_out, max_problems):
    if python_out is None and cpp_out is None:
        return
    report.outputs += 1
    if python_out is None or cpp_out is None:
        who = 'Python' if cpp_out is None else 'C++'
        problems = [('(output)', f'only {who} produced an output', python_out, cpp_out)]
    else:
        comparison = _Comparison(tolerances)
        comparison.compare(python_out, cpp_out)
        problems = comparison.problems
        for path, error in comparison.max_error.items():
            report.max_error[path] = max(report.max_error.get(path, 0.0), error)
    if not problems:
        return
    report.mismatched += 1
    for path, detail, python, cpp in problems[:3]:
        if len(report.problems) < max_problems:
            report.problems.append({
                'bag': str(bag), 'output': report.outputs, 'source': source, 'stamp_ns': stamp,
                'path': path, 'detail': detail, 'python': _short(python), 'cpp': _short(cpp)})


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


def run(adapter, bag_paths, tolerances=None, limit=None, max_problems=20, sim_time=False):
    """
    Replay bags through both implementations of an adapter and compare them.

    Each bag starts fresh implementations, as a node restart would; the
    steps and their times are replay_events'. ``limit`` caps the messages
    read across all bags. Raises ValueError if a bag lacks a required input
    topic, or /clock with ``sim_time``.
    """
    tolerances = tolerances or Tolerances()
    report = Report(bags=[str(path) for path in bag_paths])
    for bag in bag_paths:
        python, cpp = adapter.python(), adapter.cpp()
        budget = None if limit is None else limit - report.messages
        for step in replay_events(adapter, bag, sim_time, budget):
            if step[0] == 'tick':
                stamp = step[1]
                report.ticks += 1
                _step(report, tolerances, bag, 'tick', stamp, python.tick(stamp),
                      cpp.tick(stamp), max_problems)
                continue
            _, name, msg, stamp = step
            report.messages += 1
            try:
                data = adapter.decode(name, msg)
            except ValueError as error:
                # The adapter rejects this input before either replay sees it.
                report.skipped += 1
                if len(report.skips) < max_problems:
                    report.skips.append({'bag': str(bag), 'source': name, 'stamp_ns': stamp,
                                         'reason': str(error)})
                continue
            # The Python side gets a copy, so neither can change the other's input.
            _step(report, tolerances, bag, name, stamp,
                  python.feed(name, copy.deepcopy(data), stamp), cpp.feed(name, data, stamp),
                  max_problems)
    return report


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
        description='Replay bags through the Python and C++ versions of a node core and '
                    'compare every output (ADR-020).')
    parser.add_argument('--adapter', required=True, help='the port adapter, as module:Class')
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
        report = run(adapter, args.bag, tolerances, args.limit, sim_time=args.sim_time)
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
