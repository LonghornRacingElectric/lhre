import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import urllib.error
import zipfile

import pytest
import yaml

from bobsim.vehicle.vehicle_io import load_yaml, parse_tir
from tools import build_fmu, compare_fmu, fmu_model, fmu_tires, ready_fmu
from tools.invalidation import git

SIMULATION = Path(__file__).resolve().parents[1]
VEHICLE = SIMULATION.parent/'vehicle/vehicle.yml'
TIR, = build_fmu.car_tires(load_yaml(VEHICLE)).values()
TIRE = TIR.read_text()
WORKFLOW = SIMULATION.parent/'.github/workflows/ready-lite-fmu.yml'


def fmu(path, parameters):
    variables = ''.join(f'<ScalarVariable name="{name}" causality="parameter"><Real start="{start}"/></ScalarVariable>'
                        for name, start in parameters.items())
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('modelDescription.xml', f'<fmiModelDescription>{variables}</fmiModelDescription>')
    return path


def test_every_tire_number_that_the_generator_reads_becomes_a_placeholder(tmp_path):
    (tmp_path/'real.tir').write_text(TIRE)
    (tmp_path/'fake.tir').write_text(fmu_tires.with_placeholders(TIRE))
    real, fake = parse_tir(tmp_path/'real.tir'), parse_tir(tmp_path/'fake.tir')
    assert real.keys() == fake.keys()
    assert {key for key in real if real[key] != fake[key]} == fmu_tires.KEYS
    placeholders = [fake[key] for key in fmu_tires.KEYS]
    assert len(set(placeholders)) == len(placeholders)


def test_the_placeholder_car_changes_only_tire_numbers_in_the_generated_records(tmp_path):
    from bobsim.build.modelica_generator import plan_modelica_stack
    car = build_fmu.write_placeholder_car(VEHICLE, tmp_path)
    real, fake = (plan_modelica_stack(path, root=SIMULATION/'bobsim') for path in (VEHICLE, car))
    assert real.result.record_name == fake.result.record_name
    assert real.front_brake_bias == fake.front_brake_bias
    changed = set()
    for (path, before), (other, after) in zip(real.contents, fake.contents, strict=True):
        assert path == other
        for old, new in zip(re.findall(r'[\w.]+ = [^,()]+', before), re.findall(r'[\w.]+ = [^,()]+', after), strict=True):
            if old != new:
                changed.add(old.split(' = ')[0])
    names = {name.rsplit('.', 1)[1] for name in fmu_tires.start_values(load_yaml(VEHICLE))}
    assert changed == names


@pytest.mark.parametrize('line', ['PDY1 = -1.23456', 'PDY1=-1.23456$comment', 'PDY1 = -1.23456!comment',
                                  "PDY1 = '-1.23456' $ comment"])
def test_a_tire_number_in_any_form_that_bobsim_reads_is_replaced(tmp_path, line):
    real, fake = tmp_path/'real.tir', tmp_path/'fake.tir'
    real.write_text(line+'\n')
    assert parse_tir(real) == {'PDY1': -1.23456}
    fmu_tires.write_placeholders(real, fake)
    assert '1.23456' not in fake.read_text() and isinstance(parse_tir(fake)['PDY1'], float)


def test_a_tire_number_that_no_placeholder_replaced_stops_the_build(tmp_path):
    (tmp_path/'real.tir').write_text('PDY1 = 1_234.56\n')
    with pytest.raises(ValueError, match='still has its own PDY1'):
        fmu_tires.write_placeholders(tmp_path/'real.tir', tmp_path/'fake.tir')


def test_an_fmu_that_must_not_be_shared_is_deleted(tmp_path):
    placeholders = {'front.PDY1': .501, 'rear.PDY1': .501, 'rear.PKY1': .502}
    bad = {'a tire number': {**placeholders, 'rear.PDY1': -1.05}, 'a missing parameter': {'front.PDY1': .501}}
    for name, start in bad.items():
        artifact = fmu(tmp_path/f'{name}.fmu', start)
        with pytest.raises(ValueError, match='no placeholder for [12] tire numbers, such as rear.PDY1'):
            build_fmu.require_shareable(artifact, placeholders)
        assert not artifact.exists()
    damaged = tmp_path/'damaged.fmu'
    damaged.write_bytes(b'not a zip file')
    with pytest.raises(zipfile.BadZipFile):
        build_fmu.require_shareable(damaged, placeholders)
    assert not damaged.exists()
    good = fmu(tmp_path/'good.fmu', placeholders)
    build_fmu.require_shareable(good, placeholders)
    assert good.exists()


