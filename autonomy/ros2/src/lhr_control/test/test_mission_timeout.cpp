// The car stops when the mission manager sends no more states (#678). Before, the
// core kept the last state for ever: after the death of the manager in a drive, the
// speed command went up to v_max.
#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <limits>
#include <vector>

#include "lhr_control/pursuit.hpp"

namespace lhr_control
{
namespace
{

constexpr std::int64_t kMs = 1'000'000;
constexpr std::int64_t kPeriod = 50 * kMs;
constexpr std::int64_t kTimeout = 600 * kMs;

// 0.1 m/s for each tick, up and down, in a left turn of 20 m radius.
PursuitConfig config(bool closed_path)
{
  PursuitConfig c;
  c.wheelbase = 1.55;
  c.max_steer = 0.55;
  c.closed_path = closed_path;
  c.path_timeout_sec = 1000.0;
  c.wait_for_mission = true;
  c.v_min = 0.0;
  c.v_max = 5.0;
  c.max_accel = 2.0;
  c.max_decel = 2.0;
  return c;
}

class MissionTimeout : public ::testing::TestWithParam<bool>
{
protected:
  MissionTimeout()
  {
    std::vector<Point> path;
    for (int k = 0; k < 125; ++k) {
      path.push_back({20.0 * std::sin(k * 0.05), 20.0 - 20.0 * std::cos(k * 0.05)});
    }
    core.centerline(path, 0);
    core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0);
  }

  // The manager sends its state at 10 Hz until the car drives. The last state comes at now.
  void drive(int ticks = 80)
  {
    for (int k = 0; k <= ticks; ++k) {
      now += kPeriod;
      if (k % 2 == 0) {
        core.mission_status("DRIVING", now);
      }
      ASSERT_TRUE(core.tick(now));
    }
    ASSERT_GT(core.previous_speed(), 1.0);
  }

  void expect_stop(std::int64_t stamp_ns)
  {
    const auto command = core.tick(stamp_ns);
    ASSERT_TRUE(command);
    EXPECT_EQ(command->speed, 0.0);
    // The wheels stay in the turn while the car rolls.
    EXPECT_GT(command->steering_angle, 0.05);
    EXPECT_FALSE(command->target);
  }

  void expect_drive(std::int64_t stamp_ns)
  {
    const auto command = core.tick(stamp_ns);
    ASSERT_TRUE(command);
    EXPECT_GT(command->speed, 1.0);
    EXPECT_TRUE(command->target);
  }

  PursuitCore core{config(GetParam())};
  std::int64_t now = 0;
};

INSTANTIATE_TEST_SUITE_P(OpenAndClosedPath, MissionTimeout, ::testing::Bool());

TEST_P(MissionTimeout, TheCarStopsWhenTheStateIsOlderThanTheLimit)
{
  drive();
  expect_drive(now + kTimeout);
  expect_stop(now + kTimeout + 1);
  expect_stop(now + 900'000 * kMs);
}

// safety_node says MISSION_STALE after 0.5 s, so it is the first to see it.
TEST_P(MissionTimeout, AShorterPauseChangesNothing)
{
  drive();
  const double before = core.previous_speed();
  now += 500 * kMs;
  expect_drive(now);
  EXPECT_GE(core.previous_speed(), before);
}

// The car still rolls, so it goes on from its speed, with no second hold of 3 s.
TEST_P(MissionTimeout, AStateAfterAPauseDrivesOnWithNoHold)
{
  drive();
  const double before = core.previous_speed();
  core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, before);
  expect_drive(now + kTimeout);
  const double last = core.previous_speed();
  now += kTimeout + kPeriod;
  for (int k = 0; k < 3; ++k, now += kPeriod) {
    expect_stop(now);
  }
  core.mission_status("DRIVING", now);
  core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, last);
  expect_drive(now);
  EXPECT_NEAR(core.previous_speed(), last - 3 * 0.1 + 0.1, 1e-12);
}

// After a pause of the controller, the queue still has the DRIVING from before the
// pause. It arrives now, so its age does not show that it is old (#619).
TEST_P(MissionTimeout, AfterAPauseOfTheControllerTheFirstStatesDoNotDriveTheCar)
{
  drive();
  now += 3'000 * kMs;
  for (const std::int64_t resumed = now; now < resumed + 300 * kMs; now += kPeriod) {
    core.mission_status("DRIVING", now);
    expect_stop(now);
  }
  core.mission_status("EMERGENCY", now);
  expect_stop(now);
}

