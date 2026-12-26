// Each safety check trips on its fault and stays quiet on a healthy run:
// test_monitors.py's cases on the C++ core (#380), one TEST per Python test
// under the same name and in the same order, so a case added to one shows up
// missing from the other. A parametrized Python test loops over the same
// cases here, each under a SCOPED_TRACE naming it. The helpers are the Python
// ones, and their float loops run the same additions, so every tick lands on
// the same double in both.
#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <functional>
#include <limits>
#include <numbers>
#include <optional>
#include <ostream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "lhr_safety/monitors.hpp"

namespace lhr_safety
{

// Found by argument-dependent lookup, so a failed comparison prints the
// fault's name rather than its bytes.
void PrintTo(Fault fault, std::ostream * os) { *os << fault_name(fault); }

namespace
{

constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
constexpr double kInf = std::numeric_limits<double>::infinity();

constexpr double kWheelbase = 1.5494;
constexpr SafetyConfig kCfg{.wheelbase_m = kWheelbase, .max_speed_mps = 15.0};
// The yaw-rate rule only runs for a plant with no steering measurement.
constexpr SafetyConfig kYawCfg{
  .wheelbase_m = kWheelbase, .max_speed_mps = 15.0, .require_steer_measurement = false};

// Feed the EKF's inputs: one IMU sample (the gyro's yaw rate) and one wheel-speed sample.
void sensors(SafetyMonitor & m, double t, double yaw_rate = 0.0)
{
  m.on_imu(t, yaw_rate);
  m.on_wheels(t);
}

// _healthy's keyword arguments.
struct HealthyArgs
{
  double x = 0.0;
  double y = 0.0;
  double speed = 5.0;
  double steer = 0.0;
};

// Feed one consistent tick: every stream fresh and a matching command.
void healthy(SafetyMonitor & m, double t, const HealthyArgs & a = {})
{
  m.on_lidar(t);
  m.on_command(t, a.steer);
  m.on_path(t);
  m.on_steering(t, a.steer);
  const double yaw_rate = a.speed * std::tan(a.steer) / kWheelbase;
  m.on_odom(t, a.x, a.y, a.speed, 0.0, yaw_rate, 0.01, 0.01);
  sensors(m, t, yaw_rate);
}

double drive(
  SafetyMonitor & m, double start, double end, const HealthyArgs & a = {}, double dt = 0.05)
{
  double t = start;
  while (t <= end + 1e-9) {
    healthy(m, t, a);
    t += dt;
  }
  return t - dt;
}

// One odometry sample: healthy, but for the field a case overrides.
struct Odom
{
  double x = 0.0;
  double y = 0.0;
  double vx = 5.0;
  double vy = 0.0;
  double yaw_rate = 0.0;
  double var_x = 0.01;
  double var_y = 0.01;
};

void feed_odom(SafetyMonitor & m, double t, const Odom & o)
{
  m.on_odom(t, o.x, o.y, o.vx, o.vy, o.yaw_rate, o.var_x, o.var_y);
}

struct OdomCase
{
  std::string_view name;
  Odom odom;
};

// The bad samples both divergence tests run.
constexpr std::array<OdomCase, 3> kBadOdom{{
  {"vx=410", {.vx = 410.0}},             // the 10/18 EKF spike
  {"x=nan", {.x = kNan}},                // non-finite pose
  {"yaw_rate=inf", {.yaw_rate = kInf}},  // non-finite twist
}};

TEST(SafetyMonitor, HealthyRunReportsNoFault)
{
  SafetyMonitor m(kCfg, 0.0);
  const double last = drive(m, 0.0, 10.0, {.steer = 0.1});
  EXPECT_EQ(m.check(last), Fault::NONE);
}

TEST(SafetyMonitor, OdomThatNeverArrivesIsStale)
{
  SafetyMonitor m(kCfg, 0.0);
  m.on_lidar(0.2);
  EXPECT_EQ(m.check(0.2), Fault::NONE);
  m.on_lidar(0.3);
  EXPECT_EQ(m.check(0.3), Fault::ODOM_STALE);
}

TEST(SafetyMonitor, OdomThatStopsIsStale)
{
  SafetyMonitor m(kCfg, 0.0);
  const double last = drive(m, 0.0, 1.0);
  const double before = last + kCfg.odom_timeout_s - 0.01;
  m.on_lidar(before);
  EXPECT_EQ(m.check(before), Fault::NONE);
  const double after = last + kCfg.odom_timeout_s + 0.01;
  m.on_lidar(after);
  EXPECT_EQ(m.check(after), Fault::ODOM_STALE);
}

TEST(SafetyMonitor, LidarThatStopsIsStale)
{
  SafetyMonitor m(kCfg, 0.0);
  const double last = drive(m, 0.0, 1.0);
  // Odom keeps coming, the cloud does not.
  double t = last;
  while (t < last + 0.5) {
    t += 0.05;
    m.on_command(t, 0.0);
    m.on_path(t);
    m.on_odom(t, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
    sensors(m, t);
  }
  EXPECT_EQ(m.check(t), Fault::LIDAR_STALE);
}

TEST(SafetyMonitor, LidarCheckCanBeOff)
{
  constexpr SafetyConfig cfg{
    .wheelbase_m = kWheelbase, .max_speed_mps = 15.0, .monitor_lidar = false};
  SafetyMonitor m(cfg, 0.0);
  m.on_command(1.0, 0.0);
  m.on_path(1.0);
  m.on_steering(1.0, 0.0);
  m.on_odom(1.0, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
  sensors(m, 1.0);
  EXPECT_EQ(m.check(1.0), Fault::NONE);
}

TEST(SafetyMonitor, EkfDivergence)
{
  for (const OdomCase & c : kBadOdom) {
    SCOPED_TRACE(c.name);
    SafetyMonitor m(kCfg, 0.0);
    drive(m, 0.0, 1.0);
    m.on_lidar(1.05);
    feed_odom(m, 1.05, c.odom);
    EXPECT_EQ(m.check(1.05), Fault::EKF_DIVERGED);
  }
}

TEST(SafetyMonitor, UncertaintyBoundIsOffByDefault)
{
  // Dead-reckoning variance only grows without GNSS; 10 m std is normal.
  SafetyMonitor m(kCfg, 0.0);
  m.on_lidar(0.0);
  m.on_command(0.0, 0.0);
  m.on_odom(0.0, 0.0, 0.0, 5.0, 0.0, 0.0, 100.0, 100.0);
  EXPECT_EQ(m.check(0.0), Fault::NONE);
}

TEST(SafetyMonitor, UncertaintyBoundWhenEnabled)
{
  constexpr SafetyConfig cfg{
    .wheelbase_m = kWheelbase, .max_speed_mps = 15.0, .max_position_std_m = 1.0};
  SafetyMonitor m(cfg, 0.0);
  m.on_lidar(0.0);
  m.on_command(0.0, 0.0);
  m.on_odom(0.0, 0.0, 0.0, 5.0, 0.0, 0.0, 0.9 * 0.9, 0.01);
  EXPECT_EQ(m.check(0.0), Fault::NONE);
  m.on_odom(0.05, 0.0, 0.0, 5.0, 0.0, 0.0, 1.1 * 1.1, 0.01);
  EXPECT_EQ(m.check(0.05), Fault::EKF_DIVERGED);
}

TEST(SafetyMonitor, DivergenceClearsWhenTheEstimateRecovers)
{
  SafetyMonitor m(kCfg, 0.0);
  m.on_lidar(0.1);
  m.on_odom(0.1, 0.0, 0.0, 400.0, 0.0, 0.0, 0.01, 0.01);
  EXPECT_EQ(m.check(0.1), Fault::EKF_DIVERGED);
  healthy(m, 0.15);
  EXPECT_EQ(m.check(0.15), Fault::NONE);
}

TEST(SafetyMonitor, GeofenceAnchorsWhereTheCarArms)
{
  SafetyMonitor m(kCfg, 0.0);
  // Booted far from the start box; no fence until the car arms.
  healthy(m, 0.0, {.x = 0.0, .y = 0.0});
  healthy(m, 0.02, {.x = 500.0, .y = 500.0});
  EXPECT_EQ(m.check(0.02), Fault::NONE);
  m.on_mission(0.02, true);
  healthy(m, 0.05, {.x = 500.0 + kCfg.geofence_radius_m - 1.0, .y = 500.0});
  EXPECT_EQ(m.check(0.05), Fault::NONE);
  healthy(m, 0.1, {.x = 500.0 + kCfg.geofence_radius_m + 1.0, .y = 500.0});
  EXPECT_EQ(m.check(0.1), Fault::GEOFENCE);
}

TEST(SafetyMonitor, TheFenceIsACircle)
{
  // On the diagonals, where a square fence or a limit on x + y gives another
  // answer: 0.7 and 0.8 of the radius on each axis are 0.99 and 1.13 of it.
  const double near = 0.7 * kCfg.geofence_radius_m;
  const double far = 0.8 * kCfg.geofence_radius_m;
  for (const auto & [sign_x, sign_y] :
       std::vector<std::pair<double, double>>{{1.0, 1.0}, {1.0, -1.0}, {-1.0, 1.0}, {-1.0, -1.0}}) {
    SCOPED_TRACE(testing::Message() << "x " << sign_x << ", y " << sign_y);
    SafetyMonitor m(kCfg, 0.0);
    healthy(m, 0.0);
    m.on_mission(0.0, true);
    healthy(m, 0.05, {.x = sign_x * near, .y = sign_y * near});
    EXPECT_EQ(m.check(0.05), Fault::NONE);
    healthy(m, 0.1, {.x = sign_x * far, .y = sign_y * far});
    EXPECT_EQ(m.check(0.1), Fault::GEOFENCE);
  }
}

TEST(SafetyMonitor, SteeringThatDoesNotTrackTripsAfterTheWindow)
{
  SafetyMonitor m(kYawCfg, 0.0);
  // Commanding a hard turn while the car drives dead straight.
  double t = 0.0;
  while (t < kCfg.steer_window_s - 0.1) {
    m.on_lidar(t);
    m.on_command(t, 0.3);
    m.on_path(t);
    m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
    sensors(m, t);
    EXPECT_EQ(m.check(t), Fault::NONE) << "at t = " << t;
    t += 0.05;
  }
  while (t < kCfg.steer_window_s + 0.1) {
    m.on_lidar(t);
    m.on_command(t, 0.3);
    m.on_path(t);
    m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
    sensors(m, t);
    t += 0.05;
  }
  EXPECT_EQ(m.check(t - 0.05), Fault::STEER_TRACKING);
}

TEST(SafetyMonitor, BriefSteeringLagDoesNotTrip)
{
  SafetyMonitor m(kYawCfg, 0.0);
  m.on_lidar(0.0);
  m.on_command(0.0, 0.3);
  m.on_odom(0.0, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
  // The car catches up well inside the window.
  drive(m, 0.05, 3.0, {.steer = 0.3});
  EXPECT_EQ(m.check(3.0), Fault::NONE);
}

TEST(SafetyMonitor, SteeringIsIgnoredAtLowSpeed)
{
  SafetyMonitor m(kYawCfg, 0.0);
  double t = 0.0;
  while (t < 3.0) {
    m.on_lidar(t);
    m.on_command(t, 0.5);
    m.on_path(t);
    m.on_odom(t, 0.0, 0.0, 1.0, 0.0, 0.0, 0.01, 0.01);
    sensors(m, t);
    t += 0.05;
  }
  EXPECT_EQ(m.check(t - 0.05), Fault::NONE);
}

TEST(SafetyMonitor, PriorityReportsTheRootCauseFirst)
{
  SafetyMonitor m(kCfg, 0.0);
  m.on_command(0.0, 0.0);
  m.on_odom(0.0, 1000.0, 0.0, 400.0, 0.0, 0.0, 0.01, 0.01);
  // Divergence outranks the command, LiDAR, fence and steering checks: a
  // bad pose explains everything downstream of it.
  EXPECT_EQ(m.check(0.0), Fault::EKF_DIVERGED);
}

TEST(SafetyMonitor, CommandThatNeverArrivesIsStale)
{
  SafetyMonitor m(kCfg, 0.0);
  double t = 0.0;
  while (t < 0.5) {
    m.on_lidar(t);
    m.on_odom(t, 0.0, 0.0, 0.0, 0.0, 0.0, 0.01, 0.01);
    sensors(m, t);
    t += 0.05;
  }
  EXPECT_EQ(m.check(t - 0.05), Fault::CMD_STALE);
}

TEST(SafetyMonitor, CommandThatStopsIsStale)
{
  // The controller dies; odom and the cloud keep coming.
  SafetyMonitor m(kCfg, 0.0);
  const double last = drive(m, 0.0, 1.0);
  double t = last;
  while (t < last + kCfg.cmd_timeout_s - 0.05) {
    t += 0.05;
    m.on_lidar(t);
    m.on_odom(t, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
    sensors(m, t);
  }
  EXPECT_EQ(m.check(t), Fault::NONE);
  t += 0.1;
  m.on_lidar(t);
  m.on_odom(t, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
  sensors(m, t);
  EXPECT_EQ(m.check(t), Fault::CMD_STALE);
}

TEST(SafetyMonitor, OneBadOdomSampleBetweenChecksIsCaught)
{
  // Odom runs at 50 Hz and checks at 20 Hz: a good sample right after a
  // bad one must not hide it.
  for (const OdomCase & c : kBadOdom) {
    SCOPED_TRACE(c.name);
    SafetyMonitor m(kCfg, 0.0);
    drive(m, 0.0, 1.0);
    feed_odom(m, 1.02, c.odom);
    healthy(m, 1.04);
    EXPECT_EQ(m.check(1.05), Fault::EKF_DIVERGED);
    healthy(m, 1.1);
    EXPECT_EQ(m.check(1.1), Fault::NONE);
  }
}

TEST(SafetyMonitor, OneSampleOutsideTheFenceIsCaught)
{
  SafetyMonitor m(kCfg, 0.0);
  healthy(m, 0.0);
  m.on_mission(0.0, true);
  healthy(m, 0.02, {.x = kCfg.geofence_radius_m + 1.0});
  healthy(m, 0.04, {.x = kCfg.geofence_radius_m - 1.0});
  EXPECT_EQ(m.check(0.05), Fault::GEOFENCE);
}

TEST(SafetyMonitor, TheFenceClearsWhenTheMissionDisarms)
{
  // #395: armed at the origin, finished, then moved 400 m. With the old
  // fence kept, the car was outside it whether armed or not, and could
  // never arm again. Arming there centres a new fence.
  SafetyMonitor m(kCfg, 0.0);
  m.on_mission(0.0, true);
  healthy(m, 0.0);
  healthy(m, 0.05, {.x = kCfg.geofence_radius_m - 1.0});
  EXPECT_EQ(m.check(0.05), Fault::NONE);
  m.on_mission(0.1, false);
  healthy(m, 0.1, {.x = 400.0});
  EXPECT_EQ(m.check(0.1), Fault::NONE);
  // Armed again 400 m away: a new fence there.
  m.on_mission(0.15, true);
  healthy(m, 0.15, {.x = 400.0});
  EXPECT_EQ(m.check(0.15), Fault::NONE);
  healthy(m, 0.2, {.x = 400.0 + kCfg.geofence_radius_m - 1.0});
  EXPECT_EQ(m.check(0.2), Fault::NONE);
  healthy(m, 0.25, {.x = 400.0 + kCfg.geofence_radius_m + 1.0});
  EXPECT_EQ(m.check(0.25), Fault::GEOFENCE);
}

TEST(SafetyMonitor, AStatusThatStaysArmedKeepsTheFence)
{
  // READY, then DRIVING, is one arming: only a disarm drops the fence.
  SafetyMonitor m(kCfg, 0.0);
  m.on_mission(0.0, true);
  healthy(m, 0.0);
  m.on_mission(0.05, true, true);
  healthy(m, 0.05, {.x = kCfg.geofence_radius_m + 1.0});
  m.on_mission(0.1, true, true);
  EXPECT_EQ(m.check(0.1), Fault::GEOFENCE);
}

TEST(SafetyMonitor, ACarThatArmedBeforeTheFirstPoseHasAFence)
{
  // #614: the node started while the car was armed, before any odometry. The
  // fence had no centre then, and it never got one.
  SafetyMonitor m(kCfg, 0.0);
  m.on_mission(0.0, true, true);
  m.on_mission(0.1, true, true);
  healthy(m, 0.15, {.x = 500.0});
  healthy(m, 0.2, {.x = 500.0 + kCfg.geofence_radius_m - 1.0});
  m.on_cone_map(0.2, 0.2);
  EXPECT_EQ(m.check(0.2), Fault::NONE);
  healthy(m, 0.25, {.x = 500.0 + kCfg.geofence_radius_m + 1.0});
  EXPECT_EQ(m.check(0.25), Fault::GEOFENCE);
}

TEST(SafetyMonitor, ADisarmAndAnArmingBetweenTwoChecksCentreANewFence)
{
  // #614: OFF and DRIVING both arrived between two ticks. OFF dropped the
  // fence, and the tick saw no new arming, so the fence stayed off.
  SafetyMonitor m(kCfg, 0.0);
  m.on_mission(0.0, true);
  healthy(m, 0.0);
  EXPECT_EQ(m.check(0.0), Fault::NONE);
  healthy(m, 0.05, {.x = 200.0});
  m.on_mission(0.06, false);
  m.on_mission(0.07, true);
  EXPECT_EQ(m.check(0.1), Fault::NONE);
  healthy(m, 0.15, {.x = 200.0 + kCfg.geofence_radius_m - 1.0});
  EXPECT_EQ(m.check(0.15), Fault::NONE);
  healthy(m, 0.2, {.x = 200.0 + kCfg.geofence_radius_m + 1.0});
  EXPECT_EQ(m.check(0.2), Fault::GEOFENCE);
}

TEST(SafetyMonitor, TheFenceIgnoresAPoseThatIsNotFinite)
{
  SafetyMonitor m(kCfg, 0.0);
  m.on_mission(0.0, true);
  feed_odom(m, 0.0, {.x = kNan});
  EXPECT_EQ(m.check(0.0), Fault::EKF_DIVERGED);
  healthy(m, 0.05, {.x = 500.0});
  EXPECT_EQ(m.check(0.05), Fault::NONE);
  healthy(m, 0.1, {.x = 500.0 + kCfg.geofence_radius_m + 1.0});
  EXPECT_EQ(m.check(0.1), Fault::GEOFENCE);
}

TEST(SafetyMonitor, ADisarmDropsASampleOutsideTheFenceHeldForTheCheck)
{
  // The fence does not exist once disarmed, so a sample it held for the
  // next check goes with it. A disarmed fault cannot trip the latch.
  SafetyMonitor m(kCfg, 0.0);
  m.on_mission(0.0, true);
  healthy(m, 0.0);
  healthy(m, 0.02, {.x = kCfg.geofence_radius_m + 1.0});
  healthy(m, 0.04, {.x = kCfg.geofence_radius_m - 1.0});
  m.on_mission(0.045, false);
  EXPECT_EQ(m.check(0.05), Fault::NONE);
}

TEST(SafetyMonitor, ReversingDoesNotTripSteering)
{
  SafetyMonitor m(kYawCfg, 0.0);
  double t = 0.0;
  while (t < 3.0) {
    m.on_lidar(t);
    m.on_command(t, 0.2);
    m.on_path(t);
    // Backing up: negative forward speed flips the yaw rate's sign.
    const double yaw_rate = -3.0 * std::tan(0.2) / kWheelbase;
    m.on_odom(t, 0.0, 0.0, -3.0, 0.0, yaw_rate, 0.01, 0.01);
    sensors(m, t, yaw_rate);
    t += 0.05;
  }
  EXPECT_EQ(m.check(t - 0.05), Fault::NONE);
}

TEST(SafetyMonitor, ClockJumpingBackwardsCountsAsStale)
{
  // A Gazebo world reset rewinds sim time below every stored timestamp.
  SafetyMonitor m(kCfg, 0.0);
  const double last = drive(m, 0.0, 10.0);
  EXPECT_EQ(m.check(last), Fault::NONE);
  EXPECT_EQ(m.check(1.0), Fault::ODOM_STALE);
}

TEST(SafetyMonitor, AStepOfTheStampClockRanksAboveEveryOtherFault)
{
  // Nothing arrives, so each stale check is up too.
  SafetyMonitor m(kCfg, 0.0);
  m.on_clock(9.95, 1009.95);
  EXPECT_EQ(m.check(9.95), Fault::ODOM_STALE);
  m.on_clock(10.0, 1010.0 - 0.051);
  EXPECT_EQ(m.check(10.0), Fault::CLOCK_STEP);
  // 0.05 s is not a step yet, and the next check compares with this one.
  m.on_clock(11.0, 1011.0 - 0.051 + 0.049);
  EXPECT_EQ(m.check(11.0), Fault::ODOM_STALE);
}

TEST(SafetyMonitor, NonFiniteCommandIsAFault)
{
  // {steering angle, speed}. A good command after the bad one does not hide it.
  const std::vector<std::pair<double, double>> bad = {
    {kNan, 0.0}, {kInf, 0.0}, {-kInf, 0.0}, {0.0, kNan}, {0.0, kInf}, {0.0, -kInf}, {kNan, kNan}};
  for (const auto & [steering, speed] : bad) {
    SCOPED_TRACE(testing::Message() << steering << " rad, " << speed << " m/s");
    SafetyMonitor m(kCfg, 0.0);
    drive(m, 0.0, 1.0);
    m.on_command(1.02, steering, speed);
    m.on_command(1.04, 0.0, 5.0);
    EXPECT_EQ(m.check(1.05), Fault::CMD_INVALID);
    healthy(m, 1.1);
    EXPECT_EQ(m.check(1.1), Fault::NONE);
  }
}

TEST(SafetyMonitor, AFiniteSpeedCommandOfAnySizeIsValid)
{
  // The controller limits the speed. Only teleop and inspection have a cap here.
  for (const double speed : {0.0, -1.0, 15.0, 1e6}) {
    SCOPED_TRACE(speed);
    SafetyMonitor m(kCfg, 0.0);
    drive(m, 0.0, 1.0);
    m.on_command(1.02, 0.0, speed);
    EXPECT_EQ(m.check(1.05), Fault::NONE);
  }
}

TEST(SafetyMonitor, FaultCodesAreStable)
{
  // These go on the CAN heartbeat; renumbering breaks the receiver.
  const std::vector<Fault> faults = {
    Fault::NONE,       Fault::ODOM_STALE,     Fault::EKF_DIVERGED,  Fault::LIDAR_STALE,
    Fault::GEOFENCE,   Fault::STEER_TRACKING, Fault::CMD_STALE,     Fault::CMD_INVALID,
    Fault::IMU_STALE,  Fault::WHEEL_STALE,    Fault::MISSION_STALE, Fault::PERCEPTION_STALE,
    Fault::CLOCK_STEP, Fault::PATH_STALE,     Fault::LIDAR_BLIND,   Fault::SPEED_CAP};
  std::vector<int> values;
  std::vector<std::string_view> names;
  for (const Fault fault : faults) {
    values.push_back(static_cast<int>(fault));
    names.push_back(fault_name(fault));
  }
  EXPECT_EQ(values, (std::vector<int>{0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15}));
  EXPECT_EQ(
    names, (std::vector<std::string_view>{
             "NONE", "ODOM_STALE", "EKF_DIVERGED", "LIDAR_STALE", "GEOFENCE", "STEER_TRACKING",
             "CMD_STALE", "CMD_INVALID", "IMU_STALE", "WHEEL_STALE", "MISSION_STALE",
             "PERCEPTION_STALE", "CLOCK_STEP", "PATH_STALE", "LIDAR_BLIND", "SPEED_CAP"}));
  // Python lists every member; here a name past the last code would be a
  // fault the list above misses.
  EXPECT_EQ(kFaultNames.size(), faults.size());
}

// --- Measured steering angle (#208) ---

constexpr SafetyConfig kRateCfg{
  .wheelbase_m = kWheelbase, .max_speed_mps = 15.0, .max_steer_rate_rad_s = 1.0};

using Angle = std::function<double(double)>;

// Drive straight with fresh streams; commands(t) and measured(t) give the angles.
std::optional<double> steer_run(
  SafetyMonitor & m, const Angle & commands, const Angle & measured, double end, double dt = 0.02)
{
  double t = 0.0;
  std::optional<double> first_trip;
  while (t <= end + 1e-9) {
    m.on_lidar(t);
    m.on_command(t, commands(t));
    m.on_path(t);
    // A car that does not turn: the yaw-rate rule would trip, the angle rule must decide.
    m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
    sensors(m, t);
    m.on_steering(t, measured(t));
    // Python stops calling check() once it has a trip, and so does this.
    if (!first_trip && m.check(t) == Fault::STEER_TRACKING) {
      first_trip = t;
    }
    t += dt;
  }
  return first_trip;
}

TEST(SafetyMonitor, MeasuredSteeringThatFollowsNeverTrips)
{
  // A sweep the actuator follows exactly: the yaw rate disagrees, but the
  // measured angle owns the check once it arrives.
  SafetyMonitor m(kCfg, 0.0);
  const Angle sweep = [](double t) { return 0.3 * std::sin(t); };
  EXPECT_EQ(steer_run(m, sweep, sweep, 10.0), std::nullopt);
}

TEST(SafetyMonitor, RateLimitedStepIsNotAFault)
{
  // A 0.5 rad step that the wheels follow at their 1 rad/s limit.
  SafetyMonitor m(kRateCfg, 0.0);
  const std::optional<double> trip = steer_run(
    m, [](double t) { return t >= 1.0 ? 0.5 : 0.0; },
    [](double t) { return std::min(0.5, std::max(0.0, t - 1.0)); }, 4.0);
  EXPECT_EQ(trip, std::nullopt);
}

TEST(SafetyMonitor, CommandPastTheLockIsNotAFault)
{
  // The adapter clamps 0.7 rad to the 0.55 rad lock; wheels held there are right.
  constexpr SafetyConfig lock_cfg{
    .wheelbase_m = kWheelbase, .max_speed_mps = 15.0, .max_steer_rad = 0.55};
  SafetyMonitor m(lock_cfg, 0.0);
  EXPECT_EQ(
    steer_run(m, [](double) { return 0.7; }, [](double) { return 0.55; }, 3.0), std::nullopt);
}

TEST(SafetyMonitor, ActuatorSlowerThanItsLimitTrips)
{
  SafetyMonitor m(kRateCfg, 0.0);
  const std::optional<double> trip = steer_run(
    m, [](double t) { return t >= 1.0 ? 0.5 : 0.0; },
    [](double t) { return std::min(0.5, std::max(0.0, 0.5 * (t - 1.0))); }, 4.0);
  EXPECT_NE(trip, std::nullopt);
}

TEST(SafetyMonitor, FrozenSteeringTripsOneWindowAfterItShows)
{
  // Frozen at 0.1 rad while the command ramps away at 0.1 rad/s: the gap
  // passes the tolerance at 0.35 s. It counts when the actuator had its time to
  // follow, and then the window runs.
  for (const double lag : {0.0, kCfg.steer_lag_s, 0.3}) {
    SafetyConfig cfg = kCfg;
    cfg.steer_lag_s = lag;
    SafetyMonitor m(cfg, 0.0);
    const std::optional<double> trip =
      steer_run(m, [](double t) { return 0.1 + 0.1 * t; }, [](double) { return 0.1; }, 3.0);
    const double visible = kCfg.steer_angle_tol_rad / 0.1;
    ASSERT_NE(trip, std::nullopt) << lag;
    EXPECT_NEAR(*trip, visible + lag + kCfg.steer_angle_window_s, 0.05) << lag;
  }
}

// A command that swings by 0.2 rad with a period of 3 s, and an actuator that
// follows it exactly but late. A delay of 0.1 s is up to 0.042 rad.
std::optional<double> late_run(double delay, double lag, double side)
{
  SafetyConfig cfg = kCfg;
  cfg.steer_lag_s = lag;
  SafetyMonitor m(cfg, 0.0);
  const auto swing = [side](double t) {
    return side * 0.2 * std::sin(2.0 * std::numbers::pi / 3.0 * std::max(0.0, t));
  };
  return steer_run(m, swing, [&](double t) { return swing(t - delay); }, 10.0);
}

TEST(SafetyMonitor, ALateActuatorTripsOnlyAboveTheAllowance)
{
  for (const double side : {1.0, -1.0}) {
    EXPECT_NE(late_run(0.1, 0.0, side), std::nullopt) << "no allowance";
    EXPECT_EQ(late_run(0.1, 0.1, side), std::nullopt);
    // The tolerance adds 0.08 s for this command.
    EXPECT_EQ(late_run(0.16, 0.1, side), std::nullopt);
    EXPECT_NE(late_run(0.22, 0.1, side), std::nullopt);
    EXPECT_EQ(late_run(0.22, 0.2, side), std::nullopt);
  }
}

TEST(SafetyMonitor, AnActuatorAheadOfItsReferenceTrips)
{
  // The allowance is for the past only. The wheels lead the command by 0.3 s.
  SafetyMonitor m(kCfg, 0.0);
  const std::optional<double> trip =
    steer_run(m, [](double t) { return 0.3 * t; }, [](double t) { return 0.3 * (t + 0.3); }, 3.0);
  EXPECT_NE(trip, std::nullopt);
}

TEST(SafetyMonitor, AnOldAngleIsRightOnlyForTheAllowance)
{
  // The command steps from 0.3 rad to 0, and the wheels stay at 0.3 rad.
  for (const double lag : {0.0, 0.1, 0.25}) {
    SafetyConfig cfg = kCfg;
    cfg.steer_lag_s = lag;
    SafetyMonitor m(cfg, 0.0);
    const std::optional<double> trip = steer_run(
      m, [](double t) { return t < 0.99 ? 0.3 : 0.0; }, [](double) { return 0.3; }, 3.0, 0.01);
    ASSERT_NE(trip, std::nullopt) << lag;
    EXPECT_NEAR(*trip, 0.99 + lag + cfg.steer_angle_window_s, 0.021) << lag;
  }
}

TEST(SafetyMonitor, LosingTheMeasuredAngleTrips)
{
  SafetyMonitor m(kCfg, 0.0);
  const Angle zero = [](double) { return 0.0; };
  EXPECT_EQ(steer_run(m, zero, zero, 1.0), std::nullopt);
  double t = 1.0;
  while (t < 1.0 + kCfg.steer_angle_timeout_s + 0.1) {
    t += 0.02;
    m.on_lidar(t);
    m.on_command(t, 0.0);
    m.on_path(t);
    m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
    sensors(m, t);
  }
  EXPECT_EQ(m.check(t), Fault::STEER_TRACKING);
}

TEST(SafetyMonitor, NonFiniteMeasuredAngleTrips)
{
  SafetyMonitor m(kCfg, 0.0);
  const std::optional<double> trip =
    steer_run(m, [](double) { return 0.0; }, [](double t) { return t >= 1.0 ? kNan : 0.0; }, 2.0);
  ASSERT_NE(trip, std::nullopt);
  EXPECT_NEAR(*trip, 1.0 + kCfg.steer_angle_window_s, 0.05);
}

TEST(SafetyMonitor, AMeasuredAngleThatNeverArrivesTripsByDefault)
{
  // A wrong topic or a dead encoder at boot must not fall back to the yaw rate.
  SafetyMonitor m(kCfg, 0.0);
  double t = 0.0;
  while (t < kCfg.steer_angle_timeout_s + 0.1) {
    m.on_lidar(t);
    m.on_command(t, 0.0);
    m.on_path(t);
    m.on_odom(t, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
    sensors(m, t);
    t += 0.02;
  }
  EXPECT_EQ(m.check(t), Fault::STEER_TRACKING);
}

// A parametrized yaw-rate case: whether the car (or the gyro) turns as
// commanded, and the fault that should give.
struct TurnCase
{
  bool turning;
  Fault expected;
};

constexpr std::array<TurnCase, 2> kTurnCases{{
  {true, Fault::NONE},
  {false, Fault::STEER_TRACKING},
}};

TEST(SafetyMonitor, WithoutARequirementTheYawRateRuleTakesOver)
{
  // No measured angle at all: a missing measurement is not a fault here,
  // and the yaw rate alone decides whether a 0.3 rad command is followed.
  for (const TurnCase & c : kTurnCases) {
    SCOPED_TRACE(c.turning ? "turning" : "straight");
    SafetyMonitor m(kYawCfg, 0.0);
    const double yaw_rate = c.turning ? 5.0 * std::tan(0.3) / kWheelbase : 0.0;
    double t = 0.0;
    while (t < 3.0) {
      m.on_lidar(t);
      m.on_command(t, 0.3);
      m.on_path(t);
      m.on_odom(t, 0.0, 0.0, 5.0, 0.0, yaw_rate, 0.01, 0.01);
      sensors(m, t, yaw_rate);
      t += 0.05;
    }
    EXPECT_EQ(m.check(t - 0.05), c.expected);
  }
}

// --- The EKF's inputs (#126) ---

// _without's keyword arguments: which of the EKF's inputs keep arriving.
struct Keep
{
  bool imu = true;
  bool wheels = true;
};

// Drive with every stream fresh except the ones switched off; return the last time.
double without(
  SafetyMonitor & m, double start, double end, const Keep & keep = {}, double dt = 0.02)
{
  double t = start;
  while (t <= end + 1e-9) {
    m.on_lidar(t);
    m.on_command(t, 0.0);
    m.on_path(t);
    m.on_steering(t, 0.0);
    // The EKF predicts on its own timer: odometry stays fresh and finite.
    m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
    if (keep.imu) {
      m.on_imu(t, 0.0);
    }
    if (keep.wheels) {
      m.on_wheels(t);
    }
    t += dt;
  }
  return t - dt;
}

// The two sensor-loss tests' cases: which input dies, the fault it should
// give, and that fault's timeout.
struct LostSensor
{
  std::string_view lost;
  Fault fault;
  double timeout;
};

constexpr std::array<LostSensor, 2> kLostSensors{{
  {"imu", Fault::IMU_STALE, kCfg.imu_timeout_s},
  {"wheels", Fault::WHEEL_STALE, kCfg.wheel_timeout_s},
}};

TEST(SafetyMonitor, SensorThatStopsIsStaleAlthoughOdomStaysFresh)
{
  for (const LostSensor & c : kLostSensors) {
    SCOPED_TRACE(c.lost);
    SafetyMonitor m(kCfg, 0.0);
    const double last = drive(m, 0.0, 1.0);
    const Keep keep{.imu = c.lost != "imu", .wheels = c.lost != "wheels"};
    double t = without(m, last + 0.02, last + c.timeout - 0.02, keep);
    EXPECT_EQ(m.check(t), Fault::NONE);
    t = without(m, t + 0.02, last + c.timeout + 0.04, keep);
    EXPECT_EQ(m.check(t), c.fault);
  }
}

TEST(SafetyMonitor, SensorThatNeverArrivesIsStale)
{
  for (const LostSensor & c : kLostSensors) {
    SCOPED_TRACE(c.lost);
    SafetyMonitor m(kCfg, 0.0);
    const double t = without(m, 0.0, 0.5, {.imu = c.lost != "imu", .wheels = c.lost != "wheels"});
    EXPECT_EQ(m.check(t), c.fault);
  }
}

TEST(SafetyMonitor, SensorChecksCanBeOff)
{
  // A stack that does not read the IMU or wheel speeds (estimator:=truth).
  constexpr SafetyConfig cfg{
    .wheelbase_m = kWheelbase,
    .max_speed_mps = 15.0,
    .monitor_imu = false,
    .monitor_wheels = false};
  SafetyMonitor m(cfg, 0.0);
  const double t = without(m, 0.0, 2.0, {.imu = false, .wheels = false});
  EXPECT_EQ(m.check(t), Fault::NONE);
}

TEST(SafetyMonitor, DeadSensorRanksBelowThePoseAndAboveEverythingElse)
{
  SafetyMonitor m(kCfg, 0.0);
  const double last = drive(m, 0.0, 1.0);
  // The IMU, the wheels, the command and the cloud all stop; odom keeps coming.
  double t = last;
  while (t < last + 0.5) {
    t += 0.02;
    m.on_steering(t, 0.0);
    m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
  }
  EXPECT_EQ(m.check(t), Fault::IMU_STALE);
  m.on_imu(t, 0.0);
  EXPECT_EQ(m.check(t), Fault::WHEEL_STALE);
  m.on_odom(t, 0.0, 0.0, 400.0, 0.0, 0.0, 0.01, 0.01);
  EXPECT_EQ(m.check(t), Fault::EKF_DIVERGED);
}

TEST(SafetyMonitor, YawRateRuleReadsTheGyroNotTheEstimate)
{
  // The estimate says the car turns as commanded; only the gyro knows
  // whether it does, so a frozen or wrong estimate cannot hide a stuck
  // actuator.
  for (const TurnCase & c : kTurnCases) {
    SCOPED_TRACE(c.turning ? "gyro turning" : "gyro straight");
    SafetyMonitor m(kYawCfg, 0.0);
    const double turning = 5.0 * std::tan(0.3) / kWheelbase;
    double t = 0.0;
    while (t < 3.0) {
      m.on_lidar(t);
      m.on_command(t, 0.3);
      m.on_path(t);
      m.on_odom(t, 0.0, 0.0, 5.0, 0.0, turning, 0.01, 0.01);
      sensors(m, t, c.turning ? turning : 0.0);
      t += 0.05;
    }
    EXPECT_EQ(m.check(t - 0.05), c.expected);
  }
}

TEST(SafetyMonitor, WithoutAnImuTheYawRateRuleReadsTheOdometry)
{
  constexpr SafetyConfig cfg{
    .wheelbase_m = kWheelbase,
    .max_speed_mps = 15.0,
    .monitor_imu = false,
    .require_steer_measurement = false};
  for (const TurnCase & c : kTurnCases) {
    SCOPED_TRACE(c.turning ? "turning" : "straight");
    SafetyMonitor m(cfg, 0.0);
    const double yaw_rate = c.turning ? 5.0 * std::tan(0.3) / kWheelbase : 0.0;
    double t = 0.0;
    while (t < 3.0) {
      m.on_lidar(t);
      m.on_command(t, 0.3);
      m.on_path(t);
      m.on_odom(t, 0.0, 0.0, 5.0, 0.0, yaw_rate, 0.01, 0.01);
      m.on_wheels(t);
      t += 0.05;
    }
    EXPECT_EQ(m.check(t - 0.05), c.expected);
  }
}

TEST(SafetyMonitor, NonFiniteGyroIsNotReadAsASteeringFault)
{
  // The node drops a NaN gyro and trips IMU_STALE. If one comes here all the
  // same, the yaw-rate rule must not blame the steering for it.
  SafetyMonitor m(kYawCfg, 0.0);
  const double turning = 5.0 * std::tan(0.3) / kWheelbase;
  double t = 0.0;
  while (t < 3.0) {
    m.on_lidar(t);
    m.on_command(t, 0.3);
    m.on_path(t);
    m.on_odom(t, 0.0, 0.0, 5.0, 0.0, turning, 0.01, 0.01);
    m.on_imu(t, kNan);
    m.on_wheels(t);
    t += 0.05;
  }
  EXPECT_EQ(m.check(t - 0.05), Fault::NONE);
}

// --- A dead mission_manager (#127) ---

// Drive healthy; mission status at 10 Hz while status is on.
double mission(
  SafetyMonitor & m, double start, double end, bool state_armed, bool status = true,
  double dt = 0.05)
{
  double t = start;
  double next_status = start;
  while (t <= end + 1e-9) {
    healthy(m, t);
    if (status && t >= next_status - 1e-9) {
      m.on_mission(t, state_armed);
      next_status += 0.1;
    }
    t += dt;
  }
  return t - dt;
}

TEST(SafetyMonitor, MissionStatusThatStopsWhileArmedIsStale)
{
  SafetyMonitor m(kCfg, 0.0);
  const double last = mission(m, 0.0, 2.0, /*state_armed=*/true);
  m.on_mission(last, true);  // the last status DRIVING sent before dying
  double t = mission(m, last + 0.05, last + kCfg.mission_timeout_s - 0.05, true, /*status=*/false);
  EXPECT_EQ(m.check(t), Fault::NONE);
  t = mission(m, t + 0.05, last + kCfg.mission_timeout_s + 0.1, true, /*status=*/false);
  EXPECT_EQ(m.check(t), Fault::MISSION_STALE);
}

TEST(SafetyMonitor, MissionStatusThatStopsWhileNotArmedIsNotAFault)
{
  // OFF, FINISHED and EMERGENCY: the car is not driving, or already stopped.
  SafetyMonitor m(kCfg, 0.0);
  const double last = mission(m, 0.0, 2.0, /*state_armed=*/false);
  const double t = mission(m, last + 0.05, last + 3.0, false, /*status=*/false);
  EXPECT_EQ(m.check(t), Fault::NONE);
}

TEST(SafetyMonitor, MissionStatusThatNeverArrivesIsNotAFault)
{
  // The manager is still coming up; nothing has armed.
  SafetyMonitor m(kCfg, 0.0);
  const double t = mission(m, 0.0, 3.0, /*state_armed=*/true, /*status=*/false);
  EXPECT_EQ(m.check(t), Fault::NONE);
}

TEST(SafetyMonitor, AStatusThatLeavesTheArmedStatesClearsTheCheck)
{
  SafetyMonitor m(kCfg, 0.0);
  const double last = mission(m, 0.0, 1.0, /*state_armed=*/true);
  m.on_mission(last + 0.1, false);  // FINISHED, then the manager exits
  const double t = mission(m, last + 0.15, last + 2.0, false, /*status=*/false);
  EXPECT_EQ(m.check(t), Fault::NONE);
}

TEST(SafetyMonitor, DeadMissionManagerRanksAboveTheCommand)
{
  SafetyMonitor m(kCfg, 0.0);
  const double last = mission(m, 0.0, 1.0, /*state_armed=*/true);
  // pure_pursuit dies too: the command and the status both stop.
  double t = last;
  while (t < last + 1.0) {
    t += 0.02;
    m.on_lidar(t);
    m.on_steering(t, 0.0);
    m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
    sensors(m, t);
  }
  EXPECT_EQ(m.check(t), Fault::MISSION_STALE);
}

// Command 0.3 rad on the yaw-rate rule; the gyro says how much the car turns.
void yaw_tick(SafetyMonitor & m, double t, double gyro)
{
  m.on_lidar(t);
  m.on_command(t, 0.3);
  m.on_path(t);
  m.on_odom(t, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
  m.on_imu(t, gyro);
  m.on_wheels(t);
}

TEST(SafetyMonitor, AGapInTheGyroRestartsTheMismatchWindow)
{
  // 0.85 s of mismatch, a 4 s gap of NaN gyro samples, then one more
  // mismatching sample: the gap does not count as mismatch.
  SafetyMonitor m(kYawCfg, 0.0);
  double t = 0.0;
  while (t < 0.9) {
    yaw_tick(m, t, 0.0);
    t += 0.05;
  }
  while (t < 4.9) {
    yaw_tick(m, t, kNan);
    t += 0.05;
  }
  yaw_tick(m, t, 0.0);
  EXPECT_EQ(m.check(t), Fault::NONE);
  const double end = t + kYawCfg.steer_window_s + 0.1;
  while (t < end) {
    t += 0.05;
    yaw_tick(m, t, 0.0);
  }
  EXPECT_EQ(m.check(t), Fault::STEER_TRACKING);
}

// --- The planner's cone map (Sim v2's frozen-map stop) ---

constexpr SafetyConfig kNoLidarCfg{
  .wheelbase_m = kWheelbase, .max_speed_mps = 15.0, .monitor_lidar = false};

// Python's round(x, 9), which _perceive only uses to keep its times tidy: it
// lands start + i * dt on the double nearest the decimal time, as Python does.
double round9(double x) { return std::nearbyint(x * 1e9) / 1e9; }

using Cloud = std::function<bool(double)>;
using Stamp = std::function<std::optional<double>(double)>;

// _perceive's keyword arguments.
struct PerceiveArgs
{
  Cloud cloud = [](double) { return true; };
  Stamp stamp = [](double t) -> std::optional<double> { return t; };
  bool driving = true;
  double dt = 0.05;
};

// When _perceive first saw a fault, and which.
using Seen = std::optional<std::pair<double, Fault>>;

const Stamp kNoMap = [](double) -> std::optional<double> { return std::nullopt; };

// Tick at 20 Hz with every other stream fresh; return the first fault seen.
//
// A cloud arrives when cloud(t), and a cone map stamped stamp(t) (nullopt: no
// map). Each tick also carries the mission status, DRIVING when driving.
Seen perceive(SafetyMonitor & m, double start, double end, const PerceiveArgs & a = {})
{
  // std::nearbyint rounds half to even, as Python's round() does.
  const int ticks = static_cast<int>(std::nearbyint((end - start) / a.dt)) + 1;
  for (int i = 0; i < ticks; ++i) {
    const double t = round9(start + i * a.dt);
    m.on_mission(t, true, a.driving);
    m.on_command(t, 0.0);
    m.on_path(t);
    m.on_steering(t, 0.0);
    m.on_odom(t, 5.0 * t, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
    sensors(m, t);
    if (a.cloud(t)) {
      m.on_lidar(t);
    }
    m.on_cone_map(t, a.stamp(t));
    const Fault fault = m.check(t);
    if (fault != Fault::NONE) {
      return std::pair{t, fault};
    }
  }
  return std::nullopt;
}

TEST(SafetyMonitor, ConeMapThatAdvancesWithTheLidarNeverTrips)
{
  SafetyMonitor m(kCfg, 0.0);
  EXPECT_EQ(perceive(m, 0.0, 30.0), std::nullopt);
}

TEST(SafetyMonitor, ConeMapThatStopsWhileCloudsArriveTrips)
{
  // odom_nan_v8_r2: the detector kept mapping, the planner's map did not
  // move. Fusion's timer republishing the old map is no fresher than silence.
  const std::vector<std::pair<std::string_view, Stamp>> cases = {
    {"republished", [](double t) -> std::optional<double> { return std::min(t, 5.0); }},
    {"silent",
     [](double t) -> std::optional<double> {
       return t <= 5.0 ? std::optional<double>(t) : std::nullopt;
     }},
  };
  for (const auto & [frozen, stamp] : cases) {
    SCOPED_TRACE(frozen);
    SafetyMonitor m(kCfg, 0.0);
    const Seen seen = perceive(m, 0.0, 10.0, {.stamp = stamp});
    ASSERT_NE(seen, std::nullopt);
    EXPECT_EQ(seen->second, Fault::PERCEPTION_STALE);
    EXPECT_NEAR(seen->first, 5.0 + kCfg.perception_timeout_s + 0.05, 1e-9);
  }
}

TEST(SafetyMonitor, ALidarGapUnderItsTimeoutNeverTripsTheMap)
{
  // The map stands still with the LiDAR, for longer than the map timeout
  // on a CPU-rendered machine, and catches up with the next cloud.
  constexpr SafetyConfig slow_lidar{
    .wheelbase_m = kWheelbase, .max_speed_mps = 15.0, .lidar_timeout_s = 1.5};
  const std::vector<std::pair<SafetyConfig, double>> cases = {
    {kCfg, 0.25},
    // A CPU-rendered machine's LiDAR (#123): a long gap under its timeout.
    {slow_lidar, 1.4},
  };
  for (const auto & [cfg, gap] : cases) {
    SCOPED_TRACE(testing::Message() << "gap " << gap);
    SafetyMonitor m(cfg, 0.0);
    const Cloud cloud = [width = gap](double t) {
      for (const double s : {5.0, 10.0, 15.0}) {
        if (s < t && t < s + width) {
          return false;
        }
      }
      return true;
    };
    const Stamp stamp = [cloud](double t) -> std::optional<double> {
      return cloud(t) ? std::optional<double>(t) : std::nullopt;
    };
    EXPECT_EQ(perceive(m, 0.0, 20.0, {.cloud = cloud, .stamp = stamp}), std::nullopt);
  }
}

TEST(SafetyMonitor, ADeadLidarIsLidarStaleNotPerceptionStale)
{
  SafetyMonitor m(kCfg, 0.0);
  const Cloud cloud = [](double t) { return t < 5.0; };
  const Stamp stamp = [](double t) -> std::optional<double> {
    return t < 5.0 ? std::optional<double>(t) : std::nullopt;
  };
  const Seen seen = perceive(m, 0.0, 10.0, {.cloud = cloud, .stamp = stamp});
  ASSERT_NE(seen, std::nullopt);
  EXPECT_EQ(seen->second, Fault::LIDAR_STALE);
}

TEST(SafetyMonitor, NoMapIsAFaultOnlyWhileDriving)
{
  // A course with no cones in view must not withhold the heartbeat READY waits
  // for. The car then has no path, so it does not get to READY anyway.
  SafetyMonitor m(kCfg, 0.0);
  EXPECT_EQ(perceive(m, 0.0, 10.0, {.stamp = kNoMap, .driving = false}), std::nullopt);
  // DRIVING with no map ever: driving blind.
  const Seen seen = perceive(m, 10.05, 11.0, {.stamp = kNoMap});
  ASSERT_NE(seen, std::nullopt);
  EXPECT_NEAR(seen->first, 10.05, 1e-9);
  EXPECT_EQ(seen->second, Fault::PERCEPTION_STALE);
}

TEST(SafetyMonitor, AMapThatStopsIsAFaultBeforeDrivingToo)
{
  // #684: the detector died in front of the course. The planner still sends its
  // path from the old map, so only the age of the map shows it.
  SafetyMonitor m(kCfg, 0.0);
  const Stamp frozen = [](double t) -> std::optional<double> { return std::min(t, 5.0); };
  const Seen seen = perceive(m, 0.0, 10.0, {.stamp = frozen, .driving = false});
  ASSERT_NE(seen, std::nullopt);
  EXPECT_EQ(seen->second, Fault::PERCEPTION_STALE);
  EXPECT_NEAR(seen->first, 5.0 + kCfg.perception_timeout_s + 0.05, 1e-9);
}

TEST(SafetyMonitor, AnEmptyMapEndsTheFaultOnlyBeforeDriving)
{
  // The detector clears its map after a reset. It is alive, and sees no cone yet.
  for (const std::optional<double> empty : {std::optional<double>(), std::optional<double>(0.0)}) {
    SafetyMonitor m(kCfg, 0.0);
    const Stamp cleared = [empty](double t) { return t <= 5.0 ? std::optional<double>(t) : empty; };
    EXPECT_EQ(perceive(m, 0.0, 10.0, {.stamp = cleared, .driving = false}), std::nullopt);
    const Seen seen = perceive(m, 10.05, 11.0, {.stamp = cleared});
    ASSERT_NE(seen, std::nullopt);
    EXPECT_NEAR(seen->first, 10.05, 1e-9);
    EXPECT_EQ(seen->second, Fault::PERCEPTION_STALE);
  }
}

TEST(SafetyMonitor, AMapFromBeforeDrivingStillCounts)
{
  SafetyMonitor m(kCfg, 0.0);
  EXPECT_EQ(perceive(m, 0.0, 5.0, {.driving = false}), std::nullopt);
  const Stamp five = [](double) -> std::optional<double> { return 5.0; };
  EXPECT_EQ(perceive(m, 5.05, 6.0, {.stamp = five}), std::nullopt);
  const Seen seen = perceive(m, 6.05, 7.0, {.stamp = five});
  ASSERT_NE(seen, std::nullopt);
  EXPECT_NEAR(seen->first, 6.05, 1e-9);
  EXPECT_EQ(seen->second, Fault::PERCEPTION_STALE);
}

TEST(SafetyMonitor, ARestartedMapWithOlderStampsStillAdvances)
{
  SafetyMonitor m(kCfg, 0.0);
  const Stamp restarted = [](double t) -> std::optional<double> { return t < 5.0 ? t : t - 4.9; };
  EXPECT_EQ(perceive(m, 0.0, 20.0, {.stamp = restarted}), std::nullopt);
}

TEST(SafetyMonitor, AMapWithoutConesOrAStampIsNotFresh)
{
  const std::vector<std::pair<std::string_view, std::optional<double>>> cases = {
    {"None", std::nullopt}, {"0.0", 0.0}, {"nan", kNan}};
  for (const auto & [name, stamp] : cases) {
    SCOPED_TRACE(name);
    SafetyMonitor m(kCfg, 0.0);
    m.on_cone_map(1.0, 1.0);
    m.on_cone_map(2.0, stamp);
    EXPECT_EQ(m.last_cone_map(), std::optional<double>(1.0));
  }
}

TEST(SafetyMonitor, WithoutTheLidarCheckTheMapAgeItselfCounts)
{
  const Cloud no_cloud = [](double) { return false; };
  const Stamp frozen = [](double t) -> std::optional<double> { return std::min(t, 5.0); };
  SafetyMonitor m(kNoLidarCfg, 0.0);
  const Seen seen = perceive(m, 0.0, 10.0, {.cloud = no_cloud, .stamp = frozen});
  ASSERT_NE(seen, std::nullopt);
  EXPECT_EQ(seen->second, Fault::PERCEPTION_STALE);
  EXPECT_NEAR(seen->first, 5.0 + kCfg.perception_timeout_s + 0.05, 1e-9);
  // A clock that jumped backwards leaves the map in the future: stale.
  m = SafetyMonitor(kNoLidarCfg, 0.0);
  EXPECT_EQ(perceive(m, 0.0, 5.0, {.cloud = no_cloud}), std::nullopt);
  const Seen rewound = perceive(m, 1.0, 1.0, {.cloud = no_cloud, .stamp = kNoMap});
  ASSERT_NE(rewound, std::nullopt);
  EXPECT_EQ(rewound->second, Fault::PERCEPTION_STALE);
}

TEST(SafetyMonitor, PerceptionCheckCanBeOff)
{
  constexpr SafetyConfig cfg{
    .wheelbase_m = kWheelbase, .max_speed_mps = 15.0, .monitor_perception = false};
  SafetyMonitor m(cfg, 0.0);
  EXPECT_EQ(perceive(m, 0.0, 10.0, {.stamp = kNoMap}), std::nullopt);
}

TEST(SafetyMonitor, StalePoseRanksAboveAStaleMap)
{
  // The detector registers clouds on the pose, so a dead EKF explains the map.
  SafetyMonitor m(kCfg, 0.0);
  EXPECT_EQ(perceive(m, 0.0, 5.0), std::nullopt);
  double t = 5.0;
  while (t < 6.5) {
    t += 0.05;
    m.on_mission(t, true, true);
    m.on_lidar(t);
    m.on_command(t, 0.0);
    m.on_path(t);
    m.on_steering(t, 0.0);
    sensors(m, t);
  }
  EXPECT_EQ(m.check(t), Fault::ODOM_STALE);
}

// --- The path, a LiDAR that sees nothing, and limits that are no limits (#614) ---

// What one tick of the stack gets, and what a case changes.
struct TickArgs
{
  std::string_view state = "DRIVING";
  bool path = true;
  double delay = 0.0;
  bool sees = true;
};

// Feed every stream but the ones that a case stops, and check.
Fault tick(SafetyMonitor & m, double t, const TickArgs & a = {})
{
  m.on_mission(t, a.state == "READY" || a.state == "DRIVING", a.state == "DRIVING");
  m.on_lidar(t, a.delay, a.sees);
  m.on_cone_map(t, t);
  m.on_command(t, 0.0);
  if (a.path) {
    m.on_path(t);
  }
  m.on_steering(t, 0.0);
  feed_odom(m, t, {});
  sensors(m, t);
  return m.check(t);
}

constexpr std::array<std::string_view, 4> kTickStates{"OFF", "READY", "DRIVING", "FINISHED"};

TEST(SafetyMonitor, APlannerThatStopsTrips)
{
  for (const std::string_view state : kTickStates) {
    SCOPED_TRACE(state);
    SafetyMonitor m(kCfg, 0.0);
    for (int i = 0; i < 101; ++i) {
      ASSERT_EQ(tick(m, 0.05 * i, {.state = state}), Fault::NONE);
    }
    // The last path came at 5.0 s. 0.6 s is two paths missed at 5 Hz.
    EXPECT_EQ(tick(m, 5.59, {.state = state, .path = false}), Fault::NONE);
    EXPECT_EQ(tick(m, 5.61, {.state = state, .path = false}), Fault::PATH_STALE);
    EXPECT_EQ(tick(m, 5.66, {.state = state}), Fault::NONE);
  }
}

TEST(SafetyMonitor, APathThatNeverArrivesIsStale)
{
  SafetyMonitor m(kCfg, 0.0);
  EXPECT_EQ(tick(m, 0.59, {.state = "OFF", .path = false}), Fault::NONE);
  EXPECT_EQ(tick(m, 0.61, {.state = "OFF", .path = false}), Fault::PATH_STALE);
}

TEST(SafetyMonitor, APathAtTheRateOfThePlannerWithOneLostNeverTrips)
{
  SafetyMonitor m(kCfg, 0.0);
  for (int i = 0; i < 400; ++i) {
    // 5 Hz, and every tenth path is lost.
    ASSERT_EQ(tick(m, 0.05 * i, {.path = i % 4 == 0 && i % 40 != 20}), Fault::NONE);
  }
}

TEST(SafetyMonitor, ALidarThatSeesNothingTripsAlthoughItsCloudsArrive)
{
  // The detector sends its old map with a new stamp for such a cloud, so the
  // map is fresh here too.
  for (const std::string_view state : kTickStates) {
    SCOPED_TRACE(state);
    SafetyMonitor m(kCfg, 0.0);
    for (int i = 0; i < 101; ++i) {
      ASSERT_EQ(tick(m, 0.05 * i, {.state = state}), Fault::NONE);
    }
    EXPECT_EQ(tick(m, 5.29, {.state = state, .sees = false}), Fault::NONE);
    EXPECT_EQ(tick(m, 5.31, {.state = state, .sees = false}), Fault::LIDAR_BLIND);
    EXPECT_EQ(tick(m, 5.36, {.state = state}), Fault::NONE);
  }
}

TEST(SafetyMonitor, ALidarThatNeverSeesAnythingTrips)
{
  SafetyMonitor m(kCfg, 0.0);
  EXPECT_EQ(tick(m, 0.29, {.state = "OFF", .sees = false}), Fault::NONE);
  EXPECT_EQ(tick(m, 0.31, {.state = "OFF", .sees = false}), Fault::LIDAR_BLIND);
}

TEST(SafetyMonitor, TwoCloudsWithoutAViewDoNotTrip)
{
  SafetyMonitor m(kCfg, 0.0);
  for (int i = 0; i < 300; ++i) {
    ASSERT_EQ(tick(m, 0.1 * i, {.sees = i % 10 != 4 && i % 10 != 5}), Fault::NONE);
  }
}

TEST(SafetyMonitor, ABlindLidarIsIgnoredWithItsCheckOff)
{
  SafetyMonitor m(kNoLidarCfg, 0.0);
  for (int i = 0; i < 20; ++i) {
    ASSERT_EQ(tick(m, 0.1 * i, {.sees = false}), Fault::NONE);
  }
}

TEST(SafetyMonitor, ACloudFarFromItsStampIsNotFresh)
{
  const std::vector<std::pair<double, bool>> cases = {
    {0.0, true},    {0.499, true},   {0.501, false}, {2.0, false}, {9.0, false},
    {-0.499, true}, {-0.501, false}, {kNan, false},  {kInf, false}};
  for (const auto & [delay, fresh] : cases) {
    SCOPED_TRACE(delay);
    SafetyMonitor m(kCfg, 0.0);
    EXPECT_EQ(tick(m, 0.0), Fault::NONE);
    std::vector<Fault> faults;
    for (int i = 1; i < 6; ++i) {
      faults.push_back(tick(m, 0.1 * i, {.delay = delay}));
    }
    const Fault late = fresh ? Fault::NONE : Fault::LIDAR_STALE;
    EXPECT_EQ(faults[1], Fault::NONE);
    EXPECT_EQ(faults[3], late);
    EXPECT_EQ(faults[4], late);
  }
}

TEST(SafetyMonitor, ALimitThatWouldTurnItsCheckOffIsRefused)
{
  // Every comparison with NaN is false, so such a check never trips.
  struct Limit
  {
    std::string name;
    double SafetyConfig::*field;
    bool zero = false;
    bool infinite = false;
  };
  const std::vector<Limit> limits = {
    {.name = "wheelbase_m", .field = &SafetyConfig::wheelbase_m},
    {.name = "max_speed_mps", .field = &SafetyConfig::max_speed_mps},
    {.name = "lidar_timeout_s", .field = &SafetyConfig::lidar_timeout_s},
    {.name = "perception_timeout_s", .field = &SafetyConfig::perception_timeout_s},
    {.name = "odom_timeout_s", .field = &SafetyConfig::odom_timeout_s},
    {.name = "imu_timeout_s", .field = &SafetyConfig::imu_timeout_s},
    {.name = "wheel_timeout_s", .field = &SafetyConfig::wheel_timeout_s},
    {.name = "mission_timeout_s", .field = &SafetyConfig::mission_timeout_s},
    {.name = "cmd_timeout_s", .field = &SafetyConfig::cmd_timeout_s},
    {.name = "path_timeout_s", .field = &SafetyConfig::path_timeout_s},
    {.name = "max_position_std_m", .field = &SafetyConfig::max_position_std_m, .zero = true},
    {.name = "max_speed_factor", .field = &SafetyConfig::max_speed_factor},
    {.name = "geofence_radius_m", .field = &SafetyConfig::geofence_radius_m},
    {.name = "max_steer_rate_rad_s",
     .field = &SafetyConfig::max_steer_rate_rad_s,
     .infinite = true},
    {.name = "max_steer_rad", .field = &SafetyConfig::max_steer_rad, .infinite = true},
    {.name = "steer_lag_s", .field = &SafetyConfig::steer_lag_s, .zero = true},
    {.name = "steer_angle_tol_rad", .field = &SafetyConfig::steer_angle_tol_rad, .zero = true},
    {.name = "steer_angle_window_s", .field = &SafetyConfig::steer_angle_window_s, .zero = true},
    {.name = "steer_angle_timeout_s", .field = &SafetyConfig::steer_angle_timeout_s},
    {.name = "steer_min_speed_mps", .field = &SafetyConfig::steer_min_speed_mps, .zero = true},
    {.name = "steer_yaw_rate_tol", .field = &SafetyConfig::steer_yaw_rate_tol, .zero = true},
    {.name = "steer_rel_tol", .field = &SafetyConfig::steer_rel_tol, .zero = true},
    {.name = "steer_window_s", .field = &SafetyConfig::steer_window_s, .zero = true},
    {.name = "teleop_max_speed_mps", .field = &SafetyConfig::teleop_max_speed_mps}};
  const auto monitor = [](const Limit & limit, double value) {
    SafetyConfig config = kCfg;
    config.*limit.field = value;
    return SafetyMonitor(config, 0.0);
  };
  for (const Limit & limit : limits) {
    SCOPED_TRACE(limit.name);
    std::vector<double> refused{kNan, -kInf, -0.1};
    std::vector<double> allowed{0.1, 1e6};
    (limit.infinite ? allowed : refused).push_back(kInf);
    (limit.zero ? allowed : refused).push_back(0.0);
    for (const double value : refused) {
      try {
        monitor(limit, value);
        ADD_FAILURE() << "accepted " << value;
      } catch (const std::invalid_argument & error) {
        EXPECT_EQ(std::string(error.what()).rfind(limit.name + " must be", 0), 0U) << error.what();
      }
    }
    for (const double value : allowed) {
      EXPECT_NO_THROW(monitor(limit, value)) << value;
    }
  }
}

// --- Priority, limits and the steering windows ---

TEST(SafetyMonitor, TheChecksRankInOneFixedOrder)
{
  // Every check has a fault. The checks then recover one by one from the top
  // of the list, and each recovery shows the next fault. Each step checks
  // twice, because a fault without a new sample is still a fault.
  SafetyMonitor m(kCfg, 0.0);
  const auto expect = [&m](Fault fault) {
    EXPECT_EQ(m.check(10.0), fault);
    EXPECT_EQ(m.check(10.0), fault) << "at the second check";
  };
  const double outside = kCfg.geofence_radius_m + 1.0;
  m.on_mission(0.0, true, true);
  feed_odom(m, 0.0, {});
  feed_odom(m, 0.1, {.x = outside});
  feed_odom(m, 0.1, {.x = kNan});
  m.on_command(0.1, kInf);
  expect(Fault::ODOM_STALE);
  feed_odom(m, 10.0, {.x = kNan});
  expect(Fault::EKF_DIVERGED);
  feed_odom(m, 10.0, {.x = outside});
  expect(Fault::IMU_STALE);
  m.on_imu(10.0, 0.0);
  expect(Fault::WHEEL_STALE);
  m.on_wheels(10.0);
  expect(Fault::MISSION_STALE);
  m.on_mission(10.0, true, true);
  expect(Fault::CMD_STALE);
  m.on_command(10.0, kInf);
  expect(Fault::CMD_INVALID);
  m.on_command(10.0, 0.0);
  expect(Fault::LIDAR_STALE);
  m.on_lidar(10.0, 0.0, /*sees=*/false);
  expect(Fault::LIDAR_BLIND);
  m.on_lidar(10.0);
  expect(Fault::PATH_STALE);
  m.on_path(10.0);
  expect(Fault::PERCEPTION_STALE);
  // Without a map, the map check ends with DRIVING and comes back with it.
  m.on_mission(10.0, true, false);
  expect(Fault::GEOFENCE);
  m.on_mission(10.0, true, true);
  expect(Fault::PERCEPTION_STALE);
  m.on_cone_map(10.0, 10.0);
  expect(Fault::GEOFENCE);
  feed_odom(m, 10.0, {});
  expect(Fault::STEER_TRACKING);
  m.on_steering(10.0, 0.0);
  expect(Fault::NONE);
}

TEST(SafetyMonitor, TheSpeedAndTheUncertaintyHaveTheirOwnLimits)
{
  // The limits are 2 x 10 m/s in any direction and a 2 m standard deviation
  // on either axis. The estimate reports a variance.
  constexpr SafetyConfig cfg{
    .wheelbase_m = kWheelbase,
    .max_speed_mps = 10.0,
    .max_position_std_m = 2.0,
    .max_speed_factor = 2.0};
  struct LimitCase
  {
    std::string_view name;
    Odom odom;
    Fault expected;
  };
  const std::vector<LimitCase> cases = {
    {"vx=19", {.vx = 19.0}, Fault::NONE},
    {"vx=21", {.vx = 21.0}, Fault::EKF_DIVERGED},
    {"vx=-21", {.vx = -21.0}, Fault::EKF_DIVERGED},
    {"vx=vy=15", {.vx = 15.0, .vy = 15.0}, Fault::EKF_DIVERGED},
    {"std_x=1.9", {.var_x = 1.9 * 1.9}, Fault::NONE},
    {"std_x=2.1", {.var_x = 2.1 * 2.1}, Fault::EKF_DIVERGED},
    {"std_y=2.1", {.var_y = 2.1 * 2.1}, Fault::EKF_DIVERGED},
  };
  for (const LimitCase & c : cases) {
    SCOPED_TRACE(c.name);
    SafetyMonitor m(cfg, 0.0);
    feed_odom(m, 0.0, c.odom);
    EXPECT_EQ(m.check(0.0), c.expected);
  }
}

TEST(SafetyMonitor, SteeringToTheRightIsCheckedLikeTheLeft)
{
  // The cases above turn left. These are the same turns to the right.
  SafetyMonitor step(kRateCfg, 0.0);
  EXPECT_EQ(
    steer_run(
      step, [](double t) { return t >= 1.0 ? -0.5 : 0.0; },
      [](double t) { return -std::min(0.5, std::max(0.0, t - 1.0)); }, 4.0),
    std::nullopt);
  constexpr SafetyConfig lock_cfg{
    .wheelbase_m = kWheelbase, .max_speed_mps = 15.0, .max_steer_rad = 0.55};
  SafetyMonitor lock(lock_cfg, 0.0);
  EXPECT_EQ(
    steer_run(lock, [](double) { return -0.7; }, [](double) { return -0.55; }, 3.0), std::nullopt);
  SafetyMonitor frozen(kCfg, 0.0);
  const std::optional<double> trip =
    steer_run(frozen, [](double t) { return -0.1 - 0.1 * t; }, [](double) { return -0.1; }, 3.0);
  ASSERT_NE(trip, std::nullopt);
  EXPECT_NEAR(
    *trip, kCfg.steer_angle_tol_rad / 0.1 + kCfg.steer_lag_s + kCfg.steer_angle_window_s, 0.05);
}

TEST(SafetyMonitor, TheReferenceStartsWhereTheWheelsAre)
{
  // At 1 rad/s a reference that starts 0.5 rad away from the wheels needs
  // 0.5 s to arrive, and the rule trips after 0.2 s. The wheels are at 0.5 rad
  // at the first sample, and at 0 when a bad command ends.
  SafetyMonitor m(kRateCfg, 0.0);
  const Angle commands = [](double t) {
    if (t < 1.0) {
      return 0.5;
    }
    return t < 2.0 ? kNan : 0.0;
  };
  EXPECT_EQ(
    steer_run(m, commands, [](double t) { return t < 1.0 ? 0.5 : 0.0; }, 3.0), std::nullopt);
  // A sim reset starts the clock at 0 again, with the wheels at -0.5 rad.
  const Angle right = [](double) { return -0.5; };
  EXPECT_EQ(steer_run(m, right, right, 1.0), std::nullopt);
}

// The rules that can find a steering fault: the measured angle, required or
// not, and the yaw rate when no angle ever arrives.
struct SteeringRule
{
  std::string_view name;
  SafetyConfig cfg;
  bool measured;
  double window;
};

constexpr std::array<SteeringRule, 3> kSteeringRules{{
  {"required angle", kCfg, true, kCfg.steer_angle_window_s},
  {"optional angle", kYawCfg, true, kYawCfg.steer_angle_window_s},
  {"yaw rate", kYawCfg, false, kYawCfg.steer_window_s},
}};

// Command 0.3 rad for some ticks of a tenth of the rule's window; return the
// last fault. The car follows, or the rule's own sensor shows a mismatch. A
// NaN angle is a mismatch at any reference.
Fault steer_ticks(SafetyMonitor & m, const SteeringRule & rule, double & t, int ticks, bool follows)
{
  const double turning = 5.0 * std::tan(0.3) / kWheelbase;
  Fault fault = Fault::NONE;
  for (int i = 0; i < ticks; ++i) {
    t += rule.window / 10.0;
    m.on_lidar(t);
    m.on_command(t, 0.3);
    m.on_path(t);
    feed_odom(m, t, {});
    m.on_wheels(t);
    m.on_imu(t, follows || rule.measured ? turning : 0.0);
    if (rule.measured) {
      m.on_steering(t, follows ? 0.3 : kNan);
    }
    fault = m.check(t);
  }
  return fault;
}

TEST(SafetyMonitor, ASteeringMismatchCountsOnlyWhileItLasts)
{
  for (const SteeringRule & rule : kSteeringRules) {
    SCOPED_TRACE(rule.name);
    SafetyMonitor m(rule.cfg, 0.0);
    double t = 0.0;
    EXPECT_EQ(steer_ticks(m, rule, t, 5, true), Fault::NONE);
    // Two mismatches of 0.7 windows do not add up to one of 1.4.
    EXPECT_EQ(steer_ticks(m, rule, t, 7, false), Fault::NONE);
    EXPECT_EQ(steer_ticks(m, rule, t, 1, true), Fault::NONE);
    EXPECT_EQ(steer_ticks(m, rule, t, 7, false), Fault::NONE);
    // The second one goes on past its window, and ends when the car follows.
    EXPECT_EQ(steer_ticks(m, rule, t, 5, false), Fault::STEER_TRACKING);
    EXPECT_EQ(steer_ticks(m, rule, t, 1, true), Fault::NONE);
  }
}

TEST(SafetyMonitor, ASteeringMismatchCountsAgainAfterAClockReset)
{
  // A mismatch starts at 100 s, and a sim reset takes the clock back to 0.
  // The window must not wait until the clock reaches 100 s again.
  for (const SteeringRule & rule : kSteeringRules) {
    SCOPED_TRACE(rule.name);
    SafetyMonitor m(rule.cfg, 0.0);
    double t = 100.0;
    EXPECT_EQ(steer_ticks(m, rule, t, 3, false), Fault::NONE);
    t = 0.0;
    EXPECT_EQ(steer_ticks(m, rule, t, 12, false), Fault::STEER_TRACKING);
  }
}

TEST(SafetyMonitor, TheYawRateBandIsTheWiderOfItsTwoTolerances)
{
  // At 5 m/s, 0.3 rad gives 1.0 rad/s and a relative band of 0.5 rad/s.
  // 0.03 rad gives 0.1 rad/s, where the absolute band of 0.15 rad/s is wider.
  constexpr SafetyConfig cfg{
    .wheelbase_m = kWheelbase,
    .max_speed_mps = 15.0,
    .require_steer_measurement = false,
    .steer_yaw_rate_tol = 0.15,
    .steer_rel_tol = 0.5};
  struct BandCase
  {
    double speed;
    double command;
    double error;
    Fault expected;
  };
  const std::vector<BandCase> cases = {
    {5.0, 0.3, 0.4, Fault::NONE},  {5.0, 0.3, 0.6, Fault::STEER_TRACKING},
    {5.0, 0.03, 0.1, Fault::NONE}, {5.0, 0.03, 0.2, Fault::STEER_TRACKING},
    {-5.0, 0.3, 0.4, Fault::NONE}, {-5.0, 0.3, 0.6, Fault::STEER_TRACKING},
  };
  for (const BandCase & c : cases) {
    SCOPED_TRACE(testing::Message() << c.speed << " m/s, " << c.command << " rad, " << c.error);
    SafetyMonitor m(cfg, 0.0);
    const double yaw_rate = c.speed * std::tan(c.command) / kWheelbase + c.error;
    double t = 0.0;
    while (t < cfg.steer_window_s + 0.2) {
      t += 0.05;
      m.on_lidar(t);
      m.on_command(t, c.command);
      m.on_path(t);
      feed_odom(m, t, {.vx = c.speed});
      sensors(m, t, yaw_rate);
    }
    EXPECT_EQ(m.check(t), c.expected);
  }
}

}  // namespace
}  // namespace lhr_safety
