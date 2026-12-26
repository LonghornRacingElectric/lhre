import json
import math
import time
from dataclasses import dataclass

import numpy as np

from beamng.cams.render import FREEZE_CODE, cloud_code, cloud_render_code, sun_code
from beamng.course import place as course_place
from beamng.course.line import vehicle_code
from beamng.drive.backend import DriveError
from beamng.drive.mcp import lua_string
from beamng.drives import sweep
from beamng.drives.rig import Pose
from beamng.drives.scenario import CLOUDS, STEP_MS
from beamng.humandriver import take

MODEL = "lhr_orion"
# The seat stays empty, and the car is ready to drive without the start sequence of the real one.
CONFIG = "{parts={lhr_orion_driver=''},vars={['$lhr_rtd_skip']=1}}"
RIG_PATH, RIG = "lhr_orion/sensorrig", "extensions.lhr__orion_sensorrig"
TRUTH_PATH, TRUTH = "lhr_orion/truthlog", "extensions.lhr__orion_truthlog"
TRUTH_MS = 5
PHYSICS_HZ = 2000
NODES, NODE_VALUES, WHEELS = 8, 6, 4
FAR_M = sweep.FAR_M
CLOUD_SEED = 14
SAME_M = 0.002
EXPOSURE_SETTLE_S = 5.0
PROBE_M = 3.0
WAIT_S = 20.0
ANSWER_TRIES = 5000


def clouds_code(clouds):
    return ("local c = scenetree.findObject('clouds') if not c then return 'no clouds' end "
            f"c.coverage = {CLOUDS[clouds]} c.cirrusCoverage = 0 c:postApply() return 'ok'")


def heights_code(points, probe_z):
    return (f"local out = {{}} for i, p in ipairs(jsonDecode({lua_string(json.dumps(points))})) do "
            f"out[i] = string.format('%.4f', be:getSurfaceHeightBelow(vec3(p[1], p[2], {probe_z!r})) or -1e9) end "
            "return table.concat(out, ',')")


def lua_list(rows):
    return "{" + ",".join("{" + ",".join(f"{v:.7g}" if i else str(int(v)) for i, v in enumerate(row)) + "}"
                          for row in rows) + "}"


@dataclass(frozen=True)
class Truth:
    t_ms: int
    points: np.ndarray
    velocities: np.ndarray
    wheels: tuple


def parse_state(text):
    """The chassis nodes as the picture shows them, and the new truth rows as (game time in s, points, velocities,
    wheel speeds in rad/s)."""
    nodes, _, rows = text.partition("|")
    out = []
    for row in rows.split(";") if rows else []:
        v = [float(x) for x in row.split(",")]
        if len(v) != 1 + NODES * NODE_VALUES + WHEELS:
            raise DriveError(f"a truth row has {len(v)} values")
        table = np.array(v[1:-WHEELS]).reshape(NODES, NODE_VALUES)
        out.append((v[0], table[:, :3], table[:, 3:], tuple(v[-WHEELS:])))
    return np.array([float(x) for x in nodes.split(",")]).reshape(-1, 3), out


def same(nodes, points):
    # The nodes in the picture have the place of the car now but its heading of one step ago, so only their mean counts.
    return bool(np.linalg.norm((nodes - points).mean(axis=0)) < SAME_M)


def sensor_name(kind, k):
    return f"lhr_drives_{kind}{k}"


