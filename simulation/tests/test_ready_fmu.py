import io
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import urllib.error
import zipfile

import pytest

from common.vehicle_io import load_yaml, parse_tir
from tools import build_fmu, compare_fmu, fmu_tires, ready_fmu

SIMULATION = Path(__file__).resolve().parents[1]
VEHICLE = SIMULATION.parent/'vehicle/vehicle.yml'
TIRE = next((VEHICLE.parent/'tires').glob('*.tir')).read_text()


def fmu(path, files, parameters=()):
    variables = ''.join(f'<ScalarVariable name="{name}" causality="parameter"><Real/></ScalarVariable>'
                        for name in parameters)
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('modelDescription.xml', f'<fmiModelDescription>{variables}</fmiModelDescription>')
        for name, data in files.items():
            archive.writestr(name, data)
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
    from app.modelica_generator import plan_modelica_stack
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


@pytest.mark.parametrize('where', ['text', 'negative text', 'library'])
def test_one_tire_number_anywhere_in_the_fmu_is_a_leak(tmp_path, where):
    number = parse_tir(next((VEHICLE.parent/'tires').glob('*.tir')))['PDY1']
    data = {'text': f'x = {abs(number)};', 'negative text': f'x = {-abs(number):.15e};',
            'library': b'\x7fELF' + struct.pack('<d', number)}[where]
    clean = fmu(tmp_path/'clean.fmu', {'sources/a.c': 'x = 0.5010;'})
    dirty = fmu(tmp_path/'dirty.fmu', {'sources/a.c': data})
    assert fmu_tires.leaked(clean, [TIRE], VEHICLE.read_text()) == []
    assert fmu_tires.leaked(dirty, [TIRE], VEHICLE.read_text()) == [abs(number)]
    assert fmu_tires.leaked(dirty, [TIRE], f'mass_kg: {abs(number)}') == []


def test_a_leak_check_with_nothing_to_look_for_fails(tmp_path):
    with pytest.raises(ValueError, match='proves nothing'):
        fmu_tires.leaked(fmu(tmp_path/'a.fmu', {}), ['PDY1 = 1.5 $'], '')


def test_an_fmu_that_must_not_be_shared_is_deleted(tmp_path):
    start = fmu_tires.start_values(load_yaml(VEHICLE))
    number = parse_tir(next((VEHICLE.parent/'tires').glob('*.tir')))['PDY1']
    leaky = fmu(tmp_path/'leaky.fmu', {'a.c': str(number)}, start)
    with pytest.raises(ValueError, match='holds 1 numbers from the tire files'):
        build_fmu.require_shareable(leaky, VEHICLE, start)
    fixed = fmu(tmp_path/'fixed.fmu', {}, list(start)[1:])
    with pytest.raises(ValueError, match='cannot take 1 tire numbers'):
        build_fmu.require_shareable(fixed, VEHICLE, start)
    assert not leaky.exists() and not fixed.exists()
    build_fmu.require_shareable(fmu(tmp_path/'good.fmu', {}, start), VEHICLE, start)
    assert (tmp_path/'good.fmu').exists()


@pytest.fixture
def checkout(tmp_path):
    """A checkout with a car, the build tools and a BobSim commit."""
    simulation = tmp_path/'simulation'
    (simulation/'tools').mkdir(parents=True)
    for path in ('Makefile', 'tools/fmu_model.py', *ready_fmu.BUILDERS):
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
                'tires_at_start': {'PDY1': ['tires/a.tir', 'PDY1']}, **changed}
    (source/'provenance.json').write_text(json.dumps(manifest))


def test_every_input_of_the_build_changes_the_file_name(checkout):
    def name(cpu='x86_64'):
        return ready_fmu.file_name(checkout, ready_fmu.identity(checkout, cpu))
    names = [name(), name('aarch64')]
    for path in ('../vehicle/vehicle.yml', 'tools/fmu_model.py', *ready_fmu.BUILDERS):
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


