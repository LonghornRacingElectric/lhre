#!/usr/bin/env bash
# The runs behind the README, in the order they ran. Each line is one
# run.sh call; repeats share a label. Usage, from the repo root:
#   autonomy/testing/2026-12-03-fmu-realtime/campaign.sh PHASE
# with PHASE check, check-exporter, main, combos, errdom, physics, trace, tune, split,
# final, solver, jac or stepsteer. Progress goes to stdout.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
R="$HERE/run.sh"
say() { echo "$(date -Is) $*"; }
LOGS=${DATA:-$HERE/../../../simulation/out/fmu-realtime}/logs
mkdir -p "$LOGS"
# A failed run is logged and the campaign goes on; its log is in $LOGS.
run() {
    say "start $*"
    if "$R" "$@" > "$LOGS/$2.$(date +%s).log" 2>&1; then say "done $1 $2"; else say "FAILED $*"; fi
}

case $1 in
check)
    # The lab build with no switch must drive exactly like the FMU as built.
    SECONDS_SIM=8 run shipped check-shipped zoh 1e-6
    SECONDS_SIM=8 run bench check-lab zoh 1e-6
    SECONDS_SIM=8 run bench check-errdom zoh 1e-6 LHR_ERRDOM=1
    SECONDS_SIM=8 run bench check-ramp steer_ramp 1e-6 LHR_INPUT_RAMP=1
    SECONDS_SIM=8 run bench check-fine steer_fine 1e-6
    SECONDS_SIM=8 run bench check-reuse zoh 1e-6 LHR_LS_REUSE=1
    ;;
check-exporter)
    # Each FMU that the BobLib branch builds must drive exactly like the lab
    # build with the matching switches.
    reuse=(LHR_LS_REUSE=1 LHR_LS_MINSIZE=2 LHR_LS_STALE=8)
    SECONDS_SIM=8 LAB=exporter2 run bench check-exporter2 zoh 1e-6
    SECONDS_SIM=8 LAB=lab3 run bench check-lab3-reuse zoh 1e-6 "${reuse[@]}"
    SECONDS_SIM=8 LAB=exporter3 run bench check-exporter3 zoh 1e-6
    SECONDS_SIM=8 LAB=lab3 run bench check-lab3-jac500 zoh 1e-6 "${reuse[@]}" LHR_JACFREQ=500
    ;;
main)
    # Interleaved so drift lands on every variant alike.
    for _ in 1 2; do
        run bench zoh-1e-6 zoh 1e-6
        run bench zoh-1e-5 zoh 1e-5
        run bench steer_ramp-1e-6 steer_ramp 1e-6 LHR_INPUT_RAMP=1
        run bench pedal_foh-1e-6 pedal_foh 1e-6 LHR_INPUT_RAMP=1
        run bench both_foh-1e-6 both_foh 1e-6 LHR_INPUT_RAMP=1
        run bench reuse-zoh-1e-6 zoh 1e-6 LHR_LS_REUSE=1
        run bench reinit-zoh-1e-6 zoh 1e-6 LHR_REINIT_INPUT=1
    done
    run bench zoh-1e-7 zoh 1e-7
    run bench steer_fine-1e-6 steer_fine 1e-6
    run bench steer_lag-1e-6 steer_lag 1e-6
    ;;
combos)
    for _ in 1 2; do
        run bench reuse-steer_ramp-1e-6 steer_ramp 1e-6 LHR_LS_REUSE=1 LHR_INPUT_RAMP=1
        run bench reuse-zoh-1e-5 zoh 1e-5 LHR_LS_REUSE=1
        run bench reuse-steer_ramp-1e-5 steer_ramp 1e-5 LHR_LS_REUSE=1 LHR_INPUT_RAMP=1
        run bench reuse-reinit-zoh-1e-6 zoh 1e-6 LHR_LS_REUSE=1 LHR_REINIT_INPUT=1
    done
    ;;
errdom)
    run bench errdom-zoh-1e-6 zoh 1e-6 LHR_ERRDOM=1
    run bench errdom-steer_ramp-1e-6 steer_ramp 1e-6 LHR_ERRDOM=1 LHR_INPUT_RAMP=1
    ;;
physics)
    # Physics proposals: they change the plant and need sign-off. Each sets a
    # run-time parameter of the FMU as built, so no rebuild is needed.
    for _ in 1 2; do
        run bench tau5ms-zoh-1e-6 zoh 1e-6 set:pVehicle.motor.tau_tau=0.005
        run bench tau10ms-zoh-1e-6 zoh 1e-6 set:pVehicle.motor.tau_tau=0.01
        run bench steer20hz-zoh-1e-6 zoh 1e-6 set:steeringFilterFrequency=20
    done
    ;;
