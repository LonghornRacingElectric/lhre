"""
Hold the C++ loader to the Python one: same numbers, same refusals.

``vehicle_dump`` (test/vehicle_dump.cpp) prints what the C++ loader reads
as JSON. Each case runs it and ``load_vehicle()`` on the same file and
compares exactly: both parse the same decimal text, so the doubles must be
bit for bit the same. No vehicle number is written down here.
"""

import dataclasses
import json
import os
from pathlib import Path
import subprocess

from ament_index_python.packages import get_package_share_directory
from lhr_vehicle import config_path, DYNAMICS_NAME, dynamics_path, load_vehicle
import pytest
import yaml

PLACEHOLDER = 'CROSS_LANGUAGE_VALUE'
# An edit whose key path starts with this changes vehicle.yml, not autonomy.yml.
DYNAMICS = (DYNAMICS_NAME,)


def run_cpp(*args, env=None):
    """Run vehicle_dump and return its JSON."""
    dump = os.environ.get('LHR_VEHICLE_DUMP')
    assert dump, ('LHR_VEHICLE_DUMP is unset; colcon test points it at the '
                  'vehicle_dump this package builds')
    done = subprocess.run(
        [dump, *(str(a) for a in args)], capture_output=True, encoding='utf-8',
        env=env, timeout=60, check=False)
    assert done.returncode in (0, 1), done.stderr
    return json.loads(done.stdout)


def run_python(path):
    """Load path with the Python loader, in vehicle_dump's shape."""
    try:
        veh = load_vehicle(path)
    except ValueError as error:
        return {'error': {'type': 'invalid_argument', 'message': str(error)}}
    derived = {
        'chassis_center_x_m': veh.chassis_center_x_m,
        'half_track_m': veh.half_track_m,
        'body_front_x_m': veh.body_front_x_m,
        'body_rear_x_m': veh.body_rear_x_m,
        'stereo_camera': {
            'fx_px': veh.stereo_camera.fx_px, 'fy_px': veh.stereo_camera.fy_px,
            'cx_px': veh.stereo_camera.cx_px, 'cy_px': veh.stereo_camera.cy_px,
        },
        'imu': {
            'gyro_stddev_rad_s': veh.imu.gyro_stddev_rad_s,
            'accel_stddev_m_s2': veh.imu.accel_stddev_m_s2,
        },
    }
    # Through JSON too, so tuples become lists like the C++ side's arrays.
    return json.loads(json.dumps(
        {'vehicle': dataclasses.asdict(veh), 'derived': derived}))


def _write_edited(source, target, edits):
    raw = yaml.safe_load(source.read_text(encoding='utf-8'))
    texts = {}
    for n, (keys, text) in enumerate(edits):
        parent = raw
        for key in keys[:-1]:
            parent = parent[key]
        if text is None:
            del parent[keys[-1]]
        else:
            texts[f'{PLACEHOLDER}{n}'] = text
            parent[keys[-1]] = f'{PLACEHOLDER}{n}'
    body = yaml.safe_dump(raw, sort_keys=False)
    for placeholder, text in texts.items():
        body = body.replace(placeholder, text)
    target.write_text(body, encoding='utf-8')


def variant(tmp_path, edits):
    """
    Write autonomy.yml and vehicle.yml with edits applied.

    Return the path of autonomy.yml. Each edit is (keys, text): the value at
    that key path becomes the YAML text as written, so plain spellings like
    0x1F reach both parsers, or the key is removed when text is None. Keys
    that start with DYNAMICS edit vehicle.yml.
    """
    path = tmp_path / config_path().name
    _write_edited(config_path(), path,
                  [(keys, text) for keys, text in edits if keys[:1] != DYNAMICS])
    _write_edited(dynamics_path(), dynamics_path(path),
                  [(keys[1:], text) for keys, text in edits if keys[:1] == DYNAMICS])
    return path


def raw_file(tmp_path, body):
    path = tmp_path / config_path().name
    path.write_text(body, encoding='utf-8')
    dynamics_path(path).write_bytes(dynamics_path().read_bytes())
    return path


