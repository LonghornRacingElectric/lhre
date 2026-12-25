"""Keep the four committed vehicle models in sync with the generator and the vehicle files."""

from dataclasses import replace
import importlib
import importlib.util
import math
from pathlib import Path
import shutil
import sys
import xml.etree.ElementTree as ET

import pytest
import yaml

PKG_DIR = Path(__file__).resolve().parents[1]


def _generator():
    spec = importlib.util.spec_from_file_location(
        'generate_vehicle_model',
        PKG_DIR / 'scripts' / 'generate_vehicle_model.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('stereo, filename', [
    (False, 'model.sdf'), (True, 'model_stereo.sdf'),
    (False, 'model_fmu.sdf'), (True, 'model_fmu_stereo.sdf'),
])
def test_model_sdf_is_in_sync_with_vehicle_yaml(stereo, filename):
    gen = _generator()
    rendered = gen.render(gen.load_source_vehicle(), enable_stereo_camera=stereo,
                          external_plant='fmu' in filename)
    committed = (gen.OUTPUT.parent / filename).read_text(encoding='utf-8')
    assert committed == rendered, (
        f'models/fsae_vehicle/{filename} is out of date: '
        'run scripts/generate_vehicle_model.py and commit the result')


@pytest.mark.parametrize('filename', [
    'model.sdf', 'model_stereo.sdf', 'model_fmu.sdf', 'model_fmu_stereo.sdf'])
def test_model_sdf_uses_lf_line_endings(filename):
    gen = _generator()
    assert b'\r' not in (gen.OUTPUT.parent / filename).read_bytes()


@pytest.mark.parametrize('filename', [
    'model.sdf', 'model_stereo.sdf', 'model_fmu.sdf', 'model_fmu_stereo.sdf'])
def test_check_rejects_either_stale_model(filename, tmp_path, monkeypatch):
    """Fail the CLI check even when only the opt-in variant is stale."""
    gen = _generator()
    monkeypatch.setattr(gen, 'SRC_DIR', tmp_path / 'src')
    monkeypatch.setattr(gen, 'OUTPUT', tmp_path / 'model.sdf')
    monkeypatch.setattr(gen, 'STEREO_OUTPUT', tmp_path / 'model_stereo.sdf')
    assert gen.main([]) == 0
    assert gen.main(['--check']) == 0
    (tmp_path / filename).write_text('stale', encoding='utf-8')
    assert gen.main(['--check']) == 1


def test_default_model_has_no_camera_rendering_sensors():
    """Keep LiDAR-only runs free of the stereo rendering load (#123)."""
    gen = _generator()
    root = ET.fromstring(gen.render(gen.load_source_vehicle()))
    assert root.findall(".//sensor[@type='camera']") == []
    assert root.find("./model/link[@name='zed2i_link']") is None
    assert root.find("./model/joint[@name='zed2i_mount']") is None
    assert root.find(".//sensor[@type='gpu_lidar']") is not None
    assert root.find(".//sensor[@type='imu']") is not None


def test_steering_joint_limit_admits_the_inner_ackermann_angle():
    gen = _generator()
    veh = gen.load_source_vehicle()
    assert gen.inner_steer_limit(veh) > veh.max_steer_rad


@pytest.mark.parametrize('stddev', [0.0, 0.0075, 0.02, 0.000001])
def test_lidar_gaussian_range_noise_uses_vehicle_configuration(stddev):
    gen = _generator()
    veh = replace(gen.load_source_vehicle(), lidar_range_noise_std_m=stddev)
    root = ET.fromstring(gen.render(veh))
    noise = root.find(".//sensor[@type='gpu_lidar']/lidar/noise")
    assert noise is not None
    assert noise.findtext('type') == 'gaussian'
    assert float(noise.findtext('mean')) == 0.0
    assert float(noise.findtext('stddev')) == pytest.approx(stddev)


