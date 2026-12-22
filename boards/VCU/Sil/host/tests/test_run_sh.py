"""run.sh with a stub docker, df and uname first on PATH: what it hands each
container, what it leaves in the run directory, and how much room it asks
for before a build. No container, firmware or FMU runs, so these need
neither Docker nor a build."""

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from vcusil import scenario_file

SIL = Path(__file__).resolve().parents[2]
RUN_SH = SIL / 'run.sh'
REPO = SIL.parents[2]  # physical, as run.sh's pwd -P makes it
LAUNCH_IN_CONTAINER = '/work/lhre/boards/VCU/Sil/scenarios/launch.yml'
OLD = 946684800  # 2000-01-01 UTC: a previous run's meta.json
STAMP = 1577836800  # 2020-01-01 UTC: run.sh's stamp, from the mktemp stub
NOW = '20260102-030405'  # what the date stub says
UID = os.getuid()
TEN_GB_KB = 10 * 1024 * 1024

# Logs every call. A docker run with a /out mount stands in for vcusil:
# STUB_META=new writes a meta.json dated a second after run.sh's stamp, =old
# one dated before it; STUB_EXIT is its status. No time here is the clock's.
# The free-space probe (a run with --entrypoint) prints df's output for the
# cache volume, STUB_VOLUME_FREE_KB, and exits STUB_PROBE_EXIT. "image
# inspect" fails when STUB_NO_IMAGE is set. STUB_SEES_LOCK names a file
# that a run writes True or False to: whether its /out holds run.sh's
# .run.lock while it runs. A run writes stub-cid to its --cidfile.
# "docker wait" exits 1, as it does for a container that --rm removed.
# STUB_WAIT_SEES_LOCK names a file that it writes the same to, for the
# last run's /out. With STUB_TERM set, a run sends SIGTERM to
# run.sh, as kill does, and ends once run.sh is gone. A closed terminal
# sends SIGHUP, with the same result. With STUB_INSIDE set, a run instead
# runs its bash -c script, with
# its -e variables. The checkout is at /work/lhre in the script, its
# arguments and its -e values. STUB_INSIDE's python3 and bazel are first on
# PATH. The run's status is then the script's, and STUB_EXIT does nothing.
STUB_DOCKER = f'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
with open(os.environ['STUB_LOG'], 'a', encoding='utf-8') as log:
    log.write(json.dumps(args) + '\\n')
if args[:2] == ['image', 'inspect'] and os.environ.get('STUB_NO_IMAGE'):
    sys.exit(1)
if args[:1] == ['run'] and '--entrypoint' in args:
    print('Filesystem 1024-blocks Used Available Capacity Mounted on')
    print('stub 1 1 ' + os.environ.get('STUB_VOLUME_FREE_KB', '999999999') + ' 1% /mnt')
    sys.exit(int(os.environ.get('STUB_PROBE_EXIT', '0')))
def lock_seen(call):
    out = next(a[:-5] for a in call if a.endswith(':/out'))
    return str((Path(out) / '.run.lock').is_dir())
if args[:1] == ['wait'] and os.environ.get('STUB_WAIT_SEES_LOCK'):
    with open(os.environ['STUB_LOG'], encoding='utf-8') as log:
        calls = [json.loads(line) for line in log]
    last = [c for c in calls if c[:1] == ['run'] and any(a.endswith(':/out') for a in c)][-1]
    Path(os.environ['STUB_WAIT_SEES_LOCK']).write_text(lock_seen(last))
if args[:1] == ['wait']:
    sys.exit(1)
if args[:1] != ['run'] or '-d' in args:
    sys.exit(0)  # info, image inspect, build, rm and the viewer
if '--cidfile' in args:
    Path(args[args.index('--cidfile') + 1]).write_text('stub-cid')
outs = [args[i + 1][:-5] for i, a in enumerate(args) if a == '-v' and args[i + 1].endswith(':/out')]
meta = os.environ.get('STUB_META')
if outs and os.environ.get('STUB_SEES_LOCK'):
    Path(os.environ['STUB_SEES_LOCK']).write_text(lock_seen(args))
if outs and meta:
    path = Path(outs[0]) / 'meta.json'
    path.write_text('{{"run": "this one"}}', encoding='utf-8')
    when = {STAMP} + 1 if meta == 'new' else {OLD}
    os.utime(path, (when, when))
if outs and os.environ.get('STUB_TERM'):
    import signal, time
    parent = os.getppid()
    os.kill(parent, signal.SIGTERM)
    for _ in range(500):  # at most 5 s: a parent that is gone leaves this one to init
        if os.getppid() != parent:
            break
        time.sleep(0.01)
