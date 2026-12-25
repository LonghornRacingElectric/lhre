// The speed command after a gap in the path (#617). Each stop sets the last
// command to 0. Before, the command then started again from 0 while the car
// still rolled. One empty path took a car from 4.9 m/s to 1.3 m/s.
#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <optional>
#include <random>
#include <vector>

#include "lhr_control/pursuit.hpp"

namespace lhr_control
{
namespace
{

constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
constexpr std::int64_t kPeriod = 50'000'000;
using Path = std::vector<Point>;

// The speed limits of the Gazebo launch. In one tick, the command rises by
// 0.05 m/s or falls by 0.1 m/s.
PursuitConfig launch_config(double v_max = 5.0)
{
  PursuitConfig c;
  c.wheelbase = 1.55;
  c.max_steer = 0.55;
  c.closed_path = false;
  c.lookahead_dist = 5.0;
  c.lookahead_min = 2.0;
  c.lookahead_curvature_gain = 9.0;
  c.a_lat_max = 3.0;
  c.v_min = 1.0;
  c.v_max = v_max;
  c.max_accel = 1.0;
  c.max_decel = 2.0;
  c.control_hz = 20.0;
  return c;
}

Path straight(int count)
{
  Path path;
  for (int k = 0; k < count; ++k) {
    path.push_back({static_cast<double>(k), 0.0});
  }
  return path;
}

// A car that stands at the start of the path and says that it has some speed.
class Driver
{
public:
  explicit Driver(const PursuitConfig & c, double command) : core(c)
  {
    core.set_previous_speed(command);
  }

  std::optional<double> tick(const Path & path, std::optional<double> measured)
  {
    core.centerline(path, stamp);
    return tick(measured);
  }

  // A tick with no new path.
  std::optional<double> tick(std::optional<double> measured)
  {
    core.odom(x, 0.0, 0.0, 0.0, 0.0, 1.0, measured);
    const auto command = core.tick(stamp);
    stamp += kPeriod;
    return command ? std::optional(command->speed) : std::nullopt;
  }

  void gap(int ticks, std::optional<double> measured)
  {
    for (int k = 0; k < ticks; ++k) {
      EXPECT_EQ(tick(Path{}, measured), 0.0);
    }
  }

