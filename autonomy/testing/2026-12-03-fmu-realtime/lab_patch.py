"""Add the real-time test's runtime switches to an unpacked OrionFMI's sources.

    python3 lab_patch.py <unpacked FMU>/sources

Every edit is off until its environment variable turns it on, so one rebuilt
binary runs every variant, and with no variable set it computes what the
shipped FMU computes:

  LHR_CVODE_STATS=<file>  one row per CVode call: the call's CVODE counters
                          (as ../2026-12-02-fmu-solver-cost/stats_patch.py)
                          and the linear-system counters below
  LHR_INPUT_RAMP=1        apply fmi2SetRealInputDerivatives inside every
                          right-hand side and root evaluation of the step, as
                          FMI 2.0 asks of an FMU that declares
                          canInterpolateInputs. The shipped runtime applies them
                          only at the ends of each CVode call
  LHR_LS_REUSE=1          keep the LU factors of each torn linear system's
                          matrix and, from the system's last solution, refine
                          against the true residual until the update is below LHR_LS_RTOL
                          (default 1e-12) times the solution. A system that
                          does not contract by half per pass gets a new
                          matrix, as the shipped runtime computes every call
  LHR_LS_MINSIZE=<n>, LHR_LS_RATIO=<r>, LHR_LS_SKIP=<n>, LHR_LS_FLOOR=<f>
                          tune the reuse: only systems of n or more unknowns,
                          a pass must shrink the update to r times the last
                          (default 0.5), skip reuse for n calls after a
                          fallback, accept a stalled update below f times the
                          solution (default 0: never)
  LHR_LS_STALE=<k>        factor afresh at the next call after a refinement
                          that needed more than k passes (default 3)
  LHR_LS_TRACE=<file>     write per linear system, at exit: size, fresh
                          solves, reuse attempts, converged, stalled, stalled
                          below 1e-10 times the solution, residual evaluations,
                          and refinements that converged after 1 to 8 passes
  LHR_REINIT_INPUT=1      restart CVODE at the start of a step whose inputs
                          changed
  LHR_STALD=1, LHR_MAXORD=<q>, LHR_JACFREQ=<n>, LHR_LSFREQ=<n>, LHR_NLCONV=<c>
                          set CVODE's BDF stability limit detection, maximum
                          order, steps between Jacobians and between linear
                          solver setups, and Newton convergence coefficient
                          (OpenModelica leaves them at CVODE's defaults: off,
                          5, 51, 20 and 0.1)
  LHR_ERRDOM=<file>       step with CV_ONE_STEP to the same stop time and
                          write, for each accepted internal step, its size,
                          order and the state whose weighted local error is
                          largest

Like BobLib's exporter edits, each edit must match exactly once.
"""

from pathlib import Path
import sys

CVODE = 'simulation/solver/cvode_solver.c'
INTERFACE = 'fmi-export/fmu2_model_interface.c'
LAPACK = 'simulation/solver/linearSolverLapack.c'
LAPACK_H = 'simulation/solver/linearSolverLapack.h'

