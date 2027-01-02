---
name: write-tests
description: Write a test in lhre that fails when the car, the driver or the data would get a wrong result, and prove it by breaking the code. Use in every area of the repo (firmware, drivers, tools, telemetry, dash, simulation, autonomy) when you add or change behavior, fix a bug, add a feature, or when a review or the coverage report says that a test is weak or missing.
---

# Write a test

Bring the test in the same PR as the change. A good test here fails when a
person would see a wrong result, and only then.

## 1. Find what a person gets from the code

Write down the output that leaves the code: a CAN frame, a ROS message, a
pixel on the dash, a row in the database, a file, an exit code or a number in
a report. The test checks that output. Send the input the same way the car
does: a frame, a message, a tap or a command line.

Do not check that one function called another. That test passes when the
output is wrong, and fails when someone cleans up the code.

Test what this repo owns. For a library or a model from another repo, test
the handoff: our values arrive, and we read the right result.

## 2. Copy the nearest good test

| Code | Good test | What it shows |
| ---- | --------- | ------------- |
| Firmware logic | [vcu_app_test.cpp](https://github.com/LonghornRacingElectric/lhre/blob/main/boards/VCU/App/test/app/vcu_app_test.cpp) | CAN frames go in, and the torque frame comes out |
| Driver | [rate_gate_test.cpp](https://github.com/LonghornRacingElectric/lhre/blob/main/drivers/longhorn/test/rate_gate_test.cpp) | One behavior in each test, and the edges |
| ROS node | [test_topics.py](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_sim_kinematic/test/test_topics.py), or [test_range_count_shell.cpp](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_cpp_example/test/test_range_count_shell.cpp) in C++ | A message goes in on a real topic, and the answer comes out on one |
| Parser or table | [doc_hook_test.py](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/spec/doc_hook_test.py) | A second reader of the same file gives the expected values |
| Command-line tool | [monitor_test.py](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/monitor/monitor_test.py) | The real program runs against a fake board |
| Service | [logsync_test.py](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/stack/logsync/logsync_test.py) | A real transfer, with the link cut in the middle |
| Screen | [driving.test.tsx](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/BEVO/dashd/frontend/src/driving.test.tsx) | Car data goes in, and the test reads what the driver sees |
| Physics | [test_anti_oracle.py](https://github.com/LonghornRacingElectric/lhre/blob/main/simulation/tests/test_anti_oracle.py) | A hand calculation gives the same number |
| Handoff to another program | [test_bobsim_handoff.py](https://github.com/LonghornRacingElectric/lhre/blob/main/simulation/tests/test_bobsim_handoff.py) | Each number of our car arrives in its own place |

## 3. Get the expected value from another source

Use a hand calculation, a conservation law, a data sheet, the CAN spec or a
second reader of the file. Do not paste the number that the code printed, and
do not repeat the formula of the code in the test. Both agree with a wrong
sign.

A stored result is fine to show that a refactor changed nothing. It does not
show that the result is right.

## 4. Pick inputs that show a mistake

- Use a different number for each input. With 0, 1 or equal left and right
  values, a swap or a lost factor does not show.
- Test at each limit and one step past it.
- Test left and right, front and rear, drive and brake.

## 5. Break the code

Run the test first. A test that already fails, or that did not run, proves
nothing. Then take each line that you changed and that decides or outputs
something. Make one small break, run the test, and restore the line. The test
must fail because of the wrong result, and not because the code does not
compile.

| Where | Breaks to try |
| ----- | ------------- |
| A limit or a condition | Move the limit by one step. Change `<` to `<=` or "and" to "or". Make the condition always false. |
| A calculation | Flip a sign. Drop a term. Use a wrong constant or unit, such as mm for m. |
| Two of a kind | Swap left and right, front and rear, or two topics, fields or columns. |
| An output or a call | Delete the publish, the write or the fault. Leave the callback empty. |

Then break what is around the code. These mistakes pass most tests:

- **Wrong source:** the default car in place of the one that was asked for, or
  a file that the last run left behind.
- **Bad day:** old data, a missing frame, a dropped link, or a value that is
  not a number.
- **Hidden failure:** a missing input, a copy that fails or a program that
  stops halfway. The exit code must not be 0, and the last good result must
  stay.
- **Handoff:** the other program ignores our setting, or reads a field under
  another name.

Act on what you see:

- **No test runs the changed file.** This is the worst gap. Close it first.
- **The test still passes.** Fix the test, or add one. If the break changes
  nothing that a person can see, the line may have no use. Delete the line, or
  go to the next break.
- **You cannot find a break that a test catches.** Delete that test.

If the test fails only sometimes, it is not done. Find what changes between two
runs and control it, as
[Flaky tests](../../testing.md#flaky-tests) says. Do not add a retry or a
special rule for it.

Put the breaks, and the test that caught each one, in "How it's tested" in the
PR. [#626](https://github.com/LonghornRacingElectric/lhre/pull/626) is an
example.
