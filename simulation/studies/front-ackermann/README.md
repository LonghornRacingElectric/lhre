# front-ackermann

- **Question:** <!-- out:readme.json#question -->Is pro-Ackermann or anti-Ackermann steering better for the 2027 car, and which laws stay good when the inputs we do not trust change?<!-- /out -->
- **Answer:** <!-- out:readme.json#answer -->Pro-Ackermann. These laws stay good: +50%, +75%, Front V34<!-- /out -->
- **Date:** <!-- out:provenance.json#utc|.10 -->2026-10-11<!-- /out -->
- **Ran on:** Orion with the Front V34 front and the 2027 mass estimate (`vehicle.yml` <!-- out:provenance.json#vehicle/sha256|.12 -->3ab02bbf3e57<!-- /out -->), BobSim <!-- out:provenance.json#bobsim/sha|.12 -->4da577af1b04<!-- /out -->, BobLib <!-- out:provenance.json#boblib/sha|.12 -->2777aa57be4c<!-- /out --> (the pin of that BobSim)
- **Checks passed:** <!-- out:readme.json#checks -->no envelope has a gap at a design radius; every lap converges; a lap on an 8 m circle takes the time of a hand calculation<!-- /out -->

`2027_FrontV43.shk` (SVN r11810) supersedes Front V34, and BobSim changed the
corner solver and other modules that this study uses
([the changes](../../docs/bobsim.md#what-changed-in-bobsim-from-4da577a-to-fe03bab)).
The study did not run again on either. `run.py` stops on the current BobSim
pin, because the lap config no longer has `vehicle_width_m` (it was 1.35 m).
BobSim now calculates the width in `racing_line_sim.vehicle_width_m()`. Use
that and update the study before you use the result. This is a screening model. It gives
the direction and the robust range, not an exact percentage.

## Why

- **Pro, not anti.** Every variant, rear model and brake bias keeps −50% out of the robust region. Its worst case is the 3.5 m steady cell, where it loses <!-- out:readme.json#anti50_apex_3p5|.1f -->−12.4<!-- /out -->% of grip against parallel steer and <!-- out:readme.json#lsd_anti50_apex_3p5|.1f -->−18.0<!-- /out -->% with the LSD.
- **The top is flat.** The robust region holds the laws whose worst shortfall over every design condition is within 0.5 points of the best. Choosing inside it is a packaging and steering-feel decision, not a grip decision.
- **Without the 3.5 m cells,** the laws that stay good are <!-- out:readme.json#robust_laws_beyond_3p5 -->+50%, Front V34<!-- /out -->.
- **Fast corners tie.** Every law is within 0.5% of parallel at 11 m and 15 m. The hairpins decide the direction.
- **Lock is the real gate, at low speed.** At the powered grip limit Front V34 reaches a 3.5 m hairpin with 0.6° of steer to spare. Below the limit the rear does not slide, so the car needs more steer, and its tightest CG radius at walking pace is <!-- out:readme.json#min_radius_low_speed_m|.2f -->3.83<!-- /out --> m against <!-- out:readme.json#rule_hairpin_radius_m|.2f -->3.67<!-- /out --> m for a rule-minimum hairpin. Fix that before the Ackermann value.
- **Lap time is a reference.** These laws tie parallel steer: <!-- out:readme.json#lap_tied_laws -->-25%, +25%, +50%, Front V34<!-- /out -->. They are inside the <!-- out:readme.json#convergence_band_ms|.0f -->24<!-- /out --> ms lap grid band. +75% and +100% lose 25 to 46 ms, spread over the fast corners where they give up 0.2% to 0.3% of grip. −50% loses <!-- out:readme.json#anti50_lap_s|+.3f -->+0.064<!-- /out --> s.

## How sure

- **Direction: medium.** The closed form and the solver agree at 3.5 m. The −50% loss holds in every car, rear model and bias. Against this: no transient, steer camber, compliance steer or aligning moment, and the inner-rear tire in the LSD cells runs past its peak slip ratio where the ellipse tire model is not valid.
- **Size: low.** The grip scale, the LLTD and the rear model are not validated, and together they move the 3.5 m pro gain from large to near zero. The robust region, not a single percentage, is the result.

The definitions, the operating map, the linkage, the lap reference, the steps
before design freeze and the inputs are in [details.md](details.md).
