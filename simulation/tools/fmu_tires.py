"""Keep the tire numbers out of an FMU, so that it can be shared.

The license of our tire data is unknown, so vehicle/README.md says not to
upload the `.tir` files. A normal FMU holds every number in them. A ready-made
FMU has placeholders instead, and `FmuPlant` sets the numbers from the local
`.tir` files before the FMU initializes.
"""

import re
import struct
import xml.etree.ElementTree as ET
import zipfile

from app.modelica_generator import TIR_KEY_ALIASES, TIRE_RECORDS
from common.vehicle_io import tire_template_name

NUMBER = re.compile(r'^(\s*(\w+)\s*=\s*)([-+]?[\d.]+(?:[eE][-+]?\d+)?)(?=\s|$)', re.MULTILINE)
GEOMETRY = 'UNLOADED_RADIUS'  # The generator reads the wheel radius from vehicle.yml.
KEYS = {TIR_KEY_ALIASES.get(key, key) for _, keys in TIRE_RECORDS for key in keys if key != GEOMETRY}
# A number with fewer digits, such as 1.5, is in other places by chance.
LEAST_DIGITS = 4


def start_values(vehicle):
    """Return {FMU parameter: [tire file next to vehicle.yml, key in it]} for both axles."""
    return {
        f'pVehicle.chassis.{axle}Axle.tire.force.{record}.{key}':
            [f'tires/{tire_template_name(vehicle, vehicle[axle])}.tir', TIR_KEY_ALIASES.get(key, key)]
        for axle in ('front', 'rear') for record, keys in TIRE_RECORDS for key in keys if key != GEOMETRY}


def with_placeholders(text):
    """Replace each number that the generator reads. No two are equal, so a mixed-up pair changes the drive."""
    places = {}

    def replace(match):
        start, key, _ = match.groups()
        return match[0] if key not in KEYS else f'{start}{.5+places.setdefault(key, len(places)+1)/1000:.4f}'
    return NUMBER.sub(replace, text)


def distinctive(text):
    """Return the numbers in the text that have enough digits to recognize."""
    found = set()
    for match in re.finditer(r'(?<![\w.])\d+\.?\d*(?:[eE][-+]?\d+)?', text):
        digits = re.split('[eE]', match[0])[0].replace('.', '').strip('0')
        if len(digits) >= LEAST_DIGITS:
            found.add(float(match[0]))
    return found


def leaked(artifact, tires, public):
    """Return the tire numbers that the FMU holds, in text or in the compiled library.

    `public` is the text of vehicle.yml. A number that is also there is not a leak.
    """
    secret = {abs(float(number)) for text in tires for _, key, number in NUMBER.findall(text) if key in KEYS}
    secret &= set().union(*(distinctive(text) for text in tires))
    secret -= distinctive(public)
    if not secret:
        raise ValueError('The tire files have no number to look for, so the check proves nothing')
    found = set()
    with zipfile.ZipFile(artifact) as archive:
        for name in archive.namelist():
            data = archive.read(name)
            found |= secret & distinctive(data.decode('latin-1'))
            found |= {number for number in secret - found
                      if any(struct.pack('<d', signed) in data for signed in (number, -number))}
    return sorted(found)


def require_parameters(artifact, names):
    """Raise when the FMU has no settable real parameter for one of the names."""
    with zipfile.ZipFile(artifact) as archive:
        root = ET.fromstring(archive.read('modelDescription.xml'))
    settable = {v.get('name') for v in root.iter('ScalarVariable')
                if v.get('causality') == 'parameter' and v.find('Real') is not None}
    missing = sorted(set(names)-settable)
    if missing:
        raise ValueError(f'The FMU cannot take {len(missing)} tire numbers at the start, such as {missing[0]}')
