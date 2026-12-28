// The inspection mission (DO.1.3): the car stands on supports, so it has no path
// and no cones. It keeps the go and both heartbeats, and it ends by time.
#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <cstdint>

#include "lhr_mission_manager/mission_core.hpp"

namespace lhr_mission_manager
{
namespace
{

constexpr std::int64_t kS = 1'000'000'000;
constexpr std::int64_t kTick = kS / 10;

class Inspection : public ::testing::Test
{
protected:
  Inspection()
  {
    MissionConfig config;
    config.mission = "inspection";
    config.ready_hold_sec = 0.0;
    config.require_safety_heartbeat = true;
    config.safety_settle_s = 0.0;
    core = MissionCore(config);
  }

  // One tick, with a heartbeat and the speed of the wheels.
  Tick step(double speed = 0.0)
  {
    now += kTick;
    core.on_heartbeat(now);
    core.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, speed, 0.0);
    return core.tick(now);
  }

  void drive()
  {
    step();
    ASSERT_EQ(step().state, State::READY);
    core.on_go(true);
    ASSERT_EQ(step().state, State::DRIVING);
    go = now;
  }

  [[nodiscard]] double since_go() const { return static_cast<double>(now - go) / 1e9; }

  MissionCore core{MissionConfig{}};
  std::int64_t now = 0;
  std::int64_t go = 0;
};

TEST_F(Inspection, NeedsNoPathAndStartsOnlyWithAGo)
{
  EXPECT_TRUE(core.driven_mission());
  for (int i = 0; i < 100; ++i) {
    step();
    ASSERT_NE(core.state(), State::DRIVING) << i;
  }
  ASSERT_EQ(core.state(), State::READY);
  core.on_go(true);
  EXPECT_EQ(step().state, State::DRIVING);
}

TEST_F(Inspection, IsCompleteByTimeAndNotBefore)
{
  drive();
  while (since_go() < kInspectionS - 0.15) {
    ASSERT_FALSE(step(1.0).complete) << since_go();
  }
  const Tick tick = step(1.0);
  EXPECT_TRUE(tick.complete);
  EXPECT_NEAR(since_go(), kInspectionS, 1e-6);
  EXPECT_EQ(tick.state, State::DRIVING);
  EXPECT_FALSE(tick.hold_brake);
}

// The time to FINISHED, from the go and from the first motion 3 s later, must be
// 25 s to 30 s (DO.1.3.2), for wheels that stop at once and for wheels that need more
// than a second to go below kStoppedMps. The 0.25 s are for the nodes: without
// them, one drive of car.launch.py ended 24.999 s after the first motion.
TEST_F(Inspection, FinishesInTheTimeOfTheRules)
{
  for (const double decel : {0.4, 1.0, 2.0, 100.0}) {
    core = MissionCore(core.config());
    drive();
    double speed = 0.0;
    while (core.state() == State::DRIVING && since_go() < 40.0) {
      speed = core.complete() ? std::max(0.0, speed - decel * 0.1) : (since_go() < 3.0 ? 0.0 : 1.0);
      step(speed);
    }
    ASSERT_EQ(core.state(), State::FINISHED) << decel;
    EXPECT_TRUE(core.hold_brake());
    EXPECT_GE(since_go() - 3.0, 25.0 + 0.25) << decel;
    EXPECT_LE(since_go(), 30.0 - 0.25) << decel;
  }
}

TEST_F(Inspection, ALostHeartbeatAndAnEmergencyEndIt)
{
  drive();
  step(1.0);
  EXPECT_EQ(core.tick(now + std::llround(kHeartbeatGapS * kS) + 1).state, State::EMERGENCY);
  core = MissionCore(core.config());
  drive();
  core.on_emergency(true);
  EXPECT_EQ(step(1.0).state, State::EMERGENCY);
}

TEST_F(Inspection, ASecondRunHasTheFullTime)
{
  // The car must be able to do it again after the events (DI.4).
  drive();
  core.on_emergency(true);
  step();
  core.on_reset(true);
  ASSERT_EQ(step().state, State::OFF);
  core.on_select("", now);
  core.on_select("inspection", now);
  now += 100 * kS;
  drive();
  while (since_go() < kInspectionS - 0.15) {
    ASSERT_FALSE(step(1.0).complete) << since_go();
  }
  EXPECT_TRUE(step(1.0).complete);
}

}  // namespace
}  // namespace lhr_mission_manager
