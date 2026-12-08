"""The viewer's joint values from FMU samples, with and without the #454 outputs."""

import math
from types import SimpleNamespace

from lhr_sim_fmu.joints import JointTracker
from lhr_sim_fmu.plant import FmiSession, VISUAL, visual_references
from lhr_vehicle.articulation import JOINTS
import pytest

FULL = {'roll': .01, 'pitch': -.02, 'heave': -.007, 'leftSteerAngle': .38,
        'rightSteerAngle': .41, 'wheelSpinAngleFL': 1., 'wheelSpinAngleFR': 2.,
        'wheelSpinAngleRL': 3., 'wheelSpinAngleRR': 4., 'springLengthFL': .1794,
        'springLengthFR': .1794, 'springLengthRL': .247, 'springLengthRR': .247}
# The 11/29 artifact: VehicleFMI's roll and steer angles, none of the wrapper's.
OLD = {name: FULL[name] for name in ('roll', 'leftSteerAngle', 'rightSteerAngle')}


def _named(values):
    return dict(zip(JOINTS, values))


def test_a_rebuilt_artifact_drives_every_joint_at_true_scale():
    tracker = JointTracker()
    tracker.update(0., FULL, (0.,)*4, 0.)
    later = {**FULL, 'heave': -.020, 'springLengthFL': .1694, 'springLengthRR': .257,
             'roll': .0323, 'pitch': .025, 'wheelSpinAngleFL': 56.}
    joints = _named(tracker.update(.02, later, (44.,)*4, .1))
    # Heave and travel from the resting first sample; travel positive in bump.
    assert joints['body_heave'] == pytest.approx(-.013)
    assert joints['travel_fl'] == pytest.approx(.01)
    assert joints['travel_rr'] == pytest.approx(-.01)
    assert joints['travel_fr'] == 0.
    # Angles exactly as the FMU gives them: no factor anywhere.
    assert (joints['body_roll'], joints['body_pitch']) == (.0323, .025)
    assert (joints['steer_fl'], joints['steer_fr']) == (.38, .41)
    assert [joints[f'spin_{c}'] for c in ('fl', 'fr', 'rl', 'rr')] == [56., 2., 3., 4.]


def test_an_older_artifact_still_steers_and_spins_and_holds_the_rest():
    tracker = JointTracker()
    steps = [(0., (0.,)*4), (.02, (10.,)*4), (.04, (20., 20., 30., 30.))]
    for time, speed in steps:
        joints = _named(tracker.update(time, OLD, speed, .2))
    # Trapezoids: .02*(0+10)/2 + .02*(10+20)/2 = .4 front, .5 rear.
    assert [joints[f'spin_{c}'] for c in ('fl', 'fr', 'rl', 'rr')] == pytest.approx(
        [.4, .4, .5, .5])
    assert joints['body_roll'] == OLD['roll']
    assert (joints['steer_fl'], joints['steer_fr']) == (.38, .41)
    for name in ('body_heave', 'body_pitch', 'travel_fl', 'travel_fr', 'travel_rl',
                 'travel_rr'):
        assert joints[name] == 0.


def test_without_steer_outputs_both_wheels_take_the_applied_bicycle_angle():
    joints = _named(JointTracker().update(0., {}, (0.,)*4, .17))
    assert (joints['steer_fl'], joints['steer_fr']) == (.17, .17)


def test_a_repeated_sample_does_not_spin_the_wheels_further():
    tracker = JointTracker()
    tracker.update(0., {}, (5.,)*4, 0.)
    first = tracker.update(.02, {}, (5.,)*4, 0.)
    assert tracker.update(.02, {}, (5.,)*4, 0.) == first


def test_every_joint_is_a_float_in_the_published_order():
    values = JointTracker().update(0., FULL, (0,)*4, 0)
    assert len(values) == len(JOINTS) and all(type(v) is float for v in values)


def _description(**overrides):
    variables = [SimpleNamespace(name=name, type='Real', causality='output', unit=unit,
                                 valueReference=100 + i)
                 for i, (name, unit) in enumerate(VISUAL.items())]
    present = [v for v in variables if overrides.get(v.name) != 'absent']
    for variable in present:
        for key, value in overrides.get(variable.name, {}).items():
            setattr(variable, key, value)
    return SimpleNamespace(modelVariables=present)


def test_viewer_outputs_are_optional_but_must_be_right_when_present():
    assert visual_references(_description()) == {
        name: 100 + i for i, name in enumerate(VISUAL)}
    old = _description(**{name: 'absent' for name in VISUAL if name not in OLD})
    assert set(visual_references(old)) == set(OLD)
    with pytest.raises(ValueError, match='heave'):
        visual_references(_description(heave={'unit': 'mm'}))
    with pytest.raises(ValueError, match='pitch'):
        visual_references(_description(pitch={'causality': 'local'}))


def test_session_reads_viewer_outputs_with_the_state_and_refuses_nonfinite():
    session = FmiSession.__new__(FmiSession)
    session.outputs, session.sensor_outputs = list(range(6)), list(range(6, 16))
    session.visual_names, session.visual_outputs = ('roll', 'heave'), (16, 17)
    session.slave = SimpleNamespace(getReal=lambda refs: [float(r) for r in refs])
    assert session.state() == (0., 1., 2., 3., 4., 5.)
    assert session.visual == {'roll': 16., 'heave': 17.}
    session.slave = SimpleNamespace(getReal=lambda refs: [0.]*17 + [math.nan])
    with pytest.raises(RuntimeError, match='nonfinite'):
        session.state()


def test_a_session_without_viewer_outputs_reads_as_before():
    session = FmiSession.__new__(FmiSession)
    session.outputs, session.sensor_outputs = list(range(6)), list(range(6, 16))
    session.slave = SimpleNamespace(getReal=lambda refs: [float(r) for r in refs])
    session.state()
    assert session.visual == {}


def test_travel_is_published_only_for_springs_the_artifact_measures():
    """Without a spring length the viewer derives travel from the body (#454)."""
    values = JointTracker().update(0., FULL, (0.,)*4, 0.)
    names, positions = JointTracker.published(FULL, values)
    assert names == list(JOINTS) and positions == values
    names, positions = JointTracker.published(OLD, values)
    assert names == [n for n in JOINTS if not n.startswith('travel_')]
    assert positions == [v for n, v in zip(JOINTS, values) if not n.startswith('travel_')]
    one = {**OLD, 'springLengthRL': .2}
    assert JointTracker.published(one, values)[0] == [*names, 'travel_rl']