def test_both_loaders_read_the_same_vehicle():
    path = config_path()
    cpp = run_cpp(path)
    assert 'vehicle' in cpp, cpp
    assert cpp == run_python(path)


def test_cpp_finds_the_installed_file():
    installed = (Path(get_package_share_directory('lhr_vehicle'))
                 / 'config' / 'autonomy.yml')
    assert run_cpp('--config-path') == {'config_path': str(installed)}
    cpp = run_cpp()
    assert 'vehicle' in cpp, cpp
    assert cpp == run_python(installed)


def test_cpp_names_where_it_looked_without_an_install(tmp_path):
    env = dict(os.environ, AMENT_PREFIX_PATH=str(tmp_path))
    error = run_cpp('--config-path', env=env)['error']
    assert error['type'] == 'runtime_error'
    assert error['message'].startswith('autonomy.yml not found; ')
    assert str(tmp_path) in error['message']


def test_cpp_names_the_missing_installed_file(tmp_path):
    marker = tmp_path / 'share' / 'ament_index' / 'resource_index' / 'packages' / 'lhr_vehicle'
    marker.parent.mkdir(parents=True)
    marker.touch()
    env = dict(os.environ, AMENT_PREFIX_PATH=str(tmp_path))
    expected = tmp_path / 'share' / 'lhr_vehicle' / 'config' / 'autonomy.yml'
    assert run_cpp('--config-path', env=env) == {'error': {
        'type': 'runtime_error',
        'message': f'autonomy.yml not found; looked in: {expected}'}}


GEOMETRY = ('geometry',)
# Any finite number loads here, so it carries the spelling cases.
WIDTH = ('geometry', 'wheel_width_m')
LIDAR = ('sensors', 'lidar')
IMU = ('sensors', 'imu')
CAMERA = ('sensors', 'stereo_camera')

# vehicle.yml: what the loader reads there.
SPRUNG = DYNAMICS + ('sprung_mass',)
FRONT = DYNAMICS + ('front',)
REAR = DYNAMICS + ('rear',)
FRONT_CENTER = FRONT + ('suspension', 'wheel_center_m')
REAR_CENTER = REAR + ('suspension', 'wheel_center_m')
FRONT_MASSES = FRONT + ('masses',)
DYNAMICS_NUMBER_FIELDS = [
    SPRUNG + ('mass_kg',), FRONT + ('wheel', 'radius_m'), REAR + ('wheel', 'radius_m'),
    FRONT_MASSES + ('unsprung', 'mass_kg'), REAR + ('masses', 'tie_rod', 'mass_kg'),
]

# Files both loaders must load, to the same values. PyYAML's YAML 1.1
# spellings, which yaml-cpp leaves as text for the C++ loader to type.
READ_ALIKE = [
    [(WIDTH, '2')],
    [(WIDTH, '0x1F')],
    [(WIDTH, '010')],
    [(WIDTH, '0b11')],
    [(WIDTH, '1_000')],
    [(WIDTH, '-0')],
    [(WIDTH, '1_000.5')],
    [(WIDTH, '1:30')],
    [(WIDTH, '-1:30.5')],
    [(WIDTH, '.5')],
    [(WIDTH, '1.')],
    [(WIDTH, '+1.5')],
    [(WIDTH, '-1.5')],
    [(WIDTH, '1.5E+1')],
    [(WIDTH, '0.1e-3')],
    [(WIDTH, '0.15\n  wheel_width_m: 0.2')],  # duplicate key: the last wins
    [(('vehicle', 'name'), '"orion"')],
    [(('vehicle', 'name'), "'it''s'")],
    [(('vehicle', 'name'), '!!str 123')],
    [(CAMERA + ('model',), '"zed2i"')],
    [(CAMERA + ('lens_focal_length_mm',), '2.10')],
    [(CAMERA + ('image_width',), '0x500')],
    [(CAMERA + ('image_height',), '7_20')],
    [(CAMERA + ('horizontal_fov_deg',), '179.9')],
    [(IMU + ('update_rate_hz',), '100'), (IMU + ('noise_bandwidth_hz',), '50')],
    [(LIDAR + ('range_noise_std_m',), '0')],
    [(('brakes', 'ebs_reaction_s'), '0')],
    [(SPRUNG + ('mass_kg',), '0x10')],
    [(FRONT_CENTER, '[0, 6.0e-1, 0.2]'), (REAR_CENTER, '[-1:30, 0.6, 0.2]')],
    [(REAR_CENTER, '[-1.5494, 0.6057, 0.2]')],  # tracks 0.8 mm apart
    [(REAR + ('wheel', 'radius_m'), '0.2054')],  # radii 0.9 mm apart
    [(SPRUNG + ('inertia_kg_m2',), '[[1, 0, 0], [0, 2, 0], [0, 0, 3]]')],
    [(SPRUNG + ('cg_m',), '[-0x1, 0.01, 2.5e-1]')],
    [(FRONT_MASSES + ('tie_rod',), '{mass_kg: 0.1}\n    tie_rod: {mass_kg: 0.2}')],
    [(FRONT_MASSES + ('unsprung', 'mass_kg'), '-1')],
    [(FRONT_MASSES + ('ballast',), '{mass_kg: 2}')],
    [(FRONT_MASSES + ('upper_control_arm',), None)],
]

