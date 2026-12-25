// The speed before, in and after a corner (#617). Before the fix, the speed
// came from the curvature at the lookahead point only. The car then braked too
// late for a tight corner, and it accelerated in the last part of the corner.
#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <numbers>
#include <random>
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
PursuitConfig launch_config(double v_max = 5.0)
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
  c.v_max = v_max;
  c.max_accel = 1.0;
  c.max_decel = 2.0;
  c.control_hz = 20.0;
  return c;
}

void set_pose(PursuitCore & core, double x, double y, double yaw)
{
  core.odom(x, y, 0.0, 0.0, std::sin(yaw / 2.0), std::cos(yaw / 2.0));
}

double curvature_of(const PursuitCommand & command, const PursuitConfig & c)
{
  return std::tan(command.steering_angle) / c.wheelbase;
}

// An arc, or a straight if the curvature is 0. Positive turns left.
struct Segment
{
  double length;
  double curvature;
};

// A line of segments from the origin along the x axis, with a point on each
// 0.05 m.
constexpr double kFine = 0.05;

Path fine_line(const std::vector<Segment> & segments)
{
  Path line{{0.0, 0.0}};
  double yaw = 0.0;
  for (const auto & [length, curvature] : segments) {
    const auto count = std::lround(length / kFine);
    const double step = length / static_cast<double>(count);
    for (std::int64_t k = 0; k < count; ++k) {
      yaw += curvature * step / 2.0;
      const Point last = line.back();
      line.push_back({last.x + step * std::cos(yaw), last.y + step * std::sin(yaw)});
      yaw += curvature * step / 2.0;
    }
  }
  return line;
}

struct Tick
{
  double place;  // Along the line, in metres.
  double speed;
  double curvature;
};

struct Drive
{
  std::vector<Tick> ticks;
  double farthest = 0.0;  // From the line, in metres.
};

// The time constants of a car that follows its commands late, in seconds. With
// 0, it takes each command at once.
struct Delay
{
  double speed = 0.0;
  double steering = 0.0;
};

// A kinematic car. It gets a new path 5 times each second, with a point on each
// metre from the last one behind the car to 30 m ahead. So the end of the path
// does not limit a speed of 10 m/s.
Drive drive(const Path & line, const PursuitConfig & c, int copies = 1, const Delay & delay = {})
{
  constexpr std::size_t kSpacing = 20;
  constexpr std::size_t kHorizon = 30 * kSpacing;
  PursuitCore core(c);
  Path path;
  const auto add = [&path, &line, copies](std::size_t index) {
    path.insert(path.end(), static_cast<std::size_t>(copies), line[index]);
  };
  Drive result;
  const double dt = 1.0 / c.control_hz;
  // How much of the way to the command the car goes in one tick.
  const auto share = [dt](double tau) { return tau > 0.0 ? 1.0 - std::exp(-dt / tau) : 1.0; };
  double x = line[0].x;
  double y = line[0].y;
  double yaw = 0.0;
  double speed = 0.0;
  double curvature = 0.0;
  std::size_t place = 0;
  for (std::int64_t n = 0; n < 4000 && place + kHorizon < line.size(); ++n) {
    const std::int64_t stamp = n * 50'000'000;
    if (n % 4 == 0) {
      path.clear();
      const std::size_t first = place / kSpacing * kSpacing;
      for (std::size_t i = first; i <= first + kHorizon && i < line.size(); i += kSpacing) {
        add(i);
      }
      core.centerline(path, stamp);
    }
    set_pose(core, x, y, yaw);
    const auto command = core.tick(stamp).value_or(PursuitCommand{});
    speed += share(delay.speed) * (command.speed - speed);
    curvature += share(delay.steering) * (curvature_of(command, c) - curvature);
    result.ticks.push_back({static_cast<double>(place) * kFine, speed, curvature});
    const double turn = speed * dt * curvature;
    x += speed * dt * std::cos(yaw + turn / 2.0);
    y += speed * dt * std::sin(yaw + turn / 2.0);
    yaw += turn;
    const std::size_t from = place > 20 ? place - 20 : 0;
    const std::size_t to = std::min(line.size(), place + 40);
    double nearest = std::numeric_limits<double>::infinity();
    for (std::size_t i = from; i < to; ++i) {
      const double distance = std::hypot(line[i].x - x, line[i].y - y);
      if (distance < nearest) {
        nearest = distance;
        place = i;
      }
    }
    result.farthest = std::max(result.farthest, nearest);
  }
  EXPECT_GE(place + kHorizon, line.size()) << "the car did not arrive";
  return result;
}

