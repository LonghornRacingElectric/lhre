# Log

All times UTC, 3 and 4 Dec 2026, on the cloud VM in [Setup](README.md#setup).

- **22:09.** `make -C simulation build`: the simulation image, about 1 min.
- **22:17.** `make -C simulation fmu`, done 22:26 (576 s). FMU SHA-256
  `9a71631ee59b`.
- **22:26.** BobLib #79 export on CPU 3, done 22:49. #80 export, done
  23:16. Each took about 25 min.
- **22:28.** `run.sh lab`: the first lab build, done 22:35 (431 s).
  `campaign.sh check`: with no switch set, the lab build drives bitwise
  like the FMU as built. `LHR_ERRDOM` does too.
- **22:46.** `campaign.sh main`, first pass, on CPU 1. Lab build 2 (trace
  counters) done 22:52. Trace runs on another CPU.
- **23:00.** `run.sh exporter` with the first BobLib branch edits. 23:08:
  lab build 3 (`LHR_LS_MINSIZE`, `LHR_LS_STALE`). `campaign.sh tune` and
  `split` from 23:08.
- **23:10.** `campaign.sh main`, second pass, on CPU 1. `physics` from
  23:15 on another CPU.
- **23:16.** BobLib branch commit `65ee0f3`. 23:24: `exporter2`, the FMU it
  builds, bitwise like lab build 3 with the same switches.
- **23:26.** `campaign.sh solver` on CPU 2.
- **About 23:33.** The container restarted and stopped every run. The runs
  it cut short (`zoh-1e-7`, `solver-base` repeat, `steer20hz` repeat) were set
  aside and run again.
- **23:35.** Docker restarted. Lanes: `zoh-1e-7`, `steer_fine`,
  `steer_lag`, the `steer20hz` repeat and `combos` on CPU 1. `errdom` and
  the `solver-base` repeat on CPU 0. The #81 export on CPU 3, then BobLib's
  vehicle FMU tests. Replays of #79 and #80 on CPU 2.
- **23:47.** `campaign.sh jac` on CPU 0, Jacobian age 51 to 1000, two
  passes. First pass done 23:54: 500 steps chosen.
- **23:50.** Event count of #79 and #80 (FMU log, `logAll`) on CPU 2. Its
  timing is not used.
- **23:55.** BobLib branch commit `60f9437` (Jacobian age 500). The
  `exporter3` rebuild on CPU 2 alone.
- **00:01.** `campaign.sh stepsteer` on CPU 0. `combos` on CPU 1 to
  00:12.
- **00:08.** On CPU 0: Jacobian age 500 with a CVODE restart, and at
  tolerance 1e-5, twice each.
- **00:10.** `exporter3` done (926 s on one CPU). 00:11:
  `campaign.sh check-exporter` on CPU 2. `exporter2` and `exporter3` each
  drive bitwise like lab build 3 with the matching switches.
- **00:11.** BobLib's `Tests/test_modelica_fmu_export.py` at `60f9437` on
  CPU 3: 8 passed in 873 s.
- **00:12.** `campaign.sh final` on CPU 0 while other lanes ran, moved to
  `final-loaded/`. Replays of #79, #80 and #81, twice each, on CPU 1.
- **00:14.** `campaign.sh solver`, second pass, on CPU 2. The first pass's
  last `solver-base` run ran on CPU 0 after the restart. It is set aside
  in `aside/`.
- **00:17.** `stack.sh events` on CPU 3: the state events of #79, #80 and
  #81, done 00:45.
- **00:42.** BobLib #81's head with the branch's two commits on top, export
  on CPU 2.
- **About 00:46.** The container restarted again and stopped every run.
  The #80 replay that it cut short is set aside in `killed/`. The #81
  export is started again later. The VM came back on another CPU: Intel
  Xeon @ 2.30 GHz (family 6, model 173), not @ 2.10 GHz (model 207).
- **00:47.** `campaign.sh final` on CPU 0, with nothing else running.
- **01:09.** `campaign.sh final` done. Replays of #79, #80 and #81 on
  CPU 1, one pass, on the second CPU model. On CPU 2, BobLib #81's head
  with the branch's two commits: export again, done 01:27 (1,107 s), then
  two replays.
- **01:14.** BobLib branch `fmu-solve-speed` pushed and
  [BobDyn/BobLib#89](https://github.com/BobDyn/BobLib/pull/89) opened.
- **01:36.** `make -C simulation test`: 399 passed. `stack.sh export` with
  `EDITS`: #79 and #80 with the branch's two commits, on CPUs 2 and 3.
  01:37: a second replay pass of #79, #80 and #81 as exported on CPU 1.
- **01:57.** The two exports done (1,288 s and 1,281 s). `stack.sh
  replay` with `EDITS`: #79, #80 and #81 with the branch's two commits,
  two interleaved passes on CPU 2, done 02:09. The pass on CPU 1 done
  02:03.
- **02:10.** `report.py . --csv` to `results.csv`.