NUMBER_FIELDS = [
    ('geometry', 'wheel_width_m'),
    ('geometry', 'body_length_m'), ('geometry', 'body_width_m'),
    ('geometry', 'body_height_m'), ('geometry', 'body_center_x_m'),
    ('geometry', 'body_center_z_m'), ('geometry', 'chassis_z_m'),
    ('steering', 'max_angle_rad'), ('steering', 'max_rate_rad_s'),
    ('limits', 'max_speed_mps'),
]
IMU_FIELDS = [
    'update_rate_hz', 'noise_bandwidth_hz', 'gyro_noise_density_rad_s_sqrt_hz',
    'accel_noise_density_m_s2_sqrt_hz', 'gyro_bias_stddev_rad_s',
    'accel_bias_stddev_m_s2',
]

# Files both loaders must refuse with the same message.
REFUSED_ALIKE = (
    # The schema message quotes the value the way Python's repr does.
    [[(('schema',), text)] for text in (
        'lhr.vehicle.v0', None, '2', '-0', '0x10', '1:30', '1.5', '123.0',
        '0.0001', '0.00001', '1000000000000000.0', '1.0e+16',
        '123456789012345678.0', '-0.0', '-.inf', '.nan', 'true', 'off', '~',
        '[a, 1, [~]]', '{a: b, 1: 2.5}', '"it\'s"', '\'it\'\'s "x"\'',
        '"tab\\there\\\\"', '1e5', '!!str 1.5')]
    + [[((section,), text)] for section in (
        'vehicle', 'geometry', 'steering', 'limits', 'sensors', 'brakes')
       for text in (None, '[1]', '1')]
    + [[(('sensors', name), text)] for name in ('lidar', 'stereo_camera', 'imu')
       for text in (None, '[]')]
    + [[(('vehicle', 'name'), text)] for text in (
        None, '123', '1.5', 'true', '[orion]', '2026-12-03')]
    # A plain number to Python and nothing else: quoted, 1e5 and 1.0e5 (no
    # dot, no exponent sign), +.5, booleans, null, non-finite, collections,
    # dates, !!str.
    + [[(WIDTH, text)] for text in (
        '"1.5"', "'2'", '1e5', '1.0e5', '+.5', 'yes', 'True', 'Off', '~',
        '.inf', '-.inf', '.nan', '[1]', '{a: 1}', '2026-12-03', '!!str 1.5')]
    + [[((section, field), text)] for section, field in NUMBER_FIELDS
       for text in (None, '"1"', '.nan')]
    + [[(LIDAR + ('position_m',), text)] for text in (
        None, '[1, 2]', '[1, 2, x]', '[1, 2, .nan]', '1.0', '[1, 2, 3, 4]')]
    + [[(LIDAR + ('rpy_rad',), text)] for text in (
        None, '[0, 0.1]', '[0, .nan, 0]', '[0, "0.1", 0]')]
    + [[(DYNAMICS + ('schema',), text)] for text in (
        'boblib.vehicle.v2', None, '1.5', 'true', '[a]')]
    + [[(keys, text)] for keys in (
        SPRUNG, FRONT, REAR, FRONT + ('suspension',), REAR + ('wheel',), FRONT_MASSES)
       for text in (None, '[1]', '1')]
    + [[(FRONT_MASSES + ('upper_control_arm',), text)] for text in ('[1]', '1', '~')]
    + [[(keys, text)] for keys in DYNAMICS_NUMBER_FIELDS
       for text in (None, '"1"', '.nan', 'true')]
    + [[(center, text)] for center in (FRONT_CENTER, REAR_CENTER) for text in (
        None, '[0, 0.6]', '[0, .nan, 0.2]', '[0, "0.6", 0.2]', '0.6')]
    + [[(SPRUNG + ('inertia_kg_m2',), text)] for text in (
        None, '[10, 50, 56]', '[[1, 0, 0], [0, 2, 0]]', '[[1, 0, 0], [0, 2, 0], [0, 0]]',
        '[[1, 0, 0], [0, 2, 0], [0, 0, .inf]]', '[[1, 0, 0], [0, 2, 0], [0, "0", 3]]',
        '[[1, .nan, 0], [0, 2, 0], [0, 0, 3]]')]
    + [[(SPRUNG + ('cg_m',), text)] for text in (
        None, '[-0.9, 0]', '[-0.9, .nan, 0.25]', '[-0.9, 0, "0.25"]',
        # On or past an axle, and on or under the ground.
        '[0, 0, 0.25]', '[0.1, 0, 0.25]', '[-1.5494, 0, 0.25]', '[-2, 0, 0.25]',
        '[-0.9, 0, 0]', '[-0.9, 0, -0.1]')]
    + [
        # Where the axles sit: rear behind front, left wheels, one track.
        [(REAR_CENTER, '[0, 0.606110767456, 0.2]')],
        [(REAR_CENTER, '[0.1, 0.606110767456, 0.2]')],
        [(FRONT_CENTER, '[0, -0.6, 0.2]'), (REAR_CENTER, '[-1.5, -0.6, 0.2]')],
        [(FRONT_CENTER, '[0, 0, 0.2]'), (REAR_CENTER, '[-1.5, 0, 0.2]')],
        [(REAR_CENTER, '[-1.5494, 0.6067, 0.2]')],
        [(REAR_CENTER, '[-1.5494, 0.5, 0.2]')],
        # One wheel radius.
        [(FRONT + ('wheel', 'radius_m'), '0'), (REAR + ('wheel', 'radius_m'), '0')],
        [(REAR + ('wheel', 'radius_m'), '0.2056')],
        # The parts that make up a wheel's mass.
        [(FRONT_MASSES, '{}')],
        [(FRONT_MASSES, '{1: {mass_kg: 9}}')],
        [(FRONT_MASSES, '{unsprung: {mass_kg: 9}, 2: {mass_kg: 1}}')],
        [(FRONT_MASSES + ('unsprung', 'mass_kg'), '-10')],
    ]
    + [[(LIDAR + ('range_noise_std_m',), text)] for text in (
        None, '-0.01', '.nan', '.inf', 'true', '"0.02"')]
    + [[(IMU + (field,), text)] for field in IMU_FIELDS
       for text in (None, '-1.0', '.inf', 'true', '"1"')]
    + [
        [(IMU + ('update_rate_hz',), '0')],
        [(IMU + ('update_rate_hz',), '100'), (IMU + ('noise_bandwidth_hz',), '50.000001')],
        [(CAMERA + ('model',), 'zedm')],
        [(CAMERA + ('model',), None)],
        [(CAMERA + ('model',), '1')],
        [(CAMERA + ('lens_focal_length_mm',), '4.6')],
        [(CAMERA + ('lens_focal_length_mm',), '"2.1"')],
        [(CAMERA + ('baseline_m',), '0')],
        [(CAMERA + ('baseline_m',), '-1')],
        [(CAMERA + ('baseline_m',), '.inf')],
        [(CAMERA + ('update_rate_hz',), '0')],
        [(CAMERA + ('horizontal_fov_deg',), '0')],
        [(CAMERA + ('horizontal_fov_deg',), '180')],
        [(CAMERA + ('horizontal_fov_deg',), '-10')],
        [(CAMERA + ('horizontal_fov_deg',), '.nan')],
        [(CAMERA + ('image_width',), '1280.5')],
        [(CAMERA + ('image_width',), '1280.0')],
        [(CAMERA + ('image_width',), '0')],
        [(CAMERA + ('image_width',), '-0')],
        [(CAMERA + ('image_width',), '-1')],
        [(CAMERA + ('image_width',), 'true')],
        [(CAMERA + ('image_width',), '"1280"')],
        [(CAMERA + ('image_height',), None)],
        [(CAMERA + ('position_m',), '[1, 2]')],
        [(CAMERA + ('rpy_rad',), '[0, null, 0]')],
        [(('brakes', 'service_max_decel_mps2'), '0')],
        [(('brakes', 'service_max_decel_mps2'), '-3.0')],
        [(('brakes', 'ebs_decel_mps2'), '.nan')],
        [(('brakes', 'ebs_decel_mps2'), 'true')],
        [(('brakes', 'ebs_reaction_s'), '-0.1')],
        [(('brakes', 'ebs_reaction_s'), None)],
        [(('brakes', 'ebs_reaction_s'), '"0.2"')],
    ]
)