def test_stereo_pair_has_shared_rectified_optics():
    """The rendered pair must have physical separation and usable calibration."""
    gen = _generator()
    root = ET.fromstring(gen.render(gen.load_source_vehicle(), enable_stereo_camera=True))
    rig = root.find("./model/link[@name='zed2i_link']")
    assert rig is not None
    sensors = rig.findall("sensor[@type='camera']")
    assert len(sensors) == 2
    for sensor, side, y in zip(sensors, ('left', 'right'), (0.06, -0.06)):
        assert [float(v) for v in sensor.findtext('pose').split()] == [0, y, 0, 0, 0, 0]
        assert sensor.findtext('topic') == f'/zed2i/{side}/image_rect'
        assert float(sensor.findtext('update_rate')) == 30
        camera = sensor.find('camera')
        assert camera.findtext('camera_info_topic') == f'/zed2i/{side}/camera_info'
        assert camera.findtext('optical_frame_id') == f'zed2i_{side}_camera_optical_frame'
        assert camera.findtext('image/format') == 'R8G8B8'
        assert camera.findtext('image/width') == '1280'
        assert camera.findtext('image/height') == '720'
        assert float(camera.findtext('horizontal_fov')) == pytest.approx(math.radians(110))
        assert float(camera.findtext('lens/intrinsics/fx')) == pytest.approx(448.132824)
        assert float(camera.findtext('lens/intrinsics/fy')) == pytest.approx(448.132824)
        assert float(camera.findtext('lens/intrinsics/cx')) == 640
        assert float(camera.findtext('lens/intrinsics/cy')) == 360
        assert camera.find('distortion') is None


def test_mount_rotation_preserves_local_baseline():
    """Camera baseline must stay in rig y rather than the rotated chassis y."""
    gen = _generator()
    veh = gen.load_source_vehicle()
    camera = replace(veh.stereo_camera, position_m=(1.0, 0.2, 0.8),
                     rpy_rad=(0.1, 0.2, 0.3), baseline_m=0.2)
    root = ET.fromstring(gen.render(
        replace(veh, stereo_camera=camera), enable_stereo_camera=True))
    rig = root.find("./model/link[@name='zed2i_link']")
    assert rig is not None
    pose = rig.find('pose')
    assert pose.attrib['relative_to'] == 'chassis'
    assert [float(v) for v in pose.text.split()] == pytest.approx(
        [1.0 - veh.chassis_center_x_m, 0.2, 0.8 - veh.chassis_z_m, 0.1, 0.2, 0.3])
    ys = [float(s.findtext('pose').split()[1]) for s in rig.findall('sensor')]
    assert ys == pytest.approx([0.1, -0.1])
    joint = root.find("./model/joint[@name='zed2i_mount']")
    assert joint.attrib['type'] == 'fixed'
    assert joint.findtext('parent') == 'chassis'
    assert joint.findtext('child') == 'zed2i_link'


def test_odometry_tf_publisher_matches_bridge():
    """Vehicle map TF must reach the same topic consumed by the ROS bridge."""
    gen = _generator()
    root = ET.fromstring(gen.render(gen.load_source_vehicle()))
    plugin = root.find("./model/plugin[@name='gz::sim::systems::OdometryPublisher']")
    mappings = yaml.safe_load((PKG_DIR / 'config' / 'ros_gz_bridge.yaml').read_text())
    bridge = next(m for m in mappings if m['ros_topic_name'] == '/tf')
    published = plugin.findtext('tf_topic', default='/model/fsae_vehicle/pose')
    assert published == bridge['gz_topic_name']


@pytest.mark.parametrize('filename', ['model.sdf', 'model_stereo.sdf'])
def test_generated_lidar_preserves_main_gpu_sampling_geometry(filename):
    """Keep the experimental Mid-360 grid out of the default GPU source."""
    gen = _generator()
    root = ET.fromstring((gen.OUTPUT.parent / filename).read_text(encoding='utf-8'))
    sensor = root.find('.//sensor[@name="lidar"]')
    assert sensor is not None
    assert sensor.attrib['type'] == 'gpu_lidar'
    assert float(sensor.findtext('update_rate')) == 10.0
    lidar = sensor.find('lidar')
    horizontal = lidar.find('scan/horizontal')
    vertical = lidar.find('scan/vertical')
    assert int(horizontal.findtext('samples')) == 1800
    assert int(vertical.findtext('samples')) == 16
    assert float(horizontal.findtext('resolution')) == 1.0
    assert float(vertical.findtext('resolution')) == 1.0
    for tag, angle in [('min_angle', -math.pi), ('max_angle', math.pi)]:
        assert math.isclose(float(horizontal.findtext(tag)), angle, abs_tol=1e-5)
    for tag, angle in [('min_angle', -15), ('max_angle', 15)]:
        assert math.isclose(
            float(vertical.findtext(tag)), math.radians(angle), abs_tol=1e-5)
    assert float(lidar.findtext('range/min')) == 0.9
    assert float(lidar.findtext('range/max')) == 100.0
    assert float(lidar.findtext('range/resolution')) == 0.003
    assert lidar.findtext('noise/type') == 'gaussian'
    assert float(lidar.findtext('noise/stddev')) == (
        gen.load_source_vehicle().lidar_range_noise_std_m)


