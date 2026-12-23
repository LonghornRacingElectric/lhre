"""Sanity checks on the repo's vehicle/autonomy.yml, vehicle.yml and their loader."""

import hashlib
import math
from pathlib import Path

import lhr_vehicle
from lhr_vehicle import (
    config_path, dynamics_path, load_vehicle, source_config_path, vehicle_sha256)
import pytest
import vehicle_loader
import yaml


@pytest.fixture(autouse=True)
def _dynamics_beside(request):
    """Copy vehicle.yml into tmp_path, so an edited autonomy.yml there loads."""
    if 'tmp_path' in request.fixturenames:
        tmp_path = request.getfixturevalue('tmp_path')
        (tmp_path / 'vehicle.yml').write_bytes(dynamics_path().read_bytes())


def test_config_path_without_ament_falls_back_to_the_source_tree(monkeypatch):
    packages = pytest.importorskip('ament_index_python.packages')

    def not_installed(name):
        raise packages.PackageNotFoundError(name)

    monkeypatch.setattr(packages, 'get_package_share_directory', not_installed)

    here = Path(vehicle_loader.__file__).resolve()
    source_copies = [parent / 'vehicle' / 'autonomy.yml' for parent in here.parents
                     if (parent / 'vehicle' / 'autonomy.yml').is_file()]
    if source_copies:
        # Imported from the checkout or its install/ tree: the fallback is
        # the nearest vehicle/ folder above the shared loader.
        assert config_path() == source_copies[0]
        assert source_config_path() == source_copies[0]
    elif Path('/opt/lhr/vehicle/autonomy.yml').is_file():
        # The dev container mounts autonomy/ away from the repo, so the
        # fallback is the repo's mount at /opt/lhr.
        assert config_path() == Path('/opt/lhr/vehicle/autonomy.yml')
        assert source_config_path() == Path('/opt/lhr/vehicle/autonomy.yml')
    else:
        # Imported from outside any checkout: no guessing, a clear error.
        with pytest.raises(FileNotFoundError):
            config_path()
        with pytest.raises(FileNotFoundError):
            source_config_path()


def test_lhr_vehicle_is_the_shared_loader_plus_the_ament_lookup():
    """lhr_vehicle re-exports vehicle_loader and adds only where the files are."""
    assert lhr_vehicle.Vehicle is vehicle_loader.Vehicle
    assert lhr_vehicle.source_config_path is vehicle_loader.source_config_path
    assert load_vehicle() == vehicle_loader.load_vehicle(config_path())
    assert vehicle_sha256() == vehicle_loader.vehicle_sha256(config_path())
    assert dynamics_path() == vehicle_loader.dynamics_path(config_path())


def test_source_config_path_finds_the_repo_from_an_install_tree(monkeypatch, tmp_path):
    """The generators must find vehicle/ from install/, not only from src/."""
    repo = tmp_path / 'repo'
    (repo / 'vehicle').mkdir(parents=True)
    (repo / 'vehicle' / 'autonomy.yml').write_text('{}')
    module = (repo / 'autonomy' / 'ros2' / 'install' / 'lhr_vehicle' / 'lib'
              / 'python3.12' / 'site-packages' / 'vehicle_loader' / '__init__.py')
    module.parent.mkdir(parents=True)
    module.touch()
    monkeypatch.setattr(vehicle_loader, '__file__', str(module))
    assert source_config_path() == repo / 'vehicle' / 'autonomy.yml'


def test_vehicle_yml_is_the_file_beside_autonomy_yml(tmp_path):
    assert dynamics_path() == config_path().parent / 'vehicle.yml'
    assert dynamics_path(tmp_path / 'autonomy.yml') == tmp_path / 'vehicle.yml'


def test_rejects_non_mapping_yaml(tmp_path):
    empty = tmp_path / 'autonomy.yml'
    empty.write_text('# nothing here\n', encoding='utf-8')
    with pytest.raises(ValueError, match='mapping'):
        load_vehicle(empty)


def test_loads_orion():
    veh = load_vehicle()
    assert veh.name == 'orion'
    assert 1.4 < veh.wheelbase_m < 1.7
    assert 1.1 < veh.track_m < 1.3
    assert 0.15 < veh.wheel_radius_m < 0.25


