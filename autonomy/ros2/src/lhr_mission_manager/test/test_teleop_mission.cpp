// The teleop mission: a person drives through teleop_bridge (#438). It keeps
// the go, both heartbeats and the 30 s limit, and it needs the operator in
// place of a path.
#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <string>
#include <vector>

#include "lhr_mission_manager/mission_core.hpp"

namespace lhr_mission_manager
{
namespace
{

constexpr std::int64_t kS = 1'000'000'000;
constexpr std::int64_t kTick = kS / 10;

std::vector<std::string> texts(const Tick & tick)
{
  std::vector<std::string> out;
  for (const auto & note : tick.notes) {
    out.push_back(note.text);
  }
  return out;
}

class Teleop : public ::testing::Test
{
protected:
  Teleop()
  {
    MissionConfig config;
    config.mission = "teleop";
    config.auto_go = false;
    config.ready_hold_sec = 0.0;
    config.require_safety_heartbeat = true;
    config.safety_settle_s = 0.0;
    core = MissionCore(config);
  }

  // One tick, with a heartbeat and the speed of the car.
  Tick step(double speed = 0.0)
  {
    now += kTick;
    core.on_heartbeat(now);
    core.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, speed, 0.0);
    return core.tick(now);
  }

  void drive()
  {
    core.on_teleop_ready(true);
    step();
    ASSERT_EQ(step().state, State::READY);
    core.on_go(true);
    ASSERT_EQ(step().state, State::DRIVING);
  }

  MissionCore core{MissionConfig{}};
  std::int64_t now = 0;
};

TEST_F(Teleop, IsAMissionThatDrives)
{
  EXPECT_TRUE(core.known_mission());
  EXPECT_TRUE(core.driven_mission());
}

TEST_F(Teleop, NeedsTheOperatorAndNoPath)
{
  core.on_centerline(100);
  for (int i = 0; i < 50; ++i) {
    ASSERT_EQ(step().state, State::OFF) << i;
  }
  core.on_centerline(0);
  core.on_teleop_ready(true);
  EXPECT_EQ(step().state, State::READY);
}

TEST_F(Teleop, NoOtherMissionStartsWithTheOperator)
{
  core.on_select("autocross", now);
  core.on_teleop_ready(true);
  for (int i = 0; i < 50; ++i) {
    ASSERT_EQ(step().state, State::OFF) << i;
  }
}

TEST_F(Teleop, NeedsAGoAndTheHeartbeat)
{
  core.on_teleop_ready(true);
  for (int i = 0; i < 50; ++i) {
    step();
    ASSERT_NE(core.state(), State::DRIVING);
  }
  ASSERT_EQ(core.state(), State::READY);
  core.on_go(true);
  EXPECT_EQ(step().state, State::DRIVING);
  EXPECT_EQ(core.tick(now + std::llround(kHeartbeatGapS * kS) + 1).state, State::EMERGENCY);
}

TEST_F(Teleop, AnOperatorWhoLeavesEndsReadyAndNotAGo)
{
  core.on_teleop_ready(true);
  step();
  ASSERT_EQ(step().state, State::READY);
  core.on_teleop_ready(false);
  core.on_go(true);
  EXPECT_EQ(step().state, State::READY);
  Tick tick;
  for (int i = 0; i < 5; ++i) {
    tick = step();
  }
  EXPECT_EQ(tick.state, State::OFF);
  EXPECT_EQ(
    texts(tick),
    (std::vector<std::string>{"The operator is not ready in READY", "State: READY -> OFF"}));
  // The next READY needs its own go.
  core.on_teleop_ready(true);
  step();
  EXPECT_EQ(step().state, State::READY);
}

TEST_F(Teleop, AGoWaitsAMomentForTheOperatorAlsoWithAPath)
{
  core.on_centerline(100);
  core.on_teleop_ready(true);
  step();
  ASSERT_EQ(step().state, State::READY);
  core.on_teleop_ready(false);
  core.on_go(true);
  ASSERT_EQ(step().state, State::READY);
  core.on_teleop_ready(true);
  EXPECT_EQ(step().state, State::DRIVING);
}

TEST_F(Teleop, APressedPedalDoesNotEndTheDrive)
{
  drive();
  core.on_teleop_ready(false);
  for (int i = 0; i < 100; ++i) {
    ASSERT_EQ(step(1.0).state, State::DRIVING) << i;
  }
}

TEST_F(Teleop, ASlowCarDoesNotStandStill)
{
  // The operator parks the car with less than the 0.5 m/s of the other missions.
  drive();
  for (int i = 0; i < 400; ++i) {
    ASSERT_EQ(step(kHeldMps).state, State::DRIVING) << i;
  }
  for (int i = 0; i < 400; ++i) {
    step(std::nextafter(kHeldMps, 0.0));
  }
  EXPECT_EQ(core.state(), State::EMERGENCY);
}

TEST_F(Teleop, HasNoFinish)
{
  drive();
  for (int i = 1; i <= 100; ++i) {
    now += kTick;
    core.on_heartbeat(now);
    core.on_odom(1.0 * i, 0.0, 0.0, 0.0, 0.0, 1.0, 1.4, 0.0);
    const Tick tick = core.tick(now);
    ASSERT_EQ(tick.state, State::DRIVING);
    ASSERT_FALSE(tick.complete);
    ASSERT_FALSE(tick.hold_brake);
  }
}

TEST_F(Teleop, ASelectionForgetsTheLastOperator)
{
  core.on_teleop_ready(true);
  core.on_select("", now);
  core.on_select("teleop", now);
  EXPECT_FALSE(core.can_drive());
}

}  // namespace
}  // namespace lhr_mission_manager
