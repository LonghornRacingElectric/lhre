import argparse
import ctypes
from ctypes import c_char_p, c_double, c_int, c_size_t, c_uint, c_void_p, CFUNCTYPE
import json
import math
from pathlib import Path
import statistics
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile

from bobsim.vehicle.vehicle_io import load_yaml, parse_tir, tire_templates_root

from tools.invalidation import sha256_file
from tools.ready_fmu import text_sha256

VEHICLE = Path(__file__).resolve().parents[2]/'vehicle'
DT = .02
INPUTS = ('steeringAngleCommand', 'acceleratorPedalCommand', 'brakePedalCommand')
CORNERS = ('FL', 'FR', 'RL', 'RR')

LIMITS = {
    'position_m': 1e-4,
    'yaw_rad': 1e-4,
    'speed_mps': 1e-3,
    'yaw_rate_radps': 1e-3,
    'body_rate_radps': 1e-3,
    'attitude_rad': 1e-4,
    'steer_rad': 1e-4,
    'pose_m': 1e-4,
    'wheel_angle_rad': 1e-3,
    'imu_mps2': .02,
    'wheel_speed_radps': .05,
    'tire_load_n': .5,
    'spring_length_m': 1e-5,
}
# The spin is unstable, so a solver error grows in it.
SPIN_FACTOR = 10.

SIGNALS = {
    'yaw_rad': ('rearYaw',),
    'speed_mps': ('rearU', 'rearV'),
    'yaw_rate_radps': ('rearYawRate',),
    'body_rate_radps': ('imuAngularRateX', 'imuAngularRateY', 'imuAngularRateZ'),
    'attitude_rad': ('roll', 'pitch'),
    'steer_rad': ('leftSteerAngle', 'rightSteerAngle'),
    'pose_m': ('heave', 'rearReferenceX', 'rearReferenceY', 'rearReferenceZ'),
    'wheel_angle_rad': tuple(f'wheelSpinAngle{c}' for c in CORNERS),
    'imu_mps2': ('imuAccelerationX', 'imuAccelerationY', 'imuAccelerationZ'),
    'wheel_speed_radps': tuple(f'wheelSpeed{c}' for c in CORNERS),
    'tire_load_n': tuple(f'Fz_{c}' for c in CORNERS),
    'spring_length_m': tuple(f'springLength{c}' for c in CORNERS),
}
POSITION = ('rearX', 'rearY')
OUTPUTS = (*POSITION, *(name for names in SIGNALS.values() for name in names))

# The range in BobLib's PartialActuation. The right side has the opposite sign.
FITTED_RAD = (-.14, .18)
ARMS = {f'chassis.core.suspension[{i}].phi': side
        for i, side in enumerate((1, -1, 1, -1), start=1)}
MIN_FREE_TRAVEL = .1

SAME_CAR = ('vehicle_sha256', 'tires', 'record_sha256', 'bobsim_sha', 'boblib_sha')
# The ready-made FMU has other tires and so another record.
SAME_BUILD = ('vehicle_sha256', 'record_sha256', 'model_sha256', 'bobsim_sha', 'boblib_sha', 'machine')
PLANT_TOLERANCE = 1e-6


def ramp(t, start, end, before, after):
    share = min(1., max(0., (t-start)/(end-start)))
    return before + share*(after-before)


def slalom(t):
    steer = 0. if t < 3. else 1.2*math.sin(2*math.pi*(t-3.)/3.)
    return steer, ramp(t, 0., 1., 0., .12) if t < 6. else .03, 0.


def braking(t):
    cycle = t % 7.
    steer = .8 if t > 7. and cycle > 2. else 0.
    if cycle < 3.:
        return steer, ramp(cycle, 0., .5, 0., .25), 0.
    return steer, 0., .45 if cycle < 5.5 else 0.