def test_steering_limit_is_physical():
    veh = load_vehicle()
    assert 0.0 < veh.max_steer_rad < math.pi / 2
    assert veh.max_steer_rate_rad_s > 0.0


def test_the_body_box_is_orions_sprung_body_from_the_cad():
    # sprung_body.stl from the 12/7 CAD export (SVN r13248), in base_link: the
    # nose, the rearmost point, the widest point and the main hoop's top.
    veh = load_vehicle()
    assert veh.body_front_x_m == pytest.approx(2.5544, abs=1e-4)
    assert veh.body_rear_x_m == pytest.approx(-0.3664, abs=1e-4)
    assert veh.body_width_m / 2.0 == pytest.approx(0.6976, abs=1e-4)
    assert veh.body_center_z_m + veh.body_height_m / 2.0 == pytest.approx(1.1149, abs=1e-4)
    # The box is not centred on the chassis link origin, half the wheelbase.
    assert veh.body_center_x_m > veh.chassis_center_x_m + 0.3


def _dynamics():
    return yaml.safe_load(dynamics_path().read_text(encoding='utf-8'))


def test_the_shared_numbers_come_from_vehicle_yml():
    raw = _dynamics()
    veh = load_vehicle()
    front = raw['front']['suspension']['wheel_center_m']
    rear = raw['rear']['suspension']['wheel_center_m']
    assert veh.wheelbase_m == front[0] - rear[0]
    assert veh.track_m == 2.0 * front[1]
    assert veh.wheel_radius_m == raw['front']['wheel']['radius_m']
    assert veh.chassis_mass_kg == raw['sprung_mass']['mass_kg']
    inertia = raw['sprung_mass']['inertia_kg_m2']
    assert veh.chassis_inertia_kg_m2 == (inertia[0][0], inertia[1][1], inertia[2][2])
    # vehicle.yml measures x from the front axle. Autonomy measures from the
    # rear axle, so Orion's centre of mass is about 41 % of the wheelbase
    # ahead of it.
    cg = raw['sprung_mass']['cg_m']
    assert veh.chassis_cg_m == pytest.approx((cg[0] - rear[0], cg[1], cg[2]))
    assert 0 < veh.chassis_cg_m[0] < veh.wheelbase_m / 2


def test_each_axles_wheel_mass_is_the_sum_of_its_parts():
    raw = _dynamics()
    veh = load_vehicle()
    for side, mass in (('front', veh.front_wheel_mass_kg), ('rear', veh.rear_wheel_mass_kg)):
        assert mass == pytest.approx(sum(p['mass_kg'] for p in raw[side]['masses'].values()))
    # Orion's front corner is heavier: 9.03 kg against 8.30 kg.
    assert veh.front_wheel_mass_kg > veh.rear_wheel_mass_kg


def _write_dynamics(tmp_path, raw):
    (tmp_path / 'vehicle.yml').write_text(yaml.safe_dump(raw), encoding='utf-8')
    return tmp_path / 'autonomy.yml'


@pytest.fixture
def autonomy_copy(tmp_path):
    source = tmp_path / 'autonomy.yml'
    source.write_bytes(config_path().read_bytes())
    return source


def test_a_new_wheel_centre_moves_the_wheelbase_and_track(tmp_path, autonomy_copy):
    raw = _dynamics()
    raw['front']['suspension']['wheel_center_m'] = [0.0, 0.62, 0.2]
    raw['rear']['suspension']['wheel_center_m'] = [-1.6, 0.62, 0.2]
    veh = load_vehicle(_write_dynamics(tmp_path, raw))
    assert (veh.wheelbase_m, veh.track_m) == (1.6, 1.24)


@pytest.mark.parametrize('front, rear, message', [
    ([0.0, 0.6, 0.2], [0.0, 0.6, 0.2],
     'rear.suspension.wheel_center_m: require the rear axle behind the front axle'),
    ([0.0, -0.6, 0.2], [-1.5, -0.6, 0.2],
     r'front.suspension.wheel_center_m: require the left wheel centre \(y > 0\)'),
    ([0.0, 0.6, 0.2], [-1.5, 0.6006, 0.2],
     'rear.suspension.wheel_center_m: require the front track within 1 mm'),
])
def test_the_axles_must_share_one_track(tmp_path, autonomy_copy, front, rear, message):
    raw = _dynamics()
    raw['front']['suspension']['wheel_center_m'] = front
    raw['rear']['suspension']['wheel_center_m'] = rear
    with pytest.raises(ValueError, match=f'^vehicle.yml: {message}$'):
        load_vehicle(_write_dynamics(tmp_path, raw))


