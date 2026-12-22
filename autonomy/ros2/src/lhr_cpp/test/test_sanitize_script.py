"""
scripts/sanitize.sh decides what to run and when to refuse, before any build.

colcon, ctest, cc, setarch and uname are stubs that log their arguments, so
this covers the script's own logic: the packages it picks, the label per
mode, ASLR handling, the runtime start check, and the checks that keep a pass
from going green without having tested anything. Two tests run the real
colcon on this workspace, to pin which packages the passes rebuild and CI's
clang-tidy job tests.
"""

import os
import pathlib
import re
import subprocess
from xml.etree import ElementTree

import pytest

WORKSPACE = pathlib.Path(__file__).resolve().parents[3]
SCRIPT = WORKSPACE / 'scripts' / 'sanitize.sh'

# What the colcon stub lists: name, path and build type, tab-separated.
LISTING = ''.join(f'{name}\tsrc/{name}\t({kind})\n' for name, kind in [
    ('lhr_cpp', 'ros.ament_cmake'), ('lhr_gazebo', 'ros.ament_python'),
    ('lhr_safety', 'ros.ament_cmake'), ('plain', 'cmake')])
LIST_CALL = 'colcon --log-base /dev/null list --packages-above-depth 1 lhr_cpp'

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
        'case " $* " in *" list "*) printf %s "$STUB_LISTING"; exit 0 ;; esac\n'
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
               'HOME': str(tmp_path), 'TMPDIR': str(tmp_path), 'STUB_LOG': str(log),
               'STUB_LISTING': LISTING}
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


def test_rebuilds_and_tests_only_the_cmake_packages_that_use_lhr_cpp(sanitize):
    # A Python package compiles nothing, and colcon would run its whole
    # pytest suite in each pass, outside any sanitizer.
    done, calls = sanitize('address,undefined', setarch_refused=1)
    assert done.returncode == 0, done.stderr
    assert LIST_CALL in calls
    build = next(call for call in calls if call.startswith('colcon build'))
    (test,) = _colcon_test(calls)
    for call in (build, test):
        assert ' --packages-select lhr_cpp lhr_safety plain --build-base ' in call
        assert 'lhr_gazebo' not in call and '--packages-above' not in call
    assert 'rebuilding lhr_cpp lhr_safety plain' in done.stdout


def test_list_prints_the_packages_and_does_nothing_else(sanitize):
    done, calls = sanitize('--list')
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ['lhr_cpp', 'lhr_safety', 'plain']
    assert calls == [LIST_CALL]


@pytest.mark.parametrize('mode', ['thread', '--list'])
def test_nothing_to_rebuild_fails(sanitize, mode):
    done, calls = sanitize(mode, listing='lhr_gazebo\tsrc/lhr_gazebo\t(ros.ament_python)\n')
    assert done.returncode == 1 and 'no CMake package here uses lhr_cpp' in done.stderr
    assert calls == [LIST_CALL] and done.stdout == ''


def _manifests():
    """Map each workspace package to its build type, dependencies and folder."""
    found = {}
    for path in sorted((WORKSPACE / 'src').glob('*/package.xml')):
        root = ElementTree.parse(path).getroot()
        found[root.findtext('name')] = (
            root.findtext('export/build_type'),
            {tag.text for tag in root if tag.tag.endswith('depend')},
            path.parent)
    return found


def test_this_workspace_sanitizes_every_cpp_user_of_lhr_cpp_and_no_python_package():
    done = subprocess.run(['bash', str(SCRIPT), '--list'], cwd=WORKSPACE,
                          capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stderr
    selected = set(done.stdout.split())
    packages = _manifests()
    assert 'lhr_cpp' in selected
    python = {name for name, (kind, _, _) in packages.items() if kind == 'ament_python'}
    assert not selected & python
    # Found by what each package's CMake does, not by its package.xml, so a
    # port that builds against lhr_cpp without declaring it fails here too.
    builds_against = {
        name for name, (_, _, folder) in packages.items()
        if any(re.search(r'find_package\(\s*lhr_cpp\b|lhr_add_gtest\(', cmake.read_text())
               for cmake in folder.rglob('CMakeLists.txt'))}
    assert builds_against <= selected
    uses = {name for name, (_, depends, _) in packages.items() if 'lhr_cpp' in depends}
    assert selected <= uses | {'lhr_cpp'}


def test_every_package_with_a_clang_tidy_test_is_selected():
    # CI's clang-tidy job runs the clang_tidy label in these packages only,
    # and the autonomy job leaves that label out everywhere. A clang-tidy
    # test in any other package would run in neither job.
    done = subprocess.run(['bash', str(SCRIPT), '--list'], cwd=WORKSPACE,
                          capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stderr
    tidied = {
        name for name, (_, _, folder) in _manifests().items()
        if any(re.search(r'\b(lhr_add_lint_tests|ament_clang_tidy)\(', cmake.read_text())
               for cmake in folder.rglob('CMakeLists.txt'))}
    assert {'lhr_safety', 'lhr_vehicle'} <= tidied
    assert tidied <= set(done.stdout.split())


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
