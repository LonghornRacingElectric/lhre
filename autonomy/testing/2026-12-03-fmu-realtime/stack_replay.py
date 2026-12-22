"""Replay one bench run's commands into another FMU: time it and record its outputs.

    python3 stack_replay.py COMMANDS.csv FMU OUT.csv [--tolerance 1e-6] [--seconds 30]

COMMANDS.csv is a realtime_bench.py run. Its handwheel, accelerator and brake
columns go to the FMU's three driver inputs, held over each 20 ms step, open
loop. This checks the BobLib stack (#79, #80, #81) on equal terms: the same
commands, the stock OpenModelica runtime, the same tolerance. OUT.csv has one
row per step: time, wall and CPU time of fmi2DoStep, and the outputs the FMU
has from rearX, rearY, rearYaw, vehicleSpeed and yawVel.
"""

import argparse
import csv
from pathlib import Path
import time

INPUTS = ('steeringAngleCommand', 'acceleratorPedalCommand', 'brakePedalCommand')
OUTPUTS = ('rearX', 'rearY', 'rearYaw', 'vehicleSpeed', 'yawVel')
DT = 0.02


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('commands', type=Path)
    parser.add_argument('fmu', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--tolerance', type=float, default=1e-6)
    parser.add_argument('--seconds', type=float, default=30.)
    args = parser.parse_args()

    from fmpy import extract, read_model_description
    from fmpy.fmi2 import FMU2Slave
    with open(args.commands) as f:
        commands = [(float(r['handwheel']), float(r['accel']), float(r['brake']))
                    for r in csv.DictReader(f)]
    commands = commands[:round(args.seconds / DT)]
    description = read_model_description(str(args.fmu))
    refs = {v.name: v.valueReference for v in description.modelVariables}
    outputs = [n for n in OUTPUTS if n in refs]
    slave = FMU2Slave(guid=description.guid, unzipDirectory=extract(str(args.fmu)),
                      modelIdentifier=description.coSimulation.modelIdentifier,
                      instanceName='replay')
    slave.instantiate()
    slave.setupExperiment(startTime=0., tolerance=args.tolerance)
    slave.enterInitializationMode()
    slave.setReal([refs[n] for n in INPUTS], [0., 0., 0.])
    slave.exitInitializationMode()
    t = 0.
    begin = time.perf_counter()
    with open(args.out, 'w', newline='') as out:
        w = csv.writer(out, lineterminator='\n')
        w.writerow(['t', 'fmu_ms', 'fmu_cpu_ms', *outputs])
        for c in commands:
            slave.setReal([refs[n] for n in INPUTS], list(c))
            wall, cpu = time.perf_counter(), time.thread_time()
            status = slave.doStep(currentCommunicationPoint=t, communicationStepSize=DT)
            wall, cpu = time.perf_counter() - wall, time.thread_time() - cpu
            if status not in (None, 0, 1):
                raise RuntimeError(f'step at {t:.2f} s failed with status {status}')
            t += DT
            w.writerow([f'{t:.2f}', f'{wall * 1e3:.3f}', f'{cpu * 1e3:.3f}',
                        *(f'{v:.12g}' for v in slave.getReal([refs[n] for n in outputs]))])
    slave.terminate()
    slave.freeInstance()
    print(f'{args.fmu}: {len(commands)} steps in {time.perf_counter() - begin:.1f} s')


if __name__ == '__main__':
    main()
