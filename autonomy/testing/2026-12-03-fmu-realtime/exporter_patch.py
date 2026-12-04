"""Apply a BobLib exporter's source edits to the sources of an FMU it built.

    python3 exporter_patch.py BOBLIB_TESTS_DIR SOURCES_DIR [MODEL_NAME]

BOBLIB_TESTS_DIR holds BobLib's modelica_fmu_export.py, for example a
checkout of the branch under test. Edits the FMU already has are skipped,
so this adds only the edits that the branch adds. The result rebuilds with
../2026-12-02-fmu-solver-cost/rebuild_fmu.sh into the FMU that the branch
would export, without the 10-minute OpenModelica translation.
"""

import importlib.util
from pathlib import Path
import sys


def main(tests, sources, name='OrionFMI'):
    spec = importlib.util.spec_from_file_location('exporter', Path(tests) / 'modelica_fmu_export.py')
    exporter = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = exporter
    spec.loader.exec_module(exporter)
    added = 0
    edits = exporter.source_edits(name)
    if hasattr(exporter, 'linear_solver_edits'):
        edits += exporter.linear_solver_edits()
    for edit in edits:
        path = Path(sources) / edit.path
        text = path.read_bytes().decode('utf-8')
        if edit.new in text:
            continue
        if text.count(edit.old) != 1:
            raise SystemExit(f'{path}: expected one match for an edit, found {text.count(edit.old)}')
        path.write_bytes(text.replace(edit.old, edit.new).encode('utf-8'))
        added += 1
    print(f'{sources}: {added} edits added')


if __name__ == '__main__':
    main(*sys.argv[1:])