def test_the_axles_must_share_one_wheel_radius(tmp_path, autonomy_copy):
    raw = _dynamics()
    raw['rear']['wheel']['radius_m'] = raw['front']['wheel']['radius_m'] + 0.002
    with pytest.raises(
            ValueError, match='^vehicle.yml: rear.wheel.radius_m: require the front radius'):
        load_vehicle(_write_dynamics(tmp_path, raw))


@pytest.mark.parametrize('inertia', [
    None, [10.0, 50.0, 56.0], [[1.0, 0.0, 0.0], [0.0, 2.0, 0.0]],
    [[1.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 'x', 3.0]],
])
def test_sprung_inertia_must_be_a_3_by_3_matrix(tmp_path, autonomy_copy, inertia):
    raw = _dynamics()
    raw['sprung_mass']['inertia_kg_m2'] = inertia
    with pytest.raises(ValueError, match=(
            '^vehicle.yml: sprung_mass.inertia_kg_m2: '
            'require a 3 by 3 matrix of finite numbers$')):
        load_vehicle(_write_dynamics(tmp_path, raw))


def test_a_new_centre_of_mass_moves_the_cars(tmp_path, autonomy_copy):
    raw = _dynamics()
    raw['sprung_mass']['cg_m'] = [-0.5, 0.01, 0.3]
    rear = raw['rear']['suspension']['wheel_center_m'][0]
    veh = load_vehicle(_write_dynamics(tmp_path, raw))
    assert veh.chassis_cg_m == pytest.approx((-0.5 - rear, 0.01, 0.3))


@pytest.mark.parametrize('cg, message', [
    (None, 'require three finite numbers'),
    ([-0.9, 0.0], 'require three finite numbers'),
    ([0.0, 0.0, 0.25], 'require the centre of mass between the axles'),
    ([0.1, 0.0, 0.25], 'require the centre of mass between the axles'),
    ([-1.5494, 0.0, 0.25], 'require the centre of mass between the axles'),
    ([-0.9, 0.0, 0.0], 'require the centre of mass above the ground'),
])
def test_the_centre_of_mass_must_sit_between_the_axles(tmp_path, autonomy_copy, cg, message):
    raw = _dynamics()
    raw['sprung_mass']['cg_m'] = cg
    with pytest.raises(ValueError, match=f'^vehicle.yml: sprung_mass.cg_m: {message}$'):
        load_vehicle(_write_dynamics(tmp_path, raw))


def test_wheel_masses_must_add_to_a_positive_mass(tmp_path, autonomy_copy):
    raw = _dynamics()
    raw['rear']['masses'] = {}
    with pytest.raises(
            ValueError, match='^vehicle.yml: rear.masses: require a positive total mass$'):
        load_vehicle(_write_dynamics(tmp_path, raw))


def test_the_car_file_must_be_bobsims(tmp_path, autonomy_copy):
    raw = _dynamics()
    raw['schema'] = 'lhr.vehicle.v2'
    with pytest.raises(ValueError, match="expected schema 'boblib.vehicle.v1'"):
        load_vehicle(_write_dynamics(tmp_path, raw))


def test_autonomy_yml_must_not_be_vehicle_yml(tmp_path):
    """Passing vehicle.yml as the autonomy file names the schema it wanted."""
    with pytest.raises(ValueError, match="expected schema 'lhr.vehicle.v2'"):
        load_vehicle(tmp_path / 'vehicle.yml')


def test_lidar_sits_on_the_car():
    veh = load_vehicle()
    lx, ly, lz = veh.lidar_position_m
    assert -0.5 < lx < veh.wheelbase_m + 1.0
    assert abs(ly) < veh.half_track_m
    assert 0.0 < lz < 1.5


@pytest.mark.parametrize('stddev', [0.0, 0.0075, 0.02])
def test_lidar_range_noise_is_loaded_from_yaml(tmp_path, stddev):
    raw = yaml.safe_load(config_path().read_text())
    raw['sensors']['lidar']['range_noise_std_m'] = stddev
    source = tmp_path / 'autonomy.yml'
    source.write_text(yaml.safe_dump(raw))
    assert load_vehicle(source).lidar_range_noise_std_m == stddev


