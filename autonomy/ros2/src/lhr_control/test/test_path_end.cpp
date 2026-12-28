// The distance to the end of an open path, and the stop at that end (#617):
// the cases of test_path_end.py in C++, so they also run under the sanitizers.
// Before the fix, the distance from the car to the closest path point was
// added also when that point was behind the car. The braking then started late.
#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <numbers>
#include <random>
#include <stdexcept>
#include <vector>

#include "lhr_control/pursuit.hpp"

namespace lhr_control
{
namespace
{

constexpr double kPi = std::numbers::pi;
using Path = std::vector<Point>;

// Test geometry, not the car's, with the speed limits and the lookahead of
// the Gazebo launch.
PursuitConfig launch_config()
{
  PursuitConfig c;
  c.wheelbase = 1.55;
  c.max_steer = 0.45;
  c.closed_path = false;
  c.lookahead_dist = 5.0;
  c.lookahead_min = 2.0;
  c.lookahead_curvature_gain = 9.0;
  c.a_lat_max = 3.0;
  c.v_min = 1.0;
  c.v_max = 5.0;
  c.max_accel = 1.0;
  c.max_decel = 2.0;
  c.control_hz = 20.0;
  return c;
}

void set_pose(PursuitCore & core, double x, double y, double yaw)
{
  core.odom(x, y, 0.0, 0.0, std::sin(yaw / 2.0), std::cos(yaw / 2.0));
}

// The highest speed with which a car stops in this distance, if it starts to
// brake with max_decel one tick and 0.3 s late.
double stop_speed(const PursuitConfig & c, double left)
{
  const double lost = c.max_decel * (1.0 / c.control_hz + 0.3);
  return std::sqrt(lost * lost + 2.0 * c.max_decel * left) - lost;
}

double distance(const Path & path, Point car)
{
  return remaining_distance(path, closest_index(path, car.x, car.y), car.x, car.y);
}

// Points 1 m apart on the x axis, from 0 to 5.
Path straight()
{
  Path path;
  for (int k = 0; k < 6; ++k) {
    path.push_back({static_cast<double>(k), 0.0});
  }
  return path;
}

struct DistanceCase
{
  const char * name;
  Path path;
  Point car;
  double expected;
};

TEST(PathEnd, DistanceStartsAtThePlaceOnThePathNearestToTheCar)
{
  const Path line{{0.0, 0.0}, {2.0, 0.0}, {4.0, 0.0}, {6.0, 0.0}};
  const Path corner{{0.0, 0.0}, {4.0, 0.0}, {4.0, 3.0}};
  // The second step is 5 m long and goes back, 143 degrees to the left.
  const Path hairpin{{0.0, 0.0}, {5.0, 0.0}, {1.0, 3.0}};
  const std::vector<DistanceCase> cases{
    {"closest point behind", line, {2.5, 0.0}, 3.5},
    {"closest point at the car", line, {2.0, 0.0}, 4.0},
    {"closest point ahead", line, {1.5, 0.0}, 4.5},
    {"halfway between two points", line, {3.0, 0.0}, 3.0},
    {"beside and past the point", line, {2.5, 0.9}, 3.5},
    {"beside the point", line, {2.0, -0.9}, 4.0},
    {"beside and before the point", line, {1.5, -0.9}, 4.5},
    {"first point far ahead", line, {-10.0, 0.0}, 16.0},
    {"first point far ahead and beside", line, {-10.0, 1.0}, 16.0},
    {"last point ahead", line, {5.5, 0.3}, 0.5},
    {"beside the last point", line, {6.0, 0.3}, 0.0},
    {"last point behind", line, {6.5, 0.0}, 0.0},
    {"before a corner", corner, {3.0, 0.0}, 4.0},
    {"past a corner", corner, {4.0, 1.0}, 2.0},
    {"outside a corner", corner, {4.5, -0.5}, 3.0},
    {"inside a corner near the first step", corner, {3.0, 0.5}, 4.0},
    {"inside a corner near the second step", corner, {3.5, 1.0}, 2.0},
    {"before a hairpin", hairpin, {4.0, 0.0}, 6.0},
    {"past a hairpin", hairpin, {4.2, 0.6}, 4.0}};
  for (const auto & [name, path, car, expected] : cases) {
    EXPECT_NEAR(distance(path, car), expected, 1e-12) << name;
  }
}

TEST(PathEnd, RepeatedPointsGiveTheDirectionOfTheNextDifferentPoint)
{
  const Path repeated{{0.0, 0.0}, {0.0, 0.0}, {2.0, 0.0}, {2.0, 0.0},
                      {2.0, 0.0}, {4.0, 0.0}, {4.0, 0.0}};
  for (const auto & [x, expected] :
       {Point{0.5, 3.5}, Point{-0.5, 4.5}, Point{1.5, 2.5}, Point{2.5, 1.5}, Point{3.5, 0.5},
        Point{4.5, 0.0}}) {
    EXPECT_NEAR(distance(repeated, {x, 0.0}), expected, 1e-12) << x;
  }
}

TEST(PathEnd, OnePointGivesTheStraightDistance)
{
  EXPECT_EQ(distance({{3.0, 4.0}}, {0.0, 0.0}), 5.0);
  EXPECT_EQ(distance({{3.0, 4.0}, {3.0, 4.0}, {3.0, 4.0}}, {0.0, 0.0}), 5.0);
  EXPECT_EQ(distance({{3.0, 4.0}}, {3.0, 4.0}), 0.0);
}

TEST(PathEnd, TheIndexMustBeOnThePath)
{
  EXPECT_THROW(static_cast<void>(remaining_distance({}, 0, 0.0, 0.0)), std::out_of_range);
  EXPECT_THROW(static_cast<void>(remaining_distance(straight(), 6, 0.0, 0.0)), std::out_of_range);
}

TEST(PathEnd, DistanceFallsByTheDistanceThatTheCarDrives)
{
  // Straight, left, right and left again, with steps of 1.3 m to 5 m.
  const Path path{{0.0, 0.0}, {3.0, 0.0}, {6.0, 4.0}, {6.0, 6.5}, {7.2, 7.0}, {11.2, 7.0}};
  const std::vector<double> steps{3.0, 5.0, 2.5, 1.3, 4.0};
  double driven = 0.0;
  for (std::size_t i = 0; i < steps.size(); ++i) {
    const Point a = path[i];
    const Point b = path[i + 1];
    for (int k = 0; k < 20; ++k) {
      const double part = k / 20.0;
      const Point car{a.x + part * (b.x - a.x), a.y + part * (b.y - a.y)};
      EXPECT_NEAR(distance(path, car), 15.8 - driven - part * steps[i], 1e-12) << i << " " << part;
    }
    driven += steps[i];
  }
}

TEST(PathEnd, EveryDistanceIsFiniteAndNotNegative)
{
  std::mt19937 rng(617);
  std::uniform_real_distribution<double> unit(-1.0, 1.0);
  std::uniform_int_distribution<int> count(1, 6);
  std::uniform_int_distribution<int> copies(1, 3);
  for (const double size : {0.0, 1e-300, 1e-6, 1.0, 1e6, 1e150}) {
    for (int run = 0; run < 500; ++run) {
      Path path;
      for (int k = count(rng); k > 0; --k) {
        const Point point{size * unit(rng), size * unit(rng)};
        path.insert(path.end(), copies(rng) == 1 ? 2 : 1, point);
      }
      const double x = size * unit(rng);
      const double y = size * unit(rng);
      for (std::size_t closest = 0; closest < path.size(); ++closest) {
        const double result = remaining_distance(path, closest, x, y);
        ASSERT_TRUE(std::isfinite(result)) << size << " " << run;
        ASSERT_GE(result, 0.0) << size << " " << run;
      }
    }
  }
}

TEST(PathEnd, TheSpeedCanStopTheCarAtTheEnd)
{
  // Remove the rate limits, to read the speed limit in one tick.
  auto c = launch_config();
  c.max_accel = 1000.0;
  c.max_decel = 1.0;
  for (const auto & [x, left] : {Point{2.6, 2.4}, Point{3.0, 2.0}, Point{3.4, 1.6}}) {
    for (const double y : {0.0, 0.4, -0.4}) {
      PursuitCore core(c);
      core.centerline(straight(), 0);
      set_pose(core, x, y, 0.0);
      const auto command = core.tick(0);
      ASSERT_TRUE(command);
      EXPECT_NEAR(command->speed, stop_speed(c, left), 1e-12) << x << " " << y;
    }
  }
}

TEST(PathEnd, TheSpeedCountsTheDistanceAroundACorner)
{
  // The car has 1.6 m to the corner and 2 m after it. The goal is the last
  // point, so a distance from the goal and not from the closest point is 2 m.
  auto c = launch_config();
  c.max_accel = 1000.0;
  c.max_decel = 1.0;
  c.a_lat_max = 1e6;
  c.lookahead_min = 4.0;
  PursuitCore core(c);
  core.centerline(Path{{0.0, 0.0}, {1.0, 0.0}, {2.0, 0.0}, {3.0, 0.0}, {3.0, 1.0}, {3.0, 2.0}}, 0);
  set_pose(core, 1.4, 0.0, 0.0);
  const auto command = core.tick(0);
  ASSERT_TRUE(command && command->target);
  EXPECT_EQ(command->target->x, 3.0);
  EXPECT_EQ(command->target->y, 2.0);
  EXPECT_NEAR(command->speed, stop_speed(c, 3.6), 1e-12);
}

TEST(PathEnd, AClosedPathHasNoEnd)
{
  // The same points, with the car 0.1 m before the last one.
  auto c = launch_config();
  c.closed_path = true;
  PursuitCore core(c);
  core.centerline(straight(), 0);
  core.set_previous_speed(5.0);
  set_pose(core, 4.9, 0.0, 0.0);
  const auto command = core.tick(0);
  ASSERT_TRUE(command);
  EXPECT_EQ(command->speed, 5.0);
}

// How far past the end of the path a kinematic car stops, in metres. The car
// takes each command at once, but it cannot slow more than max_decel.
double drive_to_the_end(const Path & path, double start)
{
  const auto c = launch_config();
  PursuitCore core(c);
  const double dt = 1.0 / c.control_hz;
  double x = start;
  double y = 0.0;
  double yaw = 0.0;
  double speed = 0.0;
  for (std::int64_t k = 0; k < 2000; ++k) {
    const std::int64_t stamp = k * 50'000'000;
    core.centerline(path, stamp);
    set_pose(core, x, y, yaw);
    const auto command = core.tick(stamp).value_or(PursuitCommand{});
    speed = std::max(command.speed, speed - c.max_decel * dt);
    if (speed <= 0.0) {
      break;
    }
    x += speed * dt * std::cos(yaw);
    y += speed * dt * std::sin(yaw);
    yaw += speed * dt * std::tan(command.steering_angle) / c.wheelbase;
  }
  EXPECT_LE(speed, 0.0) << "the car did not stop";
  const Point a = path[path.size() - 2];
  const Point b = path.back();
  const double length = std::hypot(b.x - a.x, b.y - a.y);
  return ((x - b.x) * (b.x - a.x) + (y - b.y) * (b.y - a.y)) / length;
}

// This car has no delay, but the plan allows for one of 0.3 s. So the car does
// not pass the end. The command becomes 0 when the car is 0.1 m from the last
// point, so the car stops less than that before the end.
// test_measured_speed.cpp has the cars that follow the command late.
constexpr double kBefore = 0.1;

TEST(PathEnd, TheCarStopsAtTheEndOfAStraight)
{
  for (const double spacing : {0.5, 1.0, 1.5, 3.0}) {
    Path path;
    for (int k = 0; k <= std::lround(39.0 / spacing); ++k) {
      path.push_back({k * spacing, 0.0});
    }
    for (int part = 0; part < 10; ++part) {
      const double past = drive_to_the_end(path, part / 10.0 * spacing);
      EXPECT_LE(past, 0.0) << spacing << " " << part;
      EXPECT_GE(past, -kBefore) << spacing << " " << part;
    }
  }
}

// A straight of 24 m, then a quarter turn of 9 m radius, which the car can
// drive at v_max.
TEST(PathEnd, TheCarStopsAtTheEndOfACurve)
{
  constexpr double kRadius = 9.0;
  for (const int side : {1, -1}) {
    for (const double spacing : {0.5, 1.0, 1.5}) {
      Path path;
      for (int k = 0; k < std::lround(24.0 / spacing); ++k) {
        path.push_back({k * spacing, 0.0});
      }
      const auto count = std::lround(kRadius * kPi / 2.0 / spacing);
      for (int k = 0; k <= count; ++k) {
        const double angle = kPi / 2.0 * k / static_cast<double>(count);
        path.push_back(
          {24.0 + kRadius * std::sin(angle), side * kRadius * (1.0 - std::cos(angle))});
      }
      for (int part = 0; part < 10; ++part) {
        const double past = drive_to_the_end(path, part / 10.0 * spacing);
        EXPECT_LE(past, 0.0) << side << " " << spacing << " " << part;
        EXPECT_GE(past, -kBefore) << side << " " << spacing << " " << part;
      }
    }
  }
}

}  // namespace
}  // namespace lhr_control
