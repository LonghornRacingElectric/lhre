import json
import math
import platform
import subprocess
import time
from pathlib import Path

import numpy as np

from beamng.drives import boxes, game, motion, scenario, sweep
from beamng.drives.rig import IMU_FRAME, LIDAR_FRAME, transform
from beamng.drives.shared import load
from beamng.paths import REPO

EPOCH_NS = 1_798_761_600 * 10**9
CAMERA_MS, ODOM_MS, IMU_MS = 40, 20, 10
WHEEL_NOISE_RADPS = 0.05
UNKNOWN_ORIENTATION = [-1.0] + [0.0] * 8
TOPICS = {
    "/tf_static": ("tf2_msgs/msg/TFMessage", 1, True),
    "/tf": ("tf2_msgs/msg/TFMessage", 100, False),
    "/lhr/lidar/points": ("sensor_msgs/msg/PointCloud2", 10, False),
    "/livox/imu": ("sensor_msgs/msg/Imu", 100, False),
    "/lhr/imu/data": ("sensor_msgs/msg/Imu", 100, False),
    "/lhr/sensor/wheel_speeds": ("sensor_msgs/msg/JointState", 10, False),
    "/lhr/vehicle/odom": ("nav_msgs/msg/Odometry", 10, False),
    "/lhr/vehicle/odom_truth": ("nav_msgs/msg/Odometry", 10, False),
    "/lhr/sim/body_pose": ("nav_msgs/msg/Odometry", 10, False),
}


def vector(v):
    return dict(zip("xyz", map(float, v), strict=True))


def imu_message(header, rate, force, rate_variance, force_variance):
    return {"header": header, "orientation": {"x": 0.0, "y": 0.0, "z": 0.0, "w": 1.0},
            "orientation_covariance": UNKNOWN_ORIENTATION, "angular_velocity": vector(rate),
            "angular_velocity_covariance": np.diag([rate_variance] * 3).ravel().tolist(),
            "linear_acceleration": vector(force),
            "linear_acceleration_covariance": np.diag([force_variance] * 3).ravel().tolist()}


def odometry(header, child, pose, linear, angular):
    t = transform(pose)
    return {"header": header, "child_frame_id": child,
            "pose": {"pose": {"position": t["translation"], "orientation": t["rotation"]}, "covariance": [0.0] * 36},
            "twist": {"twist": {"linear": vector(linear), "angular": vector(angular)}, "covariance": [0.0] * 36}}


def sun_bearing(camera_pose, sun_azimuth_deg, map_yaw):
    """The sun's bearing from where the camera looks, in deg, positive to the left. 180 is behind the camera."""
    ahead = camera_pose.rotation[:, 2]
    sun = math.radians(90 - sun_azimuth_deg) - map_yaw
    return math.degrees((sun - math.atan2(ahead[1], ahead[0]) + math.pi) % (2 * math.pi) - math.pi)


