import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import zipfile

import pytest

from tools import compare_fmu
from tools.compare_fmu import (
    ARMS, DT, FITTED_RAD, Fmu, INPUTS, LIMITS, MANEUVERS, MIN_FREE_TRAVEL, OUTPUTS, SAME_CAR, SIGNALS, SPIN_FACTOR,
    check_identity, differences, failures, free_travel, least_free_travel, peaks, timing, too_gentle)

BOBLIB = Path(__file__).resolve().parents[1]/'bobsim'/'external'/'BobLib'/'BobLib'


def run(**changed):
    """Three steps of a car at rest, with some outputs changed in the last one."""
    rows = [dict.fromkeys(OUTPUTS, 0.) for _ in range(3)]
    rows[-1].update(changed)
    return [[row[name] for name in OUTPUTS] for row in rows]


def test_equal_runs_pass():
    assert failures(differences(run(), run())) == []


def test_every_signal_has_a_limit_and_fails_alone_above_it():
    assert set(LIMITS) == {'position_m', *SIGNALS}
    for signal, names in SIGNALS.items():
        for name in names:
            for sign in (1, -1):
                below = differences(run(), run(**{name: sign*.99*LIMITS[signal]}))
                assert failures(below) == [], name
                above = differences(run(), run(**{name: sign*1.01*LIMITS[signal]}))
                assert failures(above) == [signal], name


def test_every_output_that_the_wrapper_adds_is_compared():
    source = Path(compare_fmu.__file__).with_name('fmu_model.py').read_text()
    added = re.findall(r'^  output Real (\w+)\(', source, re.M)
    assert len(added) > 20
    assert set(added) <= set(OUTPUTS)


def test_position_is_the_distance_between_the_cars():
    worst = differences(run(), run(rearX=3., rearY=-4.))
    assert worst['position_m'] == pytest.approx(5.)
    assert failures(worst) == ['position_m']


@pytest.mark.parametrize('step', [0, 1, 2])
def test_an_output_that_is_not_a_number_fails_at_any_step(step):
    for signal, names in SIGNALS.items():
        rows = run()
        rows[step][OUTPUTS.index(names[-1])] = math.nan
        assert failures(differences(run(), rows)) == [signal]
        assert failures(differences(rows, rows)) == [signal]


def test_runs_of_different_length_or_no_steps_are_refused():
    with pytest.raises(ValueError, match='same, nonzero'):
        differences(run(), run()[:-1])
    with pytest.raises(ValueError, match='same, nonzero'):
        differences([], [])


def test_free_travel_reaches_zero_at_each_end_of_the_fit():
    low, high = FITTED_RAD
    assert free_travel(0.) == 1.
    assert free_travel(low) == pytest.approx(0.)
    assert free_travel(high) == pytest.approx(0.)
    assert free_travel(high/2) == pytest.approx(.5)
    assert free_travel(low*1.1) < 0. < MIN_FREE_TRAVEL
    assert sorted(ARMS.values()) == [-1, -1, 1, 1]


def test_the_fitted_range_is_the_one_in_boblib():
    text = (BOBLIB/'Chassis/Suspension/Components/FittedActuation/PartialActuation.mo').read_text()
    assert FITTED_RAD == tuple(
        float(re.search(rf'parameter Real {name} = (\S+)', text).group(1)) for name in ('lower', 'upper'))


def test_least_free_travel_uses_the_sign_of_each_side():
    low, high = FITTED_RAD
    rest = dict.fromkeys(ARMS, 0.)
    for name, side in ARMS.items():
        assert least_free_travel([rest, rest | {name: side*high/2}]) == pytest.approx(.5)
        assert least_free_travel([rest, rest | {name: side*low}]) == pytest.approx(0.)


def test_missing_or_broken_arm_angles_cannot_pass():
    rest = dict.fromkeys(ARMS, 0.)
    for angles in ([], [{}], [dict(list(rest.items())[:3])]):
        with pytest.raises(ValueError, match='four lower arm angles'):
            least_free_travel(angles)
    broken = least_free_travel([rest, rest | {next(iter(ARMS)): math.nan}, rest])
    assert not broken >= MIN_FREE_TRAVEL