// The largest lateral acceleration between two places, in m/s^2.
double peak(const Drive & drive, double from = 0.0, double to = 1e9)
{
  double result = 0.0;
  for (const auto & [place, speed, curvature] : drive.ticks) {
    if (place >= from && place < to) {
      result = std::max(result, speed * speed * std::fabs(curvature));
    }
  }
  return result;
}

double drive_time(const Drive & drive, const PursuitConfig & c)
{
  return static_cast<double>(drive.ticks.size()) / c.control_hz;
}

// The shortest time for the line that the car drove, from rest, with the same
// limits. No controller that steers this way can be faster.
double shortest_time(const Drive & drive, const PursuitConfig & c)
{
  const auto & ticks = drive.ticks;
  std::vector<double> squares(ticks.size() + 1, c.v_max * c.v_max);
  const auto step = [&](std::size_t i) { return ticks[i].speed / c.control_hz; };
  for (std::size_t i = 0; i < ticks.size(); ++i) {
    squares[i] = std::min(squares[i], c.a_lat_max / std::max(1e-9, std::fabs(ticks[i].curvature)));
  }
  squares[0] = 0.0;
  for (std::size_t i = 0; i < ticks.size(); ++i) {
    squares[i + 1] = std::min(squares[i + 1], squares[i] + 2.0 * c.max_accel * step(i));
  }
  double time = 0.0;
  for (std::size_t i = ticks.size(); i-- > 0;) {
    squares[i] = std::min(squares[i], squares[i + 1] + 2.0 * c.max_decel * step(i));
    time += 2.0 * step(i) / (std::sqrt(squares[i]) + std::sqrt(squares[i + 1]));
  }
  return time;
}

// The command of one tick for a path from the origin, with the car on it.
PursuitCommand first_command(const PursuitConfig & c, const Path & path, double previous_speed)
{
  PursuitCore core(c);
  core.centerline(path, 0);
  set_pose(core, 0.0, 0.0, 0.0);
  core.set_previous_speed(previous_speed);
  const auto command = core.tick(0);
  EXPECT_TRUE(command);
  return command.value_or(PursuitCommand{});
}

// Points 1 m apart on the x axis.
Path straight(int count)
{
  Path path;
  for (int k = 0; k < count; ++k) {
    path.push_back({static_cast<double>(k), 0.0});
  }
  return path;
}

constexpr double kStraight = 40.0;

// The tolerance is for the straight steps between the points of the path.
constexpr double kPeak = 3.0 * 1.01;

// The plan brakes 0.3 s early, because the real car follows a command late. This
// costs at most this much time in each corner, in seconds.
constexpr double kEarlyS = 0.3;

// A half turn between two straights. The peak must be right in each half of
// the turn, because the first half shows late braking and the second half
// shows early acceleration.
TEST(SpeedPlan, ATightTurnStaysInTheLateralLimitFromEntryToExit)
{
  for (const double v_max : {5.0, 8.0, 10.0}) {
    for (const double radius : {4.5, 6.0}) {
      for (const int side : {-1, 1}) {
        SCOPED_TRACE(testing::Message() << v_max << " m/s, " << side * radius << " m");
        const auto c = launch_config(v_max);
        const double turn = kPi * radius;
        const auto result =
          drive(fine_line({{kStraight, 0.0}, {turn, side / radius}, {60.0, 0.0}}), c);
        const double middle = kStraight + turn / 2.0;
        EXPECT_LE(peak(result, 0.0, middle), kPeak);
        EXPECT_LE(peak(result, middle), kPeak);
        // The car uses the limit, and it does not lose time.
        EXPECT_GE(peak(result, 0.0, middle), 2.8);
        EXPECT_LE(drive_time(result, c), 1.01 * shortest_time(result, c) + kEarlyS);
        EXPECT_LT(result.farthest, 0.6);
      }
    }
  }
}

