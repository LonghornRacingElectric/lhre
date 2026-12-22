"""run.sh with a stub docker, df and uname first on PATH: how much room it
asks for before a build, and where it measures it. No container runs."""

import json
import os
import subprocess
from pathlib import Path

import pytest

RUN_SH = Path(__file__).resolve().parents[2] / 'run.sh'
UID = os.getuid()
TEN_GB_KB = 10 * 1024 * 1024

# Logs every call. The free-space probe (a run with --entrypoint) prints df's
# output for the volume. "image inspect" fails when STUB_NO_IMAGE is set.
# Every other call succeeds and does nothing.
STUB_DOCKER = '''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as log:
    log.write(json.dumps(args) + '\\n')
if args[:2] == ['image', 'inspect'] and os.environ.get('STUB_NO_IMAGE'):
    sys.exit(1)
if args[:1] == ['run'] and '--entrypoint' in args:
    print('Filesystem 1024-blocks Used Available Capacity Mounted on')
    print('stub 1 1 ' + os.environ.get('STUB_VOLUME_FREE_KB', '999999999') + ' 1% /mnt')
    sys.exit(int(os.environ.get('STUB_PROBE_EXIT', '0')))
'''

STUB_DF = '''#!/bin/sh
[ -z "$STUB_DF_EXIT" ] || exit "$STUB_DF_EXIT"
printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\n'
printf 'stub 1 1 %s 1%% /\\n' "${STUB_FREE_KB:-999999999}"
'''

STUB_UNAME = '''#!/bin/sh
echo "${STUB_UNAME:-Linux}"
'''


def run_sh(tmp: Path, *args, **env: str):
    """run.sh's result, its docker runs, and every docker call in order."""
    bin_dir = tmp / 'bin'
    bin_dir.mkdir(exist_ok=True)
    for name, text in (('docker', STUB_DOCKER), ('df', STUB_DF), ('uname', STUB_UNAME)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    log = tmp / 'docker.log'
    log.write_text('')
    environ = {'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}', 'HOME': str(tmp),
               'STUB_LOG': str(log), **env}
    p = subprocess.run(['bash', str(RUN_SH), *map(str, args)], cwd=tmp, env=environ,
                       capture_output=True, text=True, check=False, timeout=60)
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    return p, [c for c in calls if c[0] == 'run'], calls


VOLUME_FULL = (f"run.sh: less than 10 GB free on Docker's disk, which holds the Bazel cache "
               f"volume lhre-sil-bazel-{UID} (docker system df shows what to prune)\n")
MAC_FULL = "run.sh: less than 10 GB free on this Mac's disk, which Docker's disk image grows into\n"
NOT_MEASURED = f'run.sh: cannot measure the free space for the Bazel cache volume lhre-sil-bazel-{UID}\n'
MAC_NOT_MEASURED = "run.sh: cannot measure the free space on this Mac's disk\n"

# (Docker's disk, the OS, the host's disk, the probe's status) -> run.sh's
# error, or None when the build goes ahead. The host's disk counts only on
# macOS, where Docker's disk is an image file on it.
ROOM = {
    'docker-disk-has-10-gb-exactly': (TEN_GB_KB, 'Linux', None, '0', VOLUME_FULL),
    'docker-disk-has-room': (TEN_GB_KB + 1, 'Linux', None, '0', None),
    'linux-host-disk-full-does-not-matter': (TEN_GB_KB + 1, 'Linux', 1, '0', None),
    'mac-disk-full': (TEN_GB_KB + 1, 'Darwin', TEN_GB_KB, '0', MAC_FULL),
    'mac-and-docker-disks-have-room': (TEN_GB_KB + 1, 'Darwin', TEN_GB_KB + 1, '0', None),
    'probe-failed': (TEN_GB_KB + 1, 'Linux', None, '125', NOT_MEASURED),
    'mac-df-failed': (TEN_GB_KB + 1, 'Darwin', 'fail', '0', MAC_NOT_MEASURED),
}


@pytest.mark.parametrize('case', ROOM)
@pytest.mark.parametrize('mode', ['run', 'test'])
def test_a_build_needs_10_gb_where_the_cache_volume_is(tmp_path, case, mode):
    volume_kb, os_name, host_kb, probe_exit, error = ROOM[case]
    env = {'STUB_VOLUME_FREE_KB': str(volume_kb), 'STUB_UNAME': os_name,
           'STUB_PROBE_EXIT': probe_exit}
    if host_kb == 'fail':
        env['STUB_DF_EXIT'] = '1'
    elif host_kb is not None:
        env['STUB_FREE_KB'] = str(host_kb)
    fmu = tmp_path / 'car.fmu'
    fmu.write_bytes(b'')
    out = tmp_path / 'run'
    args = ['--test'] if mode == 'test' else ['--fmu', fmu, '--out', out]
    p, runs, _ = run_sh(tmp_path, *args, **env)
    probe, *builds = runs
    assert probe[:4] == ['run', '--rm', '--entrypoint', 'df']
    assert probe[probe.index('-v') + 1] == f'lhre-sil-bazel-{UID}:/home/dev/.cache/bazel'
    assert probe[-3:] == ['lhre-vcu-sil:local', '-Pk', '/home/dev/.cache/bazel']
    if error:
        assert (p.returncode, p.stderr, builds) == (2, error, [])
        assert not out.exists()
    else:
        assert (p.returncode, len(builds)) == (0, 1), p.stderr


@pytest.mark.parametrize('image_is_there', [True, False])
def test_the_room_check_runs_before_a_rebuild_and_after_a_first_build(tmp_path, image_is_there):
    env = {} if image_is_there else {'STUB_NO_IMAGE': '1'}
    p, _, calls = run_sh(tmp_path, '--test', **env)
    assert p.returncode == 0, p.stderr
    order = [c[0] for c in calls if c[0] in ('build', 'run')]
    assert order == (['run', 'build', 'run'] if image_is_there else ['build', 'run', 'run'])
    assert '--entrypoint' in calls[[c[0] for c in calls].index('run')]


def test_a_full_disk_stops_a_rebuild_before_it_starts(tmp_path):
    p, runs, calls = run_sh(tmp_path, '--test', STUB_VOLUME_FREE_KB='1')
    assert (p.returncode, len(runs)) == (2, 1)
    assert not [c for c in calls if c[0] == 'build']


def test_a_value_may_follow_its_option_after_an_equals(tmp_path):
    fmu = tmp_path / 'car.fmu'
    fmu.write_bytes(b'')
    out = tmp_path / 'runs' / 'a=b'  # only the first = splits
    spaced, spaced_runs, _ = run_sh(tmp_path, '--fmu', fmu, '--out', out,
                                    '--scenario', 'launch', '--no-plot')
    joined, joined_runs, _ = run_sh(tmp_path, f'--fmu={fmu}', f'--out={out}',
                                    '--scenario=launch', '--no-plot')
    assert (spaced.returncode, joined.returncode) == (0, 0), joined.stderr
    assert joined_runs == spaced_runs
    assert f'{out}:/out' in joined_runs[-1]
    assert joined_runs[-1][-4:] == ['/fmu/car.fmu', '--scenario', 'launch', '--no-plot']


def test_view_takes_its_values_after_an_equals_too(tmp_path):
    run = tmp_path / 'run'
    run.mkdir()
    (run / 'run.mcap').write_bytes(b'')
    p, runs, _ = run_sh(tmp_path, f'--view={run}', '--port=18090')
    assert (p.returncode, len(runs)) == (0, 1), p.stderr
    assert '127.0.0.1:18090:8080' in runs[0] and f'{run}:/src/data:ro' in runs[0]
