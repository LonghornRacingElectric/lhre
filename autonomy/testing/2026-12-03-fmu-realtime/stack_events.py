"""Count the state events that one FMU finds on a replayed drive.

    python3 stack_events.py FMU COMMANDS.csv [--seconds 30]

Replays COMMANDS.csv's commands into FMU at tolerance 1e-6, as
stack_replay.py does, with the FMU's debug log on. Prints the number of
event indicators, the state events that CVODE located inside a step and the
event updates. The log costs time, so do not read the timing of this run.
"""

import argparse
import csv

from fmpy import extract, read_model_description
from fmpy.fmi2 import (FMU2Slave, calloc, fmi2CallbackAllocateMemoryTYPE,
                       fmi2CallbackFreeMemoryTYPE, fmi2CallbackFunctions,
                       fmi2CallbackLoggerTYPE, free)

DT = 0.02
INPUTS = ('steeringAngleCommand', 'acceleratorPedalCommand', 'brakePedalCommand')
COUNTED = {'state events': '##CVODE## state event at time',
           'event updates': 'internalEventUpdate: Start Event Update'}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('fmu')
    parser.add_argument('commands')
    parser.add_argument('--seconds', type=float, default=30.)
    args = parser.parse_args()
    counts = dict.fromkeys(COUNTED, 0)
    counting = False

    def log(env, name, status, category, message):
        if counting:
            text = message.decode(errors='replace')
            for key, marker in COUNTED.items():
                counts[key] += marker in text

    callbacks = fmi2CallbackFunctions()
    callbacks.logger = fmi2CallbackLoggerTYPE(log)
    callbacks.allocateMemory = fmi2CallbackAllocateMemoryTYPE(calloc)
    callbacks.freeMemory = fmi2CallbackFreeMemoryTYPE(free)
    model = read_model_description(args.fmu)
    refs = {v.name: v.valueReference for v in model.modelVariables}
    fmu = FMU2Slave(guid=model.guid, unzipDirectory=extract(args.fmu),
                    modelIdentifier=model.coSimulation.modelIdentifier, instanceName='events')
    fmu.instantiate(callbacks=callbacks, loggingOn=True)
    fmu.setDebugLogging(True, ['logAll'])
    fmu.setupExperiment(startTime=0., tolerance=1e-6)
    fmu.enterInitializationMode()
    fmu.exitInitializationMode()
    with open(args.commands) as f:
        rows = list(csv.DictReader(f))[:round(args.seconds / DT)]
    counting = True
    t = 0.
    for r in rows:
        fmu.setReal([refs[n] for n in INPUTS], [float(r['handwheel']), float(r['accel']), float(r['brake'])])
        fmu.doStep(currentCommunicationPoint=t, communicationStepSize=DT)
        t += DT
    fmu.terminate()
    fmu.freeInstance()
    print(f'{args.fmu}: {model.numberOfEventIndicators} event indicators, '
          f"{counts['state events']} state events and {counts['event updates']} event "
          f'updates in {len(rows) * DT:g} s')


if __name__ == '__main__':
    main()