CVODE_HEAD = r'''/* lhre real-time test: environment switches, all off by default. */
#include <stdio.h>
#include <stdlib.h>
extern long int lhrLsReuse, lhrLsFresh, lhrLsResid, lhrLsFallback;
static void lhrRecordStats(void *mem, double tStart, double tEnd, int flag, int reinit)
{
  static FILE *out = NULL;
  static int opened = 0;
  static long int prev[12];
  long int now[12];
  int i;
  if (!opened)
  {
    const char *path = getenv("LHR_CVODE_STATS");
    opened = 1;
    out = path ? fopen(path, "w") : NULL;
    if (out)
      fprintf(out, "t_start,t_end,flag,reinit,steps,rhs,lin_setups,jac,rhs_jac,"
                   "err_fails,nl_iters,nl_fails,ls_reuse,ls_fresh,ls_resid,ls_fallback\n");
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
  now[8] = lhrLsReuse;
  now[9] = lhrLsFresh;
  now[10] = lhrLsResid;
  now[11] = lhrLsFallback;
  fprintf(out, "%.9g,%.9g,%d,%d", tStart, tEnd, flag, reinit);
  for (i = 0; i < 12; i++)
  {
    fprintf(out, ",%ld", now[i] - prev[i]);
    prev[i] = now[i];
  }
  fprintf(out, "\n");
  fflush(out);
}

static FILE *lhrErrdomFile(void)
{
  static FILE *out = NULL;
  static int opened = 0;
  if (!opened)
  {
    const char *path = getenv("LHR_ERRDOM");
    opened = 1;
    out = path ? fopen(path, "w") : NULL;
    if (out)
      fprintf(out, "t,h,order,state,weighted_error,second_state,second_error\n");
  }
  return out;
}

static void lhrSolverOptions(void *mem)
{
  static void *done = NULL;
  const char *e;
  if (done == mem)
    return;
  done = mem;
  if ((e = getenv("LHR_STALD")) && e[0] == '1')
    CVodeSetStabLimDet(mem, 1);
  if ((e = getenv("LHR_MAXORD")))
    CVodeSetMaxOrd(mem, atoi(e));
  if ((e = getenv("LHR_JACFREQ")))
    CVodeSetJacEvalFrequency(mem, atol(e));
  if ((e = getenv("LHR_LSFREQ")))
    CVodeSetLSetupFrequency(mem, atol(e));
  if ((e = getenv("LHR_NLCONV")))
    CVodeSetNonlinConvCoef(mem, atof(e));
}

static int lhrOneStepLoop(void *mem, double tNext, N_Vector y, double *tOut, FILE *out)
{
  static N_Vector ele = NULL, ewt = NULL;
  int flag;
  if (!ele)
  {
    ele = N_VClone(y);
    ewt = N_VClone(y);
  }
  do
  {
    long int i, n = NV_LENGTH_S(y), first = -1, second = -1;
    double best = -1, next = -1, h = 0;
    int q = 0;
    flag = CVode(mem, tNext, y, tOut, CV_ONE_STEP);
    if (flag < 0)
      break;
    CVodeGetEstLocalErrors(mem, ele);
    CVodeGetErrWeights(mem, ewt);
    CVodeGetLastStep(mem, &h);
    CVodeGetLastOrder(mem, &q);
    for (i = 0; i < n; i++)
    {
      double e = fabs(NV_Ith_S(ele, i) * NV_Ith_S(ewt, i));
      if (e > best)
      {
        next = best;
        second = first;
        best = e;
        first = i;
      }
      else if (e > next)
      {
        next = e;
        second = i;
      }
    }
    fprintf(out, "%.12g,%.6g,%d,%ld,%.4g,%ld,%.4g\n", *tOut, h, q, first, best, second, next);
  } while (flag == CV_SUCCESS && *tOut < tNext);
  return flag;
}

'''

INTERFACE_HEAD = r'''/* lhre real-time test: apply input derivatives inside the step (LHR_INPUT_RAMP),
   restart CVODE on changed inputs (LHR_REINIT_INPUT). */
#include <stdlib.h>
extern void (*lhrInputHook)(double time);
static ModelInstance *lhrRampComp = NULL;
static double lhrRampT0 = 0;
#if NUMBER_OF_REAL_INPUTS > 0
static double lhrRampU0[NUMBER_OF_REAL_INPUTS];
static double lhrLastU[NUMBER_OF_REAL_INPUTS];
static int lhrInputVr[NUMBER_OF_REAL_INPUTS];
static int lhrHaveLastU = 0;
#endif
static int lhrSwitch(const char *name)
{
  const char *e = getenv(name);
  return e != NULL && e[0] == '1';
}
static void lhrApplyInputs(double time)
{
#if NUMBER_OF_REAL_INPUTS > 0
  int k;
  if (lhrRampComp == NULL)
    return;
  for (k = 0; k < NUMBER_OF_REAL_INPUTS; k++)
    setReal(lhrRampComp, lhrInputVr[k],
            lhrRampU0[k] + lhrRampComp->input_real_derivative[k] * (time - lhrRampT0));
#endif
}

'''

