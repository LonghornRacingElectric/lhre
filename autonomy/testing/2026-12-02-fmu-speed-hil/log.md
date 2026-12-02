# Log: FMU gate speed on hil, 2026-12-02 (Central time)

- **3:39 PM.** hil idle (load 0, no gz sim, ROS launch, gate or colcon
  processes). `1bda4219` pushed to hil's `~/lhre-bench` as
  `fmuspeed-1bda421`. FMU artifact chosen by model hash: `2026-11-29-335`
  matches the Orin's build of this commit (`c429e8edf70a`).
- **3:42 PM.** Worktree, BobSim `999dc843` and FMU `c684cd352036` in place;
  build done. The plant module loads from the source tree.
- **3:42 PM.** Stock run: pass, 525 s, 0.094x.
- **3:52 PM.** Pacing off: pass, 507 s, 0.098x.
- **4:01 PM.** Tolerance 1e-5: pass, 392 s, 0.126x.
- **4:08 PM.** Both: pass, 393 s, 0.126x.
- **4:15 PM.** Stock again: pass, 513 s, 0.096x.
- **4:24 PM.** Settings restored, container removed. hil cores verified at
  up to 2.9 GHz under `schedutil`, turbo on.
- **4:37 PM.** Parallel batches, stock settings, same worktree and build.
  Isolation checked on the live 4-run batch: each container saw only its own
  `gz sim` and `ros2 launch`, loopback only, private IPC.
- **4:50 PM.** 4 at once: 4 of 4 pass in 778 s.
- **5:10 PM.** 8 at once: 8 of 8 pass in 1170 s.
- **5:45 PM.** 12 at once: 12 of 12 pass in 2068 s, CPU saturated. All
  containers removed.
