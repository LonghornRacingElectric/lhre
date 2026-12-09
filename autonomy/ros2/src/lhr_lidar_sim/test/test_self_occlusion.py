"""Orion's own body in the Mid-360's beams: the mask, the caster and the car meshes."""

import json
import math
from pathlib import Path
import struct

from lhr_lidar_sim.mid360 import Mid360Config, table_directions, table_rows
from lhr_lidar_sim.self_occlusion import (
    car_triangles, read_glb_triangles, SelfOcclusion, TriangleCaster)
from lhr_lidar_sim.sensor import Mid360Sensor, MountPose
from lhr_vehicle.articulation import parts_path
import numpy as np
import pytest

NO_NOISE = Mid360Config(range_noise_std_m=0.0)


def _brute(triangles, directions):
    """Plain Moller-Trumbore against every triangle, for the culling check."""
    a = triangles[:, 0]
    e1, e2 = triangles[:, 1] - a, triangles[:, 2] - a
    best = np.full(len(directions), np.inf)
    for i, d in enumerate(directions):
        p = np.cross(d, e2)
        det = np.einsum('ij,ij->i', e1, p)
        ok = np.abs(det) > 1e-14
        inv = 1.0 / np.where(ok, det, 1.0)
        u = np.einsum('ij,ij->i', -a, p) * inv
        q = np.cross(-a, e1)
        v = (q @ d) * inv
        t = np.einsum('ij,ij->i', e2, q) * inv
        hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-9)
        if hit.any():
            best[i] = t[hit].min()
    return best


def _unit(v):
    v = np.asarray(v, dtype=float)
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def test_the_cube_map_culling_never_drops_a_hit():
    rng = np.random.default_rng(7)
    # Small, large and huge triangles all around the sensor, some across faces.
    centres = _unit(rng.normal(size=(300, 3))) * rng.uniform(.05, 3., (300, 1))
    triangles = centres[:, None, :] + rng.normal(scale=rng.uniform(.01, .8, (300, 1, 1)),
                                                 size=(300, 3, 3))
    directions = _unit(rng.normal(size=(4000, 3)))
    expected = _brute(triangles, directions)
    assert np.isfinite(expected).mean() > .2  # the check means something
    for cells in (8, 64, 256):
        got = TriangleCaster(triangles, cells).cast(directions)
        assert np.array_equal(np.isfinite(got), np.isfinite(expected))
        assert got[np.isfinite(got)] == pytest.approx(expected[np.isfinite(expected)])


def test_a_triangle_blocks_only_the_beams_through_it_and_only_ahead():
    # A 2 m square at x = 1 m, made of two triangles.
    square = np.array([[[1., -1., -1.], [1., 1., -1.], [1., 1., 1.]],
                       [[1., -1., -1.], [1., 1., 1.], [1., -1., 1.]]])
    caster = TriangleCaster(square)
    ranges = caster.cast(_unit([[1., 0., 0.], [1., .5, .5], [1., 1.5, 0.], [-1., 0., 0.],
                                [0., 0., 1.]]))
    assert ranges[0] == pytest.approx(1.)
    assert ranges[1] == pytest.approx(math.sqrt(1.5))
    assert np.isinf(ranges[2:]).all()


def test_the_glb_reader_returns_every_triangle_the_manifest_counts():
    path = parts_path()
    manifest = json.loads(path.read_text())
    for part in manifest['parts']:
        triangles = read_glb_triangles(path.parent / part['file'])
        assert triangles.shape == (part['triangles'], 3, 3)
        assert np.isfinite(triangles).all()


def test_the_car_is_in_base_link_on_the_ground():
    triangles = car_triangles()
    points = triangles.reshape(-1, 3)
    # Rear axle at x = 0, the nose 2.5 m ahead of it, the tyres on the ground.
    assert points[:, 0].min() == pytest.approx(-.37, abs=.02)
    assert points[:, 0].max() == pytest.approx(2.55, abs=.02)
    assert points[:, 2].min() == pytest.approx(0., abs=.01)


def _sensor_frame(mount, base_directions):
    return _unit(base_directions) @ mount.rotation()


@pytest.fixture(scope='module')
def orion():
    """Cast the default mount's mask against the real car, once for these checks."""
    mount = MountPose()
    return mount, SelfOcclusion(car_triangles(), mount.rotation(),
                                (mount.x_m, mount.y_m, mount.z_m))


def test_the_beam_straight_down_from_the_hoop_mount_meets_the_car(orion):
    mount, occlusion = orion
    (down,) = occlusion.ranges(_sensor_frame(mount, [[0., 0., -1.]]))
    assert down < mount.z_m  # it stops on the car, above the ground


