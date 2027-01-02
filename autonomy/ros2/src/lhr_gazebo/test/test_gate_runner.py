"""Exercise gate planning and provenance without starting or killing ROS processes."""

import os
from pathlib import Path
import secrets
import subprocess

import pytest
import yaml


TOOLS = Path(__file__).parents[4] / 'testing/tools/gate'
FAULT_TOOLS = TOOLS.parent / 'fault_injection'
HERE_LINE = 'HERE=$(cd "$(dirname "$0")" && pwd)'


def runner_prefix():
    """Load the runner's functions without executing its campaign or cleanup."""
    script = (TOOLS / 'run_gate.sh').read_text()
    # Without the marker the whole campaign would run, cleanup included.
    assert '# Skidpad joins the matrix' in script
    return script.split('# Skidpad joins the matrix')[0].replace(HERE_LINE, f'HERE="{TOOLS}"')


def fault_prefix():
    """Load the fault runner's functions without running its campaign."""
    script = (FAULT_TOOLS / 'run_faults.sh').read_text()
    assert '# The campaign.' in script
    return script.split('# The campaign.')[0].replace(HERE_LINE, f'HERE="{FAULT_TOOLS}"')


def gate_stack():
    """Return stack.args as the runners read it, through their own helper."""
    line = subprocess.run(['bash', '-c', f'source "{TOOLS}/stack.sh"; gate_stack'],
                          text=True, capture_output=True, check=True).stdout.split()
    return dict(arg.split(':=', 1) for arg in line)


def test_gate_stack_is_the_sim_v2_stack():
    """The file is the one place the gated stack is written down (#237), FMU plant included."""
    assert gate_stack() == {
        'plant': 'fmu', 'perception': 'lidar', 'estimator': 'ekf', 'safety': 'true',
        'lidar_source': 'mid360', 'enable_stereo_camera': 'true',
        'enable_camera_lidar_fusion': 'true',
        # Sim v2 runs the FMU's sensors with noise (#205, #171), and without the
        # IMU startup bias until the EKF estimates it (#87).
        'imu_noise': 'true', 'imu_startup_bias': 'false', 'wheel_speed_noise_std': '0.05'}


@pytest.mark.parametrize('content', ['', '# only a comment\n', 'perception:=lidar\nnot one\n',
                                     'fault:=a b\n', 'a:=b:=c\n'])
@pytest.mark.parametrize('runner', ['gate', 'faults'])
def test_runners_refuse_an_unreadable_stack(tmp_path, content, runner):
    """A broken stack file stops the runner before any run is planned."""
    stack = tmp_path / 'stack.args'
    stack.write_text(content)
    prefix = runner_prefix() if runner == 'gate' else fault_prefix()
    env = dict(os.environ, GATE_STACK_FILE=str(stack), OUT=str(tmp_path))
    result = subprocess.run(['bash', '-c', prefix + '\necho planned'],
                            env=env, text=True, capture_output=True)
    assert result.returncode == 2
    assert 'planned' not in result.stdout
    assert 'gate stack' in result.stderr


def recorded(runner, tmp_path, extra=None):
    """Return what the runner's bags would record, and the shell's result."""
    prefix = runner_prefix() if runner == 'gate' else fault_prefix()
    env = dict(os.environ, OUT=str(tmp_path))
    env.pop('RECORD_TOPICS', None)
    if extra is not None:
        env['RECORD_TOPICS'] = extra
    return subprocess.run(['bash', '-c', prefix + '\necho "$TOPICS"'],
                          env=env, text=True, capture_output=True)


@pytest.mark.parametrize('runner', ['gate', 'faults'])
def test_record_topics_adds_each_topic_once_to_every_bag(tmp_path, runner):
    """A port's parity bags need its inputs; the runner's own topics stay."""
    own = recorded(runner, tmp_path).stdout.split()
    assert '/clock' in own and '/lhr/imu/data' not in own
    more = recorded(runner, tmp_path, '/lhr/imu/data /clock /lhr/imu/data')
    assert more.returncode == 0, more.stderr
    assert more.stdout.split() == own + ['/lhr/imu/data']


@pytest.mark.parametrize('bad', ['lhr/imu/data', '/lhr/imu data?', '/lhr/*'])
@pytest.mark.parametrize('runner', ['gate', 'faults'])
def test_record_topics_refuses_a_name_that_would_record_nothing(tmp_path, runner, bad):
    """ros2 bag would skip a relative or malformed name without a word."""
    result = recorded(runner, tmp_path, bad)
    assert result.returncode == 2
    assert result.stdout == ''
    assert 'RECORD_TOPICS' in result.stderr


@pytest.mark.parametrize('runner', ['gate', 'faults'])
def test_every_bag_records_the_moving_car(tmp_path, runner):
    """The FMU car's meshes, part frames and joints replay from the bag alone (#454)."""
    own = recorded(runner, tmp_path).stdout.split()
    assert {'/tf', '/lhr/vehicle/joint_states', '/lhr/vehicle/scene'} <= set(own)


def test_every_gate_bag_records_the_colors_of_the_camera(tmp_path):
    """The camera check fails without them (#619), and a stop needs the map that it judged."""
    own = recorded('gate', tmp_path).stdout.split()
    assert {'/lhr/perception/cones_fused', '/lhr/track/centerline/cone_map',
            '/lhr/mission/hold_brake'} <= set(own)


