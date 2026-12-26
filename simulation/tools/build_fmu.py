import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import platform
import shutil
import sys
import tempfile

import yaml

from app.modelica_generator import plan_modelica_stack
from common.vehicle_io import load_yaml
from tools import fmu_tires
from tools.fmu_model import model_text, VEHICLES
from tools.invalidation import git, sha256_file


BOBLIB_SHA = '2feedc9f8ed83c06be7afc75b3b90d94001d8406'


def git_sha(path):
    return git(path, 'rev-parse', 'HEAD').strip()


def require_matching_models(source, bobsim_root):
    def tree(root):
        return git(root, 'rev-parse', 'HEAD:BobLib').strip()
    if tree(source) != tree(bobsim_root/'engines/boblib'):
        raise ValueError('FMU source and pinned BobLib model trees differ; review the dependency update')
    if git(bobsim_root, 'status', '--porcelain', '--ignore-submodules=none'):
        raise ValueError('BobSim has local changes; restore it before building the FMU')


FOLDERS = {'assembled': 'fmu', 'lite': 'fmu-lite'}
WRAPPER = Path(__file__).with_name('fmu_model.py')


def stage_records(plan, stage, original):
    for path, content in plan.contents:
        target = stage/path.relative_to(original)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    for path, name in plan.result.package_orders:
        target = stage/path.relative_to(original)
        entries = target.read_text().splitlines() if target.exists() else []
        if name not in entries:
            target.write_text('\n'.join([*entries, name])+'\n')


def tire_files(vehicle_path):
    return {str(path.relative_to(vehicle_path.parent)): path
            for path in sorted((vehicle_path.parent/'tires').glob('*.tir'))}


def provenance(artifact, text, plan, vehicle_path, bobsim_root, fmu_vehicle, tires_at_start=None):
    """Return what `FmuPlant` checks before it loads the FMU, and what the reports name."""
    tires = {} if tires_at_start else {name: sha256_file(path) for name, path in tire_files(vehicle_path).items()}
    return {
        'schema': 'lhre.fmu.v1', 'fmu_sha256': sha256_file(artifact), 'vehicle_model': fmu_vehicle,
        'boblib_sha': BOBLIB_SHA, 'bobsim_sha': git_sha(bobsim_root),
        'vehicle_sha256': sha256_file(vehicle_path),
        'model_sha256': hashlib.sha256(text.encode()).hexdigest(),
        'wrapper_sha256': sha256_file(WRAPPER),
        'record_sha256': hashlib.sha256(plan.contents[0][1].encode()).hexdigest(),
        'machine': platform.machine(),
        'tires': tires,
        **({'tires_at_start': tires_at_start} if tires_at_start else {}),
    }


def write_placeholder_car(vehicle_path, folder):
    """Write the car with placeholder tires and return its vehicle.yml."""
    for name, path in tire_files(vehicle_path).items():
        (folder/name).parent.mkdir(exist_ok=True)
        (folder/name).write_text(fmu_tires.with_placeholders(path.read_text()))
    vehicle = load_yaml(vehicle_path)
    vehicle['paths']['tire_templates'] = str(folder/'tires')
    (folder/vehicle_path.name).write_text(yaml.safe_dump(vehicle, sort_keys=False))
    return folder/vehicle_path.name


def require_shareable(artifact, vehicle_path, tires_at_start):
    """Delete the FMU and raise when it holds a tire number or cannot take one at the start."""
    try:
        fmu_tires.require_parameters(artifact, tires_at_start)
        found = fmu_tires.leaked(artifact, [path.read_text() for path in tire_files(vehicle_path).values()],
                                 vehicle_path.read_text())
        if found:
            raise ValueError(f'The FMU holds {len(found)} numbers from the tire files, so do not share it')
    except ValueError:
        artifact.unlink()
        raise


def build(source, output, vehicle_path, bobsim_root, fmu_vehicle='assembled', *, ready=False):
    if git_sha(source) != BOBLIB_SHA:
        raise ValueError('FMU source does not match the reviewed BobLib export pin')
    if git(source, 'status', '--porcelain'):
        raise ValueError('FMU source checkout has local changes')
    require_matching_models(source, bobsim_root)
    vehicle = load_yaml(vehicle_path)
    if any(vehicle['architecture'][side] != 'bellcrank_stabar' for side in ('front', 'rear')):
        raise ValueError('This VehicleFMI export supports Orion bellcrank/stabar axles only')
    with tempfile.TemporaryDirectory() as raw:
        car = write_placeholder_car(vehicle_path, Path(raw)) if ready else vehicle_path
        plan = plan_modelica_stack(car, root=bobsim_root)
    if plan.initialization_error:
        raise ValueError(plan.initialization_error)
    original = bobsim_root / 'engines/boblib/BobLib'
    output.mkdir(parents=True, exist_ok=True)
    spec = importlib.util.spec_from_file_location('boblib_fmu_export', source/'Tests/modelica_fmu_export.py')
    exporter = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = exporter
    spec.loader.exec_module(exporter)
    text = model_text(plan.result.record_name, plan.front_brake_bias, fmu_vehicle)
    with tempfile.TemporaryDirectory(prefix='orion-', dir=output) as raw:
        stage = Path(raw)/'BobLib'
        shutil.copytree(source/'BobLib', stage)
        stage_records(plan, stage, original)
        artifact = exporter.export_fmu(stage, output, timeout_s=3600, name='OrionFMI', model=text)
    tires_at_start = fmu_tires.start_values(vehicle) if ready else None
    if ready:
        require_shareable(artifact, vehicle_path, tires_at_start)
    manifest = provenance(artifact, text, plan, vehicle_path, bobsim_root, fmu_vehicle, tires_at_start)
    (output/'provenance.json').write_text(json.dumps(manifest, indent=2)+'\n')
    print(f'Built {artifact}; provenance.json records the car and upstream commits', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, default=Path('out/fmu/boblib-source'))
    parser.add_argument('--vehicle', choices=VEHICLES, default='assembled')
    parser.add_argument('--ready', action='store_true',
                        help='Leave the tire numbers out, so that the FMU can be shared')
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    folder = FOLDERS[args.vehicle] + ('-ready' if args.ready else '')
    build(args.source.resolve(), repo/'simulation/out'/folder, repo/'vehicle/vehicle.yml',
          repo/'simulation/bobsim', args.vehicle, ready=args.ready)
