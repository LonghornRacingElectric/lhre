"""
One lap in a closed loop: the real cores, a simple car and simple sensors.

There is no ROS and no Gazebo, so one lap takes a few seconds. Time is a
counter of 10 ms steps, and every random number comes from the seed of the
case. So the same case always gives the same result, to the last bit.
"""

from collections import deque
import math

from lhr_metrics.course import vehicle_boxes
from lhr_stress.cores import PLANNER_HZ, Stack
from lhr_stress.courses import Lane, make_course
from lhr_stress.faults import NOMINAL
from lhr_stress.sensors import Sensors
from lhr_trackgen.cone_geometry import CONE_SPECS
from lhr_vehicle import load_vehicle
import numpy as np

DT = 0.01
STEP_NS = 10_000_000
COMMAND_DELAY_S = 0.05     # from the speed command to the start of the change
STEER_LAG_S = 0.03         # the position controller of the steering
DRIVE_ACCEL = 4.0          # m/s^2, more than max_accel, so the command limits it
WHEEL_NOISE = 0.05         # rad/s, as in the gate

STOP_SPEED = 0.05
STOP_S = 10.0              # standing this long in DRIVING is a stop for good
START_S = 30.0             # the start needs 7 s: 2 s of heartbeat and 5 s in READY
OUTSIDE_S = 0.2            # four wheels outside for this long is off the course
STREAMS = ('detect', 'position', 'miss', 'drop', 'ghost', 'color', 'imu', 'wheel', 'beam',
           'phase', 'fixed')


class Car:
    """A kinematic bicycle with the delays, the lags and the limits of the actuators."""

    def __init__(self, vehicle, sizes):
        self._wheelbase = vehicle.wheelbase_m
        self._max_steer = vehicle.max_steer_rad
        self._rate = vehicle.max_steer_rate_rad_s
        self._brakes = vehicle.brakes
        self._lag = NOMINAL['speed_lag_s'] + sizes.get('speed_lag', 0.0)
        self._offset = sizes.get('steer_offset', 0.0)
        steer_delay = NOMINAL['steer_delay_s'] + sizes.get('steer_delay', 0.0)
        self._speed_commands = deque([0.0] * (round(COMMAND_DELAY_S / DT) + 1))
        self._steer_commands = deque([0.0] * (round(steer_delay / DT) + 1))
        self.x = self.y = self.yaw = 0.0
        self.speed = self.steer = self.yaw_rate = self.accel = 0.0
        self.command = (0.0, 0.0)
        self._emergency_s = 0.0

    def step(self, emergency):
        """Drive for one step of DT."""
        self._speed_commands.append(self.command[0])
        self._steer_commands.append(self.command[1])
        speed_command = self._speed_commands.popleft()
        steer_command = self._steer_commands.popleft()
        limit = self._rate * DT
        steer_command = max(-self._max_steer, min(self._max_steer, steer_command))
        change = (steer_command - self.steer) * DT / STEER_LAG_S
        self.steer += max(-limit, min(limit, change))
        if emergency:
            # The spring brake starts late and does not release again.
            self._emergency_s += DT
            late = self._emergency_s > self._brakes.ebs_reaction_s
            accel = -self._brakes.ebs_decel_mps2 if late else 0.0
        else:
            accel = max(-self._brakes.service_max_decel_mps2, min(
                DRIVE_ACCEL, (speed_command - self.speed) / self._lag))
        before = self.speed
        self.speed = max(0.0, self.speed + accel * DT)
        self.accel = (self.speed - before) / DT
        # The wheels cannot turn past the lock, whatever the encoder says.
        angle = max(-self._max_steer, min(self._max_steer, self.steer + self._offset))
        self.yaw_rate = self.speed / self._wheelbase * math.tan(angle)
        middle = self.yaw + 0.5 * self.yaw_rate * DT
        self.x += self.speed * math.cos(middle) * DT
        self.y += self.speed * math.sin(middle) * DT
        self.yaw += self.yaw_rate * DT


