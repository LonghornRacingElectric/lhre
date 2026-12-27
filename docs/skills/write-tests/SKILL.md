---
name: write-tests
description: Write a test in lhre that fails when the car, the driver or the data would get a wrong result. Use when you add or change behavior, fix a bug, add a feature, or when a review, the coverage report or a break list says that a test is weak or missing.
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

## 2. Copy the nearest good test

| Code | Good test | What it shows |
| ---- | --------- | ------------- |
| Firmware logic | [vcu_app_test.cpp](https://github.com/LonghornRacingElectric/lhre/blob/main/boards/VCU/App/test/app/vcu_app_test.cpp) | CAN frames go in, and the torque frame comes out |
| Driver | [rate_gate_test.cpp](https://github.com/LonghornRacingElectric/lhre/blob/main/drivers/longhorn/test/rate_gate_test.cpp) | One behavior in each test, and the edges |
| ROS node | [test_topics.py](https://github.com/LonghornRacingElectric/lhre/blob/main/autonomy/ros2/src/lhr_sim_kinematic/test/test_topics.py) | A message goes in on a real topic, and the car moves |
| Parser or table | [doc_hook_test.py](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/spec/doc_hook_test.py) | A second reader of the same file gives the expected values |
| Command-line tool | [monitor_test.py](https://github.com/LonghornRacingElectric/lhre/blob/main/tools/monitor/monitor_test.py) | The real program runs against a fake board |
| Service | [logsync_test.py](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/stack/logsync/logsync_test.py) | A real transfer, with the link cut in the middle |
| Screen | [driving.test.tsx](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/BEVO/dashd/frontend/src/driving.test.tsx) | Car data goes in, and the test reads what the driver sees |
| Physics or a study | [test_front_ackermann_physics.py](https://github.com/LonghornRacingElectric/lhre/blob/main/simulation/tests/test_front_ackermann_physics.py) | Forces balance, and a hand calculation gives the same number |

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
- Test the bad day: old data, a missing frame, a dropped link, a value that is
  not a number, a wrong unit.
- Test left and right, front and rear, drive and brake.

## 5. Break the code

Flip a sign, remove a line or swap two topics, and run the test. It must
fail. Step 3 of the [verify](../verify/SKILL.md) skill says how. If you cannot
think of a break that the test catches, the test has no use. Delete it.