class Sensors:
    """Turns the car's truth and the game's pictures into the messages of the real sensors."""

    def __init__(self, car, rig, seed, bag, labels, cones, sun=None):
        self.ros, self.rig, self.bag, self.labels, self.cones = load("lhr_ros_bag"), rig, bag, labels, cones
        self.sun = sun or (0.0, 90.0, 0.0)
        noise = load("lhr_fmu_sensors").SensorModel
        self.imu = noise(car.imu, IMU_MS / 1000, seed=seed, imu_noise=True, startup_bias=False,
                         wheel_noise_std=WHEEL_NOISE_RADPS)
        self.livox = noise(car.imu, game.TRUTH_MS / 1000, seed=seed + 1000, imu_noise=True, startup_bias=False)
        self.sweep = sweep.Sweep(rig.lidar, car.lidar_range_noise_std_m, seed, sweep.lidar_on_car(car, rig.lidar))
        self.track, self.waiting, self.slices = motion.Track(), [], []
        self.stats = {"images": 0, "clouds": 0, "returns": 0, "labels": 0}
        for name, (ros_type, depth, latched) in TOPICS.items():
            bag.topic(name, ros_type, depth, latched)
        for camera in rig.cameras:
            bag.topic(f"{camera.topic}/image_rect", "sensor_msgs/msg/Image", 5)
            bag.topic(f"{camera.topic}/camera_info", "sensor_msgs/msg/CameraInfo", 5)

    def header(self, t_ms, frame_id):
        return self.ros.header(EPOCH_NS + round(t_ms * 1e6), frame_id)

    def put(self, topic, t_ms, message):
        self.bag.write(topic, message, EPOCH_NS + round(t_ms * 1e6))

    def static(self):
        self.put("/tf_static", 0, {"transforms": [
            {"header": self.header(0, parent), "child_frame_id": child, "transform": transform(pose)}
            for parent, child, pose in self.rig.static]})

    def truth(self, samples):
        """Adds the truth in time order. Everything up to its last time goes in the bag."""
        for sample in samples:
            self.track.add(sample)
            if sample.t_ms > 0:
                self._inertial(sample)
            if sample.t_ms >= 0 and sample.t_ms % ODOM_MS == 0:
                self._odometry(sample)
        end = self.track.end_ms
        while self.waiting and self.waiting[0][0] + sweep.SLICE_MS / 2 <= end:
            t_ms, panorama = self.waiting.pop(0)
            self._slice(t_ms - sweep.SLICE_MS / 2, panorama)
        self.track.drop_before(end - 4 * sweep.SLICE_MS)

    def _inertial(self, sample):
        samples = self.track.samples
        reading = motion.inertial(samples[-2], sample, self.rig.lidar)
        force, rate = self.livox.imu(reading)
        # livox_ros_driver2 gives the force in g, no orientation and no covariance.
        message = imu_message(self.header(sample.t_ms, LIDAR_FRAME), rate, force / motion.GRAVITY, 0.0, 0.0)
        message["orientation_covariance"] = [0.0] * 9
        self.put("/livox/imu", sample.t_ms, message)
        if sample.t_ms % IMU_MS == 0:
            force, rate = self.imu.imu(motion.inertial(samples[-3], sample, self.rig.imu))
            self.put("/lhr/imu/data", sample.t_ms, imu_message(
                self.header(sample.t_ms, IMU_FRAME), rate, force, self.imu.gyro_std**2, self.imu.accel_std**2))

    def _odometry(self, sample):
        t = sample.t_ms
        planar, linear, yaw_rate = sample.planar()
        body = planar.inverse() @ sample.body
        for topic in ("/lhr/vehicle/odom", "/lhr/vehicle/odom_truth"):
            self.put(topic, t, odometry(self.header(t, "map"), "base_link", planar, linear, (0.0, 0.0, yaw_rate)))
        r = sample.body.rotation
        self.put("/lhr/sim/body_pose", t, odometry(self.header(t, "map"), "body", sample.body, r.T @ sample.velocity,
                                                   r.T @ sample.omega))
        self.put("/tf", t, {"transforms": [
            {"header": self.header(t, "map"), "child_frame_id": "base_link", "transform": transform(planar)},
            {"header": self.header(t, "base_link"), "child_frame_id": "body", "transform": transform(body)}]})
        reading = motion.Inertial(np.zeros(3), np.zeros(3), sample.wheels)
        self.put("/lhr/sensor/wheel_speeds", t, {
            "header": self.header(t, "base_link"), "name": list(motion.WHEELS), "position": [],
            "velocity": self.imu.wheels(reading), "effort": []})

    def panorama(self, t_ms, depths):
        self.waiting.append((t_ms, sweep.Panorama(sweep.ring(), depths)))

    def _slice(self, start_ms, panorama):
        self.slices.append((start_ms, *self.sweep.slice(start_ms, panorama, self.track)))
        end_ms = start_ms + sweep.SLICE_MS
        if end_ms % sweep.FRAME_MS:
            return
        first = self.slices[0][0]
        if end_ms - first != sweep.FRAME_MS:
            raise ValueError(f"the LiDAR frame that ends at {end_ms} ms starts at {first} ms")
        points = np.concatenate([p for _, p, _ in self.slices])
        times = np.concatenate([t for _, _, t in self.slices])
        self.slices = []
        self.put("/lhr/lidar/points", end_ms, sweep.cloud(points, times, EPOCH_NS, self.header(first, LIDAR_FRAME)))
        self.stats["clouds"] += 1
        self.stats["returns"] += int(np.any(points != 0, axis=1).sum())

    def picture(self, t_ms, camera, eye, picture):
        """One image with its labels. `eye` is where the camera was in the map frame."""
        header = self.header(t_ms, camera.frame_id)
        bgra = picture["colour"][:, :, [2, 1, 0, 3]]
        bgra[:, :, 3] = 255
        self.put(f"{camera.topic}/image_rect", t_ms, {
            "header": header, "height": camera.height, "width": camera.width, "encoding": "bgra8", "is_bigendian": 0,
            "step": 4 * camera.width, "data": bgra.tobytes()})
        self.put(f"{camera.topic}/camera_info", t_ms, camera.info(header))
        cones = boxes.label_image(self.cones, camera, eye, picture["depth"])
        azimuth, elevation, map_yaw = self.sun
        self.labels.write({"stamp_ns": EPOCH_NS + round(t_ms * 1e6), "topic": f"{camera.topic}/image_rect",
                           "sun_bearing_deg": round(sun_bearing(eye, azimuth, map_yaw), 1),
                           "sun_elevation_deg": round(elevation, 1), "cones": cones})
        self.stats["images"] += 1
        self.stats["labels"] += len(cones)


