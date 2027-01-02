# <!-- out:readme.json#question -->Which Ackermann is best for the 2027 car: pro, parallel or anti?<!-- /out -->

- **Answer:** <!-- out:readme.json#answer -->Pro-Ackermann. These laws stay good: +50%, +75%, Front V34<!-- /out -->
- **Can it decide?** No, screening only. It gives the front hardpoints a direction and a range to aim for, not a percentage to build. The grip scale is not validated. The roll stiffness split (LLTD), the brake bias and the differential are assumptions. The tire file is a fit of another compound than the R20 that the car runs. The rear suspension and the wheelbase are from Orion. See [what to settle first](#what-to-settle-first).
- **Date:** <!-- out:provenance.json#utc|.10 -->2026-10-11<!-- /out -->
- **Ran on:** Orion with the Front V34 front and the 2027 mass estimate (`vehicle.yml` <!-- out:provenance.json#vehicle/sha256|.12 -->3ab02bbf3e57<!-- /out -->), BobSim <!-- out:provenance.json#bobsim/sha|.12 -->4da577af1b04<!-- /out -->, BobLib <!-- out:provenance.json#boblib/sha|.12 -->2777aa57be4c<!-- /out --> (the pin of that BobSim)
- **Checks passed:** <!-- out:readme.json#checks -->no envelope has a gap at a design radius; every lap converges; a lap on an 8 m circle takes the time of a hand calculation<!-- /out -->

The Front V34 hardpoints give only the front track, one of the laws and the
steering lock. `2027_FrontV43.shk` (SVN r11810) supersedes them, so check
the lock again on the new front.

The study did not run again on Front V43 or on a newer BobSim, which changed
the corner solver and other modules that it uses
([the changes](../../docs/bobsim.md#what-changed-in-bobsim-from-4da577a-to-fe03bab)).
`run.py` works on BobSim `c3af773`. Its lap inputs are now in `study.yml`, with
the values of this run, because BobSim removed one of them.

**This run used a tire of the wrong compound.** The car runs Hoosier R20
tires. The earlier tire file, at a grip scale of 0.623, was a fit of another
compound in the same size. Do not use the percentages on this page, or the
list of laws in the answer, for the car until the study runs again on an R20
tire. The committed car now loads a synthetic placeholder tire, so do not replace this record
with a run on it. `study.yml` now holds the peak friction of the road, and
`run.py` calculates the grip scale of the tire that it loads. To run again
on a team tire, use a [private tire](../../../vehicle/private/README.md)
and a variant (`V=<name>`).

## Why

- **Pro, not anti.** Every variant, rear model and brake bias keeps −50% out of the robust region. Its worst case is the 3.5 m steady cell, where it loses <!-- out:readme.json#anti50_apex_3p5|.1f -->−12.4<!-- /out -->% of grip against parallel steer and <!-- out:readme.json#lsd_anti50_apex_3p5|.1f -->−18.0<!-- /out -->% with the LSD.
- **The top is flat.** The robust region holds the laws whose worst shortfall over every design condition is within 0.5 points of the best. Choosing inside it is a packaging and steering-feel decision, not a grip decision.
- **Without the 3.5 m cells,** the laws that stay good are <!-- out:readme.json#robust_laws_beyond_3p5 -->+50%, Front V34<!-- /out -->.
- **Fast corners tie.** Every law is within 0.5% of parallel at 11 m and 15 m. The hairpins decide the direction.
- **Lock is the real gate, at low speed.** At the powered grip limit Front V34 reaches a 3.5 m hairpin with 0.6° of steer to spare. Below the limit the rear does not slide, so the car needs more steer, and its tightest CG radius at walking pace is <!-- out:readme.json#min_radius_low_speed_m|.2f -->3.83<!-- /out --> m against <!-- out:readme.json#rule_hairpin_radius_m|.2f -->3.67<!-- /out --> m for a rule-minimum hairpin. Fix that before the Ackermann value.
- **Fix lock with rack travel or a shorter arm,** not with less Ackermann. An anti law needs more lock for the same hairpin.
- **Lap time is a reference.** These laws tie parallel steer: <!-- out:readme.json#lap_tied_laws -->-25%, +25%, +50%, Front V34<!-- /out -->. They are inside the <!-- out:readme.json#convergence_band_ms|.0f -->24<!-- /out --> ms lap grid band. +75% and +100% lose 25 to 46 ms, spread over the fast corners where they give up 0.2% to 0.3% of grip. −50% loses <!-- out:readme.json#anti50_lap_s|+.3f -->+0.064<!-- /out --> s.

## Which laws stay good

Ackermann % is `100 · (cot δ_outer − cot δ_inner) · L / t`, with roadwheel
steer δ, wheelbase L and front track t. Positive is pro, zero is parallel steer
and negative is anti. Shortfall is the lateral grip that a law gives up against
the best law in the same condition. The binding condition is the car, corner
radius and braking or drive level that gives the worst shortfall. LKY is the
tire cornering stiffness scale.

<!-- out:robust.md -->

| Option | Worst shortfall | Binding condition | In region, 0.5 pt | In region, 1 pt | Worst beyond 3.5 m | In region beyond 3.5 m, 0.5 pt |
| ------ | --------------- | ----------------- | ----------------- | --------------- | ------------------ | ------------------------------ |
| +50% | 4.5% | grip 0.75, brakes 0.65, 3.5 m, 0.6 g braking | yes | yes | 2.9% | yes |
| Front V34 | 4.6% | grip 0.75, brakes 0.65, 3.5 m, 0.6 g braking | yes | yes | 2.9% | yes |
| +75% | 5.0% | LKY 0.62, brakes 0.65, 3.5 m, 0.6 g braking | yes | yes | 3.9% | no |
| +100% | 6.0% | LKY 0.62, brakes 0.65, 3.5 m, 0.6 g braking | no | no | 4.7% | no |
| +25% | 8.1% | LLTD -0.10, open, 3.5 m, 0.6 g drive | no | no | 3.6% | no |
| +0% | 12.3% | grip 0.623, open, 3.5 m, 0.6 g drive | no | no | 5.8% | no |
| -25% | 18.5% | grip 0.623, LSD, 3.5 m, steady | no | no | 9.8% | no |
| -50% | 27.7% | grip 0.623, LSD, 3.5 m, steady | no | no | 14.7% | no |

<!-- /out -->

## How sure

- **Direction: medium.** The closed form and the solver agree at 3.5 m. The −50% loss holds in every car, rear model and bias. Against this: no transient, steer camber, compliance steer or aligning moment, and the inner-rear tire in the LSD cells runs past its peak slip ratio where the ellipse tire model is not valid.
- **Size: low.** The grip scale, the LLTD and the rear model are not validated, and together they move the 3.5 m pro gain from large to near zero. The robust region, not a single percentage, is the result.
- **The inputs that move it.** LLTD is <!-- out:readme.json#lltd_front_pct|.1f -->34.4<!-- /out -->% front, balanced at 15 m with parallel steer and not measured. The grip scale of <!-- out:readme.json#mu_nominal -->0.623<!-- /out --> is not validated. The brake bias (65%, and 84% as a second case) and the planned LSD have no part data. `study.yml` has each value and its source.

## What to settle first

The first two are inputs to the answer. The others check a finished front.

1. **Roll stiffness split.** Measure the installed bar rates and rerun at that LLTD. It moves the result the most.
2. **Brake bias and differential.** Get the 2027 hydraulic bias and the diff preload and ramps. Log rear wheel speeds in 3.5 to 8 m corners to see whether the axle locks.
3. **Lock.** Add rack travel or shorten the arm until the rule-minimum hairpin fits. Confirm the rack stop and measure the steering curves on turn plates.
4. **A/B on track.** Compare two linkages with the same static toe at 3.5 and 4.5 m: steer gradient, yaw rate, lateral g and wheel speeds, A-B-A order, several runs, accept only differences above the run-to-run scatter.
5. **Geometry.** `study.yml` holds a copy of the Front V34 hardpoints. Copy any `.shk` change into it.

The operating map, the linkage options, the toe, bias and lap tables and the
method are in
[the full version of 2026-10-11](https://github.com/LonghornRacingElectric/lhre/blob/78d11447a412678ed95a48d1193babcd00d584fd/simulation/studies/front-ackermann/README.md),
from the same run.
