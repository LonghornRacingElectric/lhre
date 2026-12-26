# FMU tests

Run `colcon test --packages-select lhr_sim_fmu --return-code-on-test-failure`
from the built ROS workspace. Contract cases cover rejected/nonfinite native
steps, resource release, map transforms, bounded driver pedals, provenance
mismatches and incompatible FMI versions/types/units. A ROS failure case
checks that rejected physics cannot publish time or odometry. External-clock
cases check fixed-step timestamps, pauses, duplicate samples and rewind rejection.
Provenance tests build the identity of the real car with BobSim. An FMU from
another BobSim commit loads when the car is the same. A changed car, tire,
damper, wrapper, BobLib commit or compiler is refused. They force Git's
different-owner check, and a failed Git read keeps its diagnostic.

`test_car.py` pins the size and the steering curve that `FmuPlant` reads from
BobSim, on `vehicle.yml`. It needs the BobSim checkout and no FMU. A change of
more than 1 µm of rack travel at any of its angles fails it.

`test_brakes.py` pins the brake model
([#199](https://github.com/LonghornRacingElectric/lhre/issues/199)). A
point mass that obeys only the FMU's pedal contract shows that an 8 m/s
speed error brakes at the regen cap, not at the error, and that the EBS
coasts through its reaction, then never decelerates below the 6 m/s² floor,
stops within the fault matrix's distance, and ignores the controller. The
spring torque stays fixed: a sizing that misses mass by up to the 5%
margin still meets the floor, and one that misses more falls under it
instead of being corrected. Loop cases cover each
trigger, the armed-state rule, a dead `mission_manager`, the reset and a
safety-off run. Node cases run the real `SimFmu` with an injected plant
through a lost heartbeat, a latch and a clean 41 s run with no EBS. One
runs it on the point mass with a hung `safety_node`: the heartbeat stops,
`mission_manager` keeps publishing `DRIVING` at 10 Hz, and the spring brake
still applies after the coast.

`test_native_fmu.py` skips unless `LHR_TEST_FMU` names the built artifact.
When set, it executes the actual model through wait, launch, both turn
directions, braking and relaunch. It checks the axle midpoint and compiled
canonical aero references and front brake bias, which differ from the upstream default car.
Its brake case checks the regen cap and the EBS floor and stop distance on
the compiled car, which is the check on the mass and torque sizing. Then it
holds the car on the spring brake for 4 s at standstill: every step must be
accepted and the car must stay under 0.5 m/s.
The aero test sets up its own import path and can run alone with `-k aero`.
There is no fallback or substitute native model. See the
[package guide](../README.md) for the artifact build and known upstream limits.

`test_timing_report.py` rejects missing streams, unmeasured gate speeds and
pose-age violations. Slow compute steps pass only when observed age stays
below one LiDAR frame.
