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
  m.on_path(t);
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

TEST(SafetyCore, ACourseWithNoConesIsAFaultOnlyWhileDriving)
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

TEST(SafetyCore, ADeadDetectorEndsReadyAndKeepsTheCarOff)
{
  // #684: the clouds go on and the cone map stops. The latch trips in an armed
  // state. In each other state the heartbeat stops, so the car cannot get READY.
  for (const MissionState & c : kStates) {
    SCOPED_TRACE(c.state);
    SafetyCore core(kCfg, 0.0);
    double t = 0.0;
    Tick tick{};
    while (t < 3.0) {
      t += 0.05;
      feed(core, t, 0.0, 0.0, /*cone_map=*/t < 1.0);
      core.on_mission_status(t, c.state);
      tick = core.tick(t);
      if (t < 1.9) {
        ASSERT_NE(tick.decision.heartbeat, std::nullopt) << t;
      }
    }
    EXPECT_EQ(tick.live, Fault::PERCEPTION_STALE);
    EXPECT_EQ(core.latch().tripped(), c.armed ? Fault::PERCEPTION_STALE : Fault::NONE);
    EXPECT_EQ(tick.decision.emergency, c.armed);
    EXPECT_EQ(tick.decision.heartbeat, std::nullopt);
  }
}

TEST(SafetyCore, AFinishedCarStandsForMinutesAndNothingTrips)
{
  // #650: the car stops hard at the finish, and then the crew stops the
  // sensors one by one. Its emergency brake is on, so nothing here is new.
  SafetyCore core(kCfg, 0.0);
  double t = 0.0;
  for (int i = 0; i < 40; ++i) {
    t += 0.05;
    EXPECT_FALSE(step(core, t, "DRIVING").decision.emergency);
  }
  Tick tick{};
  for (int i = 0; i < 20 * 600; ++i) {
    t += 0.05;
    if (i < 20 * 60) {
      core.on_mission_status(t, "FINISHED");
    }
    tick = core.tick(t);
    ASSERT_FALSE(tick.decision.emergency) << t;
  }
  EXPECT_EQ(core.latch().tripped(), Fault::NONE);
  // The missing streams show in the status and hold the heartbeat back.
  EXPECT_NE(tick.live, Fault::NONE);
  EXPECT_EQ(tick.decision.heartbeat, std::nullopt);
}