trace)
    # Which linear systems fall back to a fresh solve, on the second lab build.
    LAB=lab2 SECONDS_SIM=8 run bench trace-reuse-zoh-1e-6 zoh 1e-6 LHR_LS_REUSE=1 LHR_LS_TRACE=1
    LAB=lab2 SECONDS_SIM=8 run bench trace-floor-zoh-1e-6 zoh 1e-6 LHR_LS_REUSE=1 LHR_LS_TRACE=1 \
        LHR_LS_FLOOR=1e-10
    ;;
split)
    # The fourth corner of the per-channel split: steering ramps over the
    # whole step, pedals jump.
    for _ in 1 2; do
        run bench steer_foh-1e-6 steer_foh 1e-6 LHR_INPUT_RAMP=1
    done
    ;;
final)
    # The headline numbers, with nothing else running on the machine: the
    # FMUs that the BobLib branch's two commits build (exporter2: LU reuse,
    # exporter3: and the Jacobian age) against the FMU as built, interleaved,
    # three times each.
    for _ in 1 2 3; do
        run shipped final-shipped-zoh-1e-6 zoh 1e-6
        LAB=exporter2 run bench final-reuse-zoh-1e-6 zoh 1e-6
        LAB=exporter3 run bench final-boblib-zoh-1e-6 zoh 1e-6
        LAB=exporter3 run bench final-boblib-zoh-1e-5 zoh 1e-5
    done
    ;;
solver)
    # CVODE's own settings, which keep its error control, on top of LU reuse
    # as the BobLib branch does it (third lab build).
    reuse=(LHR_LS_REUSE=1 LHR_LS_MINSIZE=2 LHR_LS_STALE=8)
    LAB=lab3 run bench solver-base-zoh-1e-6 zoh 1e-6 "${reuse[@]}"
    LAB=lab3 run bench solver-stald-zoh-1e-6 zoh 1e-6 "${reuse[@]}" LHR_STALD=1
    LAB=lab3 run bench solver-maxord3-zoh-1e-6 zoh 1e-6 "${reuse[@]}" LHR_MAXORD=3
    LAB=lab3 run bench solver-jac200-zoh-1e-6 zoh 1e-6 "${reuse[@]}" LHR_JACFREQ=200
    LAB=lab3 run bench solver-base-zoh-1e-6 zoh 1e-6 "${reuse[@]}"
    ;;
stepsteer)
    # Where the rate limit binds: the brake profile's 0.3 rad road-wheel steps
    # at 5 s and 7 s, before its stops. steer_fine is the reference.
    for _ in 1 2; do
        PROFILE=brake SECONDS_SIM=12 run bench step-zoh zoh 1e-6
        PROFILE=brake SECONDS_SIM=12 run bench step-steer_ramp steer_ramp 1e-6 LHR_INPUT_RAMP=1
    done
    PROFILE=brake SECONDS_SIM=12 run bench step-steer_fine steer_fine 1e-6
    ;;
jac)
    # How many CVODE steps may pass between Jacobian rebuilds (OpenModelica
    # leaves CVODE's default of 51), on top of LU reuse as the BobLib branch
    # does it. CVODE still rebuilds the Jacobian when Newton fails to converge.
    reuse=(LHR_LS_REUSE=1 LHR_LS_MINSIZE=2 LHR_LS_STALE=8)
    for _ in 1 2; do
        for n in 51 100 200 500 1000; do
            LAB=lab3 run bench "jac$n-zoh-1e-6" zoh 1e-6 "${reuse[@]}" "LHR_JACFREQ=$n"
        done
    done
    ;;
tune)
    # When to factor afresh: after a refinement of more than k passes. Only
    # systems of two or more unknowns, on the third lab build.
    for k in 3 4 5 8; do
        LAB=lab3 run bench "tune-stale$k-zoh-1e-6" zoh 1e-6 LHR_LS_REUSE=1 LHR_LS_TRACE=1 \
            LHR_LS_MINSIZE=2 "LHR_LS_STALE=$k"
    done
    ;;
*)
    echo "usage: $0 check | main | combos | errdom | physics | trace | tune | split | final | solver | jac | stepsteer" >&2
    exit 2
    ;;
esac
