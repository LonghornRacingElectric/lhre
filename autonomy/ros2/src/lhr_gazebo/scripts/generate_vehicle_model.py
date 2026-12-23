#!/usr/bin/env python3
"""
Render the Gazebo/FMU and stereo vehicle SDFs from the repo's vehicle files.

The numbers come from vehicle/autonomy.yml and the vehicle/vehicle.yml beside
it. Run after editing either file, or after lhr_vehicle's CAD parts change,
and commit all four regenerated SDFs:

    python3 src/lhr_gazebo/scripts/generate_vehicle_model.py

``--check`` renders without writing and fails if any committed SDF is
out of date; lhr_gazebo's tests run the same comparison so CI catches a
YAML edit that forgot the regenerate step.

The two FMU-mode models carry Orion's CAD parts from
``lhr_vehicle/meshes/parts`` as visuals, so the camera and the GPU LiDAR
see the car's own body (#460). The launch's model overlay links that
directory in as ``fsae_vehicle/orion``.
"""

import argparse
import math
from pathlib import Path
from string import Template
import sys
import xml.etree.ElementTree as ET

PKG_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = PKG_DIR.parent
TEMPLATE = PKG_DIR / 'templates' / 'model.sdf.in'
STEREO_TEMPLATE = TEMPLATE.with_name('stereo_camera.sdf.in')
ORION_TEMPLATE = TEMPLATE.with_name('orion_part.sdf.in')
OUTPUT = PKG_DIR / 'models' / 'fsae_vehicle' / 'model.sdf'
STEREO_OUTPUT = OUTPUT.with_name('model_stereo.sdf')
PARTS_JSON = SRC_DIR / 'lhr_vehicle' / 'meshes' / 'parts' / 'parts.json'
# Seat occupancy is open (#449); the driver is never drawn into the rig.
DRIVER_KIND = 'driver'

# The STL meshes were fitted by eye to the original placeholder geometry;
# their scale and offset move with the real dimensions relative to these.
MESH_REF_WHEELBASE_M = 1.6
MESH_REF_WHEEL_RADIUS_M = 0.2
BODY_MESH_REF_SCALE = 1.7
BODY_MESH_REF_OFFSET = (-0.07, -0.02)
TIRE_MESH_REF_SCALE = 2.17
TIRE_MESH_REF_OFFSET = (-0.59, -0.20, -0.61)


# This checkout's import paths: lhr_vehicle's source, and the shared car loader
# in the repo's vehicle/loader/python (or the dev container's /opt/lhr mount
# of the repo).
SOURCE_IMPORT_DIRS = (SRC_DIR / 'lhr_vehicle',
                      SRC_DIR.parents[2] / 'vehicle' / 'loader' / 'python',
                      Path('/opt/lhr/vehicle/loader/python'))
SOURCE_PACKAGES = ('lhr_vehicle', 'vehicle_loader')


def import_source_paths():
    """Import lhr_vehicle and vehicle_loader from this checkout, never from an install."""
    # An install or another sourced workspace can hold an older copy, and
    # source_config_path() searches from its own folder, so it can find
    # another checkout's car. Put this checkout first and forget any copy
    # that came from somewhere else.
    dirs = [d.resolve() for d in SOURCE_IMPORT_DIRS if d.is_dir()]
    for d in reversed(dirs):
        if str(d) in sys.path:
            sys.path.remove(str(d))
        sys.path.insert(0, str(d))
    for name, module in list(sys.modules.items()):
        if name.split('.')[0] not in SOURCE_PACKAGES:
            continue
        origin = getattr(module, '__file__', None)
        if origin is None or not any(Path(origin).resolve().is_relative_to(d) for d in dirs):
            del sys.modules[name]


def load_source_vehicle():
    """Load this checkout's vehicle files: an installed copy can predate the edit."""
    import_source_paths()
    from vehicle_loader import load_vehicle, source_config_path
    return load_vehicle(source_config_path())


def load_source_parts():
    """Read the source tree's parts manifest: an installed copy can predate a rebuild."""
    import_source_paths()
    from lhr_vehicle.articulation import load_parts
    return load_parts(PARTS_JSON)


def inner_steer_limit(veh) -> float:
    """
    Inner-wheel angle at full lock.

    ``max_steer_rad`` is the bicycle-model center angle. The per-wheel
    steering joints see the Ackermann inner angle, which is larger, so
    that is what their limit has to allow.
    """
    turn_radius = veh.wheelbase_m / math.tan(veh.max_steer_rad)
    return math.atan(veh.wheelbase_m / (turn_radius - veh.half_track_m))