def emergency(t):
    if t < 4.:
        return ramp(t, 2., 2.5, 0., 1.), ramp(t, 0., .5, 0., .25), 0.
    return 1., 0., 1.


def launch(t):
    return 0., 1. if .5 <= t < 1.7 else 0., 0. if t < 2.4 else .2


def spin(t):
    return ramp(t, 1.9, 2.2, 0., .5), 1. if .5 <= t < 3.2 else 0., 0. if t < 3.7 else .3


# Command, seconds, and the least peak speed, lateral acceleration and yaw rate.
MANEUVERS = {'slalom': (slalom, 15., (5., 6., .8)), 'braking': (braking, 14., (6., 6., .5)),
             'emergency': (emergency, 7., (6., 6., .5)), 'launch': (launch, 5., (6., 0., 0.)),
             'spin': (spin, 6., (6., 8., 3.))}


class Callbacks(ctypes.Structure):
    LOGGER = CFUNCTYPE(None, c_void_p, c_char_p, c_int, c_char_p, c_char_p)
    ALLOCATE = CFUNCTYPE(c_void_p, c_size_t, c_size_t)
    FREE = CFUNCTYPE(None, c_void_p)
    _fields_ = [('logger', LOGGER), ('allocate', ALLOCATE), ('free', FREE),
                ('step_finished', c_void_p), ('environment', c_void_p)]


class Fmu:
    """One FMI 2.0 co-simulation instance. The simulation image has no FMI package."""

    def __init__(self, path, folder, tolerance, start=None):
        with zipfile.ZipFile(path) as archive:
            archive.extractall(folder)
        root = ET.parse(Path(folder)/'modelDescription.xml').getroot()
        self.references = {v.get('name'): int(v.get('valueReference')) for v in root.iter('ScalarVariable')
                           if v.find('Real') is not None}
        name = root.find('CoSimulation').get('modelIdentifier')
        self.library = ctypes.CDLL(str(Path(folder)/'binaries'/'linux64'/f'{name}.so'))
        libc = ctypes.CDLL(None)
        self.callbacks = Callbacks(
            Callbacks.LOGGER(lambda _environment, _name, _status, _category, message: print(message.decode())),
            Callbacks.ALLOCATE(('calloc', libc)), Callbacks.FREE(('free', libc)), None, None)
        instantiate = self.library.fmi2Instantiate
        instantiate.restype = c_void_p
        self.component = c_void_p(instantiate(
            b'car', c_int(1), root.get('guid').encode(), (Path(folder)/'resources').as_uri().encode(),
            ctypes.byref(self.callbacks), c_int(0), c_int(0)))
        if not self.component:
            raise RuntimeError(f'{path} cannot start')
        self.call('SetupExperiment', c_int(1), c_double(tolerance), c_double(0.), c_int(0), c_double(0.))
        if start:
            self.set(list(start), start.values())
        self.call('EnterInitializationMode')
        self.call('ExitInitializationMode')

    def call(self, function, *arguments):
        status = self.library['fmi2'+function](self.component, *arguments)
        if status not in (0, 1):
            raise RuntimeError(f'fmi2{function} returned status {status}')

    def vector(self, names):
        return (c_uint*len(names))(*(self.references[name] for name in names)), c_size_t(len(names))

    def set(self, names, values):
        self.call('SetReal', *self.vector(names), (c_double*len(names))(*values))

    def get(self, names):
        values = (c_double*len(names))()
        self.call('GetReal', *self.vector(names), values)
        return list(values)

    def step(self, time, size):
        self.call('DoStep', c_double(time), c_double(size), c_int(1))

    def free(self):
        self.library.fmi2FreeInstance(self.component)


def tire_folder():
    return tire_templates_root(load_yaml(VEHICLE/'vehicle.yml'))