def test_the_identity_uses_the_names_of_the_real_provenance(tmp_path):
    from types import SimpleNamespace
    artifact = tmp_path/'OrionFMI.fmu'
    artifact.write_bytes(b'artifact')
    manifest = build_fmu.provenance(artifact, 'text', SimpleNamespace(contents=[('record', 'text')]), VEHICLE,
                                    SIMULATION/'bobsim', 'lite', {'PDY1': ['tires/a.tir', 'PDY1']})
    expected = ready_fmu.identity(SIMULATION, manifest['machine'])
    assert {key: manifest[key] for key in expected} == expected
    ready_fmu.check({'OrionFMI.fmu': b'artifact', 'provenance.json': json.dumps(manifest)}, expected)


def test_a_packed_fmu_downloads_into_the_folder_of_a_local_build(checkout):
    built(checkout)
    expected = ready_fmu.identity(checkout, 'x86_64')
    packed = ready_fmu.pack(checkout, expected)
    target = ready_fmu.download(checkout, expected, packed.parent.as_uri()+'/')
    assert target == checkout/'out/fmu-lite/OrionFMI.fmu'
    assert target.read_bytes() == b'compiled'
    assert sorted(path.name for path in target.parent.iterdir()) == ['OrionFMI.fmu', 'provenance.json']


@pytest.mark.parametrize(('changed', 'message'), [
    ({'vehicle_sha256': 'other'}, 'different vehicle_sha256'),
    ({'bobsim_sha': 'other'}, 'different bobsim_sha'),
    ({'machine': 'aarch64'}, 'different machine'),
    ({'vehicle_model': 'assembled'}, 'different vehicle_model'),
    ({'tires_at_start': {}}, 'not built with --ready'),
    ({'tires': {'tires/a.tir': 'hash'}}, 'not built with --ready'),
    ({'fmu_sha256': 'other'}, 'does not match its provenance'),
])
def test_a_wrong_fmu_is_neither_packed_nor_put_in_place(checkout, changed, message):
    built(checkout, **changed)
    expected = ready_fmu.identity(checkout, 'x86_64')
    with pytest.raises(ValueError, match=message):
        ready_fmu.pack(checkout, expected)
    with zipfile.ZipFile(checkout/'out'/ready_fmu.file_name(checkout, expected), 'w') as archive:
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


def test_a_checkout_that_cannot_match_says_why(checkout, monkeypatch):
    car = checkout.parent/'vehicle/vehicle.yml'
    car.write_bytes(b'mass_kg: 250\r\n')
    with pytest.raises(ValueError, match='Windows line ends'):
        ready_fmu.identity(checkout, 'x86_64')
    car.write_bytes(b'mass_kg: 250\n')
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
    assert values['pVehicle.chassis.frontAxle.tire.force.fyPure.PDY1'] == parse_tir(
        next((VEHICLE.parent/'tires').glob('*.tir')))['PDY1']


@pytest.mark.parametrize('same', [True, False])
def test_the_ready_fmu_must_drive_exactly_like_the_built_one(tmp_path, monkeypatch, same):
    row = [100.]*len(compare_fmu.OUTPUTS)
    runs = {'built': [row], 'ready': [row if same else [100.+1e-13, *row[1:]]]}
    monkeypatch.setattr(compare_fmu, 'drive', lambda path, *_: (runs[path.parent.name], [], []))
    shared = dict.fromkeys(compare_fmu.SAME_BUILD, 'x') | {'vehicle_model': 'lite'}
    for name, extra in (('built', {}), ('ready', {'tires_at_start': {'PDY1': ['tires/a.tir', 'PDY1']}})):
        (tmp_path/name).mkdir()
        (tmp_path/name/'provenance.json').write_text(json.dumps(shared | extra))
    paths = [tmp_path/name/'OrionFMI.fmu' for name in ('built', 'ready')]
    status = compare_fmu.main(['--candidate', str(paths[0]), '--ready', str(paths[1])])
    assert status == int(not same)
    with pytest.raises(ValueError, match='must be a Lite FMU with our tires'):
        compare_fmu.ready_differs(*reversed(paths), ['slalom'])