LAPACK_HEAD = r'''/* lhre real-time test: LU reuse with refinement (LHR_LS_REUSE). */
#include <stdlib.h>
#include <math.h>
long int lhrLsReuse = 0, lhrLsFresh = 0, lhrLsResid = 0, lhrLsFallback = 0;
static int lhrLsReuseOn(void)
{
  static int on = -1;
  if (on < 0)
  {
    const char *e = getenv("LHR_LS_REUSE");
    on = e != NULL && e[0] == '1';
  }
  return on;
}
static double lhrLsRtol(void)
{
  static double rtol = -1;
  if (rtol < 0)
  {
    const char *e = getenv("LHR_LS_RTOL");
    rtol = e ? atof(e) : 1e-12;
  }
  return rtol;
}
/* An environment switch read once per call site. */
#define lhrEnv(name, fallback) __extension__({ static double v_; static int s_; \
  if (!s_) { const char *e_ = getenv(name); v_ = e_ ? atof(e_) : (fallback); s_ = 1; } v_; })
#define LHR_LS_TRACE_MAX 4096
static long int lhrTrace[LHR_LS_TRACE_MAX][16];
static int lhrTraceOn = -1;
static void lhrTraceWrite(void)
{
  FILE *out = fopen(getenv("LHR_LS_TRACE"), "w");
  int s;
  if (!out)
    return;
  fprintf(out, "system,equation,size,fresh,reuse,converged,stalled,stalled_at_floor,resid,"
               "passes1,passes2,passes3,passes4,passes5,passes6,passes7,passes8\n");
  for (s = 0; s < LHR_LS_TRACE_MAX; s++)
    if (lhrTrace[s][0] || lhrTrace[s][2] || lhrTrace[s][3])
    {
      int j;
      fprintf(out, "%d,%ld,%ld,%ld,%ld,%ld,%ld,%ld,%ld", s, lhrTrace[s][6], lhrTrace[s][7],
              lhrTrace[s][2], lhrTrace[s][3], lhrTrace[s][4], lhrTrace[s][0], lhrTrace[s][1],
              lhrTrace[s][5]);
      for (j = 8; j < 16; j++)
        fprintf(out, ",%ld", lhrTrace[s][j]);
      fprintf(out, "\n");
    }
  fclose(out);
}
static long int *lhrTraceRow(int sys, long int equation, long int size)
{
  static long int sink[16];
  if (lhrTraceOn < 0)
  {
    lhrTraceOn = getenv("LHR_LS_TRACE") != NULL;
    if (lhrTraceOn)
      atexit(lhrTraceWrite);
  }
  if (!lhrTraceOn || sys < 0 || sys >= LHR_LS_TRACE_MAX)
    return sink;
  lhrTrace[sys][6] = equation;
  lhrTrace[sys][7] = size;
  return lhrTrace[sys];
}

'''