@pytest.mark.parametrize('stddev', [-0.01, float('nan'), float('inf'), True, '0.02', None])
def test_invalid_lidar_range_noise_is_rejected(tmp_path, stddev):
    raw = yaml.safe_load(config_path().read_text())
    raw['sensors']['lidar']['range_noise_std_m'] = stddev
    source = tmp_path / 'autonomy.yml'
    source.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match='range_noise_std_m'):
        load_vehicle(source)


def test_lidar_orientation_is_loaded_from_yaml(tmp_path):
    raw = yaml.safe_load(config_path().read_text())
    raw['sensors']['lidar']['rpy_rad'] = [0.0, 0.25, 0]
    source = tmp_path / 'autonomy.yml'
    source.write_text(yaml.safe_dump(raw))
    assert load_vehicle(source).lidar_rpy_rad == (0.0, 0.25, 0.0)


@pytest.mark.parametrize('rpy', [None, [0.0, 0.1], [0.0, float('nan'), 0.0], [0.0, '0.1', 0.0]])
def test_invalid_lidar_orientation_is_rejected(tmp_path, rpy):
    raw = yaml.safe_load(config_path().read_text())
    raw['sensors']['lidar']['rpy_rad'] = rpy
    source = tmp_path / 'autonomy.yml'
    source.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match='rpy_rad'):
        load_vehicle(source)


NUMBER_FIELDS = [
    ('geometry', 'wheel_width_m'),
    ('geometry', 'body_length_m'), ('geometry', 'body_width_m'),
    ('geometry', 'body_height_m'), ('geometry', 'body_center_x_m'),
    ('geometry', 'body_center_z_m'), ('geometry', 'chassis_z_m'),
    ('steering', 'max_angle_rad'), ('steering', 'max_rate_rad_s'),
    ('limits', 'max_speed_mps'),
]
MISSING = object()


def _write(tmp_path, raw):
    source = tmp_path / 'autonomy.yml'
    source.write_text(yaml.safe_dump(raw))
    return source


@pytest.mark.parametrize('section, field', NUMBER_FIELDS)
@pytest.mark.parametrize(
    'value', [MISSING, None, True, '1.5', float('nan'), float('inf'), [1.0]])
def test_vehicle_numbers_must_be_finite_numbers(tmp_path, section, field, value):
    """float() alone would take a quoted number, a boolean or a NaN."""
    raw = yaml.safe_load(config_path().read_text())
    if value is MISSING:
        del raw[section][field]
    else:
        raw[section][field] = value
    with pytest.raises(ValueError, match=f'^{section}.{field}: require a finite number$'):
        load_vehicle(_write(tmp_path, raw))


def test_vehicle_numbers_may_be_ints(tmp_path):
    raw = yaml.safe_load(config_path().read_text())
    raw['limits']['max_speed_mps'] = 12
    speed = load_vehicle(_write(tmp_path, raw)).max_speed_mps
    assert speed == 12.0 and type(speed) is float


@pytest.mark.parametrize('keys', [
    ('vehicle',), ('geometry',), ('steering',), ('limits',),
    ('sensors',), ('sensors', 'lidar'),
])
@pytest.mark.parametrize('value', [MISSING, None, [1.0], 'orion'])
def test_sections_must_be_mappings(tmp_path, keys, value):
    raw = yaml.safe_load(config_path().read_text())
    parent = raw if len(keys) == 1 else raw[keys[0]]
    if value is MISSING:
        del parent[keys[-1]]
    else:
        parent[keys[-1]] = value
    with pytest.raises(ValueError, match=f'^{keys[-1]}: require a configuration mapping$'):
        load_vehicle(_write(tmp_path, raw))


@pytest.mark.parametrize('name', [MISSING, None, 123, 1.5, True, ['orion']])
def test_vehicle_name_must_be_a_string(tmp_path, name):
    """str() alone would turn 123 or None into a name."""
    raw = yaml.safe_load(config_path().read_text())
    if name is MISSING:
        del raw['vehicle']['name']
    else:
        raw['vehicle']['name'] = name
    with pytest.raises(ValueError, match='^vehicle.name: require a string$'):
        load_vehicle(_write(tmp_path, raw))


