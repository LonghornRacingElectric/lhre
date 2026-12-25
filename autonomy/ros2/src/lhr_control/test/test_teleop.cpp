// While a person drives through teleop_bridge, this node must be silent: two
// controllers must never command the car (#438).
#include <gtest/gtest.h>

#include <cstdint>
#include <vector>

#include "lhr_control/pursuit.hpp"

namespace lhr_control
{
namespace
{

constexpr std::int64_t kPeriod = 50'000'000;

class TeleopPursuit : public ::testing::Test
{
protected:
  TeleopPursuit()
  {
    core.centerline(std::vector<Point>{{0.0, 0.0}, {10.0, 0.0}, {20.0, 0.0}, {30.0, 0.0}}, 0);
    core.odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0);
  }

  static PursuitConfig config()
  {
    PursuitConfig c;
    c.wheelbase = 1.55;
    c.max_steer = 0.45;
    c.closed_path = false;
    c.path_timeout_sec = 1000.0;
    c.wait_for_mission = true;
    return c;
  }

  // DRIVING until the car moves. The first 3 s are the hold.
  void drive()
  {
    for (int i = 0; i < 100; ++i) {
      core.mission_status("DRIVING", now);
      ASSERT_TRUE(core.tick(now)) << i;
      now += kPeriod;
    }
    ASSERT_GT(core.previous_speed(), 0.0);
  }

  PursuitCore core{config()};
  std::int64_t now = kPeriod;
};

TEST_F(TeleopPursuit, IsSilentInEachStateOfTeleop)
{
  core.mission_selected("teleop");
  for (const char * state : {"OFF", "READY", "DRIVING", "EMERGENCY", "OFF"}) {
    for (int i = 0; i < 100; ++i) {
      core.mission_status(state, now);
      ASSERT_FALSE(core.tick(now)) << state;
      now += kPeriod;
    }
  }
}

TEST_F(TeleopPursuit, OnlyTeleopMakesItSilent)
{
  for (const char * mission : {"", "autocross", "skidpad", "acceleration", "manual", "Teleop"}) {
    core.mission_selected(mission);
    EXPECT_TRUE(core.tick(now)) << mission;
  }
}

TEST_F(TeleopPursuit, StartsTheNextMissionFromTheStandstill)
{
  drive();
  core.mission_status("OFF", now);
  core.mission_selected("teleop");
  EXPECT_FALSE(core.tick(now += kPeriod));
  core.mission_selected("autocross");
  const auto command = core.tick(now += kPeriod);
  ASSERT_TRUE(command);
  EXPECT_EQ(command->speed, 0.0);
  EXPECT_EQ(command->steering_angle, 0.0);
  drive();
}

}  // namespace
}  // namespace lhr_control