def tires_at_start(path):
    """Return the tire numbers that a ready-made FMU needs, as `FmuPlant` sets them."""
    sources = json.loads((path.parent/'provenance.json').read_text()).get('tires_at_start', {})
    tires = {name: parse_tir(tire_folder()/name) for name in {name for name, _ in sources.values()}}
    return {parameter: tires[name][key] for parameter, (name, key) in sources.items()}


def drive(path, command, seconds, tolerance):
    rows, walls, angles = [], [], []
    with tempfile.TemporaryDirectory() as folder:
        car = Fmu(path, folder, tolerance, tires_at_start(path))
        try:
            arms = [name for name in ARMS if name in car.references]
            for step in range(round(seconds/DT)):
                car.set(INPUTS, command(step*DT))
                begin = time.perf_counter()
                car.step(step*DT, DT)
                walls.append(time.perf_counter()-begin)
                rows.append(car.get(OUTPUTS))
                if arms:
                    angles.append(dict(zip(arms, car.get(arms), strict=True)))
        finally:
            car.free()
    return rows, walls, angles


def largest(values):
    values = list(values)
    return max(values) if all(map(math.isfinite, values)) else math.nan


def free_travel(angle):
    low, high = FITTED_RAD
    return min((angle-low)/-low, (high-angle)/high)


def least_free_travel(angles):
    if not angles or any(set(row) != set(ARMS) for row in angles):
        raise ValueError('The Lite FMU does not report its four lower arm angles')
    return -largest(-free_travel(ARMS[name]*angle) for row in angles for name, angle in row.items())


def differences(reference, candidate):
    if len(reference) != len(candidate) or not reference:
        raise ValueError('The runs must have the same, nonzero number of steps')
    column = {name: i for i, name in enumerate(OUTPUTS)}
    x, y = (column[name] for name in POSITION)
    pairs = list(zip(reference, candidate, strict=True))
    worst = {'position_m': largest(math.hypot(a[x]-b[x], a[y]-b[y]) for a, b in pairs)}
    for signal, names in SIGNALS.items():
        worst[signal] = largest(abs(a[column[name]]-b[column[name]]) for a, b in pairs for name in names)
    return worst


def peaks(rows):
    column = {name: [abs(row[i]) for row in rows] for i, name in enumerate(OUTPUTS)}
    return {'speed_mps': largest(column['rearU']), 'lateral_mps2': largest(column['imuAccelerationY']),
            'yaw_rate_radps': largest(column['rearYawRate'])}


def failures(worst, factor=1.):
    return [name for name, limit in LIMITS.items() if not worst[name] <= factor*limit]


def too_gentle(peak, least):
    return [f'{name} too low' for (name, value), limit in zip(peak.items(), least, strict=True) if not value >= limit]


def timing(walls):
    ordered = sorted(1e3*wall for wall in walls)
    return {'median_ms': statistics.median(ordered), 'mean_ms': statistics.fmean(ordered),
            'p99_ms': ordered[min(len(ordered)-1, math.ceil(.99*len(ordered))-1)],
            'max_ms': ordered[-1], 'share_over_20_ms': sum(w > 20. for w in ordered)/len(ordered)}


def check_identity(reference, candidate):
    """Return both provenances. Raise when the FMUs are not the two models of one car."""
    loaded = {}
    for path, model in ((reference, 'assembled'), (candidate, 'lite')):
        provenance = json.loads((path.parent/'provenance.json').read_text())
        if provenance.get('vehicle_model') != model:
            raise ValueError(f'{path} is not the {model} FMU')
        if provenance['fmu_sha256'] != sha256_file(path):
            raise ValueError(f'{path} does not match its provenance.json')
        loaded[model] = provenance
    assembled, lite = loaded['assembled'], loaded['lite']
    if lite.get('tires_at_start'):  # `drive` sets the tires of a ready-made FMU from these files.
        names = {name for name, _ in lite['tires_at_start'].values()}
        lite = {**lite, 'tires': assembled['tires'] | {name: sha256_file(tire_folder()/name) for name in names}}
        # CI hashes the car file with LF line ends. A local build hashes the bytes on this disk.
        if lite['vehicle_sha256'] == text_sha256(VEHICLE/'vehicle.yml'):
            lite['vehicle_sha256'] = sha256_file(VEHICLE/'vehicle.yml')
    different = [key for key in SAME_CAR if assembled[key] != lite[key]]
    if different:
        raise ValueError(f'The FMUs have a different {", ".join(different)}; build both again')
    return loaded