REUSE_BLOCK = r'''  /* lhre: reuse the last LU factors and refine against the true residual */
  long int *lhrRow = lhrTraceRow(sysNumber, systemData->equationIndex, systemData->size);
  if (solverData->lhrSkip > 0)
    solverData->lhrSkip--;
  else if (1 == systemData->method && !reuseMatrixJac && lhrLsReuseOn() && solverData->lhrHaveLU
      && !solverData->lhrStale && systemData->size >= lhrEnv("LHR_LS_MINSIZE", 1))
  {
    int n = (int) systemData->size, k, converged = 0;
    char trans = 'N';
    double last = 0, ratio = lhrEnv("LHR_LS_RATIO", 0.5), accept = lhrEnv("LHR_LS_FLOOR", 0);
    lhrLsReuse++;
    lhrRow[3]++;
    memcpy(solverData->lhrSave, solverData->x->data, n * sizeof(double));
    memcpy(solverData->x->data, solverData->lhrLast, n * sizeof(double));
    for (k = 0; k < 8; k++)
    {
      double step = 0, size = 0;
      wrapper_fvec_lapack(solverData->x, solverData->b, &iflag, &resUserData, sysNumber);
      lhrLsResid++;
      lhrRow[5]++;
      dgetrs_(&trans, &n, &solverData->nrhs, solverData->A->data, &n, solverData->ipiv,
              solverData->b->data, &n, &solverData->info);
      if (solverData->info != 0)
        break;
      for (i = 0; i < n; i++)
      {
        solverData->x->data[i] += solverData->b->data[i];
        step = fmax(step, fabs(solverData->b->data[i]));
        size = fmax(size, fabs(solverData->x->data[i]));
      }
      if (step <= lhrLsRtol() * size)
      {
        converged = 1;
        break;
      }
      if (k > 0 && !(step <= ratio * last))
      {
        if (step <= accept * size)
          converged = 1;
        lhrRow[step <= 1e-10 * size ? 1 : 0]++;
        break;
      }
      last = step;
    }
    if (converged)
    {
      lhrRow[4]++;
      lhrRow[8 + (k < 8 ? k : 7)]++;
      if (k >= lhrEnv("LHR_LS_STALE", 3))
        solverData->lhrStale = 1;
      wrapper_fvec_lapack(solverData->x, solverData->work, &iflag, &resUserData, sysNumber);
      residualNorm = _omc_euclideanVectorNorm(solverData->work);
      if ((isnan(residualNorm)) || (residualNorm>1e-4))
      {
        warningStreamPrintWithLimit(OMC_LOG_LS, 0, ++(systemData->numberOfFailures), data->simulationInfo->maxWarnDisplays,
                                    "Failed to solve linear system of equations (no. %d) at time %f. Residual norm is %.15g.",
                                    (int)systemData->equationIndex, data->localData[0]->timeValue, residualNorm);
        return 0;
      }
      memcpy(solverData->lhrLast, solverData->x->data, n * sizeof(double));
      return 1;
    }
    lhrLsFallback++;
    solverData->lhrSkip = (int) lhrEnv("LHR_LS_SKIP", 0);
    memcpy(solverData->x->data, solverData->lhrSave, n * sizeof(double));
  }
  if (1 == systemData->method && !reuseMatrixJac)
  {
    lhrLsFresh++;
    lhrRow[2]++;
  }

'''


