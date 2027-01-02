"""Name, pack and download the ready-made Lite FMU of this checkout's car.

    python3 tools/ready_fmu.py download    put the matching FMU in out/fmu-lite/
    python3 tools/ready_fmu.py name        print the file name for this checkout
    python3 tools/ready_fmu.py pack        write out/<name> from out/fmu-lite-ready/

It runs on the host, so it uses only the Python standard library. The file
name holds a hash of every input of the build. So a file for another car,
another BobSim or another wrapper has another name, and is never found.
"""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile

SIMULATION = Path(__file__).resolve().parents[1]
RELEASE = 'https://github.com/LonghornRacingElectric/lhre/releases/download/lite-fmu/'
FILES = ('OrionFMI.fmu', 'provenance.json')
BUILDERS = ('tools/build_fmu.py', 'tools/fmu_model.py', 'tools/fmu_tires.py')
MACHINES = {'amd64': 'x86_64', 'x86_64': 'x86_64', 'arm64': 'aarch64', 'aarch64': 'aarch64'}
# The owner of a mounted checkout can differ from the user in the container.
SAFE_DIRECTORY = {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'safe.directory', 'GIT_CONFIG_VALUE_0': '*'}
LARGEST_BYTES = 200_000_000
TIMEOUT_S = 60


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def text_sha256(path):
    """Hash a text file as CI has it. Git for Windows can check it out with other line ends."""
    return sha256(path.read_bytes().replace(b'\r\n', b'\n'))


def machine():
    """Return the CPU of the containers on this host, by its Linux name."""
    name = platform.machine().lower()
    if name not in MACHINES:
        raise ValueError(f'There is no ready-made FMU for a {name} CPU')
    return MACHINES[name]


def inputs_sha256(simulation):
    """Hash the build tools. vehicle.yml names the tire, and the BobSim commit has its file."""
    return sha256(json.dumps([text_sha256(simulation/path) for path in BUILDERS]).encode())


def identity(simulation, cpu):
    """Return the inputs of the build that provenance.json also names."""
    pin = re.search(r'^FMU_BOBLIB_SHA := (\w+)$', (simulation/'Makefile').read_text(), re.MULTILINE)
    bobsim = subprocess.run(['git', '-C', str(simulation/'bobsim'), 'rev-parse', '--show-prefix', 'HEAD'],
                            capture_output=True, text=True, check=False, env={**os.environ, **SAFE_DIRECTORY})
    prefix, _, sha = bobsim.stdout.partition('\n')
    if bobsim.returncode:
        raise ValueError(f'git cannot read simulation/bobsim: {bobsim.stderr.strip()}')
    if prefix:
        raise ValueError('simulation/bobsim is empty. Run git submodule update --init --recursive simulation/bobsim')
    return {'schema': 'lhre.fmu.v1', 'vehicle_model': 'lite', 'machine': cpu,
            'vehicle_sha256': text_sha256(simulation.parent/'vehicle/vehicle.yml'),
            'bobsim_sha': sha.strip(), 'boblib_sha': pin[1],
            'inputs_sha256': inputs_sha256(simulation)}


def file_name(expected):
    return f'lite-{expected["machine"]}-{sha256(json.dumps(expected, sort_keys=True).encode())[:16]}.zip'


def check(files, expected):
    """Raise when the files are not the ready-made FMU of these inputs."""
    manifest = json.loads(files['provenance.json'])
    different = [key for key, value in expected.items() if manifest.get(key) != value]
    if different:
        raise ValueError(f'The FMU has a different {", ".join(different)}')
    if not manifest.get('tires_at_start') or manifest.get('tires'):
        raise ValueError('The FMU was not built with --ready')
    if sha256(files['OrionFMI.fmu']) != manifest.get('fmu_sha256'):
        raise ValueError('The FMU does not match its provenance.json')


def pack(simulation, expected):
    source = simulation/'out/fmu-lite-ready'
    files = {name: (source/name).read_bytes() for name in FILES}
    check(files, expected)
    target = simulation/'out'/file_name(expected)
    with zipfile.ZipFile(target, 'w') as archive:  # The FMU is a zip file already.
        for name, data in files.items():
            archive.writestr(name, data)
    return target


def download(simulation, expected, release=RELEASE):
    """Put the ready-made FMU in out/fmu-lite/, in place of an FMU that is there."""
    url = release + file_name(expected)
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_S) as response:
            data = response.read(LARGEST_BYTES+1)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        raise ValueError('There is no ready-made FMU for this car, BobSim and CPU. CI builds one after a '
                         'change is on main. For your own change, run make fmu-lite') from error
    if len(data) > LARGEST_BYTES:
        raise ValueError('The download is too large to be the FMU')
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        files = {name: archive.read(name) for name in FILES}
    check(files, expected)
    target = simulation/'out/fmu-lite'
    try:
        target.mkdir(parents=True, exist_ok=True)
        # FmuPlant refuses an FMU and a provenance.json that do not match, so a
        # stop between the two files cannot start a wrong car.
        for name, content in files.items():
            partial = target/f'{name}.{os.getpid()}.partial'
            partial.write_bytes(content)
            partial.replace(target/name)
    except PermissionError as error:  # On Linux, make fmu-lite writes as root in its container.
        raise ValueError(f'You cannot write in {target}. A build in the container can make root its owner. '
                         f'Run sudo chown -R "$(id -u)" {simulation/"out"}') from error
    return target/'OrionFMI.fmu'


def main(argv=None):
    parser = argparse.ArgumentParser(description='The ready-made Lite FMU of this checkout.')
    parser.add_argument('command', choices=('download', 'name', 'pack'))
    args = parser.parse_args(argv)
    try:
        expected = identity(SIMULATION, machine())
        if args.command == 'name':
            print(file_name(expected))
        else:
            print({'download': download, 'pack': pack}[args.command](SIMULATION, expected))
    except (ValueError, OSError, zipfile.BadZipFile) as error:
        print(f'ready_fmu: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
