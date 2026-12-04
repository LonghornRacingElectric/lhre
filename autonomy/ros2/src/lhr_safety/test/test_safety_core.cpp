// safety_core's glue: mission state, arming, the geofence anchor, reset,
// status. The checks and the latch have their own tests; these cover what
// the core adds between them. test_safety_core.py runs the same cases on the
// Python core (#380), one TEST per Python test under the same name; a
// parametrized Python test loops over the same cases here.
#include <gtest/gtest.h>

#include <array>
#include <cstdint>
#include <optional>
#include <ostream>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "lhr_safety/safety_core.hpp"

namespace lhr_safety
{

// Found by argument-dependent lookup, so a failed comparison prints the
// fault's name rather than its bytes.
void PrintTo(Fault fault, std::ostream * os) { *os << fault_name(fault); }

namespace
{

constexpr SafetyConfig kCfg{.wheelbase_m = 1.5494, .max_speed_mps = 15.0};

struct MissionState
{
  std::string_view state;
  bool armed;
  bool driving;
};

// Each mission state, whether it arms the checks, and whether it is DRIVING.
constexpr std::array<MissionState, 5> kStates{{
  {"OFF", false, false},
  {"READY", true, false},
  {"DRIVING", true, true},
  {"FINISHED", false, false},
  {"EMERGENCY", false, false},
}};

using Heartbeat = std::optional<std::uint64_t>;
using Values = std::vector<std::pair<std::string, std::string>>;

// Feed every stream fresh at (x, y), the cone map too unless cone_map is off.
void feed(SafetyCore & core, double t, double x = 0.0, double y = 0.0, bool cone_map = true)
{
  SafetyMonitor & m = core.monitor();
  m.on_lidar(t);
  if (cone_map) {
    m.on_cone_map(t, t);
  }
  m.on_command(t, 0.0);
  m.on_steering(t, 0.0);
  m.on_odom(t, x, y, 5.0, 0.0, 0.0, 0.01, 0.01);
  m.on_imu(t, 0.0);
  m.on_wheels(t);
}

// Feed every stream and the mission status, then tick once.
Tick step(SafetyCore & core, double t, std::string_view state, double x = 0.0, double y = 0.0)
{
  feed(core, t, x, y);
  core.on_mission_status(t, state);
  return core.tick(t);
}

// Arm in DRIVING, then trip on one diverged odometry sample; return the time.
double trip(SafetyCore & core)
{
  double t = 0.0;
  for (int i = 0; i < 3; ++i) {
    t += 0.05;
    step(core, t, "DRIVING");
  }
  t += 0.05;
  feed(core, t);
  core.monitor().on_odom(t, 0.0, 0.0, 400.0, 0.0, 0.0, 0.01, 0.01);
  core.on_mission_status(t, "DRIVING");
  const Tick tick = core.tick(t);
  EXPECT_TRUE(tick.decision.newly_tripped);
  EXPECT_EQ(tick.live, Fault::EKF_DIVERGED);
  return t;
}

TEST(SafetyCore, TheMissionStateIsWhatTheManagerLastSaid)
{
  SafetyCore core(kCfg, 0.0);
  EXPECT_EQ(core.mission_state(), "");
  double t = 0.0;
  for (const MissionState & c : kStates) {
    SCOPED_TRACE(c.state);
    t += 0.05;
    const Tick tick = step(core, t, c.state);
    EXPECT_EQ(core.mission_state(), c.state);
    EXPECT_EQ(tick.mission_state, c.state);
  }
}

TEST(SafetyCore, OnlyReadyAndDrivingArmTheChecks)
{
  // One status, then silence: only an armed state makes the silence a
  // fault, and only an armed state lets that fault trip the latch.
  for (const MissionState & c : kStates) {
    SCOPED_TRACE(c.state);
    SafetyCore core(kCfg, 0.0);
    feed(core, 0.0);
    core.on_mission_status(0.0, c.state);
    double t = 0.0;
    Tick tick{};
    while (t < 1.0) {
      t += 0.05;
      feed(core, t);
      tick = core.tick(t);
    }
    const Fault expected = c.armed ? Fault::MISSION_STALE : Fault::NONE;
    EXPECT_EQ(tick.live, expected);
    EXPECT_EQ(core.latch().tripped(), expected);
    EXPECT_EQ(tick.decision.emergency, c.armed);
  }
}

TEST(SafetyCore, OnlyDrivingChecksTheConeMap)
{
  // No cone map ever and the status fresh: only DRIVING follows a path,
  // so only DRIVING needs a map.
  for (const MissionState & c : kStates) {
    SCOPED_TRACE(c.state);
    SafetyCore core(kCfg, 0.0);
    double t = 0.0;
    Tick tick{};
    while (t < 2.0) {
      t += 0.05;
      feed(core, t, 0.0, 0.0, /*cone_map=*/false);
      core.on_mission_status(t, c.state);
      tick = core.tick(t);
    }
    EXPECT_EQ(tick.live, c.driving ? Fault::PERCEPTION_STALE : Fault::NONE);
  }
}

TEST(SafetyCore, TheGeofenceIsAnchoredWhereTheCarArms)
{
  // Booted at the origin and moved 700 m before arming: no fence yet, so
  // nothing trips, and the first armed tick centres it where the car is.
  for (const std::string_view arming_state : {"READY", "DRIVING"}) {
    SCOPED_TRACE(arming_state);
    SafetyCore core(kCfg, 0.0);
    const double radius = kCfg.geofence_radius_m;
    EXPECT_EQ(step(core, 0.05, "OFF", 0.0, 0.0).live, Fault::NONE);
    EXPECT_EQ(step(core, 0.1, "OFF", 500.0, 500.0).live, Fault::NONE);
    Tick tick = step(core, 0.15, arming_state, 500.0, 500.0);
    EXPECT_TRUE(tick.decision.newly_armed);
    EXPECT_EQ(tick.live, Fault::NONE);
    // Staying armed is no new edge, so the fence stays where it was set.
    tick = step(core, 0.2, "DRIVING", 500.0 + radius - 1.0, 500.0);
    EXPECT_FALSE(tick.decision.newly_armed);
    EXPECT_EQ(tick.live, Fault::NONE);
    tick = step(core, 0.25, "DRIVING", 500.0 + radius + 1.0, 500.0);
    EXPECT_EQ(tick.live, Fault::GEOFENCE);
    EXPECT_TRUE(tick.decision.newly_tripped);
    EXPECT_EQ(core.latch().tripped(), Fault::GEOFENCE);
  }
}

TEST(SafetyCore, AResetOfFalseClearsNothing)
{
  SafetyCore core(kCfg, 0.0);
  EXPECT_EQ(core.on_reset(false), Fault::NONE);
  const double t = trip(core);
  EXPECT_EQ(core.on_reset(false), Fault::NONE);
  EXPECT_EQ(core.latch().tripped(), Fault::EKF_DIVERGED);
  const Tick tick = step(core, t + 0.05, "DRIVING");
  EXPECT_TRUE(tick.decision.emergency);
  EXPECT_EQ(tick.decision.heartbeat, std::nullopt);
}

TEST(SafetyCore, AResetReturnsWhatWasLatchedAndTheHeartbeatResumes)
{
  SafetyCore core(kCfg, 0.0);
  const double t = trip(core);
  const std::uint64_t beats = core.latch().counter();
  EXPECT_EQ(core.on_reset(true), Fault::EKF_DIVERGED);
  EXPECT_EQ(core.latch().tripped(), Fault::NONE);
  const Tick tick = step(core, t + 0.05, "DRIVING");
  EXPECT_FALSE(tick.decision.emergency);
  EXPECT_EQ(tick.decision.shown, Fault::NONE);
  EXPECT_EQ(tick.decision.heartbeat, Heartbeat(beats + 1));
  // Nothing is left to clear.
  EXPECT_EQ(core.on_reset(true), Fault::NONE);
}

TEST(SafetyCore, WhileLatchedLiveIsWhatTheChecksSeeAndShownIsWhatTripped)
{
  SafetyCore core(kCfg, 0.0);
  const double t = trip(core);
  const Tick tick = step(core, t + 0.05, "DRIVING");
  EXPECT_EQ(tick.live, Fault::NONE);
  EXPECT_EQ(tick.decision.shown, Fault::EKF_DIVERGED);
  EXPECT_TRUE(tick.decision.emergency);
  EXPECT_FALSE(tick.decision.newly_tripped);
  EXPECT_EQ(tick.decision.heartbeat, std::nullopt);
}

TEST(SafetyCore, TheCounterCountsHeartbeats)
{
  // It stands still while a fault holds the heartbeat back, armed or not,
  // and picks up where it was.
  SafetyCore core(kCfg, 0.0);
  for (std::uint64_t i = 1; i <= 3; ++i) {
    const Tick tick = step(core, 0.05 * static_cast<double>(i), "OFF");
    EXPECT_EQ(tick.decision.heartbeat, Heartbeat(i));
    EXPECT_EQ(tick.counter, i);
  }
  feed(core, 0.2);
  core.monitor().on_odom(0.2, 0.0, 0.0, 400.0, 0.0, 0.0, 0.01, 0.01);
  Tick tick = core.tick(0.2);
  EXPECT_EQ(tick.live, Fault::EKF_DIVERGED);
  EXPECT_FALSE(tick.decision.emergency);
  EXPECT_EQ(tick.decision.heartbeat, std::nullopt);
  EXPECT_EQ(tick.counter, 3U);
  tick = step(core, 0.25, "OFF");
  EXPECT_EQ(tick.decision.heartbeat, Heartbeat(4));
  EXPECT_EQ(tick.counter, 4U);
  EXPECT_EQ(core.latch().counter(), 4U);
}

TEST(SafetyCore, StatusFieldsWhenHealthy)
{
  SafetyCore core(kCfg, 0.0);
  const StatusFields status = status_fields(step(core, 0.05, "READY"));
  EXPECT_EQ(status.level, "OK");
  EXPECT_EQ(status.message, "NONE");
  EXPECT_EQ(
    status.values, (Values{
                     {"code", "0"},
                     {"latched", "False"},
                     {"live", "NONE"},
                     {"heartbeat", "1"},
                     {"mission_state", "READY"}}));
}

TEST(SafetyCore, StatusFieldsForAFaultBeforeArming)
{
  // The manager has said nothing yet and the odometry never came.
  SafetyCore core(kCfg, 0.0);
  const StatusFields status = status_fields(core.tick(0.3));
  EXPECT_EQ(status.level, "ERROR");
  EXPECT_EQ(status.message, "ODOM_STALE");
  EXPECT_EQ(
    status.values, (Values{
                     {"code", "1"},
                     {"latched", "False"},
                     {"live", "ODOM_STALE"},
                     {"heartbeat", "0"},
                     {"mission_state", ""}}));
}

TEST(SafetyCore, StatusFieldsWhileLatched)
{
  // The message and the code say what tripped; live, what the checks see now.
  SafetyCore core(kCfg, 0.0);
  const double t = trip(core);
  const StatusFields status = status_fields(step(core, t + 0.05, "DRIVING"));
  EXPECT_EQ(status.level, "ERROR");
  EXPECT_EQ(status.message, "EKF_DIVERGED");
  EXPECT_EQ(
    status.values, (Values{
                     {"code", "2"},
                     {"latched", "True"},
                     {"live", "NONE"},
                     {"heartbeat", "3"},
                     {"mission_state", "DRIVING"}}));
}

}  // namespace
}  // namespace lhr_safety
