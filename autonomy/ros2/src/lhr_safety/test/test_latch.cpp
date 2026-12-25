// The arm / latch / heartbeat / reset decisions: test_latch.py's cases on the
// C++ core (#380), one TEST per Python test under the same name, so a case
// added to one shows up missing from the other.
#include <gtest/gtest.h>

#include <cstdint>
#include <optional>
#include <ostream>
#include <string_view>
#include <vector>

#include "lhr_safety/latch.hpp"
#include "lhr_safety/monitors.hpp"

namespace lhr_safety
{

// Found by argument-dependent lookup, so a failed comparison prints the
// fault's name rather than its bytes.
void PrintTo(Fault fault, std::ostream * os) { *os << fault_name(fault); }

namespace
{

using Heartbeat = std::optional<std::uint64_t>;

TEST(SafetyLatch, HealthyTicksBeatAndNeverTrip)
{
  SafetyLatch latch;
  for (std::uint64_t i = 1; i < 4; ++i) {
    const Decision d = latch.step(Fault::NONE, "DRIVING");
    EXPECT_FALSE(d.emergency);
    EXPECT_EQ(d.heartbeat, Heartbeat(i));
    EXPECT_EQ(d.shown, Fault::NONE);
  }
}

TEST(SafetyLatch, FaultBeforeArmingStopsTheHeartbeatButDoesNotTrip)
{
  SafetyLatch latch;
  Decision d = latch.step(Fault::LIDAR_STALE, "OFF");
  EXPECT_FALSE(d.emergency);
  EXPECT_FALSE(d.newly_tripped);
  EXPECT_EQ(d.heartbeat, std::nullopt);
  EXPECT_EQ(d.shown, Fault::LIDAR_STALE);
  d = latch.step(Fault::NONE, "OFF");
  EXPECT_EQ(d.heartbeat, Heartbeat(1));
  EXPECT_FALSE(d.emergency);
}

TEST(SafetyLatch, TripInReadyLatches)
{
  SafetyLatch latch;
  const Decision d = latch.step(Fault::ODOM_STALE, "READY");
  EXPECT_TRUE(d.newly_tripped);
  EXPECT_TRUE(d.emergency);
  EXPECT_EQ(d.heartbeat, std::nullopt);
}

TEST(SafetyLatch, LatchHoldsAfterTheFaultClearsAndRepeatsTheEmergency)
{
  SafetyLatch latch;
  latch.step(Fault::CMD_STALE, "DRIVING");
  for (const std::string_view state : {"DRIVING", "EMERGENCY", "EMERGENCY"}) {
    SCOPED_TRACE(state);
    const Decision d = latch.step(Fault::NONE, state);
    EXPECT_TRUE(d.emergency);
    EXPECT_FALSE(d.newly_tripped);
    EXPECT_EQ(d.heartbeat, std::nullopt);
    EXPECT_EQ(d.shown, Fault::CMD_STALE);
  }
}

TEST(SafetyLatch, FirstFaultStaysLatched)
{
  SafetyLatch latch;
  latch.step(Fault::EKF_DIVERGED, "DRIVING");
  const Decision d = latch.step(Fault::GEOFENCE, "DRIVING");
  EXPECT_EQ(d.shown, Fault::EKF_DIVERGED);
  EXPECT_FALSE(d.newly_tripped);
}

TEST(SafetyLatch, ResetClearsAndHeartbeatResumes)
{
  SafetyLatch latch;
  latch.step(Fault::CMD_STALE, "DRIVING");
  EXPECT_EQ(latch.reset(), Fault::CMD_STALE);
  const Decision d = latch.step(Fault::NONE, "OFF");
  EXPECT_FALSE(d.emergency);
  EXPECT_NE(d.heartbeat, std::nullopt);
}

TEST(SafetyLatch, FaultStillPresentAfterResetRetripsOnceArmed)
{
  SafetyLatch latch;
  latch.step(Fault::LIDAR_STALE, "DRIVING");
  latch.reset();
  Decision d = latch.step(Fault::LIDAR_STALE, "OFF");
  EXPECT_FALSE(d.emergency);
  d = latch.step(Fault::LIDAR_STALE, "READY");
  EXPECT_TRUE(d.newly_tripped);
  EXPECT_TRUE(d.emergency);
}

TEST(SafetyLatch, ResetWithNothingLatchedIsANoOp)
{
  SafetyLatch latch;
  EXPECT_EQ(latch.reset(), Fault::NONE);
  EXPECT_EQ(latch.step(Fault::NONE, "DRIVING").heartbeat, Heartbeat(1));
}

TEST(SafetyLatch, ArmingEdgeFiresOncePerArming)
{
  SafetyLatch latch;
  std::vector<bool> edges;
  for (const std::string_view state : {"OFF", "READY", "DRIVING", "EMERGENCY", "OFF", "READY"}) {
    edges.push_back(latch.step(Fault::NONE, state).newly_armed);
  }
  EXPECT_EQ(edges, (std::vector<bool>{false, true, false, false, false, true}));
}

TEST(SafetyLatch, AResetWhileArmedIsNotANewArming)
{
  // A new arming centres a new fence, so a reset must not look like one.
  SafetyLatch latch;
  EXPECT_TRUE(latch.step(Fault::NONE, "DRIVING").newly_armed);
  latch.step(Fault::CMD_STALE, "DRIVING");
  latch.reset();
  EXPECT_FALSE(latch.step(Fault::NONE, "DRIVING").newly_armed);
}

// --- A dead mission_manager through the monitor and the latch together (#127) ---

constexpr SafetyConfig kCfg{.wheelbase_m = 1.5494, .max_speed_mps = 15.0};

// Every stream fresh; state is what the manager last said (nullopt: it said nothing).
Fault tick(SafetyMonitor & monitor, double t, std::optional<std::string_view> state)
{
  monitor.on_lidar(t);
  monitor.on_command(t, 0.0);
  monitor.on_path(t);
  monitor.on_steering(t, 0.0);
  monitor.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
  monitor.on_imu(t, 0.0);
  monitor.on_wheels(t);
  if (state) {
    monitor.on_mission(t, is_armed(*state));
  }
  return monitor.check(t);
}

// _dies_driving's return: the monitor, the latch, the time it stopped and
// when the latch tripped.
struct DiesDriving
{
  SafetyMonitor monitor;
  SafetyLatch latch;
  double t;
  std::optional<double> tripped;
};

// Drive to 1 s, then the manager stops publishing; the safety node keeps its last state.
DiesDriving dies_driving()
{
  DiesDriving run{SafetyMonitor(kCfg, 0.0), SafetyLatch(), 0.0, std::nullopt};
  while (run.t < 1.0) {
    run.latch.step(tick(run.monitor, run.t, "DRIVING"), "DRIVING");
    run.t += 0.05;
  }
  while (run.t < 2.0) {
    const Decision decision = run.latch.step(tick(run.monitor, run.t, std::nullopt), "DRIVING");
    if (decision.newly_tripped) {
      run.tripped = run.t;
    }
    run.t += 0.05;
  }
  return run;
}

TEST(SafetyLatch, DeadManagerLatchesAndARestartDoesNotClearIt)
{
  auto [monitor, latch, t, tripped] = dies_driving();
  EXPECT_NE(tripped, std::nullopt);
  EXPECT_EQ(latch.tripped(), Fault::MISSION_STALE);
  // The manager comes back in OFF: the live fault clears, the latch holds.
  const Fault fault = tick(monitor, t, "OFF");
  const Decision decision = latch.step(fault, "OFF");
  EXPECT_EQ(fault, Fault::NONE);
  EXPECT_TRUE(decision.emergency);
  EXPECT_EQ(decision.heartbeat, std::nullopt);
  EXPECT_EQ(decision.shown, Fault::MISSION_STALE);
  latch.reset();
  EXPECT_NE(latch.step(tick(monitor, t + 0.05, "OFF"), "OFF").heartbeat, std::nullopt);
}

TEST(SafetyLatch, ResetWhileTheManagerIsStillDeadTripsAgain)
{
  [[maybe_unused]] auto [monitor, latch, t, tripped] = dies_driving();
  latch.reset();
  // Still DRIVING as far as the safety node knows, and still silent.
  const Decision decision = latch.step(tick(monitor, t, std::nullopt), "DRIVING");
  EXPECT_TRUE(decision.newly_tripped);
  EXPECT_EQ(decision.shown, Fault::MISSION_STALE);
}

}  // namespace
}  // namespace lhr_safety