def test_maneuvers_give_finite_commands_in_the_pedal_range():
    for name, (command, seconds, _) in MANEUVERS.items():
        for step in range(round(seconds/DT)):
            steer, accelerator, brake = command(step*DT)
            assert math.isfinite(steer), name
            assert 0. <= accelerator <= 1. and 0. <= brake <= 1., name
            assert not (accelerator and brake), name


def test_timing_reports_the_share_over_the_step():
    summary = timing([.001]*98 + [.021, .05])
    assert summary['median_ms'] == pytest.approx(1.)
    assert summary['p99_ms'] == pytest.approx(21.)
    assert summary['max_ms'] == pytest.approx(50.)
    assert summary['share_over_20_ms'] == pytest.approx(.02)


def test_peaks_are_absolute():
    assert peaks(run(rearYawRate=-2.))['yaw_rate_radps'] == 2.


def test_a_car_that_does_not_move_is_too_gentle():
    for _, _, least in MANEUVERS.values():
        assert 'speed_mps too low' in too_gentle(peaks(run()), least)
    assert too_gentle(peaks(run(rearU=math.nan)), (0., 0., 0.)) == ['speed_mps too low']


def artifact(folder, model, **changed):
    folder.mkdir()
    path = folder/'OrionFMI.fmu'
    path.write_bytes(model.encode())
    provenance = dict.fromkeys(SAME_CAR, 'same') | {
        'vehicle_model': model, 'fmu_sha256': hashlib.sha256(model.encode()).hexdigest()}
    (folder/'provenance.json').write_text(json.dumps(provenance | changed))
    return path


def test_only_the_two_models_of_one_car_can_be_compared(tmp_path):
    orion, lite = artifact(tmp_path/'orion', 'assembled'), artifact(tmp_path/'lite', 'lite')
    assert set(check_identity(orion, lite)) == {'assembled', 'lite'}
    with pytest.raises(ValueError, match='not the lite FMU'):
        check_identity(orion, orion)
    for i, key in enumerate(SAME_CAR):
        with pytest.raises(ValueError, match=key):
            check_identity(orion, artifact(tmp_path/f'other{i}', 'lite', **{key: 'other'}))
    lite.write_bytes(b'rebuilt')
    with pytest.raises(ValueError, match='does not match'):
        check_identity(orion, lite)


@pytest.mark.parametrize('ci_mass, same', [(1, True), (2, False)])
def test_a_downloaded_fmu_matches_our_car_on_a_windows_checkout(tmp_path, monkeypatch, ci_mass, same):
    """Git for Windows can check out vehicle.yml with other line ends than CI hashed."""
    def car(mass, end):
        return f'paths: {{tire_templates: {tmp_path}}}{end}mass: {mass}{end}'.encode()
    (tmp_path/'vehicle.yml').write_bytes(car(1, '\r\n'))
    (tmp_path/'our.tir').write_text('tire')
    monkeypatch.setattr(compare_fmu, 'VEHICLE', tmp_path)
    tires = {'our.tir': hashlib.sha256(b'tire').hexdigest()}
    orion = artifact(tmp_path/'orion', 'assembled', tires=tires,
                     vehicle_sha256=hashlib.sha256(car(1, '\r\n')).hexdigest())
    ready = artifact(tmp_path/'ready', 'lite', tires_at_start={'pTire': ['our.tir', 'KEY']},
                     vehicle_sha256=hashlib.sha256(car(ci_mass, '\n')).hexdigest())
    if same:
        assert set(check_identity(orion, ready)) == {'assembled', 'lite'}
    else:
        with pytest.raises(ValueError, match='vehicle_sha256'):
            check_identity(orion, ready)


@pytest.fixture
def fake_drive(monkeypatch, tmp_path):
    moving = run(rearU=100., imuAccelerationY=100., rearYawRate=100.)
    rest = [dict.fromkeys(ARMS, 0.)]*3
    results = {'reference': (moving, [.001]*3, []), 'candidate': (moving, [.001]*3, rest)}
    monkeypatch.setattr(compare_fmu, 'check_identity', lambda *_: {})
    monkeypatch.setattr(compare_fmu, 'drive', lambda path, *_: results[path.name])

    def compare(**changed):
        results.update(changed)
        report = tmp_path/'report.json'
        status = compare_fmu.main(['--reference', 'reference', '--candidate', 'candidate', '--report', str(report)])
        return status, json.loads(report.read_text())['maneuvers']
    return compare, moving, rest