def provenance():
    def git(*args):
        return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True).stdout.strip()
    return {"commit": git("rev-parse", "HEAD"), "changed_files": len(git("status", "--porcelain").splitlines()),
            "machine": platform.node()}


def _say(text):
    print(text, flush=True)


def record(backend, plan, spec, car, rig, folder, say=_say, clock=time.monotonic,
           sleep=time.sleep, compression="zstd"):
    """Records one scenario into a new folder. The folder gets drive.json at the end, so a folder without it is not
    complete."""
    folder = Path(folder)
    folder.mkdir(parents=True)
    labels = load("lhr_drive_labels")
    started, world = clock(), game.Game(backend, rig, sleep=sleep, clock=clock)
    bag, writer = load("lhr_ros_bag").BagWriter(folder / "bag", compression), labels.LabelWriter(folder / "labels.jsonl")
    try:
        heights, start_z, placed = world.scene(spec, plan)
        rest = world.add_sensors(spec.exposure)
        frame = game.map_from_level(plan.placement, start_z)
        level = frame.inverse()
        cones = scenario.cones(plan.course, [h - start_z for h in heights])
        labels.write_cones(folder, cones)
        fitter = motion.Fitter(rest, rig.base_in_jbeam(), frame)
        sensors = Sensors(car, rig, spec.seed, bag, writer, cones,
                          (plan.sun_azimuth_deg, spec.light.sun_elevation_deg, plan.placement.yaw))
        ring, period = sweep.ring(), sweep.SLICE_MS

        def samples(rows):
            return [fitter.sample(r.t_ms, r.points, r.velocities, r.wheels) for r in rows]

        def shoot(t_ms, body):
            """The pictures of this instant: the stereo pair, the ring of the LiDAR, or both."""
            eyes, shots = [], []
            if t_ms % CAMERA_MS == 0 and t_ms < spec.end_ms:
                eyes = [body @ c.mount for c in rig.cameras]
                world.look(level @ eyes[0])
                shots = [game.optical_shot(k, level @ eye) for k, eye in enumerate(eyes)]
            swept = t_ms % period == period // 2 and t_ms < spec.end_ms
            if swept:
                shots += [game.view_shot(len(rig.cameras) + k, level @ body @ rig.lidar, v)
                          for k, v in enumerate(ring)]
            pictures = world.shoot(shots) if shots else []
            if swept:
                sensors.panorama(t_ms, [p["depth"] for p in pictures[len(eyes):]])
            for camera, eye, picture in zip(rig.cameras, eyes, pictures, strict=False):
                sensors.picture(t_ms, camera, eye, picture)

        world.free_camera()
        now = samples([world.start_truth()])
        world.look(level @ now[-1].body @ rig.cameras[0].mount)
        sleep(game.EXPOSURE_SETTLE_S)
        world.start_driver(plan, spec, "drives")
        sensors.static()
        sensors.truth(now)
        inputs = list(spec.drive.inputs)
        while world.t_ms < spec.end_ms:
            shoot(world.t_ms, now[-1].body)
            while inputs and round((spec.still_s + inputs[0][0]) * 1000) <= world.t_ms:
                world.inputs(*inputs.pop(0)[1:])
            now = samples(world.step())
            sensors.truth(now)
            if world.t_ms % 1000 == 0:
                say(f"{world.t_ms / 1000:.0f} s of {spec.end_ms / 1000:g} s, {clock() - started:.0f} s of wall time")
        hits = world.hits()
    finally:
        bag.close()
        writer.close()
        world.stop_driver()
        world.stop_truth()
        world.remove_sensors()
    size = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
    summary = {"name": spec.name, "light": spec.light.name, "scenario": spec.source, "course": plan.course.name,
               "placement": {"x": plan.placement.x, "y": plan.placement.y, "yaw_rad": plan.placement.yaw,
                             "ground_z": start_z}, "sun_azimuth_deg": round(plan.sun_azimuth_deg, 1),
               "sun_elevation_deg": round(spec.light.sun_elevation_deg, 1), "cones_hit": hits,
               "cones": placed["cones"], **sensors.stats, "size_mb": round(size / 1e6),
               "wall_s": round(clock() - started), **provenance()}
    (folder / "drive.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8", newline="\n")
    return summary
