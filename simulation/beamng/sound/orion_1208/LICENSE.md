# Orion drivetrain sound from the 12/08 test day

This folder holds a sound loop cut from team footage of Orion, the
2025-26 car of Longhorn Racing Electric. The BeamNG sound part
(`simulation/beamng/generator/sound.py`) puts it in the mod.

- The recording is © 2026 Longhorn Racing Electric. All rights
  reserved.
- The GPL-3.0 that covers the code in `simulation/beamng/` does not cover
  these files. The MIT licence of lhre does not cover them either.
- Do not use these files outside this project without the permission of
  Longhorn Racing Electric.

## Contents

- `pumps.wav`: 1.5 s of the cooling pump and fan tones of the parked
  car, from the team's GoPro clip GX010162 of the 12/08 COTA test day,
  clip time 111.75 s to 113.40 s. `derive_pump_loop` in
  `generator/sound.py` made it: a high-pass at 400 to 700 Hz, a
  resample to 24 kHz, only the spectral lines of the cut, and a 0.15 s
  cross-fade at the loop point. It is mono, 16-bit PCM.
- The source clip is not in the repo.
