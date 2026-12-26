// The motion of the inspection mission (DO.1.3): slow wheels and a slow sine wave of
// the steering, with the car on supports. It must never follow a path.
#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <optional>
#include <vector>

#include "lhr_control/pursuit.hpp"

namespace lhr_control
{
namespace
{

constexpr std::int64_t kPeriod = 50'000'000;
constexpr double kNan = std::numeric_limits<double>::quiet_NaN();

class Inspection : public ::testing::Test
{
protected:
  Inspection() { core.mission_selected("inspection"); }

  static PursuitConfig config()
  {
    PursuitConfig c;
    c.wheelbase = 1.55;
    c.max_steer = 0.42;
    c.closed_path = false;
    c.wait_for_mission = true;
    c.v_min = 1.0;
    c.v_max = 5.0;
    c.max_accel = 1.0;
    return c;
  }

  // One tick in DRIVING. t is the time since the first one.
  PursuitCommand step()
  {
    core.mission_status("DRIVING", now);
    const auto command = core.tick(now);
    EXPECT_TRUE(command);
    t = static_cast<double>(now - start) * 1e-9;
    now += kPeriod;
    return command.value_or(PursuitCommand{kNan, kNan, {}});
  }

  PursuitCore core{config()};
  std::int64_t start = kPeriod;
  std::int64_t now = kPeriod;
  double t = 0.0;
};

TEST_F(Inspection, TurnsTheWheelsAndTheSteeringSlowlyAfterTheHold)
{
  std::vector<double> angles;
  double last_speed = 0.0;
  double last_angle = 0.0;
  // mission_manager completes the mission after 24.5 s.
  while (t < 24.45) {
    const auto command = step();
    if (t < 3.0) {
      ASSERT_EQ(command.speed, 0.0) << t;
      ASSERT_EQ(command.steering_angle, 0.0) << t;
    }
    ASSERT_LE(command.speed - last_speed, 0.05 + 1e-9) << t;
    ASSERT_GE(command.speed, last_speed) << t;
    // At most 0.25 rad/s, which is half of the limit for a person in teleop.
    ASSERT_LE(std::abs(command.steering_angle - last_angle), 0.25 * 0.05) << t;
    ASSERT_FALSE(command.target);
    last_speed = command.speed;
    last_angle = command.steering_angle;
    angles.push_back(command.steering_angle);
  }
  // safety_node trips above 1.0 m/s.
  EXPECT_EQ(last_speed, 1.0);
  const auto [low, high] = std::ranges::minmax(angles);
  EXPECT_NEAR(high, kInspectionSteerRad, 1e-3);
  EXPECT_NEAR(low, -kInspectionSteerRad, 1e-3);
  // Two full waves: left, right, left, right.
  int sides = 0;
  double side = 0.0;
  for (const double angle : angles) {
    if (std::abs(angle) > 0.1 && angle * side <= 0.0) {
      side = angle;
      ++sides;
    }
  }
  EXPECT_EQ(sides, 4);
  EXPECT_GT(*std::ranges::find_if(angles, [](double angle) { return angle != 0.0; }), 0.0);
  EXPECT_NEAR(last_angle, 0.0, 0.01);
}

TEST_F(Inspection, StopsWhenTheMissionIsComplete)
{
  while (t < 10.0) {
    step();
  }
  const double angle = step().steering_angle;
  core.mission_complete(true);
  const auto command = step();
  EXPECT_EQ(command.speed, 0.0);
  EXPECT_EQ(command.steering_angle, angle);
}

TEST_F(Inspection, NeverFollowsAPathAndNeedsNoPose)
{
  std::vector<double> without;
  while (t < 12.0) {
    without.push_back(step().steering_angle);
  }
  core = PursuitCore(config());
  core.mission_selected("inspection");
  now = start;
  t = 0.0;
  std::vector<double> with;
  while (t < 12.0) {
    // Cones in the garage give a path, and the estimate is wrong.
    core.centerline(std::vector<Point>{{0.0, 0.0}, {3.0, 3.0}, {3.0, 9.0}}, now);
    core.odom(kNan, 0.0, 0.0, 0.0, 0.0, 1.0, kNan);
    const auto command = step();
    ASSERT_LE(command.speed, kInspectionMps);
    with.push_back(command.steering_angle);
  }
  EXPECT_EQ(with, without);
}

TEST_F(Inspection, StandsInEachOtherState)
{
  while (t < 6.0) {
    step();
  }
  for (const char * state : {"EMERGENCY", "OFF", "READY", "FINISHED"}) {
    core.mission_status(state, now);
    const auto command = core.tick(now);
    ASSERT_TRUE(command) << state;
    EXPECT_EQ(command->speed, 0.0) << state;
    now += kPeriod;
  }
  // The next run holds for 3 s again.
  start = now;
  EXPECT_EQ(step().speed, 0.0);
}

TEST_F(Inspection, AnOldMissionStateIsAStop)
{
  while (t < 6.0) {
    step();
  }
  std::optional<PursuitCommand> command;
  for (int i = 0; i < 12; ++i) {
    command = core.tick(now += kPeriod);
  }
  ASSERT_TRUE(command);
  EXPECT_EQ(command->speed, 0.0);
  // It speeds up from 0 again.
  now += kPeriod;
  EXPECT_LE(step().speed, 0.05 + 1e-9);
}

TEST_F(Inspection, WithoutAMissionStateNothingMoves)
{
  PursuitConfig free = config();
  free.wait_for_mission = false;
  core = PursuitCore(free);
  core.mission_selected("inspection");
  for (int i = 0; i < 200; ++i) {
    const auto command = core.tick(now += kPeriod);
    ASSERT_TRUE(command);
    ASSERT_EQ(command->speed, 0.0);
  }
}

TEST_F(Inspection, TheNextMissionFollowsItsPath)
{
  core.mission_selected("autocross");
  core.centerline(std::vector<Point>{{0.0, 0.0}, {10.0, 0.0}, {20.0, 0.0}, {30.0, 0.0}}, now);
  core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0);
  while (t < 3.5) {
    core.centerline(std::vector<Point>{{0.0, 0.0}, {10.0, 0.0}, {20.0, 0.0}, {30.0, 0.0}}, now);
    step();
  }
  const auto command = step();
  EXPECT_TRUE(command.target);
  EXPECT_EQ(command.steering_angle, 0.0);
}

}  // namespace
}  // namespace lhr_control