@pytest.mark.parametrize('stereo', [False, True])
def test_fmu_model_is_sensor_only(stereo):
    gen = _generator()
    root = ET.fromstring(gen.render(gen.load_source_vehicle(),
                                    enable_stereo_camera=stereo, external_plant=True))
    assert root.findtext('model/static') == 'true'
    assert not root.findall('.//collision')
    assert not root.findall(".//sensor[@type='imu']")
    assert root.find(".//sensor[@type='gpu_lidar']") is not None
    assert len(root.findall(".//sensor[@type='camera']")) == 2*stereo
    assert all(joint.get('type') == 'fixed' for joint in root.findall('model/joint'))
    assert [p.get('name') for p in root.findall('model/plugin')] == [
        'gz::sim::systems::PosePublisher']


@pytest.mark.parametrize('stereo', [False, True])
def test_fmu_models_draw_orions_cad_parts_where_they_sit_on_the_car(stereo):
    """The sensors see Orion's body (#460): every part but the driver, at rest."""
    gen = _generator()
    veh, parts = gen.load_source_vehicle(), gen.load_source_parts()
    root = ET.fromstring(gen.render(veh, enable_stereo_camera=stereo, external_plant=True))
    chassis = root.find("./model/link[@name='chassis']")
    visuals = {v.get('name'): v for v in chassis.findall('visual')}
    drawn = [part for part in parts.parts if part.kind != 'driver']
    assert set(visuals) == {f'orion_{part.name}' for part in drawn}
    assert {'body', 'wheel', 'upright'} <= {part.kind for part in drawn}
    link = [float(v) for v in chassis.findtext('pose').split()]
    for part in drawn:
        visual = visuals[f'orion_{part.name}']
        assert visual.findtext('geometry/mesh/uri') == (
            f'model://fsae_vehicle/orion/{part.file.name}')
        assert visual.find('geometry/mesh/scale') is None  # metres, no fitting
        pose = [float(v) for v in visual.findtext('pose').split()]
        # The CAD origin, the front axle on the ground, lands at the front axle.
        assert [a + b for a, b in zip(link[:3], pose[:3])] == pytest.approx(
            [veh.wheelbase_m, 0., 0.], abs=1e-4)
        assert pose[3:] == [0., 0., 0.]
    # The placeholder meshes are gone from the rig; the wheel links draw nothing.
    assert 'carBody.stl' not in ET.tostring(root, encoding='unicode')
    assert 'carTire.stl' not in ET.tostring(root, encoding='unicode')
    for link in root.findall('./model/link'):
        if link.get('name').endswith('_wheel'):
            assert link.find('visual') is None


def test_the_physics_models_keep_their_placeholder_meshes():
    gen = _generator()
    for stereo in (False, True):
        text = gen.render(gen.load_source_vehicle(), enable_stereo_camera=stereo)
        assert 'carBody.stl' in text and 'orion/' not in text


def test_the_rig_never_draws_the_seated_driver():
    # Seat occupancy is open (#449), so the parts' driver stays out of the rig.
    gen = _generator()
    parts = gen.load_source_parts()
    drivers = [part.name for part in parts.parts if part.kind == 'driver']
    assert drivers
    root = ET.fromstring(gen.render(gen.load_source_vehicle(), external_plant=True))
    names = [v.get('name') for v in root.findall('.//visual')]
    assert 'orion_body' in names
    assert not {f'orion_{name}' for name in drivers} & set(names)


@pytest.mark.parametrize('stereo', [False, True])
def test_the_chassis_collides_as_the_cad_body_above_the_wheel_centres(stereo):
    gen = _generator()
    veh = gen.load_source_vehicle()
    root = ET.fromstring(gen.render(veh, enable_stereo_camera=stereo))
    chassis = root.find("model/link[@name='chassis']")
    cx, _, cz = (float(v) for v in chassis.findtext('pose').split()[:3])
    collision = chassis.find("collision[@name='body_collision']")
    dx, dy, dz = (float(v) for v in collision.findtext('pose').split()[:3])
    length, width, height = (float(v) for v in collision.findtext('geometry/box/size').split())
    # The box spans the CAD body front to back and side to side (autonomy.yml).
    assert cx + dx - length / 2 == pytest.approx(veh.body_rear_x_m, abs=1e-4)
    assert cx + dx + length / 2 == pytest.approx(veh.body_front_x_m, abs=1e-4)
    assert (dy, width) == (0., pytest.approx(veh.body_width_m))
    # It stops at the wheel centres, clear of the ground, and reaches the hoop's top.
    assert cz + dz - height / 2 == pytest.approx(veh.wheel_radius_m, abs=1e-4)
    assert cz + dz + height / 2 == pytest.approx(
        veh.body_center_z_m + veh.body_height_m / 2, abs=1e-4)