if os.environ.get('STUB_INSIDE') and '-c' in args:
    import shlex, subprocess
    i = args.index('-c')
    def mounted(text, quote=str):
        return text.replace('/work/lhre', quote(os.environ['STUB_REPO']))
    env = dict(os.environ, PATH=os.environ['STUB_INSIDE'] + os.pathsep + os.environ['PATH'],
               PYTHONDONTWRITEBYTECODE='1')
    env.update(mounted(args[j + 1]).split('=', 1) for j, a in enumerate(args[:i]) if a == '-e')
    # Quoted in the script's source, so a checkout path with a space works.
    script = [mounted(args[i + 1], shlex.quote), *map(mounted, args[i + 2:])]
    sys.exit(subprocess.run(['bash', '-c', *script], env=env, check=False).returncode)
sys.exit(int(os.environ.get('STUB_EXIT', '0')))
'''

# In the container: every python3 and bazel call is logged. The scenario
# check is the real one, run by the python running these tests with their
# import path less host/, so vcusil comes only from where the script cds
# to, as in the image. It exits STUB_CHECK_EXIT instead when that is set.
# Any other python3 stands in for vcusil and exits STUB_VCUSIL_EXIT. bazel
# info gives a stub bazel-bin, and bazel build exits STUB_BUILD_EXIT.
LOG_ARGS = ('"$STUB_PYTHON" -c \'import json, os, sys; open(os.environ["STUB_INSIDE_LOG"], "a")'
            '.write(json.dumps(sys.argv[1:]) + chr(10))\'')
STUB_INSIDE_PYTHON = f'''#!/bin/sh
{LOG_ARGS} python3 "$@"
if [ "$1" = -m ] && [ "$2" = vcusil.check ]; then
  [ -z "$STUB_CHECK_EXIT" ] || exit "$STUB_CHECK_EXIT"
  export PYTHONPATH="$STUB_PYTHONPATH"
  exec "$STUB_PYTHON" "$@"
fi
exit "${{STUB_VCUSIL_EXIT:-0}}"
'''
STUB_INSIDE_BAZEL = f'''#!/bin/sh
{LOG_ARGS} bazel "$@"
case "$1" in
  info) echo /stub/bazel-bin ;;
  build) exit "${{STUB_BUILD_EXIT:-0}}" ;;