def ready_differs(built, ready, maneuvers):
    """Return the maneuvers in which a ready-made Lite FMU is not bit for bit the one built with our tires."""
    own, shared = (json.loads((path.parent/'provenance.json').read_text()) for path in (built, ready))
    if own.get('tires_at_start') or not shared.get('tires_at_start') or own['vehicle_model'] != 'lite':
        raise ValueError(f'{built} must be a Lite FMU with our tires, and {ready} one without')
    different = [key for key in SAME_BUILD if own.get(key) != shared.get(key)]
    if different:
        raise ValueError(f'The FMUs have a different {", ".join(different)}; build both again')
    failed = []
    for name in maneuvers:
        command, seconds, least = MANEUVERS[name]
        rows, _, _ = drive(built, command, seconds, PLANT_TOLERANCE)
        same = rows == drive(ready, command, seconds, PLANT_TOLERANCE)[0]
        if not same or too_gentle(peaks(rows), least):
            failed.append(name)
        print(f'{name}: {"equal" if same else "FAIL, different"}', flush=True)
    return failed


def compare(name, reference, candidate, tolerance):
    command, seconds, least = MANEUVERS[name]
    rows, walls, _ = drive(reference, command, seconds, tolerance)
    lite_rows, lite_walls, angles = drive(candidate, command, seconds, tolerance)
    worst, peak, free = differences(rows, lite_rows), peaks(lite_rows), least_free_travel(angles)
    failed = failures(worst, SPIN_FACTOR if name == 'spin' else 1.) + too_gentle(peak, least)
    if not free >= MIN_FREE_TRAVEL:
        failed.append('free_travel')
    return {'failed': failed, 'peaks': peak, 'largest_difference': worst, 'free_travel': free,
            'reference': timing(walls), 'candidate': timing(lite_walls)}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Drive both FMUs with the same commands and compare the cars.')
    parser.add_argument('--reference', type=Path, default=Path('out/fmu-legacy/OrionFMI.fmu'))
    parser.add_argument('--candidate', type=Path, default=Path('out/fmu/OrionFMI.fmu'))
    parser.add_argument('--maneuver', nargs='+', choices=MANEUVERS, default=list(MANEUVERS))
    parser.add_argument('--tolerance', type=float, default=1e-8)
    parser.add_argument('--report', type=Path)
    parser.add_argument('--ready', type=Path, help='Check that this ready-made FMU drives exactly like --candidate')
    args = parser.parse_args(argv)
    if args.ready:
        return int(bool(ready_differs(args.candidate, args.ready, args.maneuver)))
    report = {'tolerance': args.tolerance, 'provenance': check_identity(args.reference, args.candidate),
              'maneuvers': {}}
    for name in args.maneuver:
        result = compare(name, args.reference, args.candidate, args.tolerance)
        report['maneuvers'][name] = result
        print(f'{name}: {"FAIL " + ", ".join(result["failed"]) if result["failed"] else "ok"}', flush=True)
        for part in ('peaks', 'largest_difference', 'reference', 'candidate'):
            print(f'  {part:<18}', '  '.join(f'{k} {v:.3g}' for k, v in result[part].items()), flush=True)
        print(f'  free travel        {result["free_travel"]:.0%}', flush=True)
    if args.report:
        args.report.write_text(json.dumps(report, indent=2)+'\n')
    return int(any(result['failed'] for result in report['maneuvers'].values()))


if __name__ == '__main__':
    sys.exit(main())