class Game:
    """BeamNG.tech, paused, with Orion on a course. step() moves it 10 ms and shoot() takes pictures in between."""

    def __init__(self, backend, rig, sleep=time.sleep, clock=time.monotonic):
        self.backend, self.rig, self.sleep, self.clock = backend, rig, sleep, clock
        self.sensors, self.first_s, self.rows, self.t_ms = [], None, 0, 0

    def vehicle(self, code):
        answer = self.backend._ge(vehicle_code(code))
        if answer != "ok":
            raise DriveError(f"the car's Lua did not take a command: {answer}")

    def scene(self, scenario, plan):
        """Loads the level, the car, the course and the light. Returns the ground height under each cone and under
        the start, and what the placement says."""
        ge = self.backend._ge
        self.backend.prepare(scenario.level, MODEL, CONFIG)
        ge(f"extensions.unload({lua_string(RIG.split('.')[1])}) extensions.load({lua_string(RIG_PATH)}) return 'ok'")
        placed = course_place.place(self.backend, plan.course, plan.placement, plan.ground_z, visual=True)
        if placed["missed"] or placed["off_height"]:
            raise DriveError(f"cones without good ground: {placed['missed']} {placed['off_height']}")
        x, y, yaw = plan.start
        probe = plan.ground_z + PROBE_M
        answer = ge(course_place.teleport_code(x, y, yaw, probe))
        if not answer.startswith("ok|"):
            raise DriveError(f"could not put the car at the start: {answer}")
        points = [list(plan.placement.apply(c.x, c.y)) for c in plan.course.cones] + [[x, y]]
        heights = [float(h) for h in ge(heights_code(points, probe)).split(",")]
        for code in (cloud_code(CLOUD_SEED), sun_code(plan.sun_azimuth_deg, scenario.light.sun_elevation_deg),
                     clouds_code(scenario.light.clouds), FREEZE_CODE, cloud_render_code(1)):
            answer = ge(code)
            if answer.startswith("no "):
                raise DriveError(f"could not set the light: {answer}")
        self.backend.advance(1.5)
        return heights[:-1], heights[-1], placed

    def add_sensors(self, exposure, make=None):
        """Two colour and depth cameras for the ZED 2i, then the depth cameras of the LiDAR. Their numbers in shoot()
        follow that order. None of them renders until shoot() asks."""
        if make is None:
            from beamngpy.sensors import Camera as make
        common = {"requested_update_time": -1, "is_static": True, "is_render_annotations": False,
                  "integer_depth": False, "near_far_planes": (sweep.NEAR_M, FAR_M)}
        light = {} if exposure is None else {"auto_exposure": False, "manual_exposure": exposure}
        for k, camera in enumerate(self.rig.cameras):
            self.sensors.append(make(sensor_name("zed", k), self.backend.bng, None, **common, **light,
                                     resolution=(camera.width, camera.height), field_of_view_y=camera.fov_y_deg))
        for k in range(sweep.VIEWS):
            self.sensors.append(make(sensor_name("lidar", k), self.backend.bng, None, **common,
                                     is_render_colours=False, resolution=(sweep.PIXELS, sweep.PIXELS),
                                     field_of_view_y=sweep.VIEW_FOV_DEG))
        names = "{" + ",".join(lua_string(s.name) for s in self.sensors) + "}"
        answer = self.backend._ge(f"return {RIG}.setup({names})")
        if not answer.startswith("ok|"):
            raise DriveError(f"could not set up the sensors: {answer}")
        return np.array(json.loads(answer[3:]))

    def remove_sensors(self):
        while self.sensors:
            self.sensors.pop().remove()

    def start_truth(self):
        """Starts the log of the chassis and returns the truth at 0 ms, which is the instant of the first picture."""
        self.vehicle(f"extensions.load({lua_string(TRUTH_PATH)}) "
                     f"{TRUTH}.start({TRUTH_MS * PHYSICS_HZ // 1000})")
        nodes, rows = self._advance()
        self._check(nodes, rows)
        self.first_s, self.t_ms, self.rows = rows[-1][0], 0, 0
        return self._truth(rows[-1:], 0)[0]

    def _advance(self):
        """One graphics step, then the nodes in the picture and the truth of the step."""
        self.backend.advance(STEP_MS / 1000)
        self.backend._ge(f"{RIG}.ask() return 'ok'")
        rows = []
        for _ in range(ANSWER_TRIES):
            nodes, new = parse_state(self.backend._ge(f"return {RIG}.state()"))
            rows += new
            if len(rows) >= STEP_MS // TRUTH_MS:
                return nodes, rows
            self.sleep(0.001)
        raise DriveError("the car sends no truth")

    def _check(self, nodes, rows):
        if not same(nodes, rows[-1][1]):
            gap = np.linalg.norm((nodes - rows[-1][1]).mean(axis=0))
            raise DriveError(f"the picture after {self.t_ms} ms shows the car {gap * 1000:.1f} mm from its true place")

    def stop_truth(self):
        self.vehicle(f"if {TRUTH} then {TRUTH}.stop() end")

    def start_driver(self, plan, scenario, tag):
        if scenario.drive.inputs:
            self.vehicle("input.event('parkingbrake', 1, FILTER_DIRECT)")
            return
        gains = take.load_gains(settle_s=scenario.still_s)
        gains["time_limit_s"] = scenario.end_ms / 1000 + 60
        options = take.TakeOptions(gains=gains, laps=100)
        self.backend._ge(f"FS:directoryCreate({lua_string(take.GAME_DIR)}, true) return 'ok'")
        take.start(self.backend, take.start_code(take.driver_params(options, tag, plan.line)))

    def inputs(self, steering, throttle, brake):
        self.vehicle(f"input.event('parkingbrake', 0, FILTER_DIRECT) input.event('steering', {steering}, "
                     f"FILTER_DIRECT) input.event('throttle', {throttle}, FILTER_DIRECT) "
                     f"input.event('brake', {brake}, FILTER_DIRECT)")

    def stop_driver(self):
        self.vehicle(take.STOP_CODE)

    def step(self):
        """Moves the game 10 ms and returns the truth of that time. The last row is the instant that shoot() shows."""
        nodes, rows = self._advance()
        self._check(nodes, rows)
        self.t_ms += STEP_MS
        return self._truth(rows, 1)

    def _truth(self, rows, new):
        out = []
        for game_s, points, velocities, wheels in rows:
            self.rows += new
            t_ms = self.rows * TRUTH_MS
            if abs((game_s - self.first_s) * 1000 - t_ms) > 0.05:
                raise DriveError(f"the truth row for {t_ms} ms came at {(game_s - self.first_s) * 1000:.3f} ms")
            out.append(Truth(t_ms, points, velocities, wheels))
        if out[-1].t_ms != self.t_ms:
            raise DriveError(f"the last truth row is for {out[-1].t_ms} ms at {self.t_ms} ms")
        return out

    def look(self, camera_pose):
        """Puts the main view at a camera. The game's sensors copy the exposure of the main view."""
        p, r = camera_pose.position, camera_pose.rotation
        pose = ",".join(f"{v:.6f}" for v in (*p, *r[:, 2], *-r[:, 1]))
        self.backend._ge(f"{RIG}.mainView({{{pose}}}, {self.rig.cameras[0].fov_y_deg!r}) return 'ok'")

    def free_camera(self):
        self.backend._ge("commands.setFreeCamera() return 'ok'")

    def shoot(self, shots):
        """Takes pictures at one instant. Each shot is a sensor number, a position, and the directions ahead and up,
        in the level. Returns one dict for each shot, with the raw colour and the depth in m."""
        rows = [(number + 1, *position, *ahead, *up) for number, position, ahead, up in shots]
        ids = [int(float(v)) for v in self.backend._ge(f"return {RIG}.shoot({lua_list(rows)})").split(",")]
        wanted, deadline = "{" + ",".join(map(str, ids)) + "}", self.clock() + WAIT_S
        while self.backend._ge(f"return {RIG}.ready({wanted})") != "1":
            if self.clock() > deadline:
                raise DriveError(f"the game took no picture in {WAIT_S:g} s")
            self.sleep(0.001)
        out = []
        for (number, *_), request in zip(shots, ids, strict=True):
            sensor = self.sensors[number]
            raw = sensor.send_recv_ge("CollectAdHocPollRequestCamera", requestId=request)["data"]
            width, height = sensor.resolution
            picture = {"depth": np.frombuffer(sensor.ensure_bytes(raw["depth"]), "<f4").reshape(height, width) * FAR_M}
            if sensor.is_render_colours:
                picture["colour"] = np.frombuffer(sensor.ensure_bytes(raw["colour"]), np.uint8).reshape(height, width,
                                                                                                        4)
            out.append(picture)
        return out

    def hits(self):
        return json.loads(self.backend._ge(course_place.stats_code(False))).get("hits")


def optical_shot(number, pose):
    """A shot for a pose with the axes of a ROS optical frame: right, down and ahead."""
    return number, pose.position, pose.rotation[:, 2], -pose.rotation[:, 1]


def view_shot(number, lidar_pose, view):
    r = lidar_pose.rotation @ view.rotation
    return number, lidar_pose.position, r[:, 0], r[:, 2]


def map_from_level(placement, ground_z):
    c, s = math.cos(placement.yaw), math.sin(placement.yaw)
    return Pose(np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]]),
                np.array([placement.x, placement.y, ground_z])).inverse()