@pytest.mark.parametrize('edits', READ_ALIKE, ids=repr)
def test_both_loaders_read_alike(tmp_path, edits):
    path = variant(tmp_path, edits)
    cpp = run_cpp(path)
    assert 'vehicle' in cpp, cpp
    assert cpp == run_python(path)


@pytest.mark.parametrize('edits', REFUSED_ALIKE, ids=repr)
def test_both_loaders_refuse_alike(tmp_path, edits):
    path = variant(tmp_path, edits)
    cpp = run_cpp(path)
    assert 'error' in cpp, cpp
    assert cpp == run_python(path)


@pytest.mark.parametrize('body', ['', '# nothing here\n', '- a\n- b\n', 'orion\n'])
def test_both_refuse_a_file_that_is_not_a_mapping(tmp_path, body):
    path = raw_file(tmp_path, body)
    assert run_cpp(path) == run_python(path)


@pytest.mark.parametrize('edits, body', [
    # Python's error isn't a ValueError here (yaml's own, or an int too big
    # for a float), so only the refusal is compared.
    ([], 'geometry: [1\n'),
    ([], '{}\n---\n{}\n'),
    ([(WIDTH, '=')], None),
    ([(WIDTH, '1' + '0' * 400)], None),
])
def test_both_refuse_when_python_raises_something_else(tmp_path, edits, body):
    path = raw_file(tmp_path, body) if body is not None else variant(tmp_path, edits)
    assert run_cpp(path)['error']['type'] == 'invalid_argument'
    with pytest.raises((yaml.YAMLError, OverflowError)):
        load_vehicle(path)


@pytest.mark.parametrize('edits', [
    [(WIDTH, '!!float 1.5')],
    [(CAMERA + ('image_width',), '4294967296')],
], ids=repr)
def test_cpp_refuses_what_it_does_not_mirror(tmp_path, edits):
    """Explicit tags and images over INT_MAX wide: Python loads, C++ refuses."""
    path = variant(tmp_path, edits)
    assert 'vehicle' in run_python(path)
    assert run_cpp(path)['error']['type'] == 'invalid_argument'


def test_a_missing_dynamics_file_is_an_io_error_in_both(tmp_path):
    path = variant(tmp_path, [])
    dynamics_path(path).unlink()
    assert run_cpp(path) == {'error': {
        'type': 'runtime_error',
        'message': f'{dynamics_path(path)}: cannot open the file'}}
    with pytest.raises(FileNotFoundError):
        load_vehicle(path)


def test_a_missing_file_is_an_io_error_in_both(tmp_path):
    path = tmp_path / 'absent.yaml'
    assert run_cpp(path) == {'error': {
        'type': 'runtime_error', 'message': f'{path}: cannot open the file'}}
    with pytest.raises(FileNotFoundError):
        load_vehicle(path)