@pytest.fixture
def checkout(tmp_path):
    """A checkout with a car, the build tools and a BobSim commit."""
    simulation = tmp_path/'simulation'
    (simulation/'tools').mkdir(parents=True)
    for path in ('Makefile', *ready_fmu.BUILDERS):
        shutil.copyfile(SIMULATION/path, simulation/path)
    (tmp_path/'vehicle').mkdir()
    (tmp_path/'vehicle/vehicle.yml').write_bytes(b'mass_kg: 250\n')
    bobsim = simulation/'bobsim'
    subprocess.run(['git', 'init', '-q', str(bobsim)], check=True)
    commit(bobsim)
    return simulation


def commit(bobsim):
    subprocess.run(['git', '-C', str(bobsim), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                    'commit', '--allow-empty', '-qm', 'fixture'], check=True)


def built(simulation, **changed):
    """Write a ready-made FMU as the build does."""
    source = simulation/'out/fmu-lite-ready'
    source.mkdir(parents=True, exist_ok=True)
    (source/'OrionFMI.fmu').write_bytes(b'compiled')
    manifest = {**ready_fmu.identity(simulation, 'x86_64'), 'fmu_sha256': ready_fmu.sha256(b'compiled'), 'tires': {},
                'tires_at_start': {'PDY1': ['a.tir', 'PDY1']}, **changed}
    (source/'provenance.json').write_text(json.dumps(manifest))


def test_every_input_of_the_build_changes_the_file_name(checkout):
    def name(cpu='x86_64'):
        return ready_fmu.file_name(ready_fmu.identity(checkout, cpu))
    names = [name(), name('aarch64')]
    for path in ('../vehicle/vehicle.yml', *ready_fmu.BUILDERS):
        with (checkout/path).open('a') as file:
            file.write('# changed\n')
        names.append(name())
    makefile = checkout/'Makefile'
    makefile.write_text(re.sub('^(FMU_BOBLIB_SHA := ).*$', r'\g<1>' + 'a'*40, makefile.read_text(), flags=re.MULTILINE))
    names.append(name())
    commit(checkout/'bobsim')
    names.append(name())
    assert name() == names[-1]
    assert len(set(names)) == len(names)


def test_the_ready_build_holds_placeholders_and_names_the_car_with_our_tires(tmp_path, monkeypatch):
    """FmuPlant compares the record with our tires, so a hash of the placeholder record would refuse every one."""
    from bobsim.build.modelica_generator import plan_modelica_stack
    source, output = tmp_path/'source', tmp_path/'out'
    (source/'BobLib').mkdir(parents=True)
    (source/'Tests').mkdir()
    (source/'Tests/modelica_fmu_export.py').write_text('''
def export_fmu(stage, output, *, timeout_s, name, model):
    record, = (stage/'Records/VehicleDefn').glob('*.mo')
    (output/'record.mo').write_text(record.read_text())
    (output/f'{name}.fmu').write_bytes(b'an FMU')
    return output/f'{name}.fmu'
''')
    monkeypatch.setattr(build_fmu, 'git', lambda path, *args: git(path, *args) if path != source else
                        fmu_model.BOBLIB_SHA if args[0] == 'rev-parse' else '')
    monkeypatch.setattr(build_fmu, 'require_matching_models', lambda *_: None)
    monkeypatch.setattr(build_fmu, 'require_shareable', lambda *_: None)
    build_fmu.build(source, output, VEHICLE, SIMULATION/'bobsim', 'lite', ready=True)
    files = {name: (output/name).read_bytes() for name in ready_fmu.FILES}
    manifest = json.loads(files['provenance.json'])
    ready_fmu.check(files, ready_fmu.identity(SIMULATION, manifest['machine']))
    car = plan_modelica_stack(VEHICLE, root=SIMULATION/'bobsim')
    assert {key: manifest[key] for key in ('boblib_sha', 'model_sha256', 'record_sha256')} == \
        fmu_model.identity(car, 'lite')
    assert (output/'record.mo').read_text() != car.contents[0][1]


def test_an_fmu_from_before_a_tire_change_is_not_packed(checkout):
    """The tire file is in BobSim, and vehicle.yml names it."""
    built(checkout)
    commit(checkout/'bobsim')
    with pytest.raises(ValueError, match='different bobsim_sha'):
        ready_fmu.pack(checkout, ready_fmu.identity(checkout, 'x86_64'))