class Judge:
    """What a marshal sees: progress, cones that the car touches, wheels in the lane."""

    def __init__(self, course, cones, vehicle):
        self._course = course
        self.lane = Lane(course)
        self._cones = cones
        # The spare cones are small cones.
        kinds = course.kinds + ['blue'] * (len(cones) - len(course.kinds))
        self._half = np.array([CONE_SPECS[kind].base_width_m / 2.0 for kind in kinds])
        self._boxes = vehicle_boxes(vehicle)
        half, base = vehicle.half_track_m, vehicle.wheelbase_m
        self._wheels = np.array([(0.0, half), (0.0, -half), (base, half), (base, -half)])
        self._index = 0
        self._laps = 0
        self.progress = 0.0
        self.farthest = 0.0
        self.cross_track = 0.0
        self.worst = 0.0
        self.hits = {}

    def watch(self, car, now):
        """Score one pose. Return the count of wheels outside the lane."""
        course = self._course
        count = len(course.center)
        offsets = np.arange(-6, 11)
        window = (self._index + offsets) % count
        gap = course.center[window] - (car.x, car.y)
        best = int(np.hypot(gap[:, 0], gap[:, 1]).argmin())
        index = self._index + int(offsets[best])
        if course.closed:
            self._laps += (index >= count) - (index < 0)
            index %= count
        else:
            index = max(0, min(count - 1, index))
        self._index = index
        yaw = course.yaw[index]
        dx, dy = car.x - course.center[index, 0], car.y - course.center[index, 1]
        self.cross_track = float(-dx * math.sin(yaw) + dy * math.cos(yaw))
        self.progress = self._laps * course.length_m + float(course.arc[index])
        self.farthest = max(self.farthest, self.progress)
        self.worst = max(self.worst, abs(self.cross_track))
        c, s = math.cos(car.yaw), math.sin(car.yaw)
        delta = self._cones - (car.x, car.y)
        near = np.flatnonzero(np.abs(delta).max(axis=1) < 4.0)
        ahead = delta[near, 0] * c + delta[near, 1] * s
        beside = np.abs(-delta[near, 0] * s + delta[near, 1] * c)
        for rear, front, half in self._boxes:
            over = np.maximum(np.maximum(rear - ahead, ahead - front), 0.0)
            aside = np.maximum(beside - half, 0.0)
            for i in near[np.hypot(over, aside) <= self._half[near]]:
                self.hits.setdefault(int(i), (now, self.progress))
        wheels = self._wheels @ np.array([[c, s], [-s, c]]) + (car.x, car.y)
        return int((~self.lane.contains(wheels)).sum())


def to_true(points, truth, estimate):
    """Move points from the car's map to the true frame, as they are beside the car."""
    points = np.asarray(points, dtype=float).reshape(-1, 2) - estimate[:2]
    turn = truth[2] - estimate[2]
    c, s = math.cos(turn), math.sin(turn)
    return points @ np.array([[c, s], [-s, c]]) + truth[:2]


class _Estimator:
    """The EKF with only the IMU and the wheels, as on the car today, and its faults."""

    def __init__(self, case, vehicle, stack, streams):
        sizes = {name: fault.get('size', 0.0) for name, fault in case['faults'].items()}
        self._ekf, self._streams = stack.ekf, streams
        self._bias = sizes.get('gyro_bias', 0.0)
        self._scale = (1.0 + sizes.get('wheel_scale', 0.0)) / vehicle.wheel_radius_m
        root = math.sqrt(vehicle.imu.noise_bandwidth_hz)
        self._gyro_sigma = vehicle.imu.gyro_noise_density_rad_s_sqrt_hz * root
        self._accel_sigma = vehicle.imu.accel_noise_density_m_s2_sqrt_hz * root
        self._jump = case['faults'].get('pose_jump')
        self._moved = (0.0, 0.0, 0.0)

    def imu(self, car):
        """Give one IMU message to the filter. Return its yaw rate."""
        noise = self._streams['imu'].standard_normal(2)
        yaw_rate = car.yaw_rate + self._bias + self._gyro_sigma * noise[0]
        self._ekf.imu(car.accel + self._accel_sigma * noise[1], yaw_rate)
        return yaw_rate

    def tick(self, car, now_ns, part):
        """Give the wheel speeds to the filter. Return its state and the pose with a jump."""
        noise = self._streams['wheel'].standard_normal(2) * WHEEL_NOISE
        self._ekf.wheels(car.speed * self._scale + noise[0], car.speed * self._scale + noise[1])
        state = self._ekf.tick(now_ns)
        if self._jump and part > self._jump['at']:
            self._moved = (self._jump['x_m'], self._jump['y_m'], self._jump['yaw_rad'])
        return state, (state.x + self._moved[0], state.y + self._moved[1],
                       state.yaw + self._moved[2])