def edits(name):
    return (
        (CVODE,
         'int cvodeRightHandSideODEFunction(realtype time, N_Vector y, N_Vector ydot,'
         ' void *userData);\n',
         'int cvodeRightHandSideODEFunction(realtype time, N_Vector y, N_Vector ydot,'
         ' void *userData);\n'
         'void (*lhrInputHook)(double time) = NULL;\n'),
        (CVODE,
         'int cvode_solver_fmi_step(ModelInstance *comp, double tNext, double* states)\n'
         '{\n'
         '  DATA* data = comp->fmuData;\n',
         CVODE_HEAD +
         'int cvode_solver_fmi_step(ModelInstance *comp, double tNext, double* states)\n'
         '{\n'
         '  DATA* data = comp->fmuData;\n'),
        (CVODE,
         '  if (solverInfo->didEventStep || !cvodeData->isInitialized)'
         '    // TODO Save if we have had an event\n'
         '  {\n'
         '    cvode_solver_reinit(data, threadData, solverInfo, cvodeData);\n',
         '  int lhrReinit = 0;\n'
         '  double lhrStart = solverInfo->currentTime;\n'
         '  FILE *lhrErrdom = lhrErrdomFile();\n'
         '  if (solverInfo->didEventStep || !cvodeData->isInitialized)'
         '    // TODO Save if we have had an event\n'
         '  {\n'
         '    lhrReinit = 1;\n'
         '    cvode_solver_reinit(data, threadData, solverInfo, cvodeData);\n'),
        (CVODE,
         '  flag = CVode(cvodeData->cvode_mem,\n'
         '               tNext,\n'
         '               cvodeData->y,\n'
         '               &(solverInfo->currentTime),\n'
         '               CV_NORMAL);\n'
         '  /* Error handling */\n'
         '  if ((flag == CV_SUCCESS || flag == CV_TSTOP_RETURN) && solverInfo->currentTime >= tNext)\n'
         '  {\n'
         '    FILTERED_LOG(comp, fmi2OK, LOG_ALL, "fmi2DoStep:##CVODE## step done',
         '  lhrSolverOptions(cvodeData->cvode_mem);\n'
         '  if (lhrErrdom)\n'
         '    flag = lhrOneStepLoop(cvodeData->cvode_mem, tNext, cvodeData->y,\n'
         '                          &(solverInfo->currentTime), lhrErrdom);\n'
         '  else\n'
         '  flag = CVode(cvodeData->cvode_mem,\n'
         '               tNext,\n'
         '               cvodeData->y,\n'
         '               &(solverInfo->currentTime),\n'
         '               CV_NORMAL);\n'
         '  lhrRecordStats(cvodeData->cvode_mem, lhrStart, solverInfo->currentTime, flag,'
         ' lhrReinit);\n'
         '  /* Error handling */\n'
         '  if ((flag == CV_SUCCESS || flag == CV_TSTOP_RETURN) && solverInfo->currentTime >= tNext)\n'
         '  {\n'
         '    FILTERED_LOG(comp, fmi2OK, LOG_ALL, "fmi2DoStep:##CVODE## step done'),
        (CVODE,
         '  for (i = 0; i < cvodeData->N; i++)\n'
         '  {\n'
         '    data->localData[0]->realVars[i] = NV_Ith_S(y, i);\n'
         '  }\n'
         '\n'
         '  /* Debug print for states (input) */\n',
         '  for (i = 0; i < cvodeData->N; i++)\n'
         '  {\n'
         '    data->localData[0]->realVars[i] = NV_Ith_S(y, i);\n'
         '  }\n'
         '  if (lhrInputHook)\n'
         '    lhrInputHook(time);\n'
         '\n'
         '  /* Debug print for states (input) */\n'),
        (CVODE,
         '      data->localData[0]->realVars[i] = NV_Ith_S(y, i);\n'
         '    }\n'
         '  }\n'
         '  /* eval needed equations (exclude from timer) */\n',
         '      data->localData[0]->realVars[i] = NV_Ith_S(y, i);\n'
         '    }\n'
         '  }\n'
         '  if (lhrInputHook)\n'
         '    lhrInputHook(time);\n'
         '  /* eval needed equations (exclude from timer) */\n'),
        (INTERFACE,
         'fmi2Status fmi2DoStep(fmi2Component c, fmi2Real currentCommunicationPoint,'
         ' fmi2Real communicationStepSize, fmi2Boolean noSetFMUStatePriorToCurrentPoint)\n',
         INTERFACE_HEAD +
         'fmi2Status fmi2DoStep(fmi2Component c, fmi2Real currentCommunicationPoint,'
         ' fmi2Real communicationStepSize, fmi2Boolean noSetFMUStatePriorToCurrentPoint)\n'),
        (INTERFACE,
         '      realInputDerivatives[mappedIndex] = getReal(comp, i);\n'
         '  }\n'
         '#endif\n',
         '      realInputDerivatives[mappedIndex] = getReal(comp, i);\n'
         '    if (mappedIndex != -1)\n'
         '      lhrInputVr[mappedIndex] = i;\n'
         '  }\n'
         '  {\n'
         '    int k, changed = 0;\n'
         '    for (k = 0; k < NUMBER_OF_REAL_INPUTS; k++)\n'
         '    {\n'
         '      lhrRampU0[k] = realInputDerivatives[k];\n'
         '      changed |= !lhrHaveLastU || lhrLastU[k] != realInputDerivatives[k];\n'
         '      lhrLastU[k] = realInputDerivatives[k];\n'
         '    }\n'
         '    lhrHaveLastU = 1;\n'
         '    if (changed && lhrSwitch("LHR_REINIT_INPUT"))\n'
         '      comp->solverInfo->didEventStep = 1;\n'
         '    lhrRampT0 = t;\n'
         '    lhrRampComp = comp;\n'
         '    lhrInputHook = lhrSwitch("LHR_INPUT_RAMP") ? lhrApplyInputs : NULL;\n'
         '  }\n'
         '#endif\n'),
        (INTERFACE,
         '  done = 1;\n'
         '\n'
         '  /* catch */\n'
         '  MMC_CATCH_INTERNAL(simulationJumpBuffer)\n'
         '\n'
         'doStep_cleanup:\n',
         '  done = 1;\n'
         '\n'
         '  /* catch */\n'
         '  MMC_CATCH_INTERNAL(simulationJumpBuffer)\n'
         '\n'
         'doStep_cleanup:\n'
         '  lhrRampComp = NULL;\n'
         '  lhrInputHook = NULL;\n'),
        (LAPACK_H,
         '  rtclock_t timeClock;             /* time clock */\n'
         '\n'
         '} DATA_LAPACK;\n',
         '  rtclock_t timeClock;             /* time clock */\n'
         '\n'
         '  int lhrHaveLU;\n'
         '  int lhrStale;\n'
         '  double *lhrSave;\n'
         '  double *lhrLast;\n'
         '  int lhrSkip;\n'
         '} DATA_LAPACK;\n'),
        (LAPACK,
         '  data->A = _omc_createMatrix(size, size, NULL);\n',
         '  data->A = _omc_createMatrix(size, size, NULL);\n'
         '  data->lhrSave = (double*) calloc(size, sizeof(double));\n'
         '  data->lhrLast = (double*) calloc(size, sizeof(double));\n'),
        (LAPACK,
         '  free(data->ipiv);\n',
         '  free(data->ipiv);\n'
         '  free(data->lhrSave);\n'
         '  free(data->lhrLast);\n'),
        (LAPACK,
         '/*! \\fn getAnalyticalJacobian\n',
         LAPACK_HEAD + '/*! \\fn getAnalyticalJacobian\n'),
        (LAPACK,
         '  /* set data */\n'
         '  _omc_setVectorData(solverData->x, aux_x);\n'
         '  _omc_setVectorData(solverData->b, systemData->parDynamicData[omc_get_thread_num()].b);\n'
         '  _omc_setMatrixData(solverData->A, systemData->parDynamicData[omc_get_thread_num()].A);\n'
         '\n',
         '  /* set data */\n'
         '  _omc_setVectorData(solverData->x, aux_x);\n'
         '  _omc_setVectorData(solverData->b, systemData->parDynamicData[omc_get_thread_num()].b);\n'
         '  _omc_setMatrixData(solverData->A, systemData->parDynamicData[omc_get_thread_num()].A);\n'
         '\n' + REUSE_BLOCK),
        (LAPACK,
         '           solverData->b->data,\n'
         '           (int*) &systemData->size,\n'
         '           &solverData->info);\n'
         '\n'
         '  } /* further Jacobian evaluations */\n',
         '           solverData->b->data,\n'
         '           (int*) &systemData->size,\n'
         '           &solverData->info);\n'
         '    solverData->lhrHaveLU = (solverData->info == 0);\n'
         '    solverData->lhrStale = 0;\n'
         '\n'
         '  } /* further Jacobian evaluations */\n'),
        (LAPACK,
         '  }\n'
         '\n'
         '  return success;\n'
         '}\n',
         '  }\n'
         '\n'
         '  if (1 == success && 1 == systemData->method)\n'
         '    memcpy(solverData->lhrLast, solverData->x->data, systemData->size * sizeof(double));\n'
         '  return success;\n'
         '}\n'),
    )


def main(sources):
    sources = Path(sources)
    for relative, old, new in edits(None):
        path = sources / relative
        text = path.read_text()
        count = text.count(old)
        if count != 1:
            raise SystemExit(f'{path}: expected one match, found {count}:\n{old}')
        path.write_text(text.replace(old, new))
    print(f'patched {sources}')


if __name__ == '__main__':
    main(sys.argv[1])
