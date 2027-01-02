# Private tire

Put one private tire file here, with any name that ends in `.tir`. Git
ignores it, so it stays on your machine. Ask the vehicle dynamics lead
for the team's file. The car runs Hoosier 16.0x7.5-10 R20 tires, so check
that the file is a fit of that compound. Results from before 2027 used a fit
of another compound.

The committed car uses the synthetic example tire in BobSim. It is a
public placeholder with no measured data. It is good for checks that a
simulation runs. Do not use it for lap time, grip limits or setup choices.

## What uses it

| Command, from `simulation/` | Tire |
| --- | --- |
| `make car T=<target>` | The private tire when this folder has one, or else the synthetic tire |
| `make study S=<name> V=<variant>` | The same |
| `make study S=<name>` | The synthetic tire, because you commit the record |
| `make fmu`, `make fmu-legacy`, `make test`, CI | The synthetic tire |
| An autonomy run on an FMU | The synthetic tire. Add `fmu_private_tire:=true` for the [private tire](../../autonomy/ros2/src/lhr_sim_fmu/README.md#private-tire) |
| `python -m beamng.generator` | The synthetic tire. Add `--vehicle out/private-tire/vehicle.yml` for the private tire |

`TIRE=private` and `TIRE=synthetic` select a tire for `make car` and for a
study variant. `make private-tire` writes only the car copy,
`out/private-tire/vehicle.yml`, with its bundle. `make car`, `make study` and
`make check-vehicle` print the tire that they load. BeamNG does not.
The `make car` folder of a private tire ends in `--private-tire`. A study
variant writes to `out/<name>--<variant>/`, as with any tire.

## Limits

- Do not share the outputs of a private run: `out/`, generated Modelica
  records, compiled models and BeamNG mods hold numbers from the tire file.
  Also do not share the bags, metrics and logs of an autonomy run.
- A grip scale belongs to one tire. lhre records the peak friction of a
  surface instead, and each tool calculates the scale for the tire that
  it loads.
- The file name must differ from each tire in `bobsim/vehicle/tires/`. At
  this pin, BobSim's Lite targets (`lap-eval*`, `envelope-*`,
  `opt-envelope`) look for the name in that folder only. With the same name
  they would run on the synthetic tire, so `make` refuses it.
- The Lite targets cannot load a private tire yet. They stop with a missing
  file. They also do not run on our car yet for
  [other reasons](../../simulation/docs/bobsim.md#the-lite-tier). The
  standard evaluations, the FourPost targets and the studies load it.
- Two `.tir` files here are an error, because the tool cannot know which
  one you want.