def test_the_beam_to_the_front_wheel_meets_the_car_before_the_hub(orion):
    mount, occlusion = orion
    hub = np.array([1.5494, .606, .1999])
    offset = hub - [mount.x_m, mount.y_m, mount.z_m]
    (wheel,) = occlusion.ranges(_sensor_frame(mount, [offset]))
    assert wheel <= np.linalg.norm(offset)


@pytest.mark.parametrize('target', [
    (10., 3., 0.),      # ground ahead, at the track edges
    (10., -3., 0.),
    (.6, 6., 0.),       # ground abeam
    (20., 0., 3.),      # sky ahead
])
def test_beams_past_the_car_stay_clear(orion, target):
    mount, occlusion = orion
    offset = np.asarray(target) - [mount.x_m, mount.y_m, mount.z_m]
    (car,) = occlusion.ranges(_sensor_frame(mount, [offset]))
    assert car > np.linalg.norm(offset)


@pytest.mark.parametrize('target, within', [
    ((3., 0., 0.), 2.),    # the nose hides the ground just ahead of it
    ((-8., 0., 0.), 1.),   # the hoop and the rear of the car hide the ground behind
])
def test_the_car_hides_the_ground_close_ahead_and_behind(orion, target, within):
    mount, occlusion = orion
    offset = np.asarray(target) - [mount.x_m, mount.y_m, mount.z_m]
    (car,) = occlusion.ranges(_sensor_frame(mount, [offset]))
    assert car < within


def test_the_table_cache_matches_casting_each_row(orion):
    mount, _ = orion
    directions = table_directions()
    occlusion = SelfOcclusion(car_triangles(), mount.rotation(),
                              (mount.x_m, mount.y_m, mount.z_m), table_rows=len(directions))
    rows = table_rows(NO_NOISE, 1.234)
    cached = occlusion.table_ranges(rows, directions[rows])
    assert np.array_equal(cached, occlusion.ranges(directions[rows]), equal_nan=True)
    assert np.array_equal(occlusion.table_ranges(rows, directions[rows]), cached)
    # Most of the hoop mount's downward view is the car's own body.
    assert .3 < np.isfinite(cached).mean() < .6


# A 2 m square plate 0.5 m under the upside-down hoop mount: a stand-in car.
PLATE_Z = .56
PLATE = np.array([[[-.391, -1., PLATE_Z], [1.609, -1., PLATE_Z], [1.609, 1., PLATE_Z]],
                  [[-.391, -1., PLATE_Z], [1.609, 1., PLATE_Z], [-.391, 1., PLATE_Z]]])


def _inside(points, margin, z):
    return ((np.abs(points[:, 0] - .609) < 1. - margin) & (np.abs(points[:, 1]) < 1. - margin)
            & (np.abs(points[:, 2] - z) < 1e-6))


def _frame(mode, cones=np.empty((0, 2)), triangles=PLATE, t=0.):
    sensor = Mid360Sensor(config=NO_NOISE, mount=MountPose(), seed=1,
                          self_occlusion=mode, car_triangles=triangles if mode != 'none' else None)
    points, on_cone = sensor.frame_labeled(t, 0., 0., 0., cones)
    mount = sensor.mount
    base = points @ mount.rotation().T + [mount.x_m, mount.y_m, mount.z_m]
    return base, on_cone


def test_surface_mode_returns_the_car_where_it_blocks_the_ground():
    clear, _ = _frame('none')
    surface, _ = _frame('surface')
    assert _inside(surface, 0., PLATE_Z).sum() > 100
    # Every beam still comes back once: the car's surface takes the ground's place.
    assert len(surface) == len(clear)
    assert _inside(clear, .1, 0.).sum() > 100
    assert not _inside(surface, .1, 0.).any()


def test_drop_mode_returns_nothing_for_beams_that_meet_the_car():
    surface, _ = _frame('surface')
    dropped, _ = _frame('drop')
    on_plate = np.abs(surface[:, 2] - PLATE_Z) < 1e-6
    assert len(dropped) == len(surface) - on_plate.sum()
    assert not (np.abs(dropped[:, 2] - PLATE_Z) < 1e-6).any()


def test_a_cone_hidden_by_the_car_returns_no_cone_points():
    # A cone under the plate, inside the field of view: seen without the car, gone with it.
    cones = np.array([[1.309, 0.]])
    _, clear = _frame('none', cones)
    _, blocked = _frame('surface', cones)
    assert clear.any()
    assert not blocked.any()


def test_a_warmed_mask_gives_the_same_frames_as_one_filled_lazily():
    lazy = Mid360Sensor(config=NO_NOISE, seed=1, self_occlusion='surface', car_triangles=PLATE)
    warm = Mid360Sensor(config=NO_NOISE, seed=1, self_occlusion='surface', car_triangles=PLATE)
    warm.warm_self_occlusion()
    for t in (0., 2.7, 3.95):
        assert np.array_equal(lazy.frame(t, 1., 2., .3, np.empty((0, 2))),
                              warm.frame(t, 1., 2., .3, np.empty((0, 2))))


