"""Keep the tire numbers out of an FMU, so that it can be shared.

A normal FMU holds every number of its tire file. A shared FMU has
placeholders instead, and `FmuPlant` sets the numbers from the local `.tir`
file before the FMU initializes. So a shared FMU can never give away a tire,
also when a team's car names a private one (vehicle/private/README.md).
"""

import re
import xml.etree.ElementTree as ET
import zipfile

from bobsim.build.modelica_generator import TIR_KEY_ALIASES, TIRE_RECORDS
from bobsim.vehicle.vehicle_io import parse_tir, tire_template_name

NUMBER = re.compile(r'''^(\s*(\w+)\s*=\s*['"]?)([-+]?[\d.]+(?:[eE][-+]?\d+)?)(?=['"\s$!]|$)''', re.MULTILINE)
GEOMETRY = 'UNLOADED_RADIUS'  # The generator reads the wheel radius from vehicle.yml.
KEYS = {TIR_KEY_ALIASES.get(key, key) for _, keys in TIRE_RECORDS for key in keys if key != GEOMETRY}


def start_values(vehicle):
    """Return {FMU parameter: [tire file name, key in it]} for both axles."""
    return {
        f'pVehicle.chassis.{axle}Axle.tire.force.{record}.{key}':
            [f'{tire_template_name(vehicle, vehicle[axle])}.tir', TIR_KEY_ALIASES.get(key, key)]
        for axle in ('front', 'rear') for record, keys in TIRE_RECORDS for key in keys if key != GEOMETRY}


def with_placeholders(text):
    """Replace each number that the generator reads. No two are equal, so a mixed-up pair changes the drive."""
    places = {}

    def replace(match):
        start, key, _ = match.groups()
        return match[0] if key not in KEYS else f'{start}{.5+places.setdefault(key, len(places)+1)/1000:.4f}'
    return NUMBER.sub(replace, text)


def numbers(path):
    """Return the tire numbers in a `.tir` file as the generator reads them, so that a line in any form counts."""
    return {key: value for key, value in parse_tir(path).items() if key in KEYS and isinstance(value, float)}


def write_placeholders(source, target):
    """Write the `.tir` file with placeholders. Raise when a number of the real file is still there."""
    target.write_text(with_placeholders(source.read_text()))
    real, fake = numbers(source), numbers(target)
    kept = sorted(key for key in real if fake.get(key, real[key]) == real[key])
    if kept:
        raise ValueError(f'{source} still has its own {", ".join(kept)} after the placeholders')


def require_placeholders(artifact, expected):
    """Raise when a tire parameter of the FMU is not settable, or starts at another number than its placeholder."""
    with zipfile.ZipFile(artifact) as archive:
        root = ET.fromstring(archive.read('modelDescription.xml'))
    start = {v.get('name'): v.find('Real').get('start') for v in root.iter('ScalarVariable')
             if v.get('causality') == 'parameter' and v.find('Real') is not None}
    wrong = sorted(name for name, number in expected.items() if name not in start or float(start[name] or 0) != number)
    if wrong:
        raise ValueError(f'The FMU has no placeholder for {len(wrong)} tire numbers, such as {wrong[0]}')
