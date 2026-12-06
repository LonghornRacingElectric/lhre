"""
scripts/sanitize.sh decides what to run and when to refuse, before any build.

colcon, ctest, cc, setarch and uname are stubs that log their arguments, so
this covers the script's own logic: the label per mode, ASLR handling, the
runtime start check, and the checks that keep a pass from going green
without having tested anything.
"""

import os
import pathlib
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[3] / 'scripts' / 'sanitize.sh'

STUBS = {
    'uname': 'echo x86_64',
    'setarch': (
        'echo "setarch $*" >> "$STUB_LOG"\n'
        '[ -n "$STUB_SETARCH_REFUSED" ] && exit 1\n'
        'shift 2\n'
        'exec "$@"'),
    # "Compiles" the start probe into a program that exits with STUB_PROBE_RC.
    'cc': (
        'echo "cc $*" >> "$STUB_LOG"\n'
        '[ -n "$STUB_CC_FAILS" ] && exit 1\n'
        'while [ $# -gt 0 ]; do [ "$1" = -o ] && out=$2; shift; done\n'
        "printf '#!/bin/sh\\nexit %s\\n' \"${STUB_PROBE_RC:-0}\" > \"$out\"\n"
        'chmod +x "$out"'),
    'colcon': (
        'echo "colcon $*" >> "$STUB_LOG"\n'
        'if [ "$1" = build ]; then\n'
        '  while [ $# -gt 0 ]; do\n'
        '    [ "$1" = --build-base ] && mkdir -p "$2/pkg" &&\n'
        '      touch "$2/pkg/CTestTestfile.cmake"\n'
        '    shift\n'
        '  done\n'
        'fi\n'
        '[ "$1" = test ] && exit "${STUB_TEST_RC:-0}"\n'
        'exit 0'),
    'ctest': (
        'echo "ctest $*" >> "$STUB_LOG"\n'
        'echo "Total Tests: ${STUB_TOTAL:-2}"'),
}


@pytest.fixture
def sanitize(tmp_path):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    for name, body in STUBS.items():
        stub = bin_dir / name
        stub.write_text(f'#!/bin/sh\n{body}\n')
        stub.chmod(0o755)
    log = tmp_path / 'calls.log'

    def run(mode, require=False, **stub_env):
        log.write_text('')
        env = {'PATH': f'{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin',
               'HOME': str(tmp_path), 'TMPDIR': str(tmp_path), 'STUB_LOG': str(log)}
        if require:
            env['LHR_REQUIRE_SANITIZERS'] = '1'
        env.update({f'STUB_{key.upper()}': str(value) for key, value in stub_env.items()})
        done = subprocess.run(['bash', str(SCRIPT), mode], cwd=tmp_path, env=env,
                              capture_output=True, text=True, timeout=60, check=False)
        return done, log.read_text().splitlines()

    return run


def _colcon_test(calls):
    return [call for call in calls if call.startswith('colcon test ')]


def _built(calls):
    return any(call.startswith('colcon build') for call in calls)


@pytest.mark.parametrize('mode, label', [('address,undefined', 'gtest'), ('thread', 'core')])
def test_each_mode_runs_its_label_from_its_own_build(sanitize, mode, label):
    done, calls = sanitize(mode, setarch_refused=1)
    assert done.returncode == 0, done.stderr
    name = mode.replace(',', '-')
    build = next(call for call in calls if call.startswith('colcon build'))
    assert f'--build-base build-san-{name}' in build and f'-DLHR_SANITIZE={mode}' in build
    (test,) = _colcon_test(calls)
    assert f'-L {label}' in test and f'--build-base build-san-{name}' in test
    assert any(call.startswith(f'cc -fsanitize={mode} ') for call in calls)


def test_unknown_mode_is_a_usage_error(sanitize):
    done, calls = sanitize('memory')
    assert done.returncode == 2 and 'unknown mode' in done.stderr
    assert calls == []


def test_tests_and_probe_run_with_aslr_off_where_setarch_works(sanitize):
    done, calls = sanitize('thread', require=True)
    assert done.returncode == 0, done.stderr
    assert 'ASLR off' in done.stdout and 'started 10 of 10' in done.stdout
    assert len(_colcon_test(calls)) == 1
    assert any(call.startswith('setarch x86_64 -R colcon test ') for call in calls)
    assert sum('/probe' in call for call in calls if call.startswith('setarch')) == 10


def test_ci_refuses_a_host_where_the_runtime_fails_to_start(sanitize):
    done, calls = sanitize('thread', require=True, setarch_refused=1, probe_rc=66)
    assert done.returncode == 1
    assert 'started 0 of 10' in done.stdout
    assert "can't start the thread runtime reliably" in done.stderr
    assert 'seccomp=unconfined' in done.stderr
    assert not _built(calls)


def test_elsewhere_a_failing_start_only_warns(sanitize):
    done, calls = sanitize('thread', setarch_refused=1, probe_rc=66)
    assert done.returncode == 0, done.stderr
    assert 'tests may fail without a bug' in done.stderr
    assert len(_colcon_test(calls)) == 1


def test_ci_runs_with_aslr_on_where_the_runtime_always_starts(sanitize):
    done, calls = sanitize('thread', require=True, setarch_refused=1)
    assert done.returncode == 0, done.stderr
    assert 'ASLR stays on' in done.stdout and 'started 10 of 10' in done.stdout
    assert len(_colcon_test(calls)) == 1
    assert not any(call.startswith('setarch x86_64 -R colcon') for call in calls)


def test_no_compiler_for_the_probe_skips_the_check(sanitize):
    done, calls = sanitize('thread', require=True, setarch_refused=1, cc_fails=1)
    assert done.returncode == 0, done.stderr
    assert "couldn't build a thread probe" in done.stdout
    assert _built(calls)


def test_a_label_that_selects_no_tests_fails(sanitize):
    done, calls = sanitize('thread', setarch_refused=1, total=0)
    assert done.returncode == 1 and 'no tests labeled core' in done.stderr
    assert any(call.startswith('ctest --test-dir build-san-thread/pkg/ -N -L core')
               for call in calls)
    assert _colcon_test(calls) == []


def test_reports_how_many_tests_it_runs(sanitize):
    done, _ = sanitize('address,undefined', setarch_refused=1, total=5)
    assert '5 tests labeled gtest' in done.stdout


def test_a_failing_test_run_fails_the_script(sanitize):
    done, _ = sanitize('address,undefined', setarch_refused=1, test_rc=1)
    assert done.returncode == 1


def test_leaves_no_probe_behind(sanitize, tmp_path):
    sanitize('thread', setarch_refused=1)
    assert not [p for p in tmp_path.iterdir() if p.name.startswith('tmp')]