def test_a_packed_fmu_downloads_into_the_folder_of_a_local_build(checkout):
    built(checkout)
    expected = ready_fmu.identity(checkout, 'x86_64')
    packed = ready_fmu.pack(checkout, expected)
    target = ready_fmu.download(checkout, expected, packed.parent.as_uri()+'/')
    assert target == checkout/'out/fmu-lite/OrionFMI.fmu'
    assert target.read_bytes() == b'compiled'
    assert sorted(path.name for path in target.parent.iterdir()) == ['OrionFMI.fmu', 'provenance.json']


def test_a_folder_that_root_owns_says_how_to_get_it_back(checkout, monkeypatch):
    built(checkout)
    expected = ready_fmu.identity(checkout, 'x86_64')
    packed = ready_fmu.pack(checkout, expected)

    def denied(path, data):  # The tests can run as root, so a file mode would not stop them.
        raise PermissionError(13, 'Permission denied', str(path))
    monkeypatch.setattr(ready_fmu.Path, 'write_bytes', denied)
    with pytest.raises(ValueError, match='sudo chown -R'):
        ready_fmu.download(checkout, expected, packed.parent.as_uri()+'/')


@pytest.mark.parametrize(('changed', 'message'), [
    ({'vehicle_sha256': 'other'}, 'different vehicle_sha256'),
    ({'bobsim_sha': 'other'}, 'different bobsim_sha'),
    ({'machine': 'aarch64'}, 'different machine'),
    ({'vehicle_model': 'assembled'}, 'different vehicle_model'),
    ({'tires_at_start': {}}, 'not built with --ready'),
    ({'tires': {'a.tir': 'hash'}}, 'not built with --ready'),
    ({'fmu_sha256': 'other'}, 'does not match its provenance'),
])
def test_a_wrong_fmu_is_neither_packed_nor_put_in_place(checkout, changed, message):
    built(checkout, **changed)
    expected = ready_fmu.identity(checkout, 'x86_64')
    with pytest.raises(ValueError, match=message):
        ready_fmu.pack(checkout, expected)
    with zipfile.ZipFile(checkout/'out'/ready_fmu.file_name(expected), 'w') as archive:
        for name in ready_fmu.FILES:
            archive.write(checkout/'out/fmu-lite-ready'/name, name)
    with pytest.raises(ValueError, match=message):
        ready_fmu.download(checkout, expected, (checkout/'out').as_uri()+'/')
    assert not (checkout/'out/fmu-lite').exists()


def test_a_missing_fmu_says_how_to_build_one(checkout, monkeypatch):
    def missing(url, timeout):
        raise urllib.error.HTTPError(url, 404, 'Not Found', None, io.BytesIO())
    monkeypatch.setattr(ready_fmu.urllib.request, 'urlopen', missing)
    with pytest.raises(ValueError, match='make fmu-lite'):
        ready_fmu.download(checkout, ready_fmu.identity(checkout, 'x86_64'))


def test_windows_line_ends_ask_for_the_same_fmu(checkout):
    def name():
        return ready_fmu.file_name(ready_fmu.identity(checkout, 'x86_64'))
    before = name()
    for path in ('../vehicle/vehicle.yml', *ready_fmu.BUILDERS):
        text = (checkout/path).read_bytes()
        assert b'\r' not in text
        (checkout/path).write_bytes(text.replace(b'\n', b'\r\n'))
    assert name() == before


def test_a_checkout_that_cannot_match_says_why(checkout, monkeypatch):
    shutil.rmtree(checkout/'bobsim')
    subprocess.run(['git', 'init', '-q', str(checkout.parent)], check=True)
    commit(checkout.parent)
    (checkout/'bobsim').mkdir()
    with pytest.raises(ValueError, match='simulation/bobsim is empty'):
        ready_fmu.identity(checkout, 'x86_64')
    monkeypatch.setattr(ready_fmu.platform, 'machine', lambda: 'riscv64')
    with pytest.raises(ValueError, match='riscv64'):
        ready_fmu.machine()


def test_the_comparison_sets_the_tires_that_the_provenance_names(tmp_path):
    start = fmu_tires.start_values(load_yaml(VEHICLE))
    (tmp_path/'provenance.json').write_text(json.dumps({'tires_at_start': start}))
    values = compare_fmu.tires_at_start(tmp_path/'OrionFMI.fmu')
    assert len(values) == len(start)
    assert values['pVehicle.chassis.frontAxle.tire.force.fyPure.PDY1'] == parse_tir(TIR)['PDY1']


