"""
The phone e-stop starts one lap of the gate, and stops the car in two fault cases (#619).

All other runs start by themselves with auto_go, and the car never does that.
"""

import importlib.util
from itertools import islice
import os
import subprocess
import sys

from domain_coordinator import domain_id
from lhr_gazebo.fault_injector import FAULTS
from lhr_phone_estop.sender import new_key
import pytest
from test_gate_runner import fault_prefix, runner_env, runner_prefix, TOOLS


def _load(name):
    spec = importlib.util.spec_from_file_location(f'phone_{name}', TOOLS / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


phone_go = _load('phone_go')
scorer = _load('score_gate')


def planned(tmp_path, **settings):
    result = subprocess.run(
        ['bash', '-c', runner_prefix() + '\nSKIDPAD_WORLD=/nonexistent\nchecked_plan'],
        env=runner_env(tmp_path, **settings), text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    return {line.split()[0]: line.split()[1:] for line in result.stdout.splitlines()}


def test_the_go_waits_for_five_seconds_in_ready():
    ready = [0.0]
    steps = phone_go.steps(lambda: ready[0], lambda: '')
    assert list(islice(steps, 3)) == [('until', 'can-arm'), ('arm', None), None]
    ready[0] = 4.99
    assert next(steps) is None
    ready[0] = 5.0
    assert list(islice(steps, 2)) == [('until', 'can-go'), ('go', None)]
    # It holds the car, also when the car is not READY now.
    ready[0] = 0.0
    assert list(islice(steps, 100)) == [None] * 100


@pytest.mark.parametrize('kind, end', [
    ('phone_stop', [('stop', None), None, None]),  # and it stays on the link
    ('phone_lost', []),                            # and no packet says so
    ('ekf_kill', [None, None, None])])
def test_the_phone_does_its_fault_when_the_injector_says_so(kind, end):
    fault = phone_go.Fault()
    steps = phone_go.steps(lambda: 5.0, lambda: fault.kind)
    assert [*islice(steps, 6)][-3:] == [('go', None), None, None]
    fault.on_event(f'start {kind} X')
    assert [*islice(steps, 3)] == end


def test_a_lost_phone_leaves_no_thread_that_aborts_it(tmp_path):
    new_key(tmp_path, 'gate')
    # The steps end at once, as after the fault. A thread of rclpy that gets a message
    # while Python ends aborts the program.
    code = ('import sys, threading, phone_go\n'
            'phone_go.steps = lambda *_: iter(())\n'
            f'sys.argv = ["phone_go.py", {str(tmp_path)!r}, "gate", "47396"]\n'
            'assert phone_go.main() == 0\n'
            'assert threading.active_count() == 1')
    with domain_id() as domain:
        result = subprocess.run(
            [sys.executable, '-c', code], cwd=TOOLS, text=True, capture_output=True,
            env={**os.environ, 'ROS_DOMAIN_ID': str(domain)}, check=False, timeout=60)
    assert (result.returncode, result.stderr) == (0, '')


def test_the_injector_knows_the_faults_of_the_phone():
    assert {phone_go.STOP, phone_go.LOST} == {
        kind for kind, fault in FAULTS.items() if fault.expect == 'PHONE_ESTOP'}


def test_the_time_in_ready_starts_again_after_a_break():
    ready = phone_go.ReadyTime()
    ready.on_status('READY')
    assert ready.seconds() == 0.0  # no clock yet
    for now, state, seconds in ((10.0, 'OFF', 0.0), (11.0, 'READY', 0.0), (14.0, 'READY', 3.0),
                                (15.0, 'OFF', 0.0), (16.0, 'READY', 0.0), (21.0, 'READY', 5.0)):
        ready.on_clock(now)
        ready.on_status(state)
        assert ready.seconds() == seconds


def test_the_plan_ends_with_one_lap_that_the_phone_starts(tmp_path):
    rows = planned(tmp_path, SEEDS='7 9', REPEATS='1', ACCEL_REPEATS='1', IMU_SEED='5')
    assert list(rows) == [
        'autocross_s7_r1', 'autocross_s9_r1', 'acceleration_r1', 'phone_autocross_s7_r1']
    for run_id, args in rows.items():
        phone = {'auto_go:=false', 'phone_estop:=true'}
        assert phone <= set(args) if run_id.startswith('phone_') else not phone & set(args)
    # The draws of the other runs do not move.
    assert [args[-1] for args in rows.values()] == [f'imu_seed:={seed}' for seed in (5, 6, 7, 8)]


@pytest.mark.parametrize('settings', [
    {'PHONE_REPEATS': '0'}, {'PHONE_REPEATS': ''}, {'SEEDS': ''}])
def test_a_plan_can_leave_out_the_phone(tmp_path, settings):
    assert not [run_id for run_id in planned(tmp_path, **settings) if 'phone' in run_id]


# The launch and the phone run until their TERM, and write it down.
STUBS = r"""
cleanup() { :; }
until_term() {
    trap 'echo "$1 ends" >> "$OUT/order.txt"; exit' TERM
    printf '%s\n' "$@" > "$OUT/$1.txt"
    while :; do sleep .02; done
}
python3() {
    case "$1" in
        */watch_run.py) for _ in $(seq 500); do
            [ -s "$OUT/launch.txt" ] && [ -s "$OUT/phone.txt" ] && break; sleep .01; done ;;
        */phone_go.py) until_term phone "${@:2}" ;;
    esac
}
ros2() {
    case "$1 $2" in
        launch*) until_term launch "$@" ;;
        "bag record") until_term bag ;;
        "run lhr_phone_estop") touch "$5/phones.txt"; echo "$5" > "$OUT/keys.txt" ;;
    esac
}
"""


def test_the_phone_holds_the_car_until_the_recording_ends(tmp_path):
    subprocess.run(
        ['bash', '-c', runner_prefix() + STUBS +
         'one_run phone_autocross_s1_r1 seed:=1 auto_go:=false phone_estop:=true'],
        env=runner_env(tmp_path, ROS_DOMAIN_ID='12'), text=True, capture_output=True,
        check=True, timeout=60)
    keys = (tmp_path / 'keys.txt').read_text().strip()
    run_dir = tmp_path / 'runs/phone_autocross_s1_r1'
    args = (run_dir / 'args.txt').read_text().splitlines()
    assert {f'phone_estop_keys:={keys}/phones.txt', 'phone_estop_port:=47408',
            f'phone_estop_log:={run_dir}/phone_estop.jsonl'} <= set(args)
    assert (tmp_path / 'phone.txt').read_text().split() == ['phone', keys, 'gate', '47408']
    # A phone that ends before the recorder stops the car in the bag.
    assert (tmp_path / 'order.txt').read_text().splitlines() == [
        'launch ends', 'bag ends', 'phone ends']
    assert not os.path.exists(keys)


def test_a_run_that_starts_by_itself_has_no_phone(tmp_path):
    subprocess.run(
        ['bash', '-c', runner_prefix() + STUBS + 'echo x > "$OUT/phone.txt"\n'
         'one_run autocross_s1_r1 seed:=1'],
        env=runner_env(tmp_path), text=True, capture_output=True, check=True, timeout=60)
    assert (tmp_path / 'phone.txt').read_text() == 'x\n'
    assert not (tmp_path / 'keys.txt').exists()
    assert 'phone' not in (tmp_path / 'runs/autocross_s1_r1/args.txt').read_text()


@pytest.mark.parametrize('style', ['autocross', 'rules_autocross'])
def test_the_lap_of_the_phone_is_a_gate_run(tmp_path, style):
    row = scorer.score(str(tmp_path / 'missing'), f'phone_{style}_s3_r1')
    assert {key: row[key] for key in ('kind', 'event', 'track_style', 'seed', 'outcome')} == {
        'kind': 'gate', 'event': 'autocross', 'track_style': style, 'seed': '3',
        'outcome': 'missing'}


@pytest.mark.parametrize('kind', ['phone_stop', 'phone_lost'])
def test_the_phone_gives_the_go_in_its_fault_cases(tmp_path, kind):
    result = subprocess.run(
        ['bash', '-c', fault_prefix() + '\nchecked_plan'],
        env=runner_env(tmp_path, CASES=kind, SPEEDS='5', REPEATS='1', CLEAN_SEEDS=''),
        text=True, capture_output=True, check=True)
    (line,) = result.stdout.splitlines()
    # The last value of an argument counts, as in ros2 launch.
    args = dict(arg.split(':=', 1) for arg in line.split()[6:])
    assert (args['fault'], args['auto_go'], args['phone_estop']) == (kind, 'false', 'true')
    assert float(args['fault_min_speed_mps']) == pytest.approx(4.6)


def test_the_fault_runner_ends_the_phone_after_the_recording(tmp_path):
    stubs = STUBS + """
setsid() { "$@"; }
stop_launch() { kill -TERM "$1"; wait "$1"; }
one_run phone_stop_v5_r1 phone_stop oval 1 5 60 phone_estop:=true
"""
    subprocess.run(
        ['bash', '-c', fault_prefix() + stubs], env=runner_env(tmp_path, ROS_DOMAIN_ID='12'),
        text=True, capture_output=True, check=True, timeout=60)
    keys = (tmp_path / 'keys.txt').read_text().strip()
    args = (tmp_path / 'bags/phone_stop_v5_r1.args.txt').read_text().splitlines()
    assert {f'phone_estop_keys:={keys}/phones.txt', 'phone_estop_port:=47408',
            f'phone_estop_log:={tmp_path}/bags/phone_stop_v5_r1.phone_estop.jsonl'} <= set(args)
    assert (tmp_path / 'phone.txt').read_text().split() == ['phone', keys, 'gate', '47408']
    assert (tmp_path / 'order.txt').read_text().splitlines() == [
        'launch ends', 'bag ends', 'phone ends']
    assert not os.path.exists(keys)