def run_case(case, trace=False, vehicle=None):
    """
    Drive one case and return what happened as plain JSON values.

    With ``trace``, the result also has the driven line, the paths and the map.
    """
    vehicle = vehicle or load_vehicle()
    course = make_course(case['course'])
    streams = {name: np.random.default_rng([case['seed'], 2, k])
               for k, name in enumerate(STREAMS)}
    faults = case['faults']
    sizes = {name: fault.get('size', 0.0) for name, fault in faults.items()}
    sensors = Sensors(case, course, vehicle, streams)
    stack = Stack(vehicle, course.width_m + sizes.get('width_setting', 0.0), case['camera'],
                  course.mission)
    monitor = stack.safety.monitor
    car = Car(vehicle, sizes)
    judge = Judge(course, sensors.cones, vehicle)
    estimator = _Estimator(case, vehicle, stack, streams)

    # The nodes do not start together, so each timer has its own phase.
    phase = [int(value) for value in streams['phase'].integers(0, 100, 5)]
    planner_steps = round(1.0 / PLANNER_HZ / DT)
    map_steps = round((NOMINAL['map_delay_s'] + sizes.get('map_delay', 0.0)) / DT)
    gaps = [(at * course.length_m, gap) for at, gap in faults.get('map_gaps', {}).get('gaps', [])]
    gap_until = -1.0
    sensor_to_base, base_to_map = np.eye(4), np.eye(4)
    sensor_to_base[:3, 3] = vehicle.lidar_position_m
    maps = deque()
    # The oldest pose here is the pose for a scan. The odometry has 50 Hz.
    poses = deque([(0.0, 0.0, 0.0)], maxlen=1 + round(sizes.get('pose_age', 0.0) / (2 * DT)))
    estimate = truth = (0.0, 0.0, 0.0)
    mission_state, tripped, fault_name = 'OFF', False, ''
    path = []
    # When the path last left the lane or was empty: they tell the planner from the car.
    bad_path_at = empty_path_at = -math.inf
    outside_since = drive_start = None
    standing, over_line = 0.0, 0
    outcome, why = None, ''
    lines = {'truth': [], 'estimate': [], 'paths': [], 'speed': []}
    room = course.finish_m + course.room_m
    step = 0
    while outcome is None:
        step += 1
        now, now_ns = step * DT, step * STEP_NS
        car.step(tripped)
        truth = (car.x, car.y, car.yaw)
        monitor.on_imu(now, estimator.imu(car))
        if step % 2 == 0:
            state, estimate = estimator.tick(car, now_ns, judge.progress / course.length_m)
            poses.append(estimate)
            monitor.on_wheels(now)
            monitor.on_steering(now, car.steer)
            stack.odom(now_ns, estimate, state.v, state.yaw_rate, state.variance)

        # Perception at 10 Hz. The map arrives later at the planner and the safety node.
        if step % 10 == phase[0] % 10:
            dropped = streams['drop'].random() < sizes.get('map_drop', 0.0)
            while gaps and mission_state == 'DRIVING' and judge.progress >= gaps[0][0]:
                gap_until = max(gap_until, now + gaps.pop(0)[1])
            # The LiDAR itself always runs. A stop of 0.3 s of its scans is an emergency by
            # design, and such cases would hide what the planner does with an old map.
            monitor.on_lidar(now)
            if not dropped and now >= gap_until:
                detector = stack.detector
                x, y, yaw = poses[0]
                c, s = math.cos(yaw), math.sin(yaw)
                base_to_map[:2, :2] = [[c, -s], [s, c]]
                base_to_map[:2, 3] = x, y
                detector.process(sensors.scan(truth, poses[0], detector.cone_map), now_ns,
                                 sensor_to_base, base_to_map)
                seen = sensors.colors(truth, estimate, detector.cone_ids, detector.cone_map)
                maps.append((step + map_steps, now, stack.color_map(now_ns, seen)))
        while maps and maps[0][0] <= step:
            _, stamp, cones = maps.popleft()
            stack.planner.cones(cones)
            monitor.on_cone_map(now, stamp if cones else None)

        # The planner at 5 Hz.
        if step % planner_steps == phase[1] % planner_steps:
            path = stack.plan(now_ns)
            real = to_true(path, truth, estimate)
            if not len(real):
                empty_path_at = now
            near = real[np.hypot(real[:, 0] - car.x, real[:, 1] - car.y) < 8.0]
            if len(near) and not judge.lane.contains(near).all():
                bad_path_at = now
            if trace:
                lines['paths'].append((round(now, 2), real.round(3).tolist()))

        # The safety node at 20 Hz and the mission manager at 10 Hz.
        if step % 5 == phase[2] % 5:
            decision = stack.safety.tick(now).decision
            if decision.emergency:
                stack.mission.on_emergency(True)
                if not tripped:
                    tripped, fault_name = True, str(getattr(
                        decision.shown, 'name', decision.shown))
            if decision.heartbeat is not None:
                stack.mission.on_heartbeat(now_ns)
        if step % 10 == phase[3] % 10:
            tick = stack.mission.tick(now_ns)
            mission_state = tick.state
            stack.pursuit.mission_status(mission_state, now_ns)
            stack.pursuit.mission_complete(tick.complete)
            stack.safety.on_mission_status(now, mission_state)
            if mission_state == 'DRIVING' and drive_start is None:
                drive_start = now
            if mission_state == 'EMERGENCY' and not tripped:
                tripped, fault_name = True, 'mission manager'

        # The controller at 20 Hz.
        if step % 5 == phase[4] % 5:
            command = stack.pursuit.tick(now_ns)
            if command is not None:
                car.command = (command.speed, command.steering_angle)
                monitor.on_command(now, command.steering_angle)

        # The score at 20 Hz.
        if step % 5:
            continue
        outside = judge.watch(car, now)
        over_line = max(over_line, outside)
        if trace:
            lines['truth'].append([round(value, 4) for value in truth])
            lines['estimate'].append([round(value, 4) for value in estimate])
            lines['speed'].append([round(now, 2), round(car.speed, 3), round(car.command[0], 3),
                                   round(judge.cross_track, 3), round(car.command[1], 3)])
        standing = 0.0 if car.speed > STOP_SPEED else standing + 5 * DT
        outside_since = (outside_since or now) if outside == 4 else None
        if outside_since and now - outside_since >= OUTSIDE_S:
            outcome = 'left_course'
        elif mission_state == 'FINISHED':
            early = judge.progress < course.finish_m
            outcome = 'early_finish' if early else 'late_stop' if judge.progress > room else 'ok'
        elif tripped and standing:
            outcome, why = 'safe_stop', fault_name
        elif judge.progress > room + 20.0:
            outcome = 'no_finish'
        elif judge.progress < judge.farthest - 10.0:
            outcome = 'wrong_way'
        elif drive_start is None and now > START_S:
            outcome, why = 'no_start', mission_state
        # The car also stands before DRIVING. That time does not count.
        elif drive_start is not None and min(standing, now - drive_start) >= STOP_S:
            outcome = 'stopped'
        elif now > START_S + course.length_m:
            outcome, why = 'stopped', 'time limit'

    if outcome == 'ok' and judge.hits:
        outcome = 'cone_hit'
    # A car that drives wide hits a cone first. That is when the failure began.
    first_hit = min((hit[0] for hit in judge.hits.values()), default=now)
    if not why and outcome == 'stopped':
        why = 'no path' if not path else 'short path' if len(path) < 8 else 'path but no motion'
    elif not why and outcome in ('left_course', 'cone_hit', 'wrong_way'):
        why = ('path outside' if first_hit - 3.0 < bad_path_at else
               'no path' if first_hit - 3.0 < empty_path_at else 'path good')
    result = {
        'seed': case['seed'], 'course': course.name, 'length_m': round(course.length_m, 1),
        'spacing_m': case['course']['spacing_m'],
        'camera': case['camera'], 'faults': faults, 'outcome': outcome, 'why': why,
        'time_s': round(now, 2),
        'lap_s': None if drive_start is None else round(now - drive_start, 2),
        'progress_m': round(judge.progress, 1), 'hits': len(judge.hits),
        'worst_m': round(judge.worst, 3), 'wheels_out': over_line,
        'pose_error_m': round(math.hypot(estimate[0] - truth[0], estimate[1] - truth[1]), 2),
        'state': mission_state, 'safety': fault_name,
        # Every bit of the last pose, to see that two runs are the same.
        'last_pose': [float(value).hex() for value in truth],
    }
    if trace:
        final = stack.color_map(now_ns, {})
        result['trace'] = {
            **lines, 'closed': course.closed,
            'left': course.left.tolist(), 'right': course.right.tolist(),
            'cones': course.cones.tolist(), 'kinds': course.kinds,
            'spare': sensors.spare.tolist(), 'missing': sensors.missing, 'wrong': sensors.wrong,
            'hits': sorted(judge.hits),
            'map': [[side, *point] for (side, *_), point in zip(final, to_true(
                [cone[2:] for cone in final], truth, estimate).tolist())]}
    return result