TEST_P(MissionTimeout, AfterAPauseOfTheControllerTheCarDrivesWhenTheStateIsStillDriving)
{
  drive();
  core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, core.previous_speed());
  now += kTimeout + 1;
  for (int k = 0; k < 6; ++k, now += kPeriod) {
    core.mission_status("DRIVING", now);
    expect_stop(now);
  }
  core.mission_status("DRIVING", now);
  expect_drive(now);
  expect_drive(now + kPeriod);
}

// safety_node trips CMD_STALE before this. A pause that is shorter changes nothing.
TEST_P(MissionTimeout, AShortPauseOfTheControllerDoesNotStopTheCar)
{
  drive();
  now += kTimeout;
  core.mission_status("DRIVING", now);
  expect_drive(now);
}

// If the clock starts again in this stop, the 0.3 s start again too.
TEST_P(MissionTimeout, AClockThatJumpsBackInTheStopAfterAPauseDoesNotKeepTheCar)
{
  drive();
  core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, core.previous_speed());
  now += 3'000 * kMs;
  core.mission_status("DRIVING", now);
  expect_stop(now);
  const std::int64_t back = now - 2'000 * kMs;
  core.mission_status("DRIVING", back);
  expect_stop(back);
  core.mission_status("DRIVING", back + 300 * kMs);
  expect_drive(back + 300 * kMs);
}

// Another state still stops the car, and DRIVING after it starts a new hold.
TEST_P(MissionTimeout, AnotherStateAfterAPauseStartsANewHold)
{
  drive();
  now += 2 * kTimeout;
  expect_stop(now);
  core.mission_status("READY", now);
  expect_stop(now);
  core.mission_status("DRIVING", now);
  for (int k = 0; k < 60; ++k, now += kPeriod) {
    core.mission_status("DRIVING", now);
    expect_stop(now);
  }
}

// A manager that dies in the hold: the end of the hold does not start the car.
TEST_P(MissionTimeout, TheHoldDoesNotHideADeadManager)
{
  core.mission_status("DRIVING", kPeriod);
  for (std::int64_t t = kPeriod; t < 10'000 * kMs; t += kPeriod) {
    EXPECT_EQ(core.tick(t).value().speed, 0.0) << t;
  }
}

// With no manager there are no states, so none can be too old.
TEST_P(MissionTimeout, WithNoManagerTheCarDrives)
{
  auto c = config(GetParam());
  c.wait_for_mission = false;
  for (const bool empty_state : {false, true}) {
    core = PursuitCore(c);
    core.centerline(std::vector<Point>{{0.0, 0.0}, {5.0, 0.0}, {10.0, 0.0}, {15.0, 0.0}}, 0);
    core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0);
    if (empty_state) {
      core.mission_status("DRIVING", 0);
      core.mission_status("", 0);
    }
    EXPECT_GT(core.tick(900'000 * kMs).value().speed, 0.0) << empty_state;
  }
}

TEST_P(MissionTimeout, AStateWithNoTimeDoesNotExpire)
{
  drive();
  core.mission_status("DRIVING");
  expect_drive(now + 900'000 * kMs);
}

// The simulation can start its clock again. The limit then counts from the new time.
TEST_P(MissionTimeout, AClockThatJumpsBackStartsTheLimitAgain)
{
  drive();
  const std::int64_t back = now - 3'000 * kMs;
  expect_drive(back);
  expect_drive(back + kTimeout);
  expect_stop(back + kTimeout + 1);
}

// This stop does not read the pose. A bad pose must not turn it into no command.
TEST_P(MissionTimeout, TheStopDoesNotNeedAGoodPose)
{
  drive();
  core.odom(std::numeric_limits<double>::quiet_NaN(), 0.0, 0.0, 0.0, 0.0, 1.0);
  EXPECT_FALSE(core.tick(now + kPeriod));
  expect_stop(now + kTimeout + 1);
}

}  // namespace
}  // namespace lhr_control