// The car in Gazebo follows a falling speed command 0.2 to 0.3 s late. If the
// plan does not brake earlier for this, the car enters the corner too fast.
TEST(SpeedPlan, ACarThatFollowsTheCommandsLateStaysNearTheLateralLimit)
{
  for (const double v_max : {5.0, 8.0, 10.0}) {
    for (const double radius : {4.5, 6.0}) {
      const auto line = fine_line({{kStraight, 0.0}, {kPi * radius, 1.0 / radius}, {60.0, 0.0}});
      const auto result = drive(line, launch_config(v_max), 1, {0.3, 0.1});
      EXPECT_LE(peak(result), 3.2) << v_max << " m/s, " << radius << " m";
    }
  }
}

// From 10 m/s the braking distance is 25 m, so both corners are in it. The
// speed must be right for the tight corner, first or second.
TEST(SpeedPlan, TwoCornersInOneBrakingDistance)
{
  const Segment wide{12.0 * kPi / 2.0, 1.0 / 12.0};
  const Segment tight{4.5 * kPi, -1.0 / 4.5};
  const auto c = launch_config(10.0);
  for (const auto & corners : {std::vector{wide, tight}, std::vector{tight, wide}}) {
    for (const double between : {0.5, 3.0, 8.0}) {
      SCOPED_TRACE(testing::Message() << corners[0].length << " m first, " << between << " m");
      const auto result =
        drive(fine_line({{60.0, 0.0}, corners[0], {between, 0.0}, corners[1], {60.0, 0.0}}), c);
      EXPECT_LE(peak(result), kPeak);
      EXPECT_LE(drive_time(result, c), 1.01 * shortest_time(result, c) + 2.0 * kEarlyS);
    }
  }
}

// A stadium with turns of 4.5 m radius. The first point of a closed path can
// be at each place, and the speed must not depend on it.
TEST(SpeedPlan, AClosedPathHasTheSameSpeedAcrossItsWrapPoint)
{
  auto c = launch_config(10.0);
  c.closed_path = true;
  const Segment turn{4.5 * kPi, 1.0 / 4.5};
  const auto line = fine_line({{30.0, 0.0}, turn, {30.0, 0.0}, turn});
  Path path;
  for (std::size_t i = 0; i + 10 < line.size(); i += 20) {
    path.push_back(line[i]);
  }
  // On the straight, before the corner, in it, and at its exit. At each place
  // the plan gives the speed, not the rate limits.
  for (const auto & [place, previous] :
       {Point{15.3, 8.42}, Point{26.3, 5.55}, Point{36.3, 3.7}, Point{42.3, 4.2}}) {
    const auto at = static_cast<std::size_t>(std::lround(place / kFine));
    const Point a = line[at];
    const Point b = line[at + 1];
    auto rotated = path;
    double expected = 0.0;
    for (std::size_t first = 0; first < path.size(); ++first) {
      PursuitCore core(c);
      core.centerline(rotated, 0);
      set_pose(core, a.x, a.y, std::atan2(b.y - a.y, b.x - a.x));
      core.set_previous_speed(previous);
      const auto command = core.tick(0);
      ASSERT_TRUE(command);
      if (first == 0) {
        expected = command->speed;
        EXPECT_LT(expected, previous + 0.049) << place;
        EXPECT_GT(expected, previous - 0.099) << place;
      }
      EXPECT_EQ(command->speed, expected) << place << " " << first;
      std::rotate(rotated.begin(), rotated.begin() + 1, rotated.end());
    }
  }
}