def collision_span_z(veh) -> tuple:
    """
    Bottom and top of the chassis collision box above the ground.

    The CAD body box reaches the ground (its floor is at about 0 m), and the
    Gazebo chassis is rigid, so a box that low would hold the car off its
    wheels. The collision starts at the wheel centres instead, which still
    meets a 0.325 m cone.
    """
    top = veh.body_center_z_m + veh.body_height_m / 2.0
    bottom = max(veh.body_center_z_m - veh.body_height_m / 2.0, veh.wheel_radius_m)
    return bottom, top


def _fmt(value: float) -> str:
    return f'{value:.4f}'.rstrip('0').rstrip('.')


def orion_visuals(veh, parts):
    """
    Render every CAD part as a visual on the chassis link, at rest.

    The meshes are in CAD coordinates (front axle on the ground), so one
    translation per part puts it in place; no part moves relative to the
    rig. The wheels therefore neither steer nor spin, and they ride with
    the body: a static model can only be moved whole, and articulating
    them would cost a pose request per part per FMU step.
    """
    template = Template(ORION_TEMPLATE.read_text(encoding='utf-8'))
    dx = parts.cad_to_base_link_x - veh.chassis_center_x_m
    return [ET.fromstring(template.substitute(
        name=part.name, file=part.file.name, dx=_fmt(dx), dy='0',
        dz=_fmt(-veh.chassis_z_m))) for part in parts.parts if part.kind != DRIVER_KIND]


