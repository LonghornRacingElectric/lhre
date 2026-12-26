import math
from dataclasses import dataclass

import numpy as np

LIDAR_FRAME = "livox_frame"
IMU_FRAME = "imu"
CAMERAS = ("left", "right")
OPTICAL = np.array([[0.0, 0.0, 1.0], [-1.0, 0.0, 0.0], [0.0, -1.0, 0.0]])


def rotation(roll, pitch, yaw):
    cr, sr, cp, sp = math.cos(roll), math.sin(roll), math.cos(pitch), math.sin(pitch)
    cy, sy = math.cos(yaw), math.sin(yaw)
    return np.array([[cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
                     [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
                     [-sp, cp * sr, cp * cr]])


def quaternion(matrix):
    m = np.asarray(matrix, float)
    # The largest of the four terms keeps the division away from zero, also for the upside-down LiDAR.
    terms = np.array([1 + m[0, 0] - m[1, 1] - m[2, 2], 1 - m[0, 0] + m[1, 1] - m[2, 2],
                      1 - m[0, 0] - m[1, 1] + m[2, 2], 1 + m[0, 0] + m[1, 1] + m[2, 2]])
    k = int(np.argmax(terms))
    s = 2 * math.sqrt(terms[k])
    q = np.empty(4)
    q[k] = s / 4
    if k == 3:
        q[:3] = (m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s
    else:
        a, b = (k + 1) % 3, (k + 2) % 3
        q[a], q[b], q[3] = (m[a, k] + m[k, a]) / s, (m[b, k] + m[k, b]) / s, (m[b, a] - m[a, b]) / s
    return q if q[3] >= 0 else -q


@dataclass(frozen=True)
class Pose:
    rotation: np.ndarray
    position: np.ndarray

    def __matmul__(self, other):
        return Pose(self.rotation @ other.rotation, self.rotation @ other.position + self.position)

    def inverse(self):
        return Pose(self.rotation.T, -self.rotation.T @ self.position)

    def apply(self, points):
        return np.asarray(points, float) @ self.rotation.T + self.position


@dataclass(frozen=True)
class Camera:
    name: str
    mount: Pose
    width: int
    height: int
    focal: float
    baseline: float

    @property
    def frame_id(self):
        return f"zed2i_{self.name}_camera_optical_frame"

    @property
    def topic(self):
        return f"/lhr/sensor/zed2i/{self.name}"

    @property
    def cx(self):
        # OpenCV and ROS put the centre of the first pixel at 0, so the middle of the image is half a pixel less.
        return (self.width - 1) / 2

    @property
    def cy(self):
        return (self.height - 1) / 2

    @property
    def fov_y_deg(self):
        return math.degrees(2 * math.atan(self.height / 2 / self.focal))

    def info(self, header):
        f, tx = self.focal, 0.0 if self.name == "left" else -self.focal * self.baseline
        return {"header": header, "height": self.height, "width": self.width, "distortion_model": "plumb_bob",
                "d": [0.0] * 5, "k": [f, 0.0, self.cx, 0.0, f, self.cy, 0.0, 0.0, 1.0],
                "r": [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
                "p": [f, 0.0, self.cx, tx, 0.0, f, self.cy, 0.0, 0.0, 0.0, 1.0, 0.0],
                "binning_x": 0, "binning_y": 0,
                "roi": {"x_offset": 0, "y_offset": 0, "height": 0, "width": 0, "do_rectify": False}}


@dataclass(frozen=True)
class Rig:
    wheelbase: float
    lidar: Pose
    imu: Pose
    cameras: tuple
    static: tuple

    def base_in_jbeam(self):
        # The jbeam frame has +x left, +y back and its origin on the ground under the front axle.
        return Pose(np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]),
                    np.array([0.0, self.wheelbase, 0.0]))


def rig(car):
    stereo = car.stereo_camera
    centre = Pose(rotation(*stereo.rpy_rad), np.array(stereo.position_m))
    lidar = Pose(rotation(*car.lidar_rpy_rad), np.array(car.lidar_position_m))
    imu = Pose(np.eye(3), np.array([car.chassis_center_x_m, 0.0, car.chassis_z_m]))
    static = [("base_link", LIDAR_FRAME, lidar), ("base_link", IMU_FRAME, imu), ("base_link", "zed2i_link", centre)]
    cameras = []
    for name, side in zip(CAMERAS, (1.0, -1.0), strict=True):
        eye = Pose(np.eye(3), np.array([0.0, side * stereo.baseline_m / 2, 0.0]))
        optical = Pose(OPTICAL, np.zeros(3))
        camera = Camera(name, centre @ eye @ optical, stereo.image_width, stereo.image_height, stereo.fx_px,
                        stereo.baseline_m)
        static += [("zed2i_link", f"zed2i_{name}_camera_frame", eye),
                   (f"zed2i_{name}_camera_frame", camera.frame_id, optical)]
        cameras.append(camera)
    return Rig(car.wheelbase_m, lidar, imu, tuple(cameras), tuple(static))


def transform(pose):
    q = quaternion(pose.rotation)
    return {"translation": dict(zip("xyz", map(float, pose.position), strict=True)),
            "rotation": dict(zip("xyzw", map(float, q), strict=True))}
