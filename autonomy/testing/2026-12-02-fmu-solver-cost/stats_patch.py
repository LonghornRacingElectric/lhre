"""Add per-call CVODE counters to an unpacked OrionFMI's runtime sources.

    python3 stats_patch.py <unpacked FMU>/sources

After every CVode call inside fmi2DoStep, the patched runtime appends one row
to the file named by LHR_CVODE_STATS (nothing when it is unset): the call's
start and end time, whether CVODE was reinitialized first, and how much of
each counter the call used (steps, right-hand side evaluations, Jacobian
evaluations and the evaluations they cost, error test and convergence
failures). CVodeReInit zeroes CVODE's counters, so a reinit restarts the
differences. Like BobLib's exporter edits, each edit must match exactly once.
"""

from pathlib import Path
import sys

RECORD = r'''/* lhre solver-cost test: per-call CVODE counters, written only when
   LHR_CVODE_STATS names a file. */
#include <stdio.h>
#include <stdlib.h>
static void lhrRecordStats(void *mem, double tStart, double tEnd, int flag, int reinit)
{
  static FILE *out = NULL;
  static int opened = 0;
  static long int prev[8];
  long int now[8];
  int i;
  if (!opened)
  {
    const char *path = getenv("LHR_CVODE_STATS");
    opened = 1;
    out = path ? fopen(path, "w") : NULL;
    if (out)
      fprintf(out, "t_start,t_end,flag,reinit,steps,rhs,lin_setups,jac,rhs_jac,"
                   "err_fails,nl_iters,nl_fails\n");
  }
  if (!out)
    return;
  CVodeGetNumSteps(mem, &now[0]);
  CVodeGetNumRhsEvals(mem, &now[1]);
  CVodeGetNumLinSolvSetups(mem, &now[2]);
  CVodeGetNumJacEvals(mem, &now[3]);
  CVodeGetNumLinRhsEvals(mem, &now[4]);
  CVodeGetNumErrTestFails(mem, &now[5]);
  CVodeGetNumNonlinSolvIters(mem, &now[6]);
  CVodeGetNumNonlinSolvConvFails(mem, &now[7]);
  if (reinit)
    for (i = 0; i < 8; i++)
      prev[i] = 0;
  fprintf(out, "%.9g,%.9g,%d,%d", tStart, tEnd, flag, reinit);
  for (i = 0; i < 8; i++)
  {
    fprintf(out, ",%ld", now[i] - prev[i]);
    prev[i] = now[i];
  }
  fprintf(out, "\n");
  fflush(out);
}

'''

EDITS = (
    ('int cvode_solver_fmi_step(ModelInstance *comp, double tNext, double* states)\n'
     '{\n'
     '  DATA* data = comp->fmuData;\n',
     RECORD +
     'int cvode_solver_fmi_step(ModelInstance *comp, double tNext, double* states)\n'
     '{\n'
     '  DATA* data = comp->fmuData;\n'),
    ('  if (solverInfo->didEventStep || !cvodeData->isInitialized)'
     '    // TODO Save if we have had an event\n'
     '  {\n'
     '    cvode_solver_reinit(data, threadData, solverInfo, cvodeData);\n',
     '  int lhrReinit = 0;\n'
     '  double lhrStart = solverInfo->currentTime;\n'
     '  if (solverInfo->didEventStep || !cvodeData->isInitialized)'
     '    // TODO Save if we have had an event\n'
     '  {\n'
     '    lhrReinit = 1;\n'
     '    cvode_solver_reinit(data, threadData, solverInfo, cvodeData);\n'),
    ('               &(solverInfo->currentTime),\n'
     '               CV_NORMAL);\n',
     '               &(solverInfo->currentTime),\n'
     '               CV_NORMAL);\n'
     '  lhrRecordStats(cvodeData->cvode_mem, lhrStart, solverInfo->currentTime, flag,'
     ' lhrReinit);\n'),
)


def main(sources):
    path = Path(sources) / 'simulation' / 'solver' / 'cvode_solver.c'
    text = path.read_text()
    for old, new in EDITS:
        count = text.count(old)
        if count != 1:
            raise SystemExit(f'{path}: expected one match, found {count}:\n{old}')
        text = text.replace(old, new)
    path.write_text(text)
    print(f'patched {path}')


if __name__ == '__main__':
    main(sys.argv[1])