@pytest.mark.parametrize('same', [True, False])
def test_the_ready_fmu_must_drive_exactly_like_the_built_one(tmp_path, monkeypatch, same):
    row = [100.]*len(compare_fmu.OUTPUTS)
    runs = {'built': [row], 'ready': [row if same else [100.+1e-13, *row[1:]]]}
    monkeypatch.setattr(compare_fmu, 'drive', lambda path, *_: (runs[path.parent.name], [], []))
    shared = dict.fromkeys(compare_fmu.SAME_BUILD, 'x') | {'vehicle_model': 'lite'}
    for name, extra in (('built', {}), ('ready', {'tires_at_start': {'PDY1': ['a.tir', 'PDY1']}})):
        (tmp_path/name).mkdir()
        (tmp_path/name/'provenance.json').write_text(json.dumps(shared | extra))
    paths = [tmp_path/name/'OrionFMI.fmu' for name in ('built', 'ready')]
    status = compare_fmu.main(['--candidate', str(paths[0]), '--ready', str(paths[1])])
    assert status == int(not same)
    with pytest.raises(ValueError, match='must be a Lite FMU with our tires'):
        compare_fmu.ready_differs(*reversed(paths), ['slalom'])


@pytest.mark.parametrize('same', [True, False])
def test_the_ready_fmu_compares_with_orion_when_the_local_tires_are_the_same(tmp_path, same):
    shared = dict.fromkeys(compare_fmu.SAME_CAR, 'x') | {'fmu_sha256': ready_fmu.sha256(b'')}
    tire = TIR.name
    models = {'assembled': {'tires': {tire: ready_fmu.sha256(TIR.read_bytes()) if same else 'other'}},
              'lite': {'tires': {}, 'tires_at_start': {'PDY1': [tire, 'PDY1']}}}
    for name, extra in models.items():
        (tmp_path/name).mkdir()
        (tmp_path/name/'OrionFMI.fmu').write_bytes(b'')
        (tmp_path/name/'provenance.json').write_text(json.dumps(shared | {'vehicle_model': name} | extra))
    paths = [tmp_path/name/'OrionFMI.fmu' for name in models]
    if same:
        assert set(compare_fmu.check_identity(*paths)) == set(models)
    else:
        with pytest.raises(ValueError, match='different tires'):
            compare_fmu.check_identity(*paths)


def test_the_workflow_runs_on_main_for_each_input_of_the_file_name():
    paths = yaml.safe_load(WORKFLOW.read_text())[True]['push']['paths']
    assert {'simulation/bobsim', 'simulation/Makefile', 'simulation/tools/ready_fmu.py', 'vehicle/vehicle.yml',
            *(f'simulation/{path}' for path in ready_fmu.BUILDERS)} <= set(paths)


@pytest.mark.parametrize(('on_main', 'answer', 'status', 'share'), [
    ('false', 'echo release', 0, 'false'),
    ('true', 'echo release', 0, 'true'),
    ('true', 'echo "gh: Not Found (HTTP 404)" >&2; exit 1', 0, 'false'),
    ('true', 'echo "gh: Server Error (HTTP 502)" >&2; exit 1', 1, None),
])
def test_only_main_with_a_public_release_shares_the_fmus(tmp_path, on_main, answer, status, share):
    workflow = yaml.safe_load(WORKFLOW.read_text())
    step, = workflow['jobs']['plan']['steps']
    assert step['env']['ON_MAIN'] == \
        "${{ github.event_name != 'pull_request' && github.ref == 'refs/heads/main' }}"
    (tmp_path/'gh').write_text(f'#!/bin/sh\n{answer}\n')
    (tmp_path/'gh').chmod(0o755)
    output = tmp_path/'output'
    output.touch()
    result = subprocess.run(['bash', '-eo', 'pipefail', '-c', step['run']], check=False, env={
        'PATH': f'{tmp_path}:/usr/bin:/bin', 'ON_MAIN': on_main, 'GITHUB_REPOSITORY': 'o/r',
        'GITHUB_OUTPUT': str(output), 'GITHUB_STEP_SUMMARY': str(tmp_path/'summary')})
    assert result.returncode == status
    assert output.read_text() == ('' if share is None else f'share={share}\n')


def test_no_job_uploads_an_fmu_unless_the_plan_says_share():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    build, share = workflow['jobs']['build'], workflow['jobs']['share']
    upload, = (step for step in build['steps'] if 'upload-artifact' in step.get('uses', ''))
    assert "needs.plan.outputs.share == 'true'" in upload['if']
    assert "needs.plan.outputs.share == 'true'" in share['if']
    assert workflow['permissions'] == {'contents': 'read'} and 'permissions' not in build