  PursuitCore core;
  double x = 0.0;
  std::int64_t stamp = 0;
};

// The first command after a gap in the path.
std::optional<double> after_gap(
  int ticks, std::optional<double> measured, double before = 5.0,
  const PursuitConfig & c = launch_config())
{
  Driver driver(c, before);
  driver.gap(ticks, measured);
  return driver.tick(straight(30), measured);
}

TEST(PathGap, TheCommandGoesOnFromWhatMaxDecelLeft)
{
  EXPECT_NEAR(after_gap(1, 5.0).value(), 4.9 + 0.05, 1e-12);
  EXPECT_NEAR(after_gap(4, 5.0).value(), 4.6 + 0.05, 1e-12);
  EXPECT_NEAR(after_gap(10, 5.0).value(), 4.0 + 0.05, 1e-12);
  EXPECT_NEAR(after_gap(20, 5.0).value(), 3.0 + 0.05, 1e-12);
}

// 5 m/s needs 50 ticks of max_decel.
TEST(PathGap, AStopThatIsLongEnoughStartsFromZero)
{
  EXPECT_NEAR(after_gap(49, 5.0).value(), 0.1 + 0.05, 1e-12);
  EXPECT_NEAR(after_gap(50, 5.0).value(), 0.05, 1e-12);
  EXPECT_NEAR(after_gap(51, 5.0).value(), 0.05, 1e-12);
  EXPECT_NEAR(after_gap(500, 5.0).value(), 0.05, 1e-12);
}

TEST(PathGap, TheMeasuredSpeedCanOnlyMakeTheCommandLower)
{
  // A car that is slower than its command, just above and just below it.
  EXPECT_NEAR(after_gap(1, 3.5).value(), 3.55, 1e-12);
  EXPECT_NEAR(after_gap(1, 4.89).value(), 4.94, 1e-12);
  EXPECT_NEAR(after_gap(1, 4.91).value(), 4.95, 1e-12);
  // A wrong speed. More than 0.2 m/s above the limit, the command also falls
  // as it does with no gap.
  EXPECT_NEAR(after_gap(1, 15.0).value(), 4.9 - 0.15, 1e-12);
  EXPECT_NEAR(after_gap(1, 0.0).value(), 0.05, 1e-12);
  EXPECT_NEAR(after_gap(1, -1.0).value(), 0.05, 1e-12);
}

TEST(PathGap, WithNoMeasuredSpeedTheCommandStartsFromZero)
{
  EXPECT_NEAR(after_gap(1, std::nullopt).value(), 0.05, 1e-12);
}

TEST(PathGap, ANonFiniteSpeedGivesNoCommandAndTheNextGoodOneIsTheLimit)
{
  Driver driver(launch_config(), 5.0);
  driver.gap(1, kNan);
  EXPECT_FALSE(driver.tick(straight(30), kNan));
  EXPECT_EQ(driver.core.non_finite_input(), "odom");
  EXPECT_NEAR(driver.tick(straight(30), 4.0).value(), 4.05, 1e-12);
}

// The gap counts one time. After it, a command that falls is not lifted again.
TEST(PathGap, OnlyTheFirstTickAfterTheGapIsDifferent)
{
  Driver driver(launch_config(), 5.0);
  driver.gap(1, 5.0);
  EXPECT_NEAR(driver.tick(straight(30), 5.0).value(), 4.95, 1e-12);
  EXPECT_NEAR(driver.tick(straight(30), 5.0).value(), 5.0, 1e-12);
  double last = 5.0;
  for (int k = 0; k < 20; ++k) {
    const double command = driver.tick(straight(3), 5.0).value();
    EXPECT_NEAR(command, last - 0.15, 1e-12) << k;
    last = command;
  }
}

// A car that is much too fast brakes with 1.5 times max_decel. The command is
// then below the speed that max_decel allows, and a gap must not lift it.
TEST(PathGap, AGapInHardBrakingDoesNotLiftTheCommand)
{
  Driver driver(launch_config(), 5.0);
  double before = 5.0;
  for (int k = 0; k < 10; ++k) {
    before = driver.tick(straight(3), 5.0).value();
  }
  EXPECT_NEAR(before, 3.5, 1e-12);
  driver.gap(1, 5.0);
  EXPECT_NEAR(driver.tick(straight(30), 5.0).value(), 3.4 + 0.05, 1e-12);
}

// The start of the ramp is the only difference. The first command after the
// gap is that of a car whose last command was this speed. So the plan, the
// rate limits and the correction for a car that is too fast stay above it.
TEST(PathGap, TheLimitsOfThePlanStayAboveTheCommand)
{
  std::mt19937 rng(617);
  std::uniform_real_distribution<double> unit(0.0, 1.0);
  int limited = 0;
  for (int run = 0; run < 5'000; ++run) {
    const auto c = launch_config(2.0 + 8.0 * unit(rng));
    // A straight, then a corner to one side. The path is 2 to 25 m long.
    Path path;
    double y = 0.0;
    double yaw = 0.0;
    double along = -1.0;
    const double entry = 12.0 * unit(rng);
    const double curvature = (unit(rng) - 0.5) * 0.6;
    for (int k = 2 + static_cast<int>(24.0 * unit(rng)); k >= 0; --k) {
      path.push_back({along, y});
      yaw += along > entry ? curvature : 0.0;
      along += std::cos(yaw);
      y += std::sin(yaw);
    }
    const double before = c.v_max * unit(rng);
    const double measured = std::max(0.0, before + 2.0 * (unit(rng) - 0.5));
    const int ticks = 1 + static_cast<int>(30.0 * unit(rng));
    Driver gap(c, before);
    gap.gap(ticks, measured);
    const double command = gap.tick(path, measured).value();

    const double start = std::clamp(before - 0.1 * ticks, 0.0, measured);
    Driver steady(c, start);
    ASSERT_NEAR(command, steady.tick(path, measured).value(), 1e-9) << run;
    // max_accel is less than max_decel here, so the command is lower than before.
    ASSERT_LE(command, std::max(before, 0.05)) << run;
    limited += command < start ? 1 : 0;
  }
  EXPECT_GT(limited, 500);
}

// The path comes back with a tight corner 2 m ahead. The preview must see it
// from the speed of the car. From 0 it would look only a few centimetres ahead.
TEST(PathGap, TheCommandFallsAtOnceForACornerAfterTheGap)
{
  Path corner = straight(3);
  for (int k = 1; k < 12; ++k) {
    corner.push_back({2.0 + 3.5 * std::sin(k / 3.5), 3.5 * (1.0 - std::cos(k / 3.5))});
  }
  for (const int ticks : {1, 4}) {
    Driver driver(launch_config(), 5.0);
    driver.gap(ticks, 4.5);
    const double start = std::min(5.0 - 0.1 * ticks, 4.5);
    EXPECT_LT(driver.tick(corner, 4.5).value(), start) << ticks;
  }
}

TEST(PathGap, NearTheEndOfThePathTheCarStillStopsInTime)
{
  // 2 m before the end, a car at 4 m/s is too fast, so the command falls.
  EXPECT_NEAR(after_gap(1, 4.0, 4.0).value(), 3.95, 1e-12);
  Driver driver(launch_config(), 4.0);
  driver.gap(1, 4.0);
  driver.x = 27.0;
  EXPECT_LT(driver.tick(straight(30), 4.0).value(), 3.9);
}

// The path is good, but no new one comes. It is old after 0.5 s.
TEST(PathGap, APathThatGoesOldAndComesBack)
{
  auto c = launch_config();
  c.path_timeout_sec = 0.5;
  Driver driver(c, 5.0);
  EXPECT_NEAR(driver.tick(straight(30), 5.0).value(), 5.0, 1e-12);
  for (int k = 0; k < 10; ++k) {
    EXPECT_NEAR(driver.tick(5.0).value(), 5.0, 1e-12) << k;
  }
  for (int k = 0; k < 6; ++k) {
    EXPECT_EQ(driver.tick(5.0), 0.0) << k;
  }
  EXPECT_NEAR(driver.tick(straight(30), 5.0).value(), 4.4 + 0.05, 1e-12);
}

// If the clock goes back, the path is from the future. It then counts as old.
TEST(PathGap, AClockThatGoesBackIsAGap)
{
  Driver driver(launch_config(), 5.0);
  driver.stamp = 100 * kPeriod;
  EXPECT_NEAR(driver.tick(straight(30), 5.0).value(), 5.0, 1e-12);
  driver.stamp = 10 * kPeriod;
  EXPECT_EQ(driver.tick(5.0), 0.0);
  EXPECT_EQ(driver.tick(5.0), 0.0);
  EXPECT_NEAR(driver.tick(straight(30), 5.0).value(), 4.8 + 0.05, 1e-12);
}

// All points of the path are behind the car, so it has no goal.
TEST(PathGap, APathBehindTheCarIsAGap)
{
  Driver driver(launch_config(), 5.0);
  driver.x = 10.0;
  EXPECT_EQ(driver.tick(straight(5), 5.0), 0.0);
  EXPECT_NEAR(driver.tick(straight(40), 5.0).value(), 4.95, 1e-12);
}

// Each stop of the mission starts from 0. This car needs 8 s to stop with
// max_decel, so the 3 s hold alone would not be enough.
TEST(PathGap, AStopOfTheMissionStartsFromZero)
{
  auto c = launch_config(8.0);
  c.max_decel = 1.0;
  c.path_timeout_sec = 1000.0;
  for (const bool gap_first : {false, true}) {
    for (const bool tick_in_emergency : {false, true}) {
      Driver driver(c, 0.0);
      driver.core.mission_status("DRIVING");
      for (int k = 0; k <= 60; ++k) {
        driver.tick(straight(30), 0.0);
      }
      driver.core.set_previous_speed(8.0);
      if (gap_first) {
        driver.gap(1, 8.0);
      }
      driver.core.mission_status("EMERGENCY");
      if (tick_in_emergency) {
        EXPECT_EQ(driver.tick(straight(30), 8.0), 0.0);
      }
      driver.core.mission_status("DRIVING");
      for (int k = 0; k < 60; ++k) {
        EXPECT_EQ(driver.tick(straight(30), 8.0), 0.0) << k;
      }
      EXPECT_NEAR(driver.tick(straight(30), 8.0).value(), 0.05, 1e-12)
        << gap_first << tick_in_emergency;
    }
  }
}

// An empty state means that there is no manager, and then there is no hold.
TEST(PathGap, AStopOfTheMissionStartsFromZeroWithNoHoldToo)
{
  Driver driver(launch_config(), 5.0);
  driver.core.mission_status("READY");
  EXPECT_EQ(driver.tick(straight(30), 5.0), 0.0);
  driver.core.mission_status("");
  EXPECT_NEAR(driver.tick(straight(30), 5.0).value(), 0.05, 1e-12);
}

// A gap in the hold, or a gap that goes on into it, changes nothing.
TEST(PathGap, AGapInTheHoldStartsFromZero)
{
  Driver driver(launch_config(), 5.0);
  driver.core.mission_status("DRIVING");
  driver.gap(60, 5.0);
  driver.gap(3, 5.0);
  EXPECT_NEAR(driver.tick(straight(30), 5.0).value(), 0.05, 1e-12);
}

TEST(PathGap, TheBrakingAfterTheFinishStaysAtZero)
{
  Driver driver(launch_config(), 5.0);
  driver.core.mission_complete(true);
  for (int k = 0; k < 30; ++k) {
    EXPECT_EQ(driver.tick(k % 3 == 1 ? Path{} : straight(30), 5.0), 0.0) << k;
  }
  driver.core.mission_complete(false);
  EXPECT_NEAR(driver.tick(straight(30), 5.0).value(), 0.05, 1e-12);
}

// On a closed path, an empty path gives no command and not a stop.
TEST(PathGap, AClosedPathKeepsItsLastCommand)
{
  auto c = launch_config();
  c.closed_path = true;
  Driver driver(c, 3.0);
  EXPECT_FALSE(driver.tick(Path{}, 3.0));
  EXPECT_NEAR(driver.tick(straight(30), 3.0).value(), 3.05, 1e-12);
}

// The command never goes above that of a steady path, also when many paths are
// empty. With half of the paths empty, it goes down until the car stops.
TEST(PathGap, APathThatFlickersNeverMakesTheCommandHigher)
{
  for (const int every : {2, 3, 5, 10}) {
    Driver flicker(launch_config(), 5.0);
    Driver steady(launch_config(), 5.0);
    double last = 5.0;
    for (int k = 0; k < 400; ++k) {
      const bool empty = k % every == 1;
      const double command = flicker.tick(empty ? Path{} : straight(30), last).value();
      ASSERT_LE(command, steady.tick(straight(30), 5.0).value()) << every << " " << k;
      if (!empty) {
        ASSERT_LE(command, last + 0.05 + 1e-12) << every << " " << k;
        last = command;
      }
    }
    EXPECT_EQ(last < 0.1, every == 2) << every << " " << last;
  }
}

}  // namespace
}  // namespace lhr_control