def test_the_collision_never_starts_below_the_body():
    gen = _generator()
    veh = replace(gen.load_source_vehicle(), body_center_z_m=0.6, body_height_m=0.4)
    assert gen.collision_span_z(veh) == pytest.approx((0.4, 0.8))


@pytest.mark.parametrize('external_plant', [False, True])
def test_the_chassis_inertia_is_vehicle_yamls_not_a_box(external_plant):
    gen = _generator()
    veh = gen.load_source_vehicle()
    root = ET.fromstring(gen.render(veh, external_plant=external_plant))
    inertia = root.find("model/link[@name='chassis']/inertial/inertia")
    assert tuple(float(inertia.findtext(k)) for k in ('ixx', 'iyy', 'izz')) == (
        veh.chassis_inertia_kg_m2)


@pytest.mark.parametrize('external_plant', [False, True])
def test_the_chassis_mass_sits_at_vehicle_yamls_centre_of_mass(external_plant):
    gen = _generator()
    # A centre of mass away from the link origin in all three axes, so a
    # model that leaves the mass at the link fails.
    veh = replace(gen.load_source_vehicle(), chassis_cg_m=(0.5, 0.02, 0.2))
    root = ET.fromstring(gen.render(veh, external_plant=external_plant))
    chassis = root.find("model/link[@name='chassis']")
    link = [float(v) for v in chassis.findtext('pose').split()]
    offset = [float(v) for v in chassis.findtext('inertial/pose').split()]
    # The link has no rotation, so the offset adds in the model frame.
    assert link[3:] == [0, 0, 0] and offset[3:] == [0, 0, 0]
    assert [a + b for a, b in zip(link[:3], offset[:3])] == pytest.approx(
        [0.5, 0.02, 0.2], abs=1e-4)


@pytest.mark.parametrize('external_plant', [False, True])
def test_front_wheels_get_the_front_mass_and_rear_wheels_the_rear(external_plant):
    gen = _generator()
    # Masses far from the real car's, so a swapped mapping fails whatever
    # the car's own front and rear masses are.
    veh = replace(gen.load_source_vehicle(), front_wheel_mass_kg=7.0, rear_wheel_mass_kg=11.0)
    root = ET.fromstring(gen.render(veh, external_plant=external_plant))
    for corner in ('front_left', 'front_right', 'rear_left', 'rear_right'):
        mass = float(root.find(f"model/link[@name='{corner}_wheel']/inertial/mass").text)
        expected = (veh.front_wheel_mass_kg if corner.startswith('front')
                    else veh.rear_wheel_mass_kg)
        assert mass == pytest.approx(expected, abs=1e-4)


def test_a_stale_install_without_vehicle_loader_falls_back_to_the_source(
        tmp_path, monkeypatch):
    # An install from before the shared loader: lhr_vehicle imports, and
    # vehicle_loader does not.
    stale = tmp_path / 'lhr_vehicle'
    stale.mkdir()
    (stale / '__init__.py').write_text('', encoding='utf-8')
    gen = _generator()
    # Drop every path that holds vehicle_loader: the source tree's and an
    # install's site-packages.
    kept = [p for p in sys.path if not (Path(p or '.') / 'vehicle_loader').exists()]
    monkeypatch.setattr(sys, 'path', [str(tmp_path), *kept])
    for name in list(sys.modules):
        if name.split('.')[0] in ('lhr_vehicle', 'vehicle_loader'):
            monkeypatch.delitem(sys.modules, name)
    with pytest.raises(ImportError):
        importlib.import_module('vehicle_loader')
    vehicle = gen.load_source_vehicle()
    assert vehicle.wheelbase_m > 0
    # The stale lhr_vehicle has no articulation: the source tree's must load.
    assert gen.load_source_parts()
    # generate_world.py places the car by its nose, from the same files. Its
    # own path setup puts the source first, so cache the stale copy first.
    for name in list(sys.modules):
        if name.split('.')[0] == 'lhr_vehicle':
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(sys, 'path', [str(tmp_path), *sys.path])
    import lhr_vehicle  # noqa: F811
    assert not hasattr(lhr_vehicle, 'source_config_path')
    spec = importlib.util.spec_from_file_location(
        'generate_world', PKG_DIR / 'scripts' / 'generate_world.py')
    world = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(world)
    assert world._vehicle_nose_m() > 0


