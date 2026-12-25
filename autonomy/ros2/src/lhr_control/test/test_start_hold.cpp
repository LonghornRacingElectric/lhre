// The car stands still for the first 3 s of DRIVING (DD.3.2.3, #608).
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
constexpr std::int64_t kHold = 3'000 * kMs;
constexpr std::int64_t kPeriod = 50 * kMs;
// Any time. The clock of the car does not start at 0.
constexpr std::int64_t kStart = 100'000 * kMs;
constexpr double kNan = std::numeric_limits<double>::quiet_NaN();

class StartHold : public ::testing::Test
{
protected:
  static PursuitConfig config()
  {
    PursuitConfig c;
    c.wheelbase = 1.55;
    c.max_steer = 0.45;
    // An open path has no v_min, so the first command shows the acceleration.
    c.closed_path = false;
    c.path_timeout_sec = 1000.0;
    c.max_accel = 2.0;
    c.control_hz = 20.0;
    return c;
  }

  // A left corner of 10 m radius that starts at the car.
  static void give_inputs(PursuitCore & core, std::int64_t stamp_ns)
  {
    std::vector<Point> corner;
    for (int a = 0; a < 15; ++a) {
      corner.push_back({10.0 * std::sin(a / 10.0), 10.0 * (1.0 - std::cos(a / 10.0))});
    }
    core.centerline(corner, stamp_ns);
    core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0);
  }

  StartHold() { give_inputs(core, 0); }

  void expect_hold(std::int64_t stamp_ns)
  {
    const auto command = core.tick(stamp_ns);
    ASSERT_TRUE(command);
    EXPECT_EQ(command->speed, 0.0);
    EXPECT_FALSE(command->target);
    EXPECT_EQ(core.previous_speed(), 0.0);
  }

  // The first command that moves the car, from standstill and with steering.
  void expect_start(std::int64_t stamp_ns)
  {
    const auto command = core.tick(stamp_ns);
    ASSERT_TRUE(command);
    EXPECT_DOUBLE_EQ(command->speed, 2.0 / 20.0);
    EXPECT_GT(command->steering_angle, 0.05);
    EXPECT_TRUE(command->target);
  }

  // The hold lasts 3 s from this tick, to the nanosecond.
  void expect_whole_hold(std::int64_t first_tick_ns)
  {
    expect_hold(first_tick_ns);
    expect_hold(first_tick_ns + kHold - 1);
    expect_start(first_tick_ns + kHold);
  }

  PursuitCore core{config()};
};

TEST_F(StartHold, TheCarStandsStillFor3sAndThenStartsFromZero)
{
  core.set_previous_speed(5.0);
  for (int k = 0; k < 60; ++k) {
    // The mission manager repeats its state at 10 Hz. A repeat starts no new hold.
    core.mission_status("DRIVING");
    SCOPED_TRACE(k);
    expect_hold(kStart + k * kPeriod);
  }
  core.mission_status("DRIVING");
  expect_start(kStart + 60 * kPeriod);
  for (int k = 61; k < 200; ++k) {
    core.mission_status("DRIVING");
    EXPECT_GT(core.tick(kStart + k * kPeriod).value().speed, 0.1) << k;
  }
}

TEST_F(StartHold, ItEndsAtExactly3s)
{
  core.mission_status("DRIVING");
  expect_whole_hold(kStart);
}

