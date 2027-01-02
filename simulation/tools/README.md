# Simulation tools

These tools support the Make targets in [simulation](../README.md).
Run them through those targets in Docker. They use public BobSim imports;
they do not change the runtime or copy its implementation.

`check_vehicle.py` implements the loading smoke check. `bundle.py` checks
vehicle identity. `provenance.py`, `invalidation.py` and `readme.py` manage
study records and their published summaries. Their contracts are in
[studies](../docs/studies.md) and [tests](../docs/tests.md).

`compare_fmu.py` implements `make fmu-compare`. It drives the legacy and Lite
FMUs with the same commands and checks the differences against its limits.

`build_fmu.py` implements `make fmu` and `make fmu-legacy`. It generates canonical vehicle records
in temporary build space and imports the pinned upstream exporter. The wrapper in `fmu_model.py`
exports rear-axle state, chassis IMU readings and four wheel hub speeds. Source checkout, nested record bindings, package-order staging, artifact identity and native test steps are in [FMU](../docs/fmu.md).
`fmu_model.py` has the wrapper and names the inputs of an FMU. The autonomy plant
loads it to refuse an old FMU, so it imports only the standard library.
`build_fmu.py` uses `tools.invalidation.git` and `sha256_file` for source checks and
hashes. The shared Git helper handles container mounts owned by another
user and preserves Git's diagnostic when a checkout cannot be read.