def test_exit_status_follows_the_result(fake_drive):
    compare, moving, rest = fake_drive
    status, maneuvers = compare()
    assert status == 0
    assert set(maneuvers) == set(MANEUVERS)

    off = [row[:] for row in moving]
    off[-1][OUTPUTS.index('rearYaw')] += 2.*LIMITS['yaw_rad']
    status, maneuvers = compare(candidate=(off, [.001]*3, rest))
    assert status == 1
    assert SPIN_FACTOR > 2.
    assert {name for name, result in maneuvers.items() if result['failed']} == set(MANEUVERS) - {'spin'}

    far = [dict.fromkeys(ARMS, FITTED_RAD[1])]*3
    status, maneuvers = compare(candidate=(moving, [.001]*3, far))
    assert status == 1
    assert all(result['failed'] == ['free_travel'] for result in maneuvers.values())


FAKE_FMU = """
#include <stddef.h>
typedef struct { void (*log)(void *, const char *, int, const char *, const char *, ...);
                 void *(*allocate)(size_t, size_t); void (*release)(void *); } Callbacks;
static double value[4], tolerance;
void *fmi2Instantiate(const char *n, int kind, const char *guid, const char *resources,
                      const Callbacks *callbacks, int visible, int logging)
{ callbacks->log(0, n, 0, "info", "hello"); return kind == 1 ? callbacks->allocate(1, 8) : 0; }
int fmi2SetupExperiment(void *c, int defined, double t, double start, int stops, double stop)
{ tolerance = defined ? t : 0; return 0; }
int fmi2EnterInitializationMode(void *c) { return 0; }
int fmi2ExitInitializationMode(void *c) { return tolerance == 1e-8 ? 0 : 3; }
int fmi2SetReal(void *c, const unsigned *r, size_t n, const double *v)
{ for (size_t i = 0; i < n; i++) value[r[i]] = v[i]; return 0; }
int fmi2GetReal(void *c, const unsigned *r, size_t n, double *v)
{ for (size_t i = 0; i < n; i++) v[i] = value[r[i]]; return 0; }
int fmi2DoStep(void *c, double t, double h, int keep) { value[3] += h*value[0]; return value[2] > 0 ? 3 : 0; }
void fmi2FreeInstance(void *c) { (void)c; }
"""


def test_the_fmi_calls_move_values_and_report_errors(tmp_path):
    compiler = shutil.which('cc') or shutil.which('clang')
    if compiler is None:
        pytest.skip('No C compiler')
    (tmp_path/'fake.c').write_text(FAKE_FMU)
    subprocess.run([compiler, '-shared', '-fPIC', '-o', tmp_path/'fake.so', tmp_path/'fake.c'], check=True)
    variables = ''.join(f'<ScalarVariable name="{name}" valueReference="{i}"><Real/></ScalarVariable>'
                        for i, name in enumerate((*INPUTS, 'x')))
    with zipfile.ZipFile(tmp_path/'fake.fmu', 'w') as archive:
        archive.write(tmp_path/'fake.so', 'binaries/linux64/fake.so')
        archive.writestr('modelDescription.xml', '<fmiModelDescription guid="g"><CoSimulation modelIdentifier="fake"/>'
                         f'<ModelVariables>{variables}</ModelVariables></fmiModelDescription>')
    with pytest.raises(RuntimeError, match='ExitInitializationMode returned status 3'):
        Fmu(tmp_path/'fake.fmu', tmp_path/'a', 1e-6)
    car = Fmu(tmp_path/'fake.fmu', tmp_path/'b', 1e-8)
    car.set(INPUTS, (2., 0., 0.))
    car.step(0., .5)
    assert car.get(('x', INPUTS[0])) == [1., 2.]
    car.set(INPUTS, (2., 0., 1.))
    with pytest.raises(RuntimeError, match='DoStep returned status 3'):
        car.step(.5, .5)
    car.free()