esac
'''

STUB_DF = '''#!/bin/sh
[ -z "$STUB_DF_EXIT" ] || exit "$STUB_DF_EXIT"
printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\n'
printf 'stub 1 1 %s 1%% /\\n' "${STUB_FREE_KB:-999999999}"
'''

STUB_UNAME = '''#!/bin/sh
echo "${STUB_UNAME:-Linux}"
'''

# run.sh's stamp, at a known path and time. 'x': a stamp left by an earlier
# run (its trap failed) stops the next one.
STUB_MKTEMP = f'''#!/usr/bin/env python3
import os
path = os.environ['STUB_STAMP']
open(path, 'x').close()
os.utime(path, ({STAMP}, {STAMP}))
print(path)
'''

# Only the format run.sh names a run directory with.
STUB_DATE = f'''#!/bin/sh
[ "$*" = '+%Y%m%d-%H%M%S' ] || {{ echo "date stub: unexpected arguments: $*" >&2; exit 1; }}
echo {NOW}
'''


@dataclass
class Result:
    code: int
    out: str
    err: str
    calls: list
    inside: list  # the python3 and bazel calls in the container, with inside=True

    def runs(self) -> list:
        """The containers that do the work: every docker run but the probe."""
        return [c for c in self.calls if c[0] == 'run' and '--entrypoint' not in c]

    def probes(self) -> list:
        return [c for c in self.calls if c[0] == 'run' and '--entrypoint' in c]

    def run(self) -> list:
        [call] = self.runs()
        return call


def volumes(call: list) -> list:
    return [call[i + 1] for i, a in enumerate(call) if a == '-v']


def handed(call: list) -> list:
    """What follows $0 (run.sh) in the container's bash -c."""
    i = call.index('-c')
    assert call[i + 2] == 'run.sh'
    return call[i + 3:]


class RunSh:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.bin = tmp / 'bin'
        self.bin.mkdir()
        for name, text in (('docker', STUB_DOCKER), ('df', STUB_DF), ('mktemp', STUB_MKTEMP),
                           ('date', STUB_DATE), ('uname', STUB_UNAME)):
            (self.bin / name).write_text(text)
            (self.bin / name).chmod(0o755)
        self.inside = tmp / 'inside'
        self.inside.mkdir()
        for name, text in (('python3', STUB_INSIDE_PYTHON), ('bazel', STUB_INSIDE_BAZEL)):
            (self.inside / name).write_text(text)
            (self.inside / name).chmod(0o755)
        self.inside_log = tmp / 'inside.log'
        self.log = tmp / 'docker.log'
        self.stamp = tmp / 'stamp'
        self.fmu = tmp / 'fmus' / 'car.fmu'
        self.fmu.parent.mkdir()
        self.fmu.write_bytes(b'')

    def __call__(self, *args, script: Path = RUN_SH, cwd: Path | None = None,
                 inside: bool = False, **env: str) -> Result:
        self.log.write_text('')
        self.inside_log.write_text('')
        # Only what run.sh needs: no VCU_SIL_FMU from the session running this.
        environ = {'PATH': f'{self.bin}{os.pathsep}{os.environ["PATH"]}',
                   'HOME': str(self.tmp), 'TMPDIR': str(self.tmp),
                   'STUB_LOG': str(self.log), 'STUB_STAMP': str(self.stamp), **env}
        if inside:
            environ.update(STUB_INSIDE=str(self.inside), STUB_INSIDE_LOG=str(self.inside_log),
                           STUB_REPO=str(REPO), STUB_PYTHON=sys.executable,
                           STUB_PYTHONPATH=os.pathsep.join(
                               p for p in sys.path if p and Path(p).resolve() != SIL / 'host'))
        p = subprocess.run(['bash', str(script), *map(str, args)], cwd=cwd or self.tmp,
                           env=environ, capture_output=True, text=True, check=False,
                           timeout=60)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        inner = [json.loads(line) for line in self.inside_log.read_text().splitlines()]
        return Result(p.returncode, p.stdout, p.stderr, calls, inner)


@pytest.fixture
def sh(tmp_path):
    return RunSh(tmp_path)


def test_help_is_the_header_comment(sh):
    r = sh('--help')
    lines = r.out.splitlines()
    assert r.code == 0 and r.calls == []
    assert lines[0] == 'Runs the VCU firmware against the car model in the SIL dev container.'
    assert '  boards/VCU/Sil/run.sh --check [--strict] [--explain] [--errors-only]' in lines
    assert "needs neither, just Python 3.11+ with PyYAML. --test runs the SIL's C++" in lines
    assert 'check passed, 1 the car model failed, 3 a check failed (an invariant or' in lines
    assert lines[-5:] == [
        'that does not build or a scenario that cannot run. A run that stops before',
        'it starts leaves no run directory, and a reused --out as it was. Two runs',
        "never write to one run directory at the same time. If a run's default",
        'directory exists, the run gets -2, -3 and so on. A run into an --out that',
        'another run is still writing to stops.']


def test_a_value_may_follow_its_option_after_an_equals(sh):
    out = sh.tmp / 'runs' / 'a=b'  # only the first = splits
    spaced = sh('--fmu', sh.fmu, '--out', out, '--scenario', 'part-throttle', '--no-plot')
    joined = sh(f'--fmu={sh.fmu}', f'--out={out}', '--scenario=part-throttle', '--no-plot')
    assert spaced.code == joined.code == 0
    assert joined.run() == spaced.run()
    assert f'{sh.fmu.parent}:/fmu:ro' in volumes(joined.run())
    assert f'{out}:/out' in volumes(joined.run())
    assert handed(joined.run()) == ['/fmu/car.fmu', 'part-throttle', '--no-plot']


@pytest.mark.parametrize('args, message', [
    (['--fmu='], '--fmu needs a path'),
    (['--out='], '--out needs a path'),
    (['--scenario='], '--scenario needs a name or a .yml file'),
    (['--view='], '--view needs a run directory'),
    (['--port='], '--port needs a number'),
    (['--check', '--scenario'], '--scenario needs a name or a .yml file'),
    (['--out', ''], '--out needs a path'),
])
def test_an_option_without_its_value_stops_before_docker(sh, args, message):
    r = sh(*args)
    assert (r.code, r.err, r.calls) == (2, f'run.sh: {message}\n', [])


def _inside(sh):
    return {
        'name': ('launch', None, 'launch'),
        'absolute': (SIL / 'scenarios' / 'launch.yml', None, LAUNCH_IN_CONTAINER),
        'relative': ('scenarios/launch.yml', SIL, LAUNCH_IN_CONTAINER),
        'symlinked-checkout': (sh.tmp / 'checkout' / 'boards/VCU/Sil/scenarios/launch.yml',
                               None, LAUNCH_IN_CONTAINER),
        'symlinked-folder': (sh.tmp / 'alias' / 'launch.yml', None, LAUNCH_IN_CONTAINER),
    }


@pytest.mark.parametrize('spelling', ['name', 'absolute', 'relative', 'symlinked-checkout',
                                      'symlinked-folder'])
def test_check_hands_a_name_as_is_and_a_file_as_its_path_under_work_lhre(sh, spelling):
    (sh.tmp / 'checkout').symlink_to(REPO, target_is_directory=True)
    (sh.tmp / 'alias').symlink_to(SIL / 'scenarios', target_is_directory=True)
    arg, cwd, expected = _inside(sh)[spelling]
    r = sh('--check', arg, cwd=cwd)
    assert r.code == 0, r.err
    assert handed(r.run()) == [expected]


def test_through_a_symlinked_checkout_the_real_one_is_mounted(sh):
    (sh.tmp / 'checkout').symlink_to(REPO, target_is_directory=True)
    sil = sh.tmp / 'checkout' / 'boards/VCU/Sil'
    r = sh('--check', 'scenarios/launch.yml', script=sil / 'run.sh', cwd=sil)
    assert r.code == 0, r.err
    assert volumes(r.run()) == [f'{REPO}:/work/lhre:ro']
    assert handed(r.run()) == [LAUNCH_IN_CONTAINER]
    r = sh('--fmu', sh.fmu, '--out', sh.tmp / 'run', script=sil / 'run.sh')
    assert r.code == 0, r.err
    assert volumes(r.run())[0] == f'{REPO}:/work/lhre:ro'


def _unseen(sh):
    (sh.tmp / 'mine.yml').write_text((SIL / 'scenarios' / 'launch.yml').read_text())
    (sh.tmp / 'link.yml').symlink_to(SIL / 'scenarios' / 'launch.yml')
    outside = ('is outside this checkout, the only folder the SIL container sees; move it '
               'under boards/VCU/Sil/scenarios/')
    return {
        'outside': (sh.tmp / 'mine.yml', outside),
        # The link is outside even though its target is not: the container
        # would see neither the link nor that path.
        'link-from-outside': (sh.tmp / 'link.yml', outside),
        'missing': (sh.tmp / 'gone.yml', None),
        'yml-name-not-here': ('launch.yml', None),
    }


@pytest.mark.parametrize('case', ['outside', 'link-from-outside', 'missing',
                                  'yml-name-not-here'])
def test_a_file_the_container_cannot_see_stops_before_any_container(sh, case):
    arg, outside = _unseen(sh)[case]
    message = f'run.sh: {arg} {outside}\n' if outside else f'run.sh: no scenario file at {arg}\n'
    r = sh('--check', 'launch', arg)
    assert (r.code, r.err, r.runs()) == (2, message, [])
    out = sh.tmp / 'runs' / 'new'
    r = sh('--fmu', sh.fmu, '--out', out, '--scenario', arg)
    assert (r.code, r.err, r.runs()) == (2, message, [])
    assert not out.exists() and not out.parent.exists()


def test_check_passes_options_then_each_scenario_option(sh):
    r = sh('--check', '--strict', 'launch', '--scenario', 'part-throttle', '--explain',
           '--scenario=brake-over-throttle', inside=True)
    assert r.code == 0, r.err
    assert handed(r.run()) == ['--strict', 'launch', '--explain', 'part-throttle',
                               'brake-over-throttle']
    # The real check takes names after an option too.
    assert [line.split(':')[0] for line in r.out.splitlines() if line.startswith('ok ')] == [
        'ok launch', 'ok part-throttle', 'ok brake-over-throttle']
    # The check container gets the checkout read-only, and the variable that
    # keeps scenarios in it, and nothing else.
    assert r.run()[:7] == ['run', '--rm', '-v', f'{REPO}:/work/lhre:ro', '-e',
                           f'{scenario_file.ROOT_VAR}=/work/lhre', 'lhre-vcu-sil:local']
    assert handed(sh('--check').run()) == []


def test_check_needs_no_fmu_and_no_room_for_a_build(sh):
    gone = str(sh.tmp / 'gone.fmu')
    full = {'STUB_VOLUME_FREE_KB': '1', 'STUB_FREE_KB': '1', 'STUB_UNAME': 'Darwin'}
    r = sh('--check', VCU_SIL_FMU=gone, **full)
    assert (r.code, len(r.runs()), r.probes()) == (0, 1, [])
    r = sh('--fmu', sh.fmu, STUB_VOLUME_FREE_KB='1')
    assert (r.code, r.runs()) == (2, [])
    assert r.err.startswith("run.sh: less than 10 GB free on Docker's disk")
    assert sh(VCU_SIL_FMU=gone).err == f'run.sh: no FMU at {gone}\n'
    assert sh().err == 'run.sh: --fmu PATH (or VCU_SIL_FMU) is required\n'


@pytest.mark.parametrize('args, expected', [
    ([], 'launch'),
    (['--scenario', 'launch', '--scenario', 'part-throttle'], 'part-throttle'),
    (['--scenario', SIL / 'scenarios' / 'launch.yml'], LAUNCH_IN_CONTAINER),
])
def test_a_run_drives_the_last_scenario_option(sh, args, expected):
    r = sh('--fmu', sh.fmu, '--out', sh.tmp / 'run', *args)
    assert r.code == 0, r.err
    assert handed(r.run()) == ['/fmu/car.fmu', expected]


def test_a_run_checks_its_scenario_before_it_builds(sh):
    r = sh('--fmu', sh.fmu, '--out', sh.tmp / 'runs' / 'new', '--scenario', 'part-throttle',
           '--no-plot', inside=True)
    assert r.code == 0, r.err
    assert 'ok part-throttle: ' in r.out and 'warnings not checked' in r.out
    assert [call[:3] for call in r.inside] == [
        ['python3', '-m', 'vcusil.check'], ['bazel', 'build', '--config=local'],
        ['bazel', 'info', '--config=local'], ['python3', '-m', 'vcusil']]
    assert r.inside[0] == ['python3', '-m', 'vcusil.check', '--errors-only', 'part-throttle']
    assert r.inside[-1] == [
        'python3', '-m', 'vcusil', '--lib', '/stub/bazel-bin/boards/VCU/libvcu_sil.so',
        '--can-table', '/stub/bazel-bin/lib/codegen/can_table/can_table.json',
        '--fmu', '/fmu/car.fmu', '--out', '/out', '--scenario', 'part-throttle', '--no-plot']


@pytest.mark.parametrize('scenario', ['no-such-drive', SIL / 'README.md'])
def test_a_scenario_that_cannot_run_stops_before_the_build(sh, scenario):
    out = sh.tmp / 'runs' / 'new'
    r = sh('--fmu', sh.fmu, '--out', out, '--scenario', scenario, inside=True)
    assert r.code == 2, r.err
    # The container got the name as it is, or the file under /work/lhre. The
    # stub docker maps that path back to the checkout for the real check.
    assert handed(r.run())[1] == (scenario if isinstance(scenario, str)
                                  else '/work/lhre/boards/VCU/Sil/README.md')
    assert r.inside == [['python3', '-m', 'vcusil.check', '--errors-only', str(scenario)]]
    assert r.out.startswith('FAIL ') and '[' in r.err
    assert not out.exists()


def test_a_check_that_crashes_stops_with_2_before_the_build(sh):
    # A traceback exits 1, which would read as "the car model failed".
    out = sh.tmp / 'runs' / 'new'
    r = sh('--fmu', sh.fmu, '--out', out, inside=True, STUB_CHECK_EXIT='1')
    assert r.code == 2, r.err
    assert [call[:3] for call in r.inside] == [['python3', '-m', 'vcusil.check']]
    assert not out.exists()


def test_a_firmware_that_does_not_build_stops_with_2(sh):
    out = sh.tmp / 'runs' / 'new'
    r = sh('--fmu', sh.fmu, '--out', out, inside=True, STUB_BUILD_EXIT='1')
    assert r.code == 2
    assert 'run.sh: libvcu_sil.so did not build' in r.err
    assert [call[:2] for call in r.inside] == [['python3', '-m'], ['bazel', 'build']]
    assert not out.exists()


# vcusil's own status, 0 to 3, is run.sh's. Any other, such as a crash
# in the firmware library (139, SIGSEGV), is the harness's: 2.
@pytest.mark.parametrize('vcusil, status', [('0', 0), ('1', 1), ('2', 2), ('3', 3), ('139', 2)])
def test_run_sh_exits_with_vcusil_s_status(sh, vcusil, status):
    r = sh('--fmu', sh.fmu, '--out', sh.tmp / 'runs' / 'new', inside=True,
           STUB_VCUSIL_EXIT=vcusil)
    assert r.code == status, r.err
    assert r.inside[-1][:3] == ['python3', '-m', 'vcusil']


def _links(sh) -> Path:
    """fake_sil's checkout, with links in scenarios/ that the container can
    follow and links that it cannot."""
    sil = fake_sil(sh)
    fake, sc = sil.parents[2], sil / 'scenarios'
    (fake / 'extra').mkdir()
    (fake / 'extra' / 'x.yml').write_text('')
    (sh.tmp / 'away').mkdir()
    (sh.tmp / 'away' / 'x.yml').write_text('')
    (sh.tmp / 'elsewhere.yml').write_text('')
    links = {
        'alias.yml': 'my-drive.yml', 'chain.yml': 'alias.yml',
        # A relative link to a folder in the checkout.
        'more': '../../../../extra', 'deep.yml': 'more/x.yml',
        'escape.yml': '../../../../../elsewhere.yml',
        # Out of the checkout and back in: the container has no fake/ above
        # its /work/lhre.
        'back.yml': '../../../../../fake/boards/VCU/Sil/scenarios/my-drive.yml',
        'out': '../../../../../away', 'viafolder.yml': 'out/x.yml',
        'absolute.yml': str(sc / 'my-drive.yml'),
        'absdir': str(fake / 'extra'), 'viadir.yml': 'absdir/x.yml',
        'dangling.yml': 'gone.yml', 'loop.yml': 'loop.yml',
    }
    for name, target in links.items():
        (sc / name).symlink_to(target)
    return sil


IN_FAKE = '/work/lhre/boards/VCU/Sil/scenarios/'


@pytest.mark.parametrize('spelled', [False, True])
@pytest.mark.parametrize('arg, handed_as', [
    ('alias', 'alias'), ('chain', 'chain'), ('deep', 'deep'), ('my-drive', 'my-drive'),
    ('scenarios/alias.yml', IN_FAKE + 'alias.yml'), ('scenarios/chain.yml', IN_FAKE + 'chain.yml'),
    ('scenarios/deep.yml', IN_FAKE + 'deep.yml'),
    # Not a link: the check reports a name with no file.
    ('no-such-drive', 'no-such-drive')])
def test_a_relative_link_that_stays_in_the_checkout_runs(sh, arg, handed_as, spelled):
    sil = _links(sh)
    if spelled:  # through a symlinked spelling of the checkout
        (sh.tmp / 'spelled').symlink_to(sil.parents[2], target_is_directory=True)
        sil = sh.tmp / 'spelled' / 'boards/VCU/Sil'
    r = sh('--check', arg, script=sil / 'run.sh', cwd=sil)
    assert r.code == 0, r.err
    assert handed(r.run()) == [handed_as]


@pytest.mark.parametrize('spelled', [False, True])
@pytest.mark.parametrize('arg', ['escape', 'scenarios/escape.yml', 'back', 'scenarios/back.yml',
                                 'viafolder', 'scenarios/viafolder.yml', 'absolute',
                                 'scenarios/absolute.yml', 'viadir', 'scenarios/viadir.yml',
                                 'dangling', 'loop'])
def test_a_link_the_container_cannot_follow_in_the_checkout_stops(sh, arg, spelled):
    sil = real = _links(sh)
    if spelled:
        (sh.tmp / 'spelled').symlink_to(sil.parents[2], target_is_directory=True)
        sil = sh.tmp / 'spelled' / 'boards/VCU/Sil'
    sc = real / 'scenarios'
    out = ('leads out of this checkout, which the SIL container mounts at /work/lhre. Copy the '
           'file under boards/VCU/Sil/scenarios/.')
    message = {
        'escape': out, 'back': out, 'viafolder': out,
        'absolute': f'goes through {sc}/absolute.yml, a link to the absolute path '
                    f'{sc}/my-drive.yml. The SIL container does not follow it. Make the link '
                    'relative.',
        'viadir': f'goes through {sc}/absdir, a link to the absolute path {real.parents[2]}/extra. '
                  'The SIL container does not follow it. Make the link relative.',
        'dangling': f'leads to {sc}/gone.yml, which is not a file',
        'loop': 'goes through more than 40 links',
    }[Path(arg).stem]
    for mode in (('--check', arg), ('--fmu', sh.fmu, '--scenario', arg)):
        r = sh(*mode, script=sil / 'run.sh', cwd=sil)
        assert (r.code, r.err, r.runs()) == (2, f'run.sh: {arg} {message}\n', [])
    assert not (real / 'out').exists()


def envs(call: list) -> list:
    return [call[i + 1] for i, a in enumerate(call) if a == '-e']


def test_only_a_check_and_a_run_keep_scenarios_in_the_checkout(sh):
    # vcusil refuses a scenario that leads out of the checkout when this is
    # set. The tests' own scenarios are in a temp dir, so --test does not set
    # it. The test uses scenario_file.ROOT_VAR, so run.sh and vcusil must use
    # one name for it.
    root = f'{scenario_file.ROOT_VAR}=/work/lhre'
    assert root in envs(sh('--check').run())
    assert root in envs(sh('--fmu', sh.fmu, '--out', sh.tmp / 'run').run())
    assert not any(e.startswith(scenario_file.ROOT_VAR) for e in envs(sh('--test').run()))


def test_a_run_hands_the_container_the_checkout_caches_fmu_and_run_directory(sh):
    out = sh.tmp / 'run'
    r = sh('--fmu', sh.fmu, '--out', out)
    assert volumes(r.run()) == [f'{REPO}:/work/lhre:ro',
                                f'lhre-sil-bazel-{UID}:/home/dev/.cache/bazel',
                                f'lhre-sil-bazelisk-{UID}:/home/dev/.cache/bazelisk',
                                f'{sh.fmu.parent}:/fmu:ro', f'{out}:/out']


# (directory before, what the run writes, its status) -> (run.sh's status,
# whether it says it wrote the run, whether the directory is still there)
RUN_DIRECTORIES = {
    'new-and-completed': ('none', 'new', '0', 0, True, True),
    'new-and-the-car-model-failed': ('none', 'new', '1', 1, True, True),
    'new-and-a-check-failed': ('none', 'new', '3', 3, True, True),
    # Docker's own statuses start at 125; a signal is 128 + its number.
    'new-and-killed-by-a-signal': ('none', 'new', '137', 2, True, True),
    # A directory run.sh made holds only this run, whatever the file clock.
    'new-with-a-meta-older-than-the-stamp': ('none', 'old', '0', 0, True, True),
    'new-and-stopped-before-it-started': ('none', None, '2', 2, False, False),
    'new-and-docker-failed': ('none', None, '125', 2, False, False),
    'reused-and-stopped-before-it-started': ('previous', None, '2', 2, False, True),
    'reused-and-completed': ('previous', 'new', '0', 0, True, True),
    'reused-empty-and-stopped-before-it-started': ('empty', None, '2', 2, False, True),
}


@pytest.mark.parametrize('case', RUN_DIRECTORIES)
def test_what_a_run_leaves_in_its_directory(sh, case):
    before, meta, status, code, wrote, kept = RUN_DIRECTORIES[case]
    out = sh.tmp / 'run'
    if before != 'none':
        out.mkdir()
    if before == 'previous':
        (out / 'meta.json').write_text('{"run": "the previous one"}')
        os.utime(out / 'meta.json', (OLD, OLD))
    env = {'STUB_EXIT': status, **({'STUB_META': meta} if meta else {})}
    r = sh('--fmu', sh.fmu, '--out', out, **env)
    assert r.code == code
    line = f'  wrote {out} (open it with: {RUN_SH} --view {out})\n'
    assert r.out == (line if wrote else '')
    assert out.is_dir() == kept
    assert not sh.stamp.exists()  # run.sh's trap removes it
    assert not (out / '.run.lock').exists()
    if before == 'previous' and not wrote:
        assert (out / 'meta.json').read_text() == '{"run": "the previous one"}'
        assert (out / 'meta.json').stat().st_mtime == OLD


def fake_sil(sh) -> Path:
    """run.sh in a checkout of its own under the test's temp dir. So the
    default run directory and any links are made there, not in the real
    one. scenarios/ holds an empty my-drive.yml."""
    sil = sh.tmp / 'fake' / 'boards/VCU/Sil'
    (sil / 'scenarios').mkdir(parents=True)
    (sil / 'scenarios' / 'my-drive.yml').write_text('')
    shutil.copy(RUN_SH, sil / 'run.sh')
    return sil


@pytest.mark.parametrize('scenario, stem', [('launch', 'launch'),
                                             ('scenarios/my-drive.yml', 'my-drive')])
def test_a_run_without_out_is_named_for_its_scenario(sh, scenario, stem):
    sil = fake_sil(sh)
    r = sh('--fmu', sh.fmu, '--scenario', scenario, script=sil / 'run.sh', cwd=sil,
           STUB_META='new')
    assert r.code == 0, r.err
    [out] = (sil / 'out').iterdir()
    assert out.name == f'{stem}-{NOW}'
    assert f'{out}:/out' in volumes(r.run())
    assert volumes(r.run())[0] == f'{sil.parents[2]}:/work/lhre:ro'
    expected = '/work/lhre/boards/VCU/Sil/scenarios/my-drive.yml' if '/' in scenario else stem
    assert handed(r.run()) == ['/fmu/car.fmu', expected]


def test_a_default_run_directory_is_never_shared(sh):
    # Earlier runs that started in the same second, the date stub's NOW.
    sil = fake_sil(sh)
    first = sil / 'out' / f'launch-{NOW}'
    first.mkdir(parents=True)
    (first / 'meta.json').write_text('{"run": "the first one"}')
    (sil / 'out' / f'launch-{NOW}-2').mkdir()
    r = sh('--fmu', sh.fmu, script=sil / 'run.sh', cwd=sil, STUB_META='new')
    assert r.code == 0, r.err
    assert f'{sil}/out/launch-{NOW}-3:/out' in volumes(r.run())
    assert sorted(p.name for p in (sil / 'out').iterdir()) == [
        f'launch-{NOW}', f'launch-{NOW}-2', f'launch-{NOW}-3']
    assert (first / 'meta.json').read_text() == '{"run": "the first one"}'
    assert list((sil / 'out' / f'launch-{NOW}-2').iterdir()) == []


def test_a_run_holds_its_directory_until_it_ends(sh):
    out = sh.tmp / 'run'
    seen = sh.tmp / 'seen'
    r = sh('--fmu', sh.fmu, '--out', out, STUB_META='new', STUB_SEES_LOCK=str(seen))
    assert r.code == 0, r.err
    assert seen.read_text() == 'True'
    assert sorted(p.name for p in out.iterdir()) == ['meta.json']


def test_a_run_into_a_directory_another_run_is_using_stops(sh):
    out = sh.tmp / 'run'
    (out / '.run.lock').mkdir(parents=True)
    (out / 'meta.json').write_text('{"run": "the other one"}')
    r = sh('--fmu', sh.fmu, '--out', out, STUB_META='new')
    assert (r.code, r.runs()) == (2, [])
    assert r.err == (f'run.sh: another run is writing to {out} (if none is, remove '
                     f'{out}/.run.lock)\n')
    # The other run's lock and files stay as they were.
    assert (out / '.run.lock').is_dir()
    assert (out / 'meta.json').read_text() == '{"run": "the other one"}'


def test_a_run_sh_killed_while_its_container_runs_keeps_the_lock(sh):
    # The container may still write, so a second run must not start.
    out = sh.tmp / 'run'
    out.mkdir()
    r = sh('--fmu', sh.fmu, '--out', out, STUB_TERM='1')
    assert r.code == -15 and len(r.runs()) == 1  # SIGTERM
    assert (out / '.run.lock').is_dir()
    assert not sh.stamp.exists()  # the trap still removes the stamp
    r = sh('--fmu', sh.fmu, '--out', out)
    assert (r.code, r.runs()) == (2, [])
    assert r.err == (f'run.sh: another run is writing to {out} (if none is, remove '
                     f'{out}/.run.lock)\n')


@pytest.mark.parametrize('status', ['0', '137'])
def test_a_run_waits_for_its_container_before_it_unlocks(sh, status):
    # 137: a docker CLI killed on its own, which leaves its container running.
    out = sh.tmp / 'run'
    seen = sh.tmp / 'seen'
    cid = f'{sh.stamp}.cid'
    r = sh('--fmu', sh.fmu, '--out', out, STUB_META='new', STUB_EXIT=status,
           STUB_WAIT_SEES_LOCK=str(seen))
    assert r.code == (0 if status == '0' else 2)
    run = r.run()
    assert run[run.index('--cidfile') + 1] == cid
    assert r.calls[r.calls.index(run) + 1:] == [['wait', 'stub-cid']]
    assert seen.read_text() == 'True'  # still locked while it waits
    assert not (out / '.run.lock').exists()
    assert not Path(cid).exists()  # the trap removes it


def test_a_run_that_stops_after_it_locks_its_directory_unlocks_it(sh):
    # mktemp fails on a stamp an earlier run left, after the lock is taken.
    sh.stamp.write_text('')
    out = sh.tmp / 'run'
    out.mkdir()
    r = sh('--fmu', sh.fmu, '--out', out)
    assert (r.code, r.runs()) == (2, [])
    assert r.err.endswith('run.sh: cannot make a temporary file\n')
    assert list(out.iterdir()) == []


def test_an_out_that_cannot_be_a_directory_stops_before_any_container(sh):
    taken = sh.tmp / 'a-file'
    taken.write_text('not a run')
    r = sh('--fmu', sh.fmu, '--out', taken)
    assert (r.code, r.runs()) == (2, [])
    assert r.err.endswith(f'run.sh: cannot make the run directory {taken}\n')
    assert taken.read_text() == 'not a run'


def test_view_takes_its_values_after_an_equals_too(sh):
    run = sh.tmp / 'run'
    run.mkdir()
    (run / 'run.mcap').write_bytes(b'')
    r = sh(f'--view={run}', '--port=18090')
    assert r.code == 0, r.err
    assert [c[:2] for c in r.calls] == [['info'], ['rm', '-f'], ['run', '-d']]
    assert r.calls[1][2] == f'lhre-sil-view-{UID}'
    assert '127.0.0.1:18090:8080' in r.run() and f'{run}:/src/data:ro' in volumes(r.run())
    assert r.out.startswith('Open http://127.0.0.1:18090/?ds=remote-file&ds.url=')


def test_test_mode_hands_pytest_only_its_own_options(sh):
    r = sh('--test')
    assert r.code == 0, r.err
    assert handed(r.run()) == [] and 'VCU_SIL_FMU=' in r.run()
    r = sh('--test', '--fmu', sh.fmu, '-k', 'a b')
    assert handed(r.run()) == ['-k', 'a b'] and 'VCU_SIL_FMU=/fmu/car.fmu' in r.run()


def test_every_shipped_scenario_is_a_name_run_sh_passes_through(sh):
    """Names, not paths, so neither the check nor a run maps them."""
    names = scenario_file.names()
    r = sh('--check', *names)
    assert r.code == 0, r.err
    assert handed(r.run()) == names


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
def test_a_build_needs_10_gb_where_the_cache_volume_is(sh, case, mode):
    volume_kb, os_name, host_kb, probe_exit, error = ROOM[case]
    env = {'STUB_VOLUME_FREE_KB': str(volume_kb), 'STUB_UNAME': os_name,
           'STUB_PROBE_EXIT': probe_exit}
    if host_kb == 'fail':
        env['STUB_DF_EXIT'] = '1'
    elif host_kb is not None:
        env['STUB_FREE_KB'] = str(host_kb)
    out = sh.tmp / 'run'
    args = ['--test'] if mode == 'test' else ['--fmu', sh.fmu, '--out', out]
    r = sh(*args, **env)
    [probe] = r.probes()
    assert probe[:4] == ['run', '--rm', '--entrypoint', 'df']
    assert probe[probe.index('-v') + 1] == f'lhre-sil-bazel-{UID}:/home/dev/.cache/bazel'
    assert probe[-3:] == ['lhre-vcu-sil:local', '-Pk', '/home/dev/.cache/bazel']
    if error:
        assert (r.code, r.err, r.runs()) == (2, error, [])
        assert not out.exists()
    else:
        assert (r.code, len(r.runs())) == (0, 1), r.err


@pytest.mark.parametrize('image_is_there', [True, False])
def test_the_room_check_runs_before_a_rebuild_and_after_a_first_build(sh, image_is_there):
    r = sh('--test', **({} if image_is_there else {'STUB_NO_IMAGE': '1'}))
    assert r.code == 0, r.err
    order = ['probe' if '--entrypoint' in c else c[0] for c in r.calls
             if c[0] in ('build', 'run')]
    assert order == (['probe', 'build', 'run'] if image_is_there else ['build', 'probe', 'run'])


def test_a_full_disk_stops_a_rebuild_before_it_starts(sh):
    r = sh('--test', STUB_VOLUME_FREE_KB='1')
    assert (r.code, r.runs(), len(r.probes())) == (2, [], 1)
    assert not [c for c in r.calls if c[0] == 'build']