TEST(SafetyCore, ATripFromTheEndOfDrivingGoesOnInFinished)
{
  // The fault and the FINISHED status cross on the way. The mission manager
  // has to hear about the trip, so the run does not end as a good one.
  SafetyCore core(kCfg, 0.0);
  double t = trip(core);
  for (int i = 0; i < 100; ++i) {
    t += 0.05;
    const Tick tick = step(core, t, "FINISHED");
    ASSERT_TRUE(tick.decision.emergency) << t;
    ASSERT_EQ(tick.decision.heartbeat, std::nullopt) << t;
  }
  EXPECT_EQ(core.latch().tripped(), Fault::EKF_DIVERGED);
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

TEST(SafetyCore, TheFenceComesBackWhenTheCarArmsAgainBetweenTwoTicks)
{
  // #614: no tick sees the OFF, so the latch sees no new arming. The fence
  // of the first arming is gone, and the second one must bring its own.
  SafetyCore core(kCfg, 0.0);
  const double radius = kCfg.geofence_radius_m;
  EXPECT_TRUE(step(core, 0.05, "DRIVING").decision.newly_armed);
  core.on_mission_status(0.06, "OFF");
  const Tick tick = step(core, 0.1, "DRIVING", 10.0);
  EXPECT_FALSE(tick.decision.newly_armed);
  EXPECT_EQ(tick.live, Fault::NONE);
  EXPECT_EQ(step(core, 0.15, "DRIVING", 9.0 + radius).live, Fault::NONE);
  EXPECT_EQ(step(core, 0.2, "DRIVING", 11.0 + radius).live, Fault::GEOFENCE);
}

TEST(SafetyCore, ACarThatIsArmedBeforeItsFirstPoseGetsAFence)
{
  // #614: safety_node starts while the mission is DRIVING, and its first
  // tick comes before the first odometry.
  SafetyCore core(kCfg, 0.0);
  const double radius = kCfg.geofence_radius_m;
  core.on_mission_status(0.01, "DRIVING");
  EXPECT_TRUE(core.tick(0.05).decision.newly_armed);
  EXPECT_EQ(step(core, 0.1, "DRIVING", 500.0).live, Fault::NONE);
  EXPECT_EQ(step(core, 0.15, "DRIVING", 499.0 + radius).live, Fault::NONE);
  EXPECT_EQ(step(core, 0.2, "DRIVING", 501.0 + radius).live, Fault::GEOFENCE);
}

TEST(SafetyCore, AfterAnEStopATowAndAResetTheCarArmsWhereItStands)
{
  // #395: armed at the origin, e-stopped (from the pit, or by a trip
  // here), towed 400 m in EMERGENCY, then reset. The fence went with the
  // arming, so the heartbeat that mission_manager waits for in OFF comes
  // back, and the arming tick centres a new fence where the car stands.
  for (const bool tripped : {false, true}) {
    SCOPED_TRACE(tripped ? "tripped" : "e-stop");
    SafetyCore core(kCfg, 0.0);
    const double radius = kCfg.geofence_radius_m;
    double t = tripped ? trip(core) : 0.05;
    if (!tripped) {
      EXPECT_TRUE(step(core, t, "DRIVING").decision.newly_armed);
    }
    Tick tick{};
    for (const double x : {0.0, 100.0, 200.0, 300.0, 400.0}) {
      t += 0.05;
      tick = step(core, t, "EMERGENCY", x);
      EXPECT_EQ(tick.live, Fault::NONE);
      EXPECT_EQ(tick.decision.emergency, tripped);
    }
    EXPECT_EQ(core.on_reset(true), tripped ? Fault::EKF_DIVERGED : Fault::NONE);
    t += 0.05;
    tick = step(core, t, "OFF", 400.0);
    EXPECT_EQ(tick.live, Fault::NONE);
    EXPECT_FALSE(tick.decision.emergency);
    EXPECT_NE(tick.decision.heartbeat, std::nullopt);
    // The status that arms the car centres the fence where it stands.
    t += 0.05;
    tick = step(core, t, "READY", 400.0);
    EXPECT_TRUE(tick.decision.newly_armed);
    EXPECT_EQ(tick.live, Fault::NONE);
    EXPECT_FALSE(tick.decision.newly_tripped);
    EXPECT_NE(tick.decision.heartbeat, std::nullopt);
    t += 0.05;
    tick = step(core, t, "DRIVING", 400.0 + radius - 1.0);
    EXPECT_EQ(tick.live, Fault::NONE);
    t += 0.05;
    tick = step(core, t, "DRIVING", 400.0 + radius + 1.0);
    EXPECT_EQ(tick.live, Fault::GEOFENCE);
    EXPECT_TRUE(tick.decision.newly_tripped);
  }
}

TEST(SafetyCore, AGeofenceTripStaysLatchedAndAResetArmsWhereTheCarStopped)
{
  // The fence trip latches until a reset, like any trip. Once disarmed the
  // fence is gone, so after the reset the car can arm where it stopped,
  // outside the old fence, with a new fence centred there.
  SafetyCore core(kCfg, 0.0);
  const double radius = kCfg.geofence_radius_m;
  EXPECT_TRUE(step(core, 0.05, "DRIVING").decision.newly_armed);
  Tick tick = step(core, 0.1, "DRIVING", radius + 1.0);
  EXPECT_EQ(tick.live, Fault::GEOFENCE);
  EXPECT_TRUE(tick.decision.newly_tripped);
  tick = step(core, 0.15, "EMERGENCY", radius + 5.0);
  EXPECT_EQ(tick.live, Fault::NONE);
  EXPECT_EQ(tick.decision.shown, Fault::GEOFENCE);
  EXPECT_TRUE(tick.decision.emergency);
  EXPECT_EQ(tick.decision.heartbeat, std::nullopt);
  EXPECT_EQ(core.on_reset(true), Fault::GEOFENCE);
  tick = step(core, 0.2, "OFF", radius + 5.0);
  EXPECT_FALSE(tick.decision.emergency);
  EXPECT_NE(tick.decision.heartbeat, std::nullopt);
  tick = step(core, 0.25, "READY", radius + 5.0);
  EXPECT_TRUE(tick.decision.newly_armed);
  EXPECT_EQ(tick.live, Fault::NONE);
  tick = step(core, 0.3, "DRIVING", 2.0 * radius + 4.0);
  EXPECT_EQ(tick.live, Fault::NONE);
  tick = step(core, 0.35, "DRIVING", 2.0 * radius + 6.0);
  EXPECT_EQ(tick.live, Fault::GEOFENCE);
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

// --- A step of the clock that stamps the messages (#611) ---

// Feed every stream, then tick with the stamp clock this far ahead (s).
Tick step_clocks(SafetyCore & core, double t, std::string_view state, double ahead)
{
  feed(core, t);
  core.on_mission_status(t, state);
  return core.tick(t, t + ahead);
}

TEST(SafetyCore, AStepOfTheStampClockTripsInEachDirection)
{
  for (const double jump : {5.0, -5.0, 0.15, -0.15}) {
    SCOPED_TRACE(jump);
    SafetyCore core(kCfg, 0.0);
    double t = 0.0;
    double ahead = 1000.0;
    for (int i = 0; i < 20; ++i) {
      t += 0.05;
      EXPECT_EQ(step_clocks(core, t, "DRIVING", ahead).live, Fault::NONE);
    }
    ahead += jump;
    t += 0.05;
    Tick tick = step_clocks(core, t, "DRIVING", ahead);
    EXPECT_EQ(tick.live, Fault::CLOCK_STEP);
    EXPECT_TRUE(tick.decision.newly_tripped);
    EXPECT_TRUE(tick.decision.emergency);
    EXPECT_EQ(tick.decision.heartbeat, std::nullopt);

    // The fault ends after its hold. The latch waits for a reset.
    for (int i = 0; i < 21; ++i) {
      t += 0.05;
      tick = step_clocks(core, t, "EMERGENCY", ahead);
    }
    EXPECT_EQ(tick.live, Fault::NONE);
    EXPECT_TRUE(tick.decision.emergency);
    EXPECT_EQ(tick.decision.shown, Fault::CLOCK_STEP);
    EXPECT_EQ(core.on_reset(true), Fault::CLOCK_STEP);
    t += 0.05;
    EXPECT_NE(step_clocks(core, t, "OFF", ahead).decision.heartbeat, std::nullopt);
  }
}

TEST(SafetyCore, ASlowCorrectionOfTheStampClockIsNotAStep)
{
  // chrony slews by at most 1/12 s in each second. In 60 s that is 5 s.
  for (const double rate : {1.0 / 12.0, -1.0 / 12.0}) {
    SCOPED_TRACE(rate);
    SafetyCore core(kCfg, 0.0);
    for (int i = 1; i <= 1200; ++i) {
      const double t = 0.05 * i;
      ASSERT_EQ(step_clocks(core, t, "DRIVING", 1000.0 + rate * t).live, Fault::NONE) << t;
    }
  }
}

TEST(SafetyCore, AStepInOffStopsTheHeartbeatButDoesNotTrip)
{
  // mission_manager starts its settle time again after a gap of 0.25 s.
  SafetyCore core(kCfg, 0.0);
  EXPECT_NE(step_clocks(core, 0.05, "OFF", 1000.0).decision.heartbeat, std::nullopt);
  int silent = 0;
  for (int i = 2; i <= 60; ++i) {
    const Tick tick = step_clocks(core, 0.05 * i, "OFF", 995.0);
    EXPECT_FALSE(tick.decision.emergency);
    silent += tick.decision.heartbeat ? 0 : 1;
  }
  EXPECT_NEAR(0.05 * silent, 1.0, 0.051);
}

TEST(SafetyCore, ALateTickTripsWhenEveryAgeIsNew)
{
  // Every stream is new in each tick, so only the time between the ticks
  // shows the freeze. The limit is odom_timeout_s, which is 0.25 s. A clock
  // that goes back (a sim reset) counts as late, as it does for the ages.
  for (const double gap : {0.05, 0.25, 0.251, 0.6, 3.0, -0.5}) {
    SCOPED_TRACE(gap);
    const bool late = gap > 0.25 || gap < 0.0;
    SafetyCore core(kCfg, 0.0);
    EXPECT_EQ(step(core, 1.0, "DRIVING").live, Fault::NONE);
    Tick tick = step(core, 1.0 + gap, "DRIVING");
    EXPECT_EQ(tick.live, late ? Fault::ODOM_STALE : Fault::NONE);
    EXPECT_EQ(tick.decision.newly_tripped, late);
    // One tick has the fault. The latch waits for a reset.
    tick = step(core, 1.05 + gap, "DRIVING");
    EXPECT_EQ(tick.live, Fault::NONE);
    EXPECT_EQ(tick.decision.emergency, late);
  }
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