def render(veh, *, enable_stereo_camera=False, external_plant=False, parts=None) -> str:
    body_ratio = veh.wheelbase_m / MESH_REF_WHEELBASE_M
    tire_ratio = veh.wheel_radius_m / MESH_REF_WHEEL_RADIUS_M
    m = veh.chassis_mass_kg
    mf, mr = veh.front_wheel_mass_kg, veh.rear_wheel_mass_kg
    r, w = veh.wheel_radius_m, veh.wheel_width_m
    cx, cz = veh.chassis_center_x_m, veh.chassis_z_m
    gx, gy, gz = veh.chassis_cg_m
    ixx, iyy, izz = veh.chassis_inertia_kg_m2
    bottom, top = collision_span_z(veh)
    lx, ly, lz = veh.lidar_position_m

    values = {
        'wheelbase': veh.wheelbase_m,
        'track': veh.track_m,
        'half_track': veh.half_track_m,
        'wheel_radius': r,
        'wheel_width': w,
        'chassis_x': cx,
        'chassis_z': cz,
        'chassis_mass': m,
        'chassis_cg_x': gx,
        'chassis_cg_z': gz,
        'chassis_cg_dx': gx - cx,
        'chassis_cg_dy': gy,
        'chassis_cg_dz': gz - cz,
        'chassis_ixx': ixx,
        'chassis_iyy': iyy,
        'chassis_izz': izz,
        'body_length': veh.body_length_m,
        'body_width': veh.body_width_m,
        'collision_height': top - bottom,
        'collision_dx': veh.body_center_x_m - cx,
        'collision_dz': (top + bottom) / 2.0 - cz,
        'body_mesh_scale': BODY_MESH_REF_SCALE * body_ratio,
        'body_mesh_dx': BODY_MESH_REF_OFFSET[0] * body_ratio,
        'body_mesh_dy': BODY_MESH_REF_OFFSET[1] * body_ratio,
        'lidar_dx': lx - cx,
        'lidar_dy': ly,
        'lidar_dz': lz - cz,
        'front_wheel_mass': mf,
        'front_wheel_i_spin': 0.5 * mf * r * r,
        'front_wheel_i_perp': 0.25 * mf * r * r + mf * w * w / 12.0,
        'rear_wheel_mass': mr,
        'rear_wheel_i_spin': 0.5 * mr * r * r,
        'rear_wheel_i_perp': 0.25 * mr * r * r + mr * w * w / 12.0,
        'tire_mesh_scale': TIRE_MESH_REF_SCALE * tire_ratio,
        'tire_mesh_dx': TIRE_MESH_REF_OFFSET[0] * tire_ratio,
        'tire_mesh_dy': TIRE_MESH_REF_OFFSET[1] * tire_ratio,
        'tire_mesh_dz': TIRE_MESH_REF_OFFSET[2] * tire_ratio,
        'max_steer': veh.max_steer_rad,
        'joint_steer_limit': inner_steer_limit(veh),
        'max_steer_rate': veh.max_steer_rate_rad_s,
    }
    substitutions = {k: _fmt(v) for k, v in values.items()}
    imu = veh.imu
    substitutions['imu_update_rate_hz'] = format(imu.update_rate_hz, '.12g')
    channels = []
    for channel, stddev, bias in (
        ('angular_velocity', imu.gyro_stddev_rad_s, imu.gyro_bias_stddev_rad_s),
        ('linear_acceleration', imu.accel_stddev_m_s2, imu.accel_bias_stddev_m_s2),
    ):
        axes = '\n'.join(
            f'            <{axis}><noise type="gaussian">'
            f'<mean>0</mean><stddev>{stddev:.12g}</stddev>'
            f'<bias_mean>0</bias_mean><bias_stddev>{bias:.12g}</bias_stddev>'
            f'</noise></{axis}>' for axis in 'xyz')
        channels.append(f'          <{channel}>\n{axes}\n          </{channel}>')
    substitutions['imu_noise'] = '\n'.join(channels)
    substitutions['lidar_range_noise_std_m'] = format(veh.lidar_range_noise_std_m, '.12g')
    # Full precision: the detector places the cloud with these same angles.
    substitutions.update({f'lidar_{name}': format(value, '.12g') for name, value in
                          zip(('roll', 'pitch', 'yaw'), veh.lidar_rpy_rad)})
    camera = veh.stereo_camera
    x, y, z = camera.position_m
    roll, pitch, yaw = camera.rpy_rad
    stereo_values = {
        'stereo_dx': x - cx, 'stereo_dy': y, 'stereo_dz': z - cz,
        'stereo_roll': roll, 'stereo_pitch': pitch, 'stereo_yaw': yaw,
        'stereo_half_baseline': camera.baseline_m / 2.0,
        'stereo_width': camera.image_width, 'stereo_height': camera.image_height,
        'stereo_rate': camera.update_rate_hz, 'stereo_hfov': camera.horizontal_fov_rad,
        'stereo_fx': camera.fx_px, 'stereo_fy': camera.fy_px,
        'stereo_cx': camera.cx_px, 'stereo_cy': camera.cy_px,
    }
    # Optical metadata needs more precision than the existing chassis dimensions.
    substitutions.update({k: format(v, '.12g') for k, v in stereo_values.items()})
    substitutions['stereo_camera'] = (
        Template(STEREO_TEMPLATE.read_text(encoding='utf-8')).substitute(substitutions).rstrip()
        if enable_stereo_camera else '')
    template = Template(TEMPLATE.read_text(encoding='utf-8'))
    rendered = template.substitute(substitutions)
    if not external_plant:
        return rendered
    # Preserve all render geometry, but never let a second plant move it.
    root = ET.fromstring(rendered)
    model = root.find('model')
    ET.SubElement(model, 'static').text = 'true'
    for plugin in list(model.findall('plugin')):
        model.remove(plugin)
    for link in model.findall('link'):
        for element in list(link.findall('collision')) + list(link.findall("sensor[@type='imu']")):
            link.remove(element)
    # Static joints cannot articulate; fixed transforms retain the spawn geometry.
    for joint in model.findall('joint'):
        joint.set('type', 'fixed')
        for axis in list(joint.findall('axis')):
            joint.remove(axis)
    # Orion's own body, so the sensors see the nose, bodywork and wheels the
    # real ones will (#460), in place of the placeholder body and tyre meshes.
    chassis = model.find("link[@name='chassis']")
    for link in model.findall('link'):
        if link is chassis or link.get('name', '').endswith('_wheel'):
            for visual in list(link.findall('visual')):
                link.remove(visual)
    after = list(chassis).index(chassis.find('inertial')) + 1
    for index, visual in enumerate(orion_visuals(veh, parts or load_source_parts())):
        chassis.insert(after + index, visual)
    plugin = ET.SubElement(model, 'plugin', {
        'filename': 'gz-sim-pose-publisher-system', 'name': 'gz::sim::systems::PosePublisher'})
    for tag, value in (('publish_model_pose', 'true'), ('publish_link_pose', 'false'),
                       ('use_pose_vector_msg', 'true'), ('update_frequency', '50')):
        ET.SubElement(plugin, tag).text = value
    ET.indent(root, space='  ')
    return '<?xml version="1.0" ?>\n' + ET.tostring(root, encoding='unicode') + '\n'


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument('--check', action='store_true',
                        help='fail if any committed vehicle SDF is out of date')
    args = parser.parse_args(argv)

    veh = load_source_vehicle()
    stale = False
    for output, stereo, external in (
            (OUTPUT, False, False), (STEREO_OUTPUT, True, False),
            (OUTPUT.with_name('model_fmu.sdf'), False, True),
            (OUTPUT.with_name('model_fmu_stereo.sdf'), True, True)):
        rendered = render(veh, enable_stereo_camera=stereo, external_plant=external)
        rel = output.relative_to(SRC_DIR.parent)
        if args.check:
            current = output.read_text(encoding='utf-8') if output.exists() else ''
            if current != rendered:
                print(f'{rel} is out of date with the vehicle files; '
                      f'run {Path(__file__).name} and commit the result')
                stale = True
            else:
                print(f'{rel} is in sync with the vehicle files')
        else:
            output.write_text(rendered, encoding='utf-8', newline='\n')
            print(f'wrote {rel}')
    return int(stale)


if __name__ == '__main__':
    raise SystemExit(main())