// If the first tick in DRIVING is late, the car stands still for longer, not for less.
TEST_F(StartHold, ItCountsFromTheFirstTickInDriving)
{
  core.mission_status("READY");
  expect_hold(kStart);
  core.mission_status("DRIVING");
  expect_whole_hold(kStart + 2'000 * kMs);
}

// The car had the command 0 the whole time, so the time without ticks counts.
TEST_F(StartHold, ALateTickInTheHoldEndsIt)
{
  core.mission_status("DRIVING");
  expect_hold(kStart);
  expect_start(kStart + 10'000 * kMs);
}

TEST_F(StartHold, EachDrivingHasItsOwnHold)
{
  std::int64_t now = kStart;
  for (const char * between : {"OFF", "READY", "EMERGENCY", "FINISHED", ""}) {
    for (const bool tick_between : {true, false}) {
      SCOPED_TRACE(::testing::Message() << "state '" << between << "' tick " << tick_between);
      core.mission_status("DRIVING");
      expect_whole_hold(now);
      core.mission_status(between);
      now += kHold + kPeriod;
      if (tick_between) {
        ASSERT_TRUE(core.tick(now));
      }
      now += kPeriod;
    }
  }
}

TEST_F(StartHold, DrivingThatEndsInTheHoldStartsANewOne)
{
  core.mission_status("DRIVING");
  expect_hold(kStart);
  expect_hold(kStart + 2'000 * kMs);
  core.mission_status("EMERGENCY");
  core.mission_status("DRIVING");
  expect_whole_hold(kStart + 2'050 * kMs);
}

TEST_F(StartHold, AClockThatJumpsBackInTheHoldDoesNotMakeItShorter)
{
  give_inputs(core, -kStart);
  core.mission_status("DRIVING");
  expect_hold(kStart);
  expect_hold(kStart + 2'000 * kMs);
  // To a time before the start. The 3 s start again, and do not wait for the old time.
  expect_hold(kStart - 60'000 * kMs);
  expect_whole_hold(kStart - 60'000 * kMs);
}

TEST_F(StartHold, AClockThatJumpsBackInsideTheHoldKeepsItsEnd)
{
  core.mission_status("DRIVING");
  expect_hold(kStart);
  expect_hold(kStart + 2'000 * kMs);
  expect_hold(kStart + 1'000 * kMs);
  expect_hold(kStart + kHold - 1);
  expect_start(kStart + kHold);
}

// A stop here would brake the car in the middle of the course.
TEST_F(StartHold, AClockThatJumpsBackAfterTheHoldDoesNotStopTheCar)
{
  give_inputs(core, -kStart);
  core.mission_status("DRIVING");
  expect_whole_hold(kStart);
  double speed = core.previous_speed();
  for (const std::int64_t now : {kStart + 1'000 * kMs, kStart - 1, kStart - 60'000 * kMs}) {
    const auto command = core.tick(now);
    ASSERT_TRUE(command);
    EXPECT_GT(command->speed, speed) << now;
    speed = command->speed;
  }
}

TEST_F(StartHold, WithoutAMissionManagerThereIsNoHold)
{
  expect_start(kStart);
  auto c = config();
  // An empty name is no manager too.
  PursuitCore empty(c);
  give_inputs(empty, 0);
  empty.mission_status("");
  EXPECT_GT(empty.tick(kStart).value().speed, 0.0);
}

TEST(StartHoldWait, AControllerThatWaitsForTheManagerHoldsToo)
{
  PursuitConfig c;
  c.wheelbase = 1.55;
  c.max_steer = 0.45;
  c.wait_for_mission = true;
  PursuitCore core(c);
  core.centerline(std::vector<Point>{{0.0, 0.0}, {10.0, 0.0}, {20.0, 0.0}}, 0);
  core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0);
  EXPECT_EQ(core.tick(0).value().speed, 0.0);
  core.mission_status("DRIVING");
  EXPECT_EQ(core.tick(kHold).value().speed, 0.0);
  EXPECT_EQ(core.tick(2 * kHold - 1).value().speed, 0.0);
  EXPECT_GT(core.tick(2 * kHold).value().speed, 0.0);
}

// The stop after the finish follows the path. The hold holds the angle, so it must not come back.
TEST_F(StartHold, TheStopAfterTheFinishIsAsBefore)
{
  core.mission_status("DRIVING");
  expect_whole_hold(kStart);
  core.mission_complete(true);
  for (int k = 1; k < 100; ++k) {
    const auto command = core.tick(kStart + kHold + k * kPeriod);
    ASSERT_TRUE(command);
    EXPECT_EQ(command->speed, 0.0) << k;
    EXPECT_TRUE(command->target) << k;
  }
}

// A trip after the finish and a new go: the mission is complete at once.
TEST_F(StartHold, ACompleteMissionDoesNotStartAfterTheHold)
{
  core.mission_complete(true);
  core.mission_status("DRIVING");
  expect_hold(kStart);
  EXPECT_EQ(core.tick(kStart + kHold).value().speed, 0.0);
  EXPECT_EQ(core.tick(kStart + 2 * kHold).value().speed, 0.0);
}

// On a closed path a missing input gives no command at all. In the hold the stop goes out, as in
// READY, so that safety_node does not see a missing command while the car stands.
TEST(StartHoldInputs, TheStopNeedsNoPathAndNoPose)
{
  PursuitConfig c;
  c.wheelbase = 1.55;
  c.max_steer = 0.45;
  PursuitCore nothing(c);
  PursuitCore nan(c);
  nan.centerline(std::vector<Point>{{0.0, 0.0}, {10.0, 0.0}, {kNan, 0.0}}, 0);
  nan.odom(kNan, 0.0, 0.0, 0.0, 0.0, 1.0);
  for (auto * core : {&nothing, &nan}) {
    core->mission_status("DRIVING");
    for (const std::int64_t now : {std::int64_t{0}, kHold - 1}) {
      const auto stop = core->tick(now);
      ASSERT_TRUE(stop);
      EXPECT_EQ(stop->speed, 0.0);
      EXPECT_EQ(core->non_finite_input(), "");
    }
    EXPECT_FALSE(core->tick(kHold));
  }
  EXPECT_EQ(nan.non_finite_input(), "odom");
}

}  // namespace
}  // namespace lhr_control
