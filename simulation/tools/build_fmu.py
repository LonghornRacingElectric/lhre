import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile

from bobsim.build.modelica_generator import plan_modelica_stack
from bobsim.vehicle.vehicle_io import load_yaml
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


def build(source, output, vehicle_path, bobsim_root, fmu_vehicle='assembled'):
    if git_sha(source) != BOBLIB_SHA:
        raise ValueError('FMU source does not match the reviewed BobLib export pin')
    if git(source, 'status', '--porcelain'):
        raise ValueError('FMU source checkout has local changes')
    require_matching_models(source, bobsim_root)
    vehicle = load_yaml(vehicle_path)
    if any(vehicle['architecture'][side] != 'bellcrank_stabar' for side in ('front', 'rear')):
        raise ValueError('This VehicleFMI export supports Orion bellcrank/stabar axles only')
    plan = plan_modelica_stack(vehicle_path, root=bobsim_root)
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
    manifest = {
        'schema': 'lhre.fmu.v1', 'fmu_sha256': sha256_file(artifact),
        'vehicle_model': fmu_vehicle,
        **identity(plan, fmu_vehicle), 'bobsim_sha': git_sha(bobsim_root),
        'vehicle_sha256': sha256_file(vehicle_path),
        'tires': {path.name: sha256_file(path) for path in tire_files(vehicle, Layout.default()).values()},
    }
    (output/'provenance.json').write_text(json.dumps(manifest, indent=2)+'\n')
    print(f'Built {artifact}; provenance.json records the car and upstream commits', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, default=Path('out/fmu/boblib-source'))
    parser.add_argument('--vehicle', choices=VEHICLES, default='assembled')
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    build(args.source.resolve(), repo/'simulation/out'/FOLDERS[args.vehicle], repo/'vehicle/vehicle.yml',
          repo/'simulation/bobsim', args.vehicle)
