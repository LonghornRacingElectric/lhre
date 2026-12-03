# Log

All times Central, 2 Dec 2026. hil and jet-sone idle before each run.

- **8:05 PM.** Read the x86 FMU's model description and runtime sources on
  hil: 49 states, 58 linear and 20 nonlinear systems, `canInterpolateInputs`
  true, no directional derivatives, CVODE with a hard-coded dense Jacobian,
  input derivatives applied only around each CVODE call.
- **8:17 PM.** First `run_hil.sh`. All four rebuilds failed:
  `ModelicaStrings.h` not found. The FMU's CMake project includes the
  Modelica library from `/root/.openmodelica`, and the build ran as a
  regular user. `rebuild_fmu.sh` now runs as root, as the export does, and
  hands the files back.
- **8:26 PM.** `run_hil.sh` again. Builds done 8:34 PM; the six input
  variants at once, 8:34 to 8:39 PM; zoh timing per build, 8:39 to 8:46 PM.
- **8:26 PM.** `run_jet.sh` on jet-sone, clocks at stock. Counter build done
  8:33 PM, counter run 8:33 to 8:38 PM, timing 8:38 PM. The profile failed:
  under sudo, Python did not see fmpy in the user's site-packages. Fixed in
  `run_jet.sh` and rerun at 8:41 PM; the report was read as root, since the
  unpacked FMU belonged to root.
- **8:47 PM.** `perf stat` on jet-sone, 6 s of zoh.
- **8:49 PM.** `run_os.sh` on hil: the `-Os` build, then zoh timing on
  shipped, os, shipped, os. 9:02 PM: 4% less machine code, 6 to 14% slower.