// The cones have noise, so the path has it too. A curvature from three near
// points would slow the car here.
TEST(SpeedPlan, ANoisyStraightDoesNotSlowTheCar)
{
  std::mt19937 rng(617);
  std::uniform_real_distribution<double> noise(-0.15, 0.15);
  for (const double v_max : {5.0, 8.0}) {
    for (int run = 0; run < 500; ++run) {
      auto path = straight(20);
      for (auto & point : path) {
        point.x += noise(rng);
        point.y += noise(rng);
      }
      EXPECT_EQ(first_command(launch_config(v_max), path, v_max).speed, v_max) << run;
    }
  }
}

// A straight of 12 m from the origin, then a half turn of 4.5 m radius.
Path straight_and_turn()
{
  const auto line = fine_line({{12.0, 0.0}, {4.5 * kPi, 1.0 / 4.5}});
  Path path;
  for (std::size_t i = 0; i < line.size(); i += 20) {
    path.push_back(line[i]);
  }
  return path;
}

// The car brakes only when it must. With the 0.3 s, it needs 13.3 m from 7.6 m/s
// to the speed of the turn, and 14.6 m from 7.9 m/s. The steering gets to the
// curvature of the turn about 2 m after its start.
TEST(SpeedPlan, TheCarKeepsItsSpeedUntilTheBrakingDistance)
{
  const auto c = launch_config(10.0);
  EXPECT_NEAR(first_command(c, straight_and_turn(), 7.6).speed, 7.65, 1e-12);
  EXPECT_NEAR(first_command(c, straight_and_turn(), 7.9).speed, 7.8, 1e-12);
}

TEST(SpeedPlan, AnOpenPathKeepsTheMinimumSpeedInACorner)
{
  auto c = launch_config();
  c.a_lat_max = 0.1;
  const auto line = fine_line({{18.0, 1.0 / 4.5}});
  Path path;
  for (std::size_t i = 0; i < line.size(); i += 20) {
    path.push_back(line[i]);
  }
  EXPECT_EQ(first_command(c, path, c.v_min).speed, c.v_min);
}

// Near its end, a path gives a large steering angle for a small offset to the
// side. The distance to the end already limits the speed there.
TEST(SpeedPlan, AnOffsetAtTheEndOfThePathDoesNotSlowTheCarMore)
{
  const auto c = launch_config();
  for (const double left : {0.5, 1.0, 2.0, 3.5, 5.0}) {
    for (const double y : {-0.3, -0.1, 0.1, 0.3}) {
      PursuitCore core(c);
      core.centerline(straight(20), 0);
      set_pose(core, 19.0 - left, y, 0.0);
      // The car starts to brake one tick and 0.3 s late.
      const double lost = c.max_decel * (1.0 / c.control_hz + 0.3);
      const double expected = std::sqrt(lost * lost + 2.0 * c.max_decel * left) - lost;
      core.set_previous_speed(expected);
      const auto command = core.tick(0);
      ASSERT_TRUE(command);
      EXPECT_NEAR(command->speed, expected, 1e-12) << left << " " << y;
    }
  }
}

// The largest value up to high for which good() is true.
template <typename Good>
double largest(double high, const Good & good)
{
  double low = 0.0;
  for (int k = 0; k < 50; ++k) {
    const double middle = (low + high) / 2.0;
    (good(middle) ? low : high) = middle;
  }
  return low;
}

