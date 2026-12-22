"""The dev image installs requirements_lock.txt with pip --require-hashes.
requirements.txt names what the host and its tests import, and nothing
else. The lock is what uv makes from it, with a hash for every package."""

import ast
import re
import sys
from importlib.metadata import packages_distributions
from pathlib import Path

HOST = Path(__file__).resolve().parents[1]
PIN = re.compile(r'([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)')
LOCAL = {'vcusil', 'fakes', 'conftest'}


def _name(dist: str) -> str:
    return re.sub(r'[-_.]+', '-', dist).lower()


def _direct() -> dict[str, str]:
    pins = {}
    for line in (HOST / 'requirements.txt').read_text(encoding='utf-8').splitlines():
        line = line.split('#', 1)[0].strip()
        if line:
            m = PIN.fullmatch(line)
            assert m, f'requirements.txt: {line!r} is not NAME==VERSION'
            pins[_name(m[1])] = m[2]
    return pins


def _locked() -> tuple[dict[str, str], dict[str, int]]:
    pins, hashes, name = {}, {}, None
    for line in (HOST / 'requirements_lock.txt').read_text(encoding='utf-8').splitlines():
        if m := PIN.match(line):
            name = _name(m[1])
            pins[name], hashes[name] = m[2], 0
        elif line.strip().startswith('--hash=sha256:'):
            hashes[name] += 1
    return pins, hashes


def _imported() -> set[str]:
    """Top-level modules outside the standard library and this folder."""
    names = set()
    for path in [*HOST.glob('vcusil/*.py'), *HOST.glob('tests/*.py')]:
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                names |= {a.name.split('.')[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names.add(node.module.split('.')[0])
    tests = {p.stem for p in HOST.glob('tests/test_*.py')}
    return names - set(sys.stdlib_module_names) - LOCAL - tests - {'__future__'}


def test_requirements_are_exactly_what_the_host_imports():
    dists = packages_distributions()
    imported = {_name(dists[m][0]) for m in _imported()}
    assert imported == set(_direct())


def test_every_direct_pin_is_locked_at_its_version():
    locked, _ = _locked()
    direct = _direct()
    assert {n: locked.get(n) for n in direct} == direct


def test_every_locked_package_has_a_hash():
    _, hashes = _locked()
    assert hashes
    assert [n for n, count in hashes.items() if not count] == []


def test_the_image_installs_the_lock_by_hash():
    text = (HOST.parent / 'Dockerfile').read_text(encoding='utf-8')
    assert 'COPY requirements_lock.txt ' in text
    assert re.search(r'pip install [^\n]*--require-hashes', text)