@pytest.mark.parametrize('position', [
    MISSING, None, [0.6, 0.0], [0.6, 0.0, 1.0, 0.0], [0.6, 0.0, '1.0'],
    [0.6, float('nan'), 1.0], [True, 0.0, 1.0], 0.6,
])
def test_lidar_position_must_be_three_finite_numbers(tmp_path, position):
    raw = yaml.safe_load(config_path().read_text())
    if position is MISSING:
        del raw['sensors']['lidar']['position_m']
    else:
        raw['sensors']['lidar']['position_m'] = position
    with pytest.raises(ValueError, match='^lidar.position_m: require three finite numbers$'):
        load_vehicle(_write(tmp_path, raw))


def test_vehicle_sha256_covers_both_files_on_disk():
    lines = ''.join(
        f'{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n'
        for path in (dynamics_path(), config_path()))
    assert vehicle_sha256() == hashlib.sha256(lines.encode()).hexdigest()
    assert len(vehicle_sha256()) == 64


def test_vehicle_sha256_changes_with_either_file(tmp_path):
    autonomy = tmp_path / 'autonomy.yml'
    autonomy.write_text('wheel_width_m: 0.15\n', encoding='utf-8')
    before = vehicle_sha256(autonomy)
    autonomy.write_text('wheel_width_m: 0.16\n', encoding='utf-8')
    after_autonomy = vehicle_sha256(autonomy)
    (tmp_path / 'vehicle.yml').write_text('mass_kg: 1\n', encoding='utf-8')
    after_dynamics = vehicle_sha256(autonomy)
    assert len({before, after_autonomy, after_dynamics}) == 3


def test_stereo_optics_describe_a_wide_rectified_pair():
    """The lens label must produce pixel calibration, not a millimeter K value."""
    veh = load_vehicle()
    assert hasattr(veh, 'stereo_camera')
    camera = veh.stereo_camera
    assert camera.model == 'zed2i'
    assert camera.lens_focal_length_mm == 2.1
    assert camera.baseline_m == 0.12
    assert (camera.image_width, camera.image_height) == (1280, 720)
    assert camera.update_rate_hz == 30.0
    assert camera.position_m == (0.625, 0.0, 1.150)
    assert camera.rpy_rad == (0.0, 0.0872664626, 0.0)
    assert veh.lidar_position_m == (0.609, 0.0, 1.06)
    assert camera.fx_px == pytest.approx(448.132824)
    assert camera.fy_px == camera.fx_px
    assert (camera.cx_px, camera.cy_px) == (640.0, 360.0)


@pytest.mark.parametrize('field, value', [
    ('baseline_m', 0), ('baseline_m', -1), ('baseline_m', float('inf')),
    ('baseline_m', float('nan')), ('baseline_m', True),
    ('update_rate_hz', 0), ('update_rate_hz', -1),
    ('update_rate_hz', float('nan')), ('update_rate_hz', float('inf')),
    ('image_width', 0), ('image_width', -1), ('image_width', 1280.5),
    ('image_width', True), ('image_width', '1280'),
    ('image_height', 0), ('image_height', -1), ('image_height', 720.5),
    ('image_height', False), ('image_height', '720'),
    ('horizontal_fov_deg', 0), ('horizontal_fov_deg', 180),
    ('horizontal_fov_deg', float('nan')), ('horizontal_fov_deg', float('inf')),
    ('position_m', [1, 2]), ('position_m', [1, 2, 'bad']),
    ('position_m', [1, 2, float('inf')]), ('position_m', None),
    ('rpy_rad', [0]), ('rpy_rad', [0, None, 0]),
    ('rpy_rad', [0, 0, float('nan')]),
    ('model', 'zedm'), ('lens_focal_length_mm', 4.6),
])
def test_invalid_stereo_configuration_names_the_field(tmp_path, field, value):
    """Malformed calibration must fail before entering the model or TF graph."""
    raw = yaml.safe_load(config_path().read_text())
    camera = raw['sensors'].setdefault('stereo_camera', {
        'model': 'zed2i', 'lens_focal_length_mm': 2.1,
        'baseline_m': 0.12, 'position_m': [1.8, 0, 0.65],
        'rpy_rad': [0, 0, 0], 'image_width': 1280, 'image_height': 720,
        'update_rate_hz': 30.0, 'horizontal_fov_deg': 110.0,
    })
    camera[field] = value
    source = tmp_path / 'autonomy.yml'
    source.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match=field):
        load_vehicle(source)