// The highest speed that keeps the limits on the next 40 m, if the car brakes
// 0.3 s from now. A car drives there in steps of 0.05 m with the steering
// commands of the core.
double speed_from_a_drive(const PursuitConfig & c, const Path & path)
{
  PursuitCore core(c);
  core.centerline(path, 0);
  double x = 0.0;
  double y = 0.0;
  double yaw = 0.0;
  std::vector<double> squares;
  for (int k = 0; k < 800; ++k) {
    set_pose(core, x, y, yaw);
    const auto command = core.tick(0);
    if (!command || !command->target) {
      ADD_FAILURE() << "no target at " << k * kFine << " m";
      break;
    }
    const double dx = command->target->x - x;
    const double dy = command->target->y - y;
    const double wanted = 2.0 * (dy * std::cos(yaw) - dx * std::sin(yaw)) / (dx * dx + dy * dy);
    squares.push_back(c.a_lat_max / std::max(1e-9, std::fabs(wanted)));
    const double turn = kFine * curvature_of(*command, c);
    x += kFine * std::cos(yaw + turn / 2.0);
    y += kFine * std::sin(yaw + turn / 2.0);
    yaw += turn;
  }
  return largest(c.v_max, [&](double speed) {
    for (std::size_t k = 0; k < squares.size(); ++k) {
      const double braking = static_cast<double>(k) * kFine - kEarlyS * speed;
      if (speed * speed > squares[k] + 2.0 * c.max_decel * std::max(0.0, braking)) {
        return false;
      }
    }
    return true;
  });
}

// The highest speed that the car can keep in one tick.
double speed_of_the_plan(const PursuitConfig & c, const Path & path)
{
  return largest(
    c.v_max, [&](double speed) { return first_command(c, path, speed).speed >= speed; });
}

// The plan must see the steering that the car then needs. With weak brakes, a
// corner far ahead counts too. The car cannot steer the turns of 2.5 m radius,
// so it drives wide and then wants more steering. The plan may be slower than
// the drive, because it brakes one step and one control period early.
TEST(SpeedPlan, ThePlanAgreesWithADriveOnTheSamePath)
{
  for (const double radius : {2.5, 4.5, 9.0}) {
    for (const double before : {2.0, 6.0, 12.0}) {
      for (const double max_decel : {0.2, 2.0}) {
        auto c = launch_config(8.0);
        c.closed_path = true;
        c.v_min = 0.0;
        c.max_decel = max_decel;
        const Segment turn{radius * kPi, 1.0 / radius};
        const auto line = fine_line({{before, 0.0}, turn, {30.0, 0.0}, turn, {30.0 - before, 0.0}});
        Path path;
        for (std::size_t i = 0; i + 10 < line.size(); i += 20) {
          path.push_back(line[i]);
        }
        const double expected = speed_from_a_drive(c, path);
        const double plan = speed_of_the_plan(c, path);
        EXPECT_LE(plan, 1.01 * expected) << radius << " " << before << " " << max_decel;
        EXPECT_GE(plan, 0.95 * expected) << radius << " " << before << " " << max_decel;
      }
    }
  }
}

// The turn after the straight goes round to the left by 270 degrees, and then
// the path crosses the straight 7.5 m from the car. The plan must stay on the
// straight there, and not lose the turn.
TEST(SpeedPlan, APathThatCrossesItselfDoesNotHideTheTurn)
{
  const auto line = fine_line({{12.0, 0.0}, {4.5 * kPi * 1.5, 1.0 / 4.5}, {15.0, 0.0}});
  Path path;
  for (std::size_t i = 0; i < line.size(); i += 20) {
    path.push_back(line[i]);
  }
  EXPECT_NEAR(first_command(launch_config(10.0), path, 8.5).speed, 8.4, 1e-12);
}

// curvature_window counts the repeated points, so the lookahead and the
// steering jump more. Allow 10% for that.
TEST(SpeedPlan, RepeatedPointsKeepTheLateralLimit)
{
  const auto c = launch_config(8.0);
  const auto result =
    drive(fine_line({{kStraight, 0.0}, {4.5 * kPi, 1.0 / 4.5}, {60.0, 0.0}}), c, 3);
  EXPECT_LE(peak(result), 3.3);
}