def test_moving_the_mount_moves_the_mask_with_it():
    sensor = Mid360Sensor(config=NO_NOISE, seed=1, self_occlusion='surface', car_triangles=PLATE)

    def heights():
        points = sensor.frame(0., 0., 0., 0., np.empty((0, 2)))
        mount = sensor.mount
        return (points @ mount.rotation().T + [mount.x_m, mount.y_m, mount.z_m])[:, 2]

    assert (np.abs(heights() - PLATE_Z) < 1e-6).sum() > 100
    sensor.mount = MountPose(z_m=2.06)  # a metre higher
    moved = heights()
    assert (np.abs(moved - PLATE_Z) < 1e-6).sum() > 100
    # The old mask's ranges cast from the new mount would land a metre up.
    assert not (np.abs(moved - (PLATE_Z + 1.)) < 1e-6).any()


def test_synthetic_sweeps_are_masked_beam_by_beam():
    config = Mid360Config(range_noise_std_m=0.0, elevation_profile='uniform')
    sensor = Mid360Sensor(config=config, seed=1, self_occlusion='surface', car_triangles=PLATE)
    points = sensor.frame(0., 0., 0., 0., np.empty((0, 2)))
    mount = sensor.mount
    base = points @ mount.rotation().T + [mount.x_m, mount.y_m, mount.z_m]
    assert (np.abs(base[:, 2] - PLATE_Z) < 1e-6).sum() > 100


def test_bad_modes_fail_at_construction():
    with pytest.raises(ValueError, match='self_occlusion must be one of'):
        Mid360Sensor(self_occlusion='solid', car_triangles=PLATE)
    with pytest.raises(ValueError, match='needs the car_triangles'):
        Mid360Sensor(self_occlusion='surface')


def _glb(path, triangles):
    """Write triangles as a minimal one-primitive GLB."""
    points = np.asarray(triangles, dtype='<f4').reshape(-1, 3)
    indices = np.arange(len(points), dtype='<u2')
    blob = points.tobytes() + indices.tobytes()
    blob += b'\0' * (-len(blob) % 4)
    doc = {
        'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [0]}],
        'nodes': [{'mesh': 0}],
        'meshes': [{'primitives': [{'attributes': {'POSITION': 0}, 'indices': 1, 'mode': 4}]}],
        'accessors': [
            {'bufferView': 0, 'componentType': 5126, 'count': len(points), 'type': 'VEC3'},
            {'bufferView': 1, 'componentType': 5123, 'count': len(indices), 'type': 'SCALAR'}],
        'bufferViews': [{'buffer': 0, 'byteOffset': 0, 'byteLength': points.nbytes},
                        {'buffer': 0, 'byteOffset': points.nbytes,
                         'byteLength': indices.nbytes}],
        'buffers': [{'byteLength': len(blob)}],
    }
    text = json.dumps(doc).encode()
    text += b' ' * (-len(text) % 4)
    body = (struct.pack('<II', len(text), 0x4E4F534A) + text
            + struct.pack('<II', len(blob), 0x004E4942) + blob)
    Path(path).write_bytes(struct.pack('<III', 0x46546C67, 2, 12 + len(body)) + body)


def _manifest(tmp_path, with_driver):
    body = [[[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]]]
    driver = [[[0., 0., 1.], [1., 0., 1.], [0., 1., 1.]],
              [[0., 0., 2.], [1., 0., 2.], [0., 1., 2.]]]
    _glb(tmp_path / 'body.glb', body)
    parts = [{'name': 'body', 'kind': 'body', 'corner': None, 'file': 'body.glb'}]
    if with_driver:
        _glb(tmp_path / 'driver.glb', driver)
        parts.append({'name': 'driver', 'kind': 'driver', 'corner': None, 'file': 'driver.glb'})
    path = tmp_path / 'parts.json'
    path.write_text(json.dumps({'rear_axle_x_m': -1.5, 'parts': parts}))
    return path


def test_the_driver_is_left_out_unless_asked_for(tmp_path):
    path = _manifest(tmp_path, with_driver=True)
    without = car_triangles(path)
    assert len(without) == 1
    # CAD x moves to base_link x by the rear axle's offset.
    assert without[0, :, 0].tolist() == [1.5, 2.5, 1.5]
    assert len(car_triangles(path, include_driver=True)) == 3


def test_asking_for_a_driver_the_parts_lack_fails_rather_than_casting_an_empty_seat(tmp_path):
    with pytest.raises(ValueError, match='no driver part'):
        car_triangles(_manifest(tmp_path, with_driver=False), include_driver=True)