def _other_checkout(tmp_path):
    """Copy this checkout's car, loader and lhr_vehicle, with a body 1 m longer."""
    # The dev container mounts autonomy/ away from the repo, so ask the
    # loader where this checkout's vehicle/ is.
    _generator().import_source_paths()
    from vehicle_loader import source_config_path
    vehicle = source_config_path().parent
    other = tmp_path / 'other'
    skip = shutil.ignore_patterns('__pycache__')
    shutil.copytree(vehicle, other / 'vehicle', ignore=skip)
    shutil.copytree(PKG_DIR.parent / 'lhr_vehicle' / 'lhr_vehicle',
                    other / 'autonomy' / 'ros2' / 'src' / 'lhr_vehicle' / 'lhr_vehicle',
                    ignore=skip)
    config = other / 'vehicle' / 'autonomy.yml'
    raw = yaml.safe_load(config.read_text(encoding='utf-8'))
    raw['geometry']['body_length_m'] += 1.0
    config.write_text(yaml.safe_dump(raw), encoding='utf-8')
    return [str(other / 'autonomy' / 'ros2' / 'src' / 'lhr_vehicle'),
            str(other / 'vehicle' / 'loader' / 'python')]


def _forget_vehicle_packages(monkeypatch):
    for name in list(sys.modules):
        if name.split('.')[0] in ('lhr_vehicle', 'vehicle_loader'):
            monkeypatch.delitem(sys.modules, name)


def _nose(veh):
    """Return the nose that generate_world.py places the car by."""
    return max(veh.body_front_x_m, veh.wheelbase_m + veh.wheel_radius_m)


def test_another_checkouts_loader_does_not_pick_the_car(tmp_path, monkeypatch):
    # Another sourced workspace puts its lhr_vehicle and vehicle_loader first.
    # Its source_config_path() finds that workspace's car, so both generators
    # must import the loader from this checkout instead.
    other = _other_checkout(tmp_path)
    own = _generator().load_source_vehicle()
    _forget_vehicle_packages(monkeypatch)
    monkeypatch.setattr(sys, 'path', [*other, *sys.path])
    loader = importlib.import_module('vehicle_loader')
    assert loader.__file__.startswith(str(tmp_path))
    theirs = loader.load_vehicle(loader.source_config_path())
    assert theirs.body_length_m == pytest.approx(own.body_length_m + 1.0)
    assert _nose(theirs) != pytest.approx(_nose(own))

    assert _generator().load_source_vehicle().body_length_m == pytest.approx(own.body_length_m)

    # generate_world.py places the car by its nose, from the same files.
    _forget_vehicle_packages(monkeypatch)
    monkeypatch.setattr(sys, 'path', [*other, *sys.path])
    assert importlib.import_module('vehicle_loader').__file__.startswith(str(tmp_path))
    spec = importlib.util.spec_from_file_location(
        'generate_world', PKG_DIR / 'scripts' / 'generate_world.py')
    world = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(world)
    assert world._vehicle_nose_m() == pytest.approx(_nose(own))


def test_the_world_importer_reads_one_car_from_this_checkout(tmp_path, monkeypatch):
    # import_world.py checks the spawn with lhr_vehicle and places the car by
    # generate_world's nose. Both must read this checkout's car, even when
    # another copy of the loader was imported first.
    other = _other_checkout(tmp_path)
    own = _generator().load_source_vehicle()
    _forget_vehicle_packages(monkeypatch)
    for name in ('lhr_gazebo.imported_tracks', 'generate_world', 'generate_vehicle_model'):
        if name in sys.modules:
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(sys, 'path', [*other, *sys.path])
    assert importlib.import_module('vehicle_loader').__file__.startswith(str(tmp_path))
    spec = importlib.util.spec_from_file_location(
        'competition_importer', PKG_DIR / 'scripts' / 'import_world.py')
    importer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(importer)
    tracks = sys.modules['lhr_gazebo.imported_tracks']
    assert tracks.load_vehicle().body_length_m == pytest.approx(own.body_length_m)
    assert importer._vehicle_nose_m() == pytest.approx(_nose(own))

    # In a sourced workspace, lhr_vehicle.load_vehicle() reads the installed
    # autonomy.yml, which can predate an edit. The importer must not use it.
    def installed_copy():
        raise AssertionError('the importer read the installed car')

    monkeypatch.setattr(tracks, 'load_vehicle', installed_copy)
    world = tmp_path / 'import.sdf'
    assert importer.main([
        '--source', str(PKG_DIR / 'worlds' / 'competition' / 'amz_fsi.yaml'),
        '--format', 'fssim', '--normalized-csv', str(tmp_path / 'input.csv'),
        '--name', 'test_fsi', '--output', str(world), '--fit-spawn',
        '--allow-out-of-envelope']) == 0
    assert world.is_file()