TEST(SpeedPlan, ShortAndRepeatedPathsGiveAFiniteSpeed)
{
  const std::vector<Path> paths{
    {{3.0, 0.0}},
    {{0.5, 2.0}},
    {{0.0, 0.0}},
    {{0.2, 0.0}, {0.4, 0.1}},
    {{0.0, 0.0}, {0.0, 0.0}, {0.0, 0.0}},
    {{4.0, 1.0}, {4.0, 1.0}, {4.0, 1.0}, {4.0, 1.0}},
    {{1.0, 0.0}, {2.0, 0.0}, {1.0, 0.0}, {2.0, 0.0}},
    {{-3.0, 0.0}, {-2.0, 0.0}},
    {{1e200, 0.0}, {0.0, 1e200}, {-1e200, 1e200}}};
  for (const bool closed : {false, true}) {
    auto c = launch_config(10.0);
    c.closed_path = closed;
    for (std::size_t i = 0; i < paths.size(); ++i) {
      for (const double previous : {0.0, 5.0, 10.0}) {
        PursuitCore core(c);
        core.centerline(paths[i], 0);
        set_pose(core, 0.0, 0.0, 0.0);
        core.set_previous_speed(previous);
        const auto command = core.tick(0);
        // On a closed path the car can stand on its goal. Then there is no
        // command.
        ASSERT_TRUE(command || closed) << i;
        if (command) {
          EXPECT_GE(command->speed, 0.0) << i;
          EXPECT_LE(command->speed, c.v_max) << i;
        }
      }
    }
  }
}

TEST(SpeedPlan, ANaNAtEachPlaceOnThePathGivesNoCommand)
{
  for (std::size_t i = 0; i < 20; ++i) {
    auto path = straight(20);
    path[i].y = std::numeric_limits<double>::quiet_NaN();
    PursuitCore core(launch_config());
    core.centerline(path, 0);
    set_pose(core, 0.0, 0.0, 0.0);
    EXPECT_FALSE(core.tick(0)) << i;
  }
}

// The points past the braking distance do not change the speed.
TEST(SpeedPlan, AVeryLongPathGivesTheSpeedOfItsFirstPart)
{
  const auto c = launch_config(10.0);
  auto path = straight_and_turn();
  for (int k = 0; k < 40; ++k) {
    path.push_back({path.back().x - 1.0, path.back().y});
  }
  const double expected = first_command(c, path, 8.3).speed;
  EXPECT_LT(expected, 8.3);
  for (int k = 0; k < 200'000; ++k) {
    path.push_back({path.back().x - 1.0, path.back().y});
  }
  EXPECT_EQ(first_command(c, path, 8.3).speed, expected);
}

// The plan sees 100 m of the path. The car must be able to stop there: 100 m,
// less one step and the distance before the car brakes.
TEST(SpeedPlan, TheCarCanStopWhereThePreviewEnds)
{
  const auto c = launch_config(30.0);
  const double late = 0.25 + 19.35 * (1.0 / c.control_hz + kEarlyS);
  EXPECT_NEAR(
    first_command(c, straight(1000), 19.3).speed, std::sqrt(2.0 * c.max_decel * (100.0 - late)),
    1e-12);
  EXPECT_NEAR(first_command(c, straight(1000), 30.0).speed, 29.9, 1e-12);
  EXPECT_NEAR(first_command(c, straight(1000), 15.0).speed, 15.05, 1e-12);
}

// On a closed path there is no speed for the end of the path. If the steering
// has no goal at some place, the car must be able to stop there.
TEST(SpeedPlan, AClosedPathWithNoGoalAtAPlaceStopsTheCarThere)
{
  auto c = launch_config();
  c.closed_path = true;
  c.v_min = 0.0;
  const double late = 0.25 + 2.1 * (1.0 / c.control_hz + kEarlyS);
  EXPECT_NEAR(
    first_command(c, {{2.0, 0.0}}, 2.05).speed, std::sqrt(2.0 * c.max_decel * (2.0 - late)), 1e-9);
}

}  // namespace
}  // namespace lhr_control