@pytest.mark.parametrize('runner', ['gate', 'faults'])
def test_every_bag_asks_for_the_latched_scene(tmp_path, runner):
    """The scene is sent once, so the recorder asks for transient local, not by inference."""
    prefix = runner_prefix() if runner == 'gate' else fault_prefix()
    result = subprocess.run(['bash', '-c', prefix + '\necho "$RECORD_QOS"'],
                            env=dict(os.environ, OUT=str(tmp_path)),
                            text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    qos = Path(result.stdout.strip())
    assert qos.resolve() == (TOOLS.parents[2] / 'ros2/src/lhr_vehicle/config'
                             / 'record_qos.yaml').resolve()
    scene = yaml.safe_load(qos.read_text())['/lhr/vehicle/scene']
    assert scene['durability'] == 'transient_local'
    script = (TOOLS / 'run_gate.sh' if runner == 'gate' else FAULT_TOOLS / 'run_faults.sh')
    record = [line for line in script.read_text().splitlines() if 'ros2 bag record' in line]
    assert len(record) == 1
    assert '--qos-profile-overrides-path "$RECORD_QOS"' in record[0]


def test_record_qos_refuses_when_the_file_is_missing(tmp_path):
    """A recorder without the override could miss the scene and say nothing."""
    moved = tmp_path / 'stack.sh'
    moved.write_text((TOOLS / 'stack.sh').read_text())
    result = subprocess.run(['bash', '-c', f'source "{moved}"; record_qos'],
                            text=True, capture_output=True)
    assert result.returncode == 2
    assert result.stdout == ''
    assert 'record_qos' in result.stderr


@pytest.mark.parametrize('style', ['autocross', 'rules_autocross'])
@pytest.mark.parametrize('baseline', ['0', '1'])
@pytest.mark.parametrize('imports', ['', 'amz_fsg amz_fsi'])
def test_gate_plan_selects_fusion_without_changing_truth_baselines(
        tmp_path, style, baseline, imports):
    """Every event runs the whole gate stack; only truth baselines opt out."""
    world = tmp_path / 'skidpad.sdf'
    world.touch()
    env = dict(os.environ, TRACK_STYLE=style, SEEDS='1 2', REPEATS='2',
               ACCEL_REPEATS='1', SKIDPAD_REPEATS='1', BASELINE=baseline, OUT=str(tmp_path),
               REAL_TRACKS=imports, ALLOW_NONCOMPLIANT='1')
    result = subprocess.run(
        ['bash', '-c', runner_prefix() + '\nSKIDPAD_WORLD="$1"\nplan', 'test', str(world)],
        env=env, text=True, capture_output=True, check=True)
    rows = {line.split()[0]: dict(arg.split(':=', 1) for arg in line.split()[1:])
            for line in result.stdout.splitlines()}
    expected = {f'{style}_s{s}_r{r}' for s in (1, 2) for r in (1, 2)}
    expected |= {'acceleration_r1', 'skidpad_r1'}
    expected |= {f'{name}_s1_r1' for name in imports.split()} | {f'phone_{style}_s1_r1'}
    if baseline == '1':
        expected |= {f'baseline_{style}_s{s}' for s in (1, 2)}
        expected |= {f'baseline_{name}_s1' for name in imports.split()}
    assert set(rows) == expected
    stack = gate_stack()
    for run_id, args in rows.items():
        if run_id.startswith('baseline_'):
            assert args['perception'] == 'sim'
            assert args['estimator'] == 'truth'
            assert args['safety'] == 'true'
            assert args.get('lidar_source', 'gazebo') == 'gazebo'
            assert args.get('enable_stereo_camera', 'false') == 'false'
            assert args.get('enable_camera_lidar_fusion', 'false') == 'false'
        else:
            assert stack.items() <= args.items(), f'{run_id} leaves out part of the gate stack'
    assert rows['skidpad_r1']['mission'] == 'skidpad'


@pytest.mark.parametrize('baseline', ['0', '1'])
@pytest.mark.parametrize('first', ['1', '101'])
def test_gate_draws_are_distinct_recorded_and_independent_of_track(tmp_path, baseline, first):
    env = dict(os.environ, SEEDS='7 9', REPEATS='2', ACCEL_REPEATS='3', SKIDPAD_REPEATS='1',
               BASELINE=baseline, IMU_SEED=first, OUT=str(tmp_path))
    world = tmp_path / 'skidpad.sdf'
    world.touch()
    command = ['bash', '-c', runner_prefix() + '\nSKIDPAD_WORLD="$1"\nplan', 'test', str(world)]
    result = subprocess.run(command, env=env, text=True, capture_output=True, check=True)
    assert result.stdout == subprocess.run(
        command, env=env, text=True, capture_output=True, check=True).stdout
    rows = {line.split()[0]: dict(arg.split(':=', 1) for arg in line.split()[1:])
            for line in result.stdout.splitlines() if not line.startswith('baseline_')}
    assert [int(args['imu_seed']) for args in rows.values()] == list(
        range(int(first), int(first) + 9))
    assert rows['autocross_s7_r1']['seed'] == rows['autocross_s7_r2']['seed'] == '7'
    assert rows['autocross_s9_r1']['seed'] == rows['autocross_s9_r2']['seed'] == '9'


@pytest.mark.parametrize('seed', ['-1', '4294967296', 'garbage'])
def test_gate_rejects_invalid_imu_seed_before_planning(tmp_path, seed):
    env = dict(os.environ, IMU_SEED=seed, OUT=str(tmp_path))
    result = subprocess.run(['bash', '-c', runner_prefix() + '\necho planned'],
                            env=env, text=True, capture_output=True)
    assert result.returncode == 2
    assert 'IMU_SEED' in result.stderr
    assert 'planned' not in result.stdout


def test_gate_seed_exhaustion_refuses_the_partial_plan(tmp_path):
    env = dict(os.environ, IMU_SEED='4294967295', SEEDS='1', REPEATS='2',
               ACCEL_REPEATS='0', SKIDPAD_REPEATS='0', BASELINE='0', OUT=str(tmp_path))
    result = subprocess.run(
        ['bash', '-c', runner_prefix() + '\nSKIDPAD_WORLD=/missing\nchecked_plan'],
        env=env, text=True, capture_output=True)
    assert result.returncode == 2
    assert result.stdout == ''
    assert 'plan failed' in result.stderr


def test_fault_plan_runs_every_case_and_clean_lap_on_the_gate_stack(tmp_path):
    """The fault matrix gates on the same stack as the gate (#237)."""
    cases = ('ekf_kill controller_kill controller_pause odom_nan odom_spike lidar_drop '
             'cmd_nan steer_freeze geofence')
    env = dict(os.environ, CASES=cases, SPEEDS='3 8', REPEATS='2', CLEAN_SEEDS='1 2',
               OUT=str(tmp_path))
    result = subprocess.run(['bash', '-c', fault_prefix() + '\nplan'],
                            env=env, text=True, capture_output=True, check=True)
    rows = {}
    for line in result.stdout.splitlines():
        run_id, kind, track, seed, v_max, secs, *launch = line.split()
        rows[run_id] = (kind, track, seed, v_max, secs, dict(a.split(':=', 1) for a in launch))
    expected = {f'{kind}_v{v}_r{r}' for kind in cases.split() for v in (3, 8) for r in (1, 2)}
    expected |= {'clean_s1', 'clean_s2'}
    assert set(rows) == expected
    stack = gate_stack()
    for run_id, (kind, track, seed, v_max, secs, args) in rows.items():
        assert stack.items() <= args.items(), f'{run_id} leaves out part of the gate stack'
        if kind == 'clean':
            assert (track, v_max) == ('rules_autocross', '5') and 'fault' not in args
            assert 'fault_min_speed_mps' not in args
        elif kind == 'geofence':
            assert args['safety_geofence_radius_m'] == '20' and 'fault' not in args
            assert 'fault_min_speed_mps' not in args
        else:
            assert (track, seed) == ('oval', '1')
            # 25 s of driving, after the 3 s in which the car stands still (DD.3.2.3).
            assert args['fault'] == kind and args['fault_after_s'] == '28'
            # Every injected fault waits for its tier's speed (#207).
            assert float(args['fault_min_speed_mps']) == pytest.approx(0.92 * float(v_max))
    assert rows['controller_pause_v3_r1'][5]['fault_duration_s'] == '3'


@pytest.mark.parametrize('kind, metrics, laps', [
    ('lidar_drop', 'false', 'true'), ('geofence', 'false', 'true'), ('clean', 'true', 'false')])
def test_only_fault_trials_keep_lapping(tmp_path, kind, metrics, laps):
    """
    A fault can start after the first lap, so its car must still be driving then.

    A clean run ends its own lap, as the gate's runs and the car do.
    """
    stubs = r"""
cleanup() { :; }
stop_launch() { :; }
python3() { :; }
setsid() { "$@"; }
ros2() { :; }
one_run "$1_r1" "$1" oval 1 5 60
"""
    subprocess.run(['bash', '-c', fault_prefix() + stubs, 'test', kind],
                   env=runner_env(tmp_path), text=True, capture_output=True, check=True)
    saved = (tmp_path / f'bags/{kind}_r1.args.txt').read_text().splitlines()
    args = dict(line.split(':=', 1) for line in saved)
    assert (args['enable_metrics'], args['keep_lapping']) == (metrics, laps)


def test_the_gate_drives_what_the_car_drives(tmp_path):
    """No planned run changes where its lap ends, so the gate tests the mission's own finish."""
    env = runner_env(tmp_path, SEEDS='1', REPEATS='1', ACCEL_REPEATS='1', SKIDPAD_REPEATS='0')
    result = subprocess.run(['bash', '-c', runner_prefix() + '\nSKIDPAD_WORLD=/missing\nplan'],
                            env=env, text=True, capture_output=True, check=True)
    assert 'autocross_s1_r1' in result.stdout
    assert not {'keep_lapping', 'autocross_finish_m'} & {
        arg.split(':=', 1)[0] for arg in result.stdout.split()}


def test_default_fault_matrix_is_the_sim_v2_cases(tmp_path):
    """The Sim v2 criteria's fault cases, and those of the silent failures (#614)."""
    env = dict(os.environ, SPEEDS='3', REPEATS='1', CLEAN_SEEDS='', OUT=str(tmp_path))
    env.pop('CASES', None)
    result = subprocess.run(['bash', '-c', fault_prefix() + '\nplan'],
                            env=env, text=True, capture_output=True, check=True)
    kinds = {line.split()[1] for line in result.stdout.splitlines()}
    assert kinds == {'ekf_kill', 'controller_kill', 'controller_pause', 'odom_nan',
                     'odom_spike', 'lidar_drop', 'cmd_nan', 'steer_freeze', 'imu_drop',
                     'wheel_drop', 'mission_kill', 'planner_kill', 'lidar_blind', 'lidar_old',
                     'detector_kill', 'fusion_kill', 'detector_kill_corner',
                     'fusion_kill_corner', 'planner_kill_corner', 'geofence',
                     'phone_stop', 'phone_lost', 'remote_stop'}


def test_a_corner_case_waits_for_the_turn_and_has_no_fast_tier(tmp_path):
    """The car cannot drive 8 m/s in the tight end of the oval, so that fault would never start."""
    env = dict(os.environ, CASES='planner_kill planner_kill_corner', SPEEDS='3 5 8', REPEATS='1',
               CLEAN_SEEDS='', OUT=str(tmp_path))
    result = subprocess.run(['bash', '-c', fault_prefix() + '\nplan'],
                            env=env, text=True, capture_output=True, check=True)
    rows = {line.split()[0]: line.split() for line in result.stdout.splitlines()}
    assert set(rows) == {'planner_kill_v3_r1', 'planner_kill_v5_r1', 'planner_kill_v8_r1',
                         'planner_kill_corner_v3_r1', 'planner_kill_corner_v5_r1'}
    for run_id, row in rows.items():
        args = dict(a.split(':=', 1) for a in row[6:])
        assert args['fault'] == 'planner_kill'
        assert float(args['fault_min_speed_mps']) == pytest.approx(0.92 * float(row[4]))
        assert row[1] == run_id.rsplit('_v', 1)[0]
        # The oval turns with a radius of 9 m at its ends and 42 m on its sides.
        assert ('_corner_' in run_id) == ('fault_min_curvature' in args)
        assert 1 / 42 < float(args.get('fault_min_curvature', '0.1')) < 1 / 9


@pytest.mark.parametrize('share, gate', [('0.5', 4.0), ('1', 8.0), ('0', 0.0)])
def test_fault_plan_scales_the_speed_gate_with_at_speed(tmp_path, share, gate):
    env = dict(os.environ, CASES='ekf_kill', SPEEDS='8', REPEATS='1', CLEAN_SEEDS='',
               AT_SPEED=share, OUT=str(tmp_path))
    result = subprocess.run(['bash', '-c', fault_prefix() + '\nplan'],
                            env=env, text=True, capture_output=True, check=True)
    (line,) = result.stdout.splitlines()
    args = dict(a.split(':=', 1) for a in line.split()[6:])
    assert float(args['fault_min_speed_mps']) == pytest.approx(gate)


@pytest.mark.parametrize('share', ['0,95', 'abc', '1.5', '-0.1', '.'])
def test_fault_runner_refuses_a_bad_at_speed(tmp_path, share):
    """A typo must stop the runner, not silently turn the speed gate off."""
    env = dict(os.environ, AT_SPEED=share, OUT=str(tmp_path))
    result = subprocess.run(['bash', '-c', fault_prefix() + '\necho planned'],
                            env=env, text=True, capture_output=True)
    assert result.returncode == 2
    assert 'planned' not in result.stdout
    assert 'AT_SPEED' in result.stderr


@pytest.mark.parametrize('style', ['autocross', 'rules_autocross'])
@pytest.mark.parametrize('extra', ['', 'fusion_camera_max_age_sec:=0.9'])
def test_completed_run_records_executed_arguments_and_resumes(tmp_path, style, extra):
    """Provenance includes common/world/extra arguments and is written after launch."""
    out = tmp_path / 'campaign with spaces'
    env = dict(os.environ, OUT=str(out), EXTRA=extra,
               RUN_S='12', SETTLE_S='5', HANG_S='30')
    # Replace only external commands. Keep one_run(), its background jobs and
    # completion/resume logic real; never let this test invoke process cleanup.
    stubs = r"""
cleanup() { :; }
pkill() { :; }
python3() {
    case "$1" in
        */generate_world.py) touch "$OUT/worlds/rules_autocross_seed9.sdf" ;;
        */watch_run.py)
            printf '%s\n' "$@" > "$OUT/watcher.txt"
            for _ in $(seq 100); do
                [ -e "$OUT/executed.txt" ] && break
                sleep .01
            done
            [ ! -e "$OUT/runs/$RUN_ID/args.txt" ] || touch "$OUT/early-marker"
            ;;
    esac
}
timeout() { return 97; }
ros2() {
    if [ "$1" = launch ]; then
        printf '%s\n' ros2 "$@" > "$OUT/executed.txt"
        echo launch >> "$OUT/launches.txt"
        [ ! -e "$OUT/runs/$RUN_ID/args.txt" ] || touch "$OUT/early-marker"
    fi
}
RUN_ID="${1}_s9_r1"
one_run "$RUN_ID" track_style:="$1" seed:=9 $STACK
one_run "$RUN_ID" track_style:="$1" seed:=9
"""
    subprocess.run(['bash', '-c', runner_prefix() + stubs, 'test', style],
                   env=env, text=True, capture_output=True, check=True)
    saved = (out / 'runs' / f'{style}_s9_r1' / 'args.txt').read_text().splitlines()
    assert saved == (out / 'executed.txt').read_text().splitlines()
    assert saved[:4] == ['ros2', 'launch', 'lhr_gazebo', 'gazebo_demo.launch.py']
    assert {'gui:=false',
            f'output_csv:={out}/runs/{style}_s9_r1/metrics.csv'} <= set(saved)
    # RViz is gone (ADR-036) and the launch leaves Foxglove off, so the gate
    # names neither viewer.
    assert not [arg for arg in saved if arg.startswith(('rviz:=', 'foxglove:='))]
    assert {f'{name}:={value}' for name, value in gate_stack().items()} <= set(saved)
    if extra:
        assert extra in saved
    worlds = [arg for arg in saved if arg.startswith('world:=')]
    assert worlds == ([f'world:={out}/worlds/rules_autocross_seed9.sdf']
                      if style == 'rules_autocross' else [])
    assert not (out / 'early-marker').exists()
    assert (out / 'launches.txt').read_text().splitlines() == ['launch']
    watcher = (out / 'watcher.txt').read_text().splitlines()
    assert watcher[0] == str(TOOLS / 'watch_run.py')
    options = dict(zip(watcher[1::2], watcher[2::2]))
    assert options['--cap'] == '12'
    assert options['--settle'] == '5'
    assert options['--hang'] == '30'
    assert int(options['--pid']) > 0
    assert options['--out'] == str(out / 'runs' / f'{style}_s9_r1' / 'end.txt')


# --- A plan that dies part way never runs half a campaign ---

RUNNERS = {
    'gate': (TOOLS / 'run_gate.sh', '# Skidpad joins the matrix', TOOLS),
    'faults': (FAULT_TOOLS / 'run_faults.sh', '# The campaign.', FAULT_TOOLS),
}
# Everything the campaign would start or kill, so no test touches a process.
CAMPAIGN_STUBS = r"""
pkill() { :; }
pgrep() { return 1; }
setsid() { :; }
ros2() { :; }
python3() { :; }
one_run() { echo "$1" >> "$OUT/ran.txt"; }
"""
# The runners' own settings: a stray one in the caller's environment must not
# change what a test plans.
RUNNER_VARS = ('SEEDS', 'REPEATS', 'ACCEL_REPEATS', 'SKIDPAD_REPEATS', 'PHONE_REPEATS',
               'BASELINE', 'TRACK_STYLE', 'EXTRA', 'GATE_STACK_FILE', 'CASES', 'SPEEDS',
               'CLEAN_SEEDS', 'TRACK', 'CLEAN_TRACK', 'AT_SPEED', 'AFTER', 'RUN_S',
               'CLEAN_S', 'FENCE', 'STALE_NAME', 'LHR_RUN_LOCK_DIR',
               'ROS_DOMAIN_ID', 'ROS_AUTOMATIC_DISCOVERY_RANGE', 'GZ_PARTITION', 'GZ_IP')


def runner_env(tmp_path, **settings):
    """Return a clean environment for one runner, writing only under tmp_path."""
    env = {k: v for k, v in os.environ.items() if k not in RUNNER_VARS}
    env.update(OUT=str(tmp_path), TMPDIR=str(tmp_path),
               LHR_RUN_LOCK_DIR=str(tmp_path / 'domains'))
    env.update(settings)
    return env


def campaign(runner, plan):
    """Return the whole runner with its processes stubbed and plan() replaced."""
    path, marker, here = RUNNERS[runner]
    script = path.read_text()
    assert marker in script
    head, tail = script.split(marker, 1)
    return head.replace(HERE_LINE, f'HERE="{here}"') + CAMPAIGN_STUBS + plan + marker + tail


@pytest.mark.parametrize('runner', ['gate', 'faults'])
@pytest.mark.parametrize('plan', [
    # set -u ends it at the stale name, after one row is out (#223, #218).
    'plan() { echo "first_r1 x:=1"; echo "$STALE_NAME"; echo "last_r1 x:=2"; }\n',
    # Inside a $(...) the stale name only kills that subshell, and plan()
    # carries on and returns 0 with the rows around it.
    'plan() { echo "first_r1 x:=1"; for r in $(seq 1 "$STALE_NAME"); do echo "r$r x:=2"; done;'
    ' echo "last_r1 x:=3"; }\n',
    'plan() { :; }\n',
])
def test_runners_refuse_a_plan_that_fails_or_is_empty(tmp_path, runner, plan):
    result = subprocess.run(['bash', '-c', campaign(runner, plan)],
                            env=runner_env(tmp_path), text=True, capture_output=True)
    assert result.returncode == 2
    assert 'plan failed or is empty' in result.stderr
    assert not (tmp_path / 'ran.txt').exists(), 'part of the plan ran'
    if runner == 'gate':
        assert not (tmp_path / 'expected.txt').exists()


@pytest.mark.parametrize('runner', ['gate', 'faults'])
def test_runners_run_every_planned_row_in_order(tmp_path, runner):
    plan = 'plan() { echo "first_r1 x:=1"; echo "second_r1 x:=2"; }\n'
    result = subprocess.run(['bash', '-c', campaign(runner, plan)],
                            env=runner_env(tmp_path), text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / 'ran.txt').read_text().split() == ['first_r1', 'second_r1']
    if runner == 'gate':
        assert (tmp_path / 'expected.txt').read_text().split() == ['first_r1', 'second_r1']


@pytest.mark.parametrize('runner, runs', [
    ('gate', 'one_run() { [ "$1" = bad_r1 ] && return; mkdir -p "$OUT/runs/$1";'
             ' touch "$OUT/runs/$1/args.txt"; }\n'),
    ('faults', 'one_run() { [ "$1" != bad_r1 ] || failed="$failed $1"; }\n')])
def test_runners_print_the_progress_that_lhr_reads(tmp_path, runner, runs):
    """One line when a run starts and one when it ends, with 1 for a run that did not finish."""
    plan = 'plan() { echo "good_r1 x:=1"; echo "bad_r1 x:=2"; echo "last_r1 x:=3"; }\n'
    result = subprocess.run(['bash', '-c', campaign(runner, plan + runs)],
                            env=runner_env(tmp_path), text=True, capture_output=True, check=False)
    assert [line for line in result.stdout.splitlines() if line.startswith('===')] == [
        '=== [1/3] good_r1', '=== [1/3] good_r1 exit 0',
        '=== [2/3] bad_r1', '=== [2/3] bad_r1 exit 1',
        '=== [3/3] last_r1', '=== [3/3] last_r1 exit 0']


ISOLATION_PLAN = 'plan() { echo "first_r1 x:=1"; echo "second_r1 x:=2"; }\n'
ISOLATION_PROBE = r"""
cleanup() { echo cleanup >> "$OUT/cleanup.txt"; }
one_run() {
    for name in ROS_DOMAIN_ID GZ_PARTITION ROS_AUTOMATIC_DISCOVERY_RANGE GZ_IP; do
        command printenv "$name"
    done >> "$OUT/isolation.txt"
}
"""


@pytest.mark.parametrize('runner', ['gate', 'faults'])
# The setup file of ROS sets SUBNET when the variable is empty.
@pytest.mark.parametrize('sourced', [{}, {'ROS_AUTOMATIC_DISCOVERY_RANGE': 'SUBNET'}])
def test_runners_default_to_separate_run_domains_and_partitions(tmp_path, runner, sourced):
    script = campaign(runner, ISOLATION_PLAN + ISOLATION_PROBE)
    result = subprocess.run(['bash', '-c', script], env=runner_env(tmp_path, **sourced),
                            text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    first_domain, first_partition, discovery, ip, second_domain, second_partition, \
        second_discovery, second_ip = (tmp_path / 'isolation.txt').read_text().splitlines()
    assert 1 <= int(first_domain) <= 101
    assert 1 <= int(second_domain) <= 101
    assert first_domain != second_domain
    assert first_partition and second_partition and first_partition != second_partition
    assert discovery == second_discovery == 'LOCALHOST'
    assert ip == second_ip == '127.0.0.1'


@pytest.mark.parametrize('runner', ['gate', 'faults'])
def test_runners_preserve_isolation_overrides(tmp_path, runner):
    overrides = {'ROS_DOMAIN_ID': '74', 'GZ_PARTITION': 'review',
                 'ROS_AUTOMATIC_DISCOVERY_RANGE': 'SYSTEM_DEFAULT', 'GZ_IP': '192.0.2.1'}
    script = campaign(runner, ISOLATION_PLAN + ISOLATION_PROBE)
    result = subprocess.run(['bash', '-c', script], env=runner_env(tmp_path, **overrides),
                            text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / 'isolation.txt').read_text().splitlines() == list(overrides.values()) * 2


@pytest.mark.parametrize('holder, contender', [('gate', 'faults'), ('faults', 'gate')])
@pytest.mark.parametrize('requested_domain', ['037', ''])
def test_runners_share_domain_reservations(tmp_path, holder, contender, requested_domain):
    lock_dir = tmp_path / 'domains'
    outer_out = tmp_path / 'outer'
    inner_out = tmp_path / 'inner'
    outer_out.mkdir()
    inner_out.mkdir()
    inner = inner_out / 'contender.sh'
    inner.write_text(campaign(contender, ISOLATION_PLAN + ISOLATION_PROBE +
                              'NEXT_RUN_DOMAIN=37\n'))
    holder_plan = ISOLATION_PLAN + r"""
one_run() {
    OUT="$CONTENDER_OUT" ROS_DOMAIN_ID="$CONTENDER_DOMAIN" bash "$CONTENDER" \
        > "$OUT/contender.stdout" 2> "$OUT/contender.stderr"
    echo "$?" >> "$OUT/contender-status.txt"
}
"""
    env = runner_env(outer_out, ROS_DOMAIN_ID='37', LHR_RUN_LOCK_DIR=str(lock_dir),
                     CONTENDER=str(inner), CONTENDER_OUT=str(inner_out),
                     CONTENDER_DOMAIN=requested_domain)
    result = subprocess.run(['bash', '-c', campaign(holder, holder_plan)], env=env,
                            text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    statuses = (outer_out / 'contender-status.txt').read_text().splitlines()
    if requested_domain:
        assert statuses == ['2', '2']
        assert 'already in use' in (outer_out / 'contender.stderr').read_text()
        assert not (inner_out / 'cleanup.txt').exists()
        assert not (inner_out / 'isolation.txt').exists()
    else:
        assert statuses == ['0', '0']
        values = (inner_out / 'isolation.txt').read_text().splitlines()
        assert values[::4] == ['38', '39', '38', '39']

    env = runner_env(inner_out, ROS_DOMAIN_ID='37', LHR_RUN_LOCK_DIR=str(lock_dir))
    result = subprocess.run(['bash', str(inner)], env=env, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert (inner_out / 'cleanup.txt').exists()


def test_fault_runner_reuses_explicit_domain_after_stopping_launch(tmp_path):
    # Exercise both rows with the real shutdown function. Replace ROS commands
    # and scoring so the test needs no simulator or bag.
    stubs = r"""
mkfifo "$OUT/guard-ready" || exit 1
exec 8<>"$OUT/guard-ready"
sleepers=()
trap 'for pid in ${sleepers[@]}; do builtin kill "$pid" 2>/dev/null; done' EXIT
ros2() { :; }
setsid() { :; }
pkill() { :; }
sleep() {
    if [ "$1" = 15 ]; then
        bash -c 'printf "%s\n" "$$" >&8; exec sleep "$1"' bash "$1" </dev/null >/dev/null
    fi
}
kill() {
    if [ "$#" = 1 ]; then
        # Wait until the guard's child has inherited its descriptors.
        local pid
        read -r -t 5 pid <&8 || exit 1
        sleepers+=("$pid")
        builtin kill "$1"
    fi
}
python3() {
    case "$1" in
        */analyze_run.py) printf '%s %s\n' "$4" "$ROS_DOMAIN_ID" >> "$OUT/scored.txt" ;;
        */summarize.py) cat "$OUT/scored.txt" ;;
    esac
    return 0
}
"""
    path, marker, here = RUNNERS['faults']
    script = path.read_text().replace(HERE_LINE, f'HERE="{here}"')
    assert marker in script
    script = script.replace(marker, stubs + marker, 1)
    env = runner_env(tmp_path, CASES='', CLEAN_SEEDS='1 2', ROS_DOMAIN_ID='74')
    result = subprocess.run(['bash', '-c', script], env=env, text=True, capture_output=True,
                            timeout=20, check=False)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / 'summary.md').read_text().splitlines() == [
        'clean_s1 74', 'clean_s2 74']


def test_fault_runner_fails_when_a_run_cannot_be_analyzed(tmp_path):
    stubs = ('plan() { echo "lidar_drop_v5_r1 lidar_drop oval 1 5 60"; }\n'
             'one_run() { failed="$failed $1"; }\n')
    result = subprocess.run(['bash', '-c', campaign('faults', stubs)],
                            env=runner_env(tmp_path), text=True, capture_output=True, check=False)
    assert result.returncode == 1
    assert (tmp_path / 'expected.txt').read_text().splitlines() == ['lidar_drop_v5_r1']
    assert 'failed analysis: lidar_drop_v5_r1' in result.stdout


def test_fault_runner_scores_the_same_timeout_arguments_it_launches(tmp_path):
    stubs = r"""
cleanup() { :; }
stop_launch() { :; }
ros2() { :; }
setsid() {
    shift 4
    printf '%s\n' "$@" > "$OUT/launched.txt"
}
python3() {
    case "$1" in
        */analyze_run.py) printf '%s\n' "$@" > "$OUT/analysis.txt" ;;
    esac
    return 0
}
one_run lidar_drop_v5_r1 lidar_drop oval 1 5 60 safety_lidar_timeout_s:=0.2
"""
    subprocess.run(['bash', '-c', fault_prefix() + stubs],
                   env=runner_env(tmp_path, EXTRA='safety_lidar_timeout_s:=1.5'),
                   text=True, capture_output=True, check=True)
    args_file = tmp_path / 'bags/lidar_drop_v5_r1.args.txt'
    args = args_file.read_text().splitlines()
    assert args == (tmp_path / 'launched.txt').read_text().splitlines()
    timers = [arg for arg in args if arg.startswith('safety_lidar_timeout_s:=')]
    assert timers == ['safety_lidar_timeout_s:=1.5', 'safety_lidar_timeout_s:=0.2']
    analysis = (tmp_path / 'analysis.txt').read_text().splitlines()
    assert analysis[analysis.index('--launch-args') + 1] == str(args_file)


@pytest.mark.parametrize('prefix', [runner_prefix, fault_prefix])
def test_cleanup_deletes_the_shared_memory_of_killed_nodes(tmp_path, prefix):
    """Otherwise the nodes of the fourth run get none in a container with 2 GB."""
    name = f'fastrtps_{secrets.token_hex(8)}'
    left = [Path('/dev/shm') / file for file in (name, f'sem.{name}_mutex', f'{name}_el')]
    stubs = 'pkill() { :; }\npgrep() { return 1; }\nsleep() { :; }\ncleanup\n'
    try:
        for file in left:
            file.touch()
        subprocess.run(['bash', '-c', prefix() + stubs], env=runner_env(tmp_path), check=True)
        assert [file for file in left if file.exists()] == []
    finally:
        for file in left:
            file.unlink(missing_ok=True)


@pytest.mark.parametrize('extra', ['', 'safety_lidar_timeout_s:=1.5 a_lat_max:=2.0'])
def test_fault_runner_hands_extra_to_the_scorer(tmp_path, extra):
    """Every row records EXTRA, so a campaign with its own settings cannot pass."""
    stubs = r"""
cleanup() { :; }
stop_launch() { :; }
ros2() { :; }
setsid() { :; }
python3() {
    case "$1" in
        */analyze_run.py) printf '%s\n' "$@" > "$OUT/analysis.txt" ;;
    esac
    return 0
}
one_run lidar_drop_v5_r1 lidar_drop oval 1 5 60
"""
    result = subprocess.run(['bash', '-c', fault_prefix() + stubs],
                            env=runner_env(tmp_path, EXTRA=extra),
                            text=True, capture_output=True, check=True)
    analysis = (tmp_path / 'analysis.txt').read_text().splitlines()
    assert f'--extra={extra}' in analysis
    assert ('diagnostic' in result.stderr) is bool(extra)


# The first planned row of each runner through its real one_run, with every
# process stubbed, and the file that records what it launched.
ONE_ROW = {
    'gate': ({'SEEDS': '1', 'REPEATS': '1', 'ACCEL_REPEATS': '0', 'SKIDPAD_REPEATS': '0'},
             r"""
cleanup() { :; }
ros2() { :; }
python3() { :; }
SKIDPAD_WORLD=/nonexistent
read -r id args <<< "$(checked_plan)"
one_run "$id" $args
""", 'runs/autocross_s1_r1/args.txt'),
    'faults': ({'CASES': 'lidar_drop', 'SPEEDS': '5', 'REPEATS': '1', 'CLEAN_SEEDS': ''},
               r"""
cleanup() { :; }
stop_launch() { :; }
ros2() { :; }
setsid() { :; }
python3() {
    case "$1" in
        */analyze_run.py) printf '%s\n' "$@" > "$OUT/analysis.txt" ;;
    esac
    return 0
}
read -r id kind track seed v secs args <<< "$(checked_plan)"
one_run "$id" "$kind" "$track" "$seed" "$v" "$secs" $args
""", 'bags/lidar_drop_v5_r1.args.txt'),
}


@pytest.mark.parametrize('runner', ['gate', 'faults'])
@pytest.mark.parametrize('drop_plant, plant', [(False, 'fmu'), (True, 'gazebo')])
def test_extra_cannot_take_a_gated_run_off_the_fmu(tmp_path, runner, drop_plant, plant):
    """The stack follows EXTRA, so only a stack file without plant:=fmu runs Gazebo's plant."""
    settings, stubs, record = ONE_ROW[runner]
    settings = dict(settings, EXTRA='plant:=gazebo')
    if drop_plant:
        # The gate README's diagnostic: a copy of the stack without its plant.
        lines = (TOOLS / 'stack.args').read_text().splitlines()
        stack = tmp_path / 'gazebo.args'
        stack.write_text(''.join(f'{line}\n' for line in lines
                                 if not line.startswith('plant:=')))
        settings['GATE_STACK_FILE'] = str(stack)
    prefix = runner_prefix() if runner == 'gate' else fault_prefix()
    result = subprocess.run(['bash', '-c', prefix + stubs],
                            env=runner_env(tmp_path, **settings), text=True,
                            capture_output=True, check=True)
    launched = (tmp_path / record).read_text().splitlines()
    if runner == 'gate':
        assert launched[:4] == ['ros2', 'launch', 'lhr_gazebo', 'gazebo_demo.launch.py']
        launched = launched[4:]
    assert launched.count('plant:=gazebo') == 1
    from ros2launch.api.api import parse_launch_arguments

    # ros2 launch's own parser, so a repeated argument resolves as it does at launch.
    assert dict(parse_launch_arguments(launched))['plant'] == plant
    if runner == 'faults':
        # Every row records EXTRA, so the summary calls the campaign diagnostic.
        analysis = (tmp_path / 'analysis.txt').read_text().splitlines()
        assert '--extra=plant:=gazebo' in analysis
        assert 'diagnostic' in result.stderr


@pytest.mark.parametrize('skidpad, rows', [(False, 19), (True, 22)])
def test_real_gate_plan_passes_the_check(tmp_path, skidpad, rows):
    """Skidpad's world is still missing on main: a complete plan without it is not refused."""
    world = tmp_path / 'skidpad.sdf'
    if skidpad:
        world.touch()
    result = subprocess.run(
        ['bash', '-c', runner_prefix() + '\nSKIDPAD_WORLD="$1"\nchecked_plan', 'test', str(world)],
        env=runner_env(tmp_path), text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.splitlines()) == rows


@pytest.mark.parametrize('repeats', ['3x', '-'])
def test_real_gate_plan_with_a_bad_repeat_count_is_refused(tmp_path, repeats):
    # seq fails inside a $(...): the autocross runs would have silently
    # dropped out and acceleration alone could score PASS.
    result = subprocess.run(
        ['bash', '-c', runner_prefix() + '\nSKIDPAD_WORLD=/nonexistent\nchecked_plan'],
        env=runner_env(tmp_path, REPEATS=repeats), text=True, capture_output=True)
    assert result.returncode == 2
    assert result.stdout == ''


def test_default_fault_plan_is_the_sim_v2_matrix(tmp_path):
    """The repo's defaults are the criteria's 137 runs, with no run's own settings."""
    result = subprocess.run(['bash', '-c', fault_prefix() + '\nchecked_plan'],
                            env=runner_env(tmp_path), text=True, capture_output=True, check=True)
    rows = {}
    for line in result.stdout.splitlines():
        run_id, kind, track, seed, v_max, secs, *launch = line.split()
        rows[run_id] = (kind, track, seed, v_max, secs, launch)
    cases = ('ekf_kill', 'controller_kill', 'controller_pause', 'odom_nan', 'odom_spike',
             'lidar_drop', 'cmd_nan', 'steer_freeze', 'imu_drop', 'wheel_drop', 'mission_kill',
             'planner_kill', 'lidar_blind', 'lidar_old', 'detector_kill', 'fusion_kill',
             'geofence', 'phone_stop', 'phone_lost', 'remote_stop')
    corners = ('detector_kill', 'fusion_kill', 'planner_kill')
    faults = {f'{kind}_v{v}_r{r}' for kind in cases for v in (3, 5, 8) for r in (1, 2)}
    faults |= {f'{kind}_corner_v{v}_r{r}' for kind in corners for v in (3, 5) for r in (1, 2)}
    assert set(rows) == faults | {f'clean_s{s}' for s in range(1, 6)}
    stack = gate_stack()
    for run_id, (kind, track, seed, v_max, secs, launch) in rows.items():
        names = [arg.split(':=', 1)[0] for arg in launch]
        assert not [n for n in names if n.startswith('safety_') and n.endswith('_s')], run_id
        assert stack.items() <= dict(a.split(':=', 1) for a in launch).items(), run_id
        if kind == 'clean':
            # The criteria's clean laps, under the gate's 180 s cap for these courses.
            assert (track, seed, v_max, secs) == ('rules_autocross', run_id[-1], '5', '180')
        else:
            # 60 s, and the 3 s in which the car stands still (DD.3.2.3).
            assert (track, seed, secs) == ('oval', '1', '63')


def test_real_fault_plan_passes_the_check(tmp_path):
    result = subprocess.run(['bash', '-c', fault_prefix() + '\nchecked_plan'],
                            env=runner_env(tmp_path), text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    # 20 cases at 3 speeds and 3 corner cases at 2 speeds, twice each, plus 5 clean laps.
    assert len(result.stdout.splitlines()) == 137