def test_missing_stereo_configuration_is_an_explicit_error(tmp_path):
    """A stale installed vehicle configuration cannot silently omit the camera."""
    raw = yaml.safe_load(config_path().read_text())
    raw['sensors'].pop('stereo_camera', None)
    source = tmp_path / 'autonomy.yml'
    source.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match='stereo_camera'):
        load_vehicle(source)


def test_imu_si_conversion_and_bandwidth():
    imu = load_vehicle().imu
    assert imu.gyro_stddev_rad_s == pytest.approx(math.radians(0.0045) * math.sqrt(50))
    assert imu.accel_stddev_m_s2 == pytest.approx(100e-6 * 9.80665 * math.sqrt(50))
    assert imu.gyro_bias_stddev_rad_s == pytest.approx(math.radians(1) / 3)
    assert imu.accel_bias_stddev_m_s2 == pytest.approx(0.040 * 9.80665 / 3)


@pytest.mark.parametrize('field,value', [
    ('update_rate_hz', 0), ('noise_bandwidth_hz', 51),
    ('noise_bandwidth_hz', -1), ('gyro_bias_stddev_rad_s', float('nan')),
    ('accel_bias_stddev_m_s2', float('inf')), ('gyro_noise_density_rad_s_sqrt_hz', True),
    ('accel_noise_density_m_s2_sqrt_hz', 'bad'),
])
def test_imu_rejects_invalid_configuration(tmp_path, field, value):
    raw = yaml.safe_load(config_path().read_text())
    raw['sensors']['imu'][field] = value
    source = tmp_path / 'autonomy.yml'
    source.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match=field):
        load_vehicle(source)


def test_brakes_are_the_orion_requirements():
    brakes = load_vehicle().brakes
    # SB2/SB5 regen cap, EB3 reaction and the EB4 floor the fault matrix's
    # stop distance assumes.
    assert brakes.service_max_decel_mps2 == 3.0
    assert brakes.ebs_decel_mps2 == 6.0
    assert brakes.ebs_reaction_s == 0.2


@pytest.mark.parametrize('field,value', [
    ('service_max_decel_mps2', 0), ('service_max_decel_mps2', -3.0),
    ('ebs_decel_mps2', 0), ('ebs_decel_mps2', float('nan')),
    ('ebs_reaction_s', -0.1), ('ebs_reaction_s', float('inf')),
    ('ebs_decel_mps2', True), ('service_max_decel_mps2', '3'), ('ebs_reaction_s', None),
])
def test_brakes_reject_invalid_configuration(tmp_path, field, value):
    raw = yaml.safe_load(config_path().read_text())
    raw['brakes'][field] = value
    source = tmp_path / 'autonomy.yml'
    source.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match=field):
        load_vehicle(source)


def test_missing_brakes_are_an_explicit_error(tmp_path):
    raw = yaml.safe_load(config_path().read_text())
    raw.pop('brakes')
    source = tmp_path / 'autonomy.yml'
    source.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match='brakes'):
        load_vehicle(source)


def test_the_neutral_loader_reads_the_source_pair_when_given_no_path(
        tmp_path, autonomy_copy, monkeypatch):
    """With no path, vehicle_loader reads source_config_path() and its vehicle.yml."""
    raw = _dynamics()
    raw['front']['suspension']['wheel_center_m'] = [0.0, 0.62, 0.2]
    raw['rear']['suspension']['wheel_center_m'] = [-1.6, 0.62, 0.2]
    _write_dynamics(tmp_path, raw)
    # Values that no other copy of the car has, so a wrong default fails.
    monkeypatch.setattr(vehicle_loader, 'source_config_path', lambda: autonomy_copy)
    assert vehicle_loader.dynamics_path() == tmp_path / 'vehicle.yml'
    lines = ''.join(
        f'{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n'
        for f in (tmp_path / 'vehicle.yml', autonomy_copy))
    assert vehicle_loader.vehicle_sha256() == hashlib.sha256(lines.encode()).hexdigest()
    veh = vehicle_loader.load_vehicle()
    assert (veh.wheelbase_m, veh.track_m) == (1.6, 1.24)
