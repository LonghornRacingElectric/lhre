import argparse
import importlib.util
import json
from pathlib import Path
import platform
import shutil
import sys
import tempfile

import yaml

from bobsim.build.modelica_generator import plan_modelica_stack
from bobsim.vehicle.vehicle_io import load_yaml, parse_tir
from tools import fmu_tires, ready_fmu
from tools.fmu_model import BOBLIB_SHA, identity, model_text, VEHICLES
from tools.invalidation import Layout, git, sha256_file, tire_files


def git_sha(path):
    return git(path, 'rev-parse', 'HEAD').strip()


def require_matching_models(source, bobsim_root):
    def tree(root):
        return git(root, 'rev-parse', 'HEAD:BobLib').strip()
    if tree(source) != tree(bobsim_root/'external/BobLib'):
        raise ValueError('FMU source and pinned BobLib model trees differ; review the dependency update')
    if git(bobsim_root, 'status', '--porcelain', '--ignore-submodules=none'):
        raise ValueError('BobSim has local changes; restore it before building the FMU')


FOLDERS = {'assembled': 'fmu', 'lite': 'fmu-lite'}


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


def car_tires(vehicle):
    """Return the tire files that the car loads, by file name."""
    return {path.name: path for path in tire_files(vehicle, Layout.default()).values()}


def write_placeholder_car(vehicle_path, folder):
    """Write the car with placeholder tires and return its vehicle.yml."""
    vehicle = load_yaml(vehicle_path)
    for name, path in car_tires(vehicle).items():
        fmu_tires.write_placeholders(path, folder/name)
    vehicle['paths']['tire_templates'] = str(folder)
    (folder/vehicle_path.name).write_text(yaml.safe_dump(vehicle, sort_keys=False))
    return folder/vehicle_path.name


def require_shareable(artifact, placeholders):
    """Delete the FMU and raise when one of its tire numbers is not the placeholder."""
    try:
        fmu_tires.require_placeholders(artifact, placeholders)
    except Exception:  # Also for a damaged file: no later step may find it.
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
    # The provenance names the car with our tires, because FmuPlant sets them in a ready-made FMU.
    car = plan = plan_modelica_stack(vehicle_path, root=bobsim_root)
    inputs = ready_fmu.inputs_sha256(Path(__file__).resolve().parents[1])
    if ready:
        tires_at_start = fmu_tires.start_values(vehicle)
        with tempfile.TemporaryDirectory() as raw:
            plan = plan_modelica_stack(write_placeholder_car(vehicle_path, Path(raw)), root=bobsim_root)
            placeholders = {parameter: parse_tir(Path(raw)/name)[key]
                            for parameter, (name, key) in tires_at_start.items()}
    if plan.initialization_error:
        raise ValueError(plan.initialization_error)
    original = bobsim_root / 'external/BobLib/BobLib'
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
    if ready:
        require_shareable(artifact, placeholders)
    manifest = {
        'schema': 'lhre.fmu.v1', 'fmu_sha256': sha256_file(artifact),
        'vehicle_model': fmu_vehicle, 'machine': platform.machine(),
        **identity(car, fmu_vehicle), 'bobsim_sha': git_sha(bobsim_root),
        'vehicle_sha256': sha256_file(vehicle_path),
        # The tires that are in the FMU, or where FmuPlant finds the numbers of a ready-made one.
        **({'tires': {}, 'tires_at_start': tires_at_start, 'inputs_sha256': inputs} if ready else
           {'tires': {name: sha256_file(path) for name, path in car_tires(vehicle).items()}}),
    }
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
