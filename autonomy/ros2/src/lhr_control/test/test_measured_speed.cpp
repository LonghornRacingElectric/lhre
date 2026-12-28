// What the controller does with the measured speed of the car (#617). Before,
// it did not read it. A car that brakes late then passed the end of its path,
// and the command of a car with no torque went up to v_max. The limit of the
// steering angle at speed is here too.
#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <limits>
#include <numbers>
#include <optional>
#include <random>
#include <vector>

#include "lhr_control/pursuit.hpp"

namespace lhr_control
{
namespace
{

constexpr double kPi = std::numbers::pi;
constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
constexpr double kInf = std::numeric_limits<double>::infinity();
using Path = std::vector<Point>;

// Test geometry, not the car's, with the speed limits and the lookahead of
// the Gazebo launch.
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

void set_state(PursuitCore & core, double x, double y, double yaw, std::optional<double> speed)
{
  core.odom(x, y, 0.0, 0.0, std::sin(yaw / 2.0), std::cos(yaw / 2.0), speed);
}

double curvature_of(double steering_angle, const PursuitConfig & c)
{
  return std::tan(steering_angle) / c.wheelbase;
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

// A straight, a half turn to the left and a straight, with a point on each
// 0.05 m.
constexpr double kFine = 0.05;
constexpr double kStraight = 40.0;

Path fine_turn(double radius)
{
  Path line{{0.0, 0.0}};
  double yaw = 0.0;
  for (const auto & [length, curvature] :
       {Point{kStraight, 0.0}, Point{kPi * radius, 1.0 / radius}, Point{60.0, 0.0}}) {
    for (std::int64_t k = std::lround(length / kFine); k > 0; --k) {
      yaw += curvature * kFine / 2.0;
      const Point last = line.back();
      line.push_back({last.x + kFine * std::cos(yaw), last.y + kFine * std::sin(yaw)});
      yaw += curvature * kFine / 2.0;
    }
  }
  return line;
}

// How the car follows its speed command. The FMU car has pedals in proportion
// to the speed error. That is a first-order lag, of 0.3 s when it brakes and
// 0.9 s when it accelerates.
struct Plant
{
  const char * name;
  double brake_lag;
  double drive_lag;
  double delay;  // Before the car starts to follow a new command.
};

constexpr Plant kIdeal{"no delay", 0.0, 0.0, 0.0};
constexpr Plant kFmu{"FMU car", 0.3, 0.9, 0.0};
constexpr Plant kSlowLag{"lag of 0.6 s", 0.6, 0.9, 0.0};
constexpr Plant kShortDelay{"delay of 0.3 s", 0.05, 0.05, 0.3};
constexpr Plant kLongDelay{"delay of 0.6 s", 0.05, 0.05, 0.6};
constexpr double kBrakeLimit = 3.0;  // The service brake of vehicle/autonomy.yml.

// A car that drives on its own speed, not on the command.
class Car
{
public:
  Car(const Plant & plant, double speed)
  : speed_(speed),
    plant_(plant),
    commands_(static_cast<std::size_t>(std::lround(plant.delay / kStep)) + 1, speed)
  {
  }

  // Drives for one control period of 0.05 s.
  void drive(double command, double curvature)
  {
    for (int k = 0; k < 10; ++k) {
      commands_.push_back(command);
      const double error = commands_.front() - speed_;
      commands_.pop_front();
      const double lag = error < 0.0 ? plant_.brake_lag : plant_.drive_lag;
      double accel = error / std::max(lag, kStep);
      if (lag > 0.0) {
        accel = std::max(-kBrakeLimit, accel);
      }
      speed_ = std::max(0.0, speed_ + accel * kStep);
      const double turn = speed_ * kStep * curvature;
      x_ += speed_ * kStep * std::cos(yaw_ + turn / 2.0);
      y_ += speed_ * kStep * std::sin(yaw_ + turn / 2.0);
      yaw_ += turn;
    }
  }

  [[nodiscard]] double x() const { return x_; }
  [[nodiscard]] double y() const { return y_; }
  [[nodiscard]] double yaw() const { return yaw_; }
  [[nodiscard]] double speed() const { return speed_; }

private:
  static constexpr double kStep = 0.005;
  double x_ = 0.0;
  double y_ = 0.0;
  double yaw_ = 0.0;
  double speed_;
  Plant plant_;
  std::deque<double> commands_;
};

// How far past the end of a straight path the car stops, in metres.
double stop_past_the_end(const Plant & plant, double speed)
{
  const auto path = straight(51);
  PursuitCore core(launch_config(speed));
  core.set_previous_speed(speed);
  Car car(plant, speed);
  for (std::int64_t k = 0; k < 1200; ++k) {
    const std::int64_t stamp = k * 50'000'000;
    core.centerline(path, stamp);
    set_state(core, car.x(), car.y(), car.yaw(), car.speed());
    const auto command = core.tick(stamp).value_or(PursuitCommand{});
    car.drive(command.speed, 0.0);
  }
  EXPECT_LT(car.speed(), 1e-6) << "the car did not stop";
  return car.x() - path.back().x;
}

TEST(MeasuredSpeed, TheCarStopsNearTheEndOfThePathWithEachDelay)
{
  struct Case
  {
    Plant plant;
    double most;  // With no measured speed and no allowance, it was 0.1 to 4.4 m.
  };
  for (const double speed : {5.0, 8.0}) {
    for (const auto & [plant, most] :
         {Case{kIdeal, 0.01}, Case{kFmu, 0.2}, Case{kShortDelay, 0.2}, Case{kSlowLag, 0.8},
          Case{kLongDelay, 0.45}}) {
      const double past = stop_past_the_end(plant, speed);
      EXPECT_LE(past, most) << plant.name << ", " << speed << " m/s";
      EXPECT_GE(past, -0.1) << plant.name << ", " << speed << " m/s";
    }
  }
}

struct Lap
{
  double peak = 0.0;      // The largest lateral acceleration, in m/s^2.
  double farthest = 0.0;  // From the line, in metres.
  double time = 0.0;
  double slowest = kInf;  // Before the turn, after the first 15 m.
  double braking = 0.0;   // The largest deceleration, in m/s^2.
};

// No tick has an empty path.
constexpr auto kNoGap = [](double, std::int64_t) { return false; };

// Drives a line with a new path 5 times each second, of 30 m ahead of the car.
// measure() turns the speed of the car into the speed that the core gets.
// empty() is true for a tick in which the path is empty.
template <typename Measure, typename Empty = decltype(kNoGap)>
Lap lap(
  const Path & line, const PursuitConfig & c, const Plant & plant, const Measure & measure,
  const Empty & empty = kNoGap)
{
  constexpr std::size_t kSpacing = 20;
  constexpr std::size_t kHorizon = 30 * kSpacing;
  PursuitCore core(c);
  Car car(plant, 0.0);
  Lap result;
  Path path;
  std::size_t place = 0;
  std::int64_t n = 0;
  for (; n < 4000 && place + kHorizon < line.size(); ++n) {
    if (n % 4 == 0) {
      path.clear();
      for (std::size_t i = place / kSpacing * kSpacing; i <= place + kHorizon && i < line.size();
           i += kSpacing) {
        path.push_back(line[i]);
      }
      core.centerline(path, n * 50'000'000);
    }
    const bool gap = empty(car.x(), n);
    if (gap) {
      core.centerline(Path{}, n * 50'000'000);
    }
    set_state(core, car.x(), car.y(), car.yaw(), measure(car.speed(), n));
    const auto command = core.tick(n * 50'000'000).value_or(PursuitCommand{});
    const double curvature = curvature_of(command.steering_angle, c);
    result.peak = std::max(result.peak, car.speed() * car.speed() * std::fabs(curvature));
    const double speed = car.speed();
    car.drive(command.speed, curvature);
    if (gap) {
      core.centerline(path, n * 50'000'000);
    }
    result.braking = std::max(result.braking, (speed - car.speed()) * c.control_hz);
    if (car.x() > 15.0 && car.x() < 35.0 && car.y() < 1.0) {
      result.slowest = std::min(result.slowest, car.speed());
    }
    double nearest = kInf;
    for (std::size_t i = place > 20 ? place - 20 : 0; i < std::min(line.size(), place + 60); ++i) {
      const double distance = std::hypot(line[i].x - car.x(), line[i].y - car.y());
      if (distance < nearest) {
        nearest = distance;
        place = i;
      }
    }
    result.farthest = std::max(result.farthest, nearest);
  }
  result.time = static_cast<double>(n) / c.control_hz;
  EXPECT_GE(place + kHorizon, line.size()) << "the car did not arrive";
  return result;
}

constexpr auto kRight = [](double speed, std::int64_t) { return std::optional(speed); };
constexpr auto kNone = [](double, std::int64_t) { return std::optional<double>(); };

// The path is empty for some ticks, on the straight or in front of the turn.
// From 0, one empty path cost 2.1 to 2.6 s, and the car fell below 2 m/s.
TEST(MeasuredSpeed, TheCarDrivesOnAfterAShortGapInThePath)
{
  struct Case
  {
    int ticks;
    double slowest;
    double lost;
  };
  const auto line = fine_turn(4.5);
  for (const auto & plant : {kFmu, kSlowLag}) {
    const auto steady = lap(line, launch_config(), plant, kRight);
    for (const auto & [ticks, slowest, lost] :
         {Case{1, 4.7, 0.051}, Case{4, 4.2, 0.21}, Case{10, 3.4, 0.61}, Case{20, 1.9, 1.76}}) {
      for (const double from : {20.0, 33.0}) {
        std::int64_t first = -1;
        const auto gap =
          lap(line, launch_config(), plant, kRight, [&, ticks = ticks](double x, std::int64_t n) {
            first = first < 0 && x >= from ? n : first;
            return first >= 0 && n < first + ticks;
          });
        EXPECT_GE(gap.slowest, slowest) << plant.name << " " << ticks << " " << from;
        EXPECT_LE(gap.time - steady.time, lost) << plant.name << " " << ticks << " " << from;
        EXPECT_LE(gap.braking, kBrakeLimit + 1e-9) << plant.name << " " << ticks << " " << from;
        EXPECT_LE(gap.peak, steady.peak + 0.05) << plant.name << " " << ticks << " " << from;
        EXPECT_LE(gap.farthest, steady.farthest + 0.03)
          << plant.name << " " << ticks << " " << from;
      }
    }
  }
}

// From 15 m on, the path is empty in each tenth tick. The car is slower, but it
// arrives. From 0 after each gap, it did not.
TEST(MeasuredSpeed, TheCarArrivesWhenEachTenthTickHasNoPath)
{
  const auto line = fine_turn(4.5);
  for (const auto & plant : {kFmu, kSlowLag}) {
    const auto steady = lap(line, launch_config(), plant, kRight);
    const auto flicker = lap(line, launch_config(), plant, kRight, [](double x, std::int64_t n) {
      return x > 15.0 && n % 10 == 5;
    });
    EXPECT_GE(flicker.time, steady.time) << plant.name;
    EXPECT_LE(flicker.time, steady.time + 8.0) << plant.name;
    EXPECT_LE(flicker.peak, steady.peak + 0.05) << plant.name;
    EXPECT_LE(flicker.farthest, steady.farthest + 0.03) << plant.name;
  }
}

TEST(MeasuredSpeed, ACarThatBrakesVeryLateEntersATightTurnSlower)
{
  for (const auto & plant : {kSlowLag, kLongDelay}) {
    const auto line = fine_turn(4.5);
    const auto c = launch_config(8.0);
    const double before = lap(line, c, plant, kNone).peak;
    const double after = lap(line, c, plant, kRight).peak;
    EXPECT_GE(before, 4.2) << plant.name;
    EXPECT_LE(after, 3.9) << plant.name;
  }
}

// The allowance of 0.3 s is enough for these cars, so the correction must not
// cost time.
TEST(MeasuredSpeed, ACarThatFollowsWellDrivesAsWithoutTheMeasurement)
{
  for (const auto & plant : {kIdeal, kFmu, kShortDelay}) {
    for (const double radius : {3.4, 4.5, 9.0}) {
      const auto line = fine_turn(radius);
      const auto without = lap(line, launch_config(), plant, kNone);
      const auto with = lap(line, launch_config(), plant, kRight);
      EXPECT_NEAR(with.time, without.time, 0.051) << plant.name << " " << radius;
      EXPECT_NEAR(with.farthest, without.farthest, 0.01) << plant.name << " " << radius;
      EXPECT_LE(with.peak, 3.2) << plant.name << " " << radius;
    }
  }
}

// Each wrong speed can only cost time. The car stays as near to the line as
// with a good speed, and it does not go faster.
TEST(MeasuredSpeed, AWrongSpeedDoesNotTakeTheCarOffATightTurn)
{
  struct Case
  {
    const char * name;
    double factor;
    double offset;
  };
  const auto line = fine_turn(4.5);
  const auto good = lap(line, launch_config(), kFmu, kRight);
  for (const auto & [name, factor, offset] :
       {Case{"half", 0.5, 0.0}, Case{"10% low", 0.9, 0.0}, Case{"20% high", 1.2, 0.0},
        Case{"50% high", 1.5, 0.0}, Case{"always 0", 0.0, 0.0}, Case{"always 2 m/s", 0.0, 2.0},
        Case{"always 5 m/s", 0.0, 5.0}}) {
    const auto wrong =
      lap(line, launch_config(), kFmu, [factor = factor, offset = offset](double speed, auto) {
        return std::optional(factor * speed + offset);
      });
    EXPECT_LE(wrong.peak, good.peak + 0.01) << name;
    EXPECT_LE(wrong.farthest, good.farthest + 0.05) << name;
    EXPECT_GE(wrong.time, good.time) << name;
  }
}

// One command for a car at (x, 0) that faces along x.
PursuitCommand command_at(
  const PursuitConfig & c, const Path & path, double x, double previous,
  std::optional<double> speed)
{
  PursuitCore core(c);
  core.centerline(path, 0);
  set_state(core, x, 0.0, 0.0, speed);
  core.set_previous_speed(previous);
  const auto command = core.tick(0);
  EXPECT_TRUE(command);
  return command.value_or(PursuitCommand{});
}

// For the same path, pose and last command, no speed gives a faster command
// than no speed measurement at all. The steering never turns more than the path
// asks for, and it stays under 1.5 times a_lat_max.
TEST(MeasuredSpeed, NoSpeedGivesAFasterCommandOrMoreSteering)
{
  std::mt19937 rng(617);
  std::uniform_real_distribution<double> unit(0.0, 1.0);
  int slower = 0;
  int straighter = 0;
  for (int run = 0; run < 20'000; ++run) {
    auto c = launch_config(2.0 + 8.0 * unit(rng));
    c.closed_path = run % 2 == 0;
    Path path;
    double x = 0.0;
    double y = 0.0;
    double yaw = 0.0;
    const double curvature = (unit(rng) - 0.5) * 0.6;
    const double steps = 2.0 + 20.0 * unit(rng);
    for (int k = 0; k < static_cast<int>(steps); ++k) {
      path.push_back({x, y});
      x += std::cos(yaw);
      y += std::sin(yaw);
      yaw += curvature;
    }
    const double at = unit(rng);
    const double previous = c.v_max * unit(rng);
    const auto none = command_at(c, path, at, previous, std::nullopt);
    // The steering angle that the path asks for, with no limit from the speed.
    const double wanted = command_at(c, path, at, 0.0, std::nullopt).steering_angle;
    for (const double speed :
         {-410.0, -1.0, 0.0, 12.0 * unit(rng), previous, 1.3 * previous + 0.3, 410.0}) {
      const auto command = command_at(c, path, at, previous, speed);
      ASSERT_LE(command.speed, none.speed) << run << " " << speed;
      ASSERT_GE(command.speed, c.closed_path ? c.v_min : 0.0) << run << " " << speed;
      ASSERT_LE(std::fabs(command.steering_angle), std::fabs(wanted)) << run << " " << speed;
      ASSERT_GE(command.steering_angle * wanted, 0.0) << run << " " << speed;
      ASSERT_LE(
        command.speed * command.speed * std::fabs(curvature_of(command.steering_angle, c)),
        1.5 * c.a_lat_max + 1e-9)
        << run << " " << speed;
      slower += command.speed < none.speed ? 1 : 0;
      straighter += command.steering_angle != none.steering_angle ? 1 : 0;
    }
  }
  EXPECT_GT(slower, 10'000);
  EXPECT_GT(straighter, 1'000);
}

// The margin is 0.2 m/s. Above it, the command goes below the plan by the rest
// of the difference, and it falls by at most 1.5 times max_decel.
TEST(MeasuredSpeed, OnlyASpeedAboveTheMarginLowersTheCommand)
{
  const auto c = launch_config();
  const auto path = straight(30);
  EXPECT_EQ(command_at(c, path, 0.0, 5.0, 5.0).speed, 5.0);
  EXPECT_EQ(command_at(c, path, 0.0, 5.0, 5.199).speed, 5.0);
  EXPECT_NEAR(command_at(c, path, 0.0, 5.0, 5.3).speed, 4.9, 1e-12);
  EXPECT_NEAR(command_at(c, path, 0.0, 5.0, 5.34).speed, 4.86, 1e-12);
  EXPECT_NEAR(command_at(c, path, 0.0, 5.0, 6.0).speed, 4.85, 1e-12);
}

// A car that brakes late is faster than the plan. That alone must not lower the
// command, only a speed from which max_decel cannot stop the car in time.
TEST(MeasuredSpeed, OnlyASpeedThatIsTooHighForTheEndOfThePathLowersTheCommand)
{
  const auto c = launch_config();
  const auto path = straight(30);
  // 4 m before the end, the limits are 4 m/s for the car and 3.361 m/s for the plan.
  const double plan = std::sqrt(0.7 * 0.7 + 16.0) - 0.7;
  EXPECT_NEAR(command_at(c, path, 25.0, 3.4, 4.19).speed, plan, 1e-12);
  EXPECT_NEAR(command_at(c, path, 25.0, 3.4, 4.25).speed, plan - 0.05, 1e-12);
}

// The lowest speed for a corner is v_min, also for the speed of the car.
TEST(MeasuredSpeed, ACarAtTheMinimumSpeedInACornerKeepsIt)
{
  auto c = launch_config();
  c.a_lat_max = 0.1;
  const Path path{{0.0, 0.0}, {2.0, 0.45}, {3.9, 2.25}, {4.5, 4.5}, {3.9, 6.75}, {2.25, 8.4}};
  EXPECT_EQ(command_at(c, path, 0.0, 1.0, 1.19).speed, 1.0);
  EXPECT_LT(command_at(c, path, 0.0, 1.0, 1.25).speed, 1.0);
}

// The preview sees 100 m. With max_decel 2 m/s^2 the car must be at 20 m/s or
// less, or it cannot stop there.
TEST(MeasuredSpeed, TheCarMustBeAbleToStopWhereThePreviewEnds)
{
  const auto c = launch_config(30.0);
  const auto path = straight(300);
  const double plan = command_at(c, path, 0.0, 19.3, std::nullopt).speed;
  EXPECT_EQ(command_at(c, path, 0.0, 19.3, 20.19).speed, plan);
  EXPECT_NEAR(command_at(c, path, 0.0, 19.3, 20.25).speed, plan - 0.05, 1e-12);
}

// A closed path can have a place from which no goal is ahead of the car. The
// car must be able to stop there.
TEST(MeasuredSpeed, TheCarMustBeAbleToStopWhereAClosedPathHasNoGoal)
{
  auto c = launch_config();
  c.closed_path = true;
  c.v_min = 0.0;
  const Path path{{2.0, 0.0}};
  const double stop = std::sqrt(2.0 * c.max_decel * 2.0);
  const double plan = command_at(c, path, 0.0, 2.05, std::nullopt).speed;
  EXPECT_EQ(command_at(c, path, 0.0, 2.05, stop + 0.19).speed, plan);
  EXPECT_NEAR(command_at(c, path, 0.0, 2.05, stop + 0.25).speed, plan - 0.05, 1e-12);
}

// The noise of a good speed estimate is inside the margin, so the command does
// not move.
TEST(MeasuredSpeed, NoiseDoesNotMoveTheCommandAtAConstantSpeed)
{
  std::mt19937 rng(617);
  std::uniform_real_distribution<double> noise(-0.19, 0.19);
  PursuitCore core(launch_config());
  core.set_previous_speed(5.0);
  const auto path = straight(30);
  for (std::int64_t k = 0; k < 2000; ++k) {
    core.centerline(path, k * 50'000'000);
    set_state(core, 0.0, 0.0, 0.0, 5.0 + noise(rng));
    const auto command = core.tick(k * 50'000'000);
    ASSERT_TRUE(command);
    ASSERT_EQ(command->speed, 5.0) << k;
  }
}

// A car that is always 10% faster than its command. The command settles, and
// it does not swing.
TEST(MeasuredSpeed, TheCorrectionOfAFastCarSettles)
{
  PursuitCore core(launch_config());
  core.set_previous_speed(5.0);
  const auto path = straight(30);
  double speed = 5.5;
  double lowest = kInf;
  double highest = 0.0;
  for (std::int64_t k = 0; k < 1000; ++k) {
    core.centerline(path, k * 50'000'000);
    set_state(core, 0.0, 0.0, 0.0, speed);
    const double command = core.tick(k * 50'000'000).value_or(PursuitCommand{}).speed;
    speed += 0.15 * (1.1 * command - speed);
    if (k > 200) {
      lowest = std::min(lowest, command);
      highest = std::max(highest, command);
    }
  }
  EXPECT_LT(highest - lowest, 0.1);
  EXPECT_LT(speed, 5.4);
  EXPECT_GT(speed, 5.2);
}

// With no torque the car stands still. The command waits at 1.5 s of
// max_accel, so the car does not get the full step when the torque comes.
TEST(MeasuredSpeed, TheCommandWaitsForACarThatDoesNotMove)
{
  for (const double max_accel : {1.0, 2.0}) {
    auto c = launch_config();
    c.max_accel = max_accel;
    PursuitCore core(c);
    const auto path = straight(30);
    double command = 0.0;
    for (std::int64_t k = 0; k < 200; ++k) {
      core.centerline(path, k * 50'000'000);
      set_state(core, 0.0, 0.0, 0.0, 0.0);
      command = core.tick(k * 50'000'000).value_or(PursuitCommand{}).speed;
    }
    EXPECT_NEAR(command, 1.5 * max_accel, 1e-12);
    // The car moves, and the command goes on.
    set_state(core, 0.0, 0.0, 0.0, 1.0);
    const auto next = core.tick(200LL * 50'000'000 - 1);
    ASSERT_TRUE(next);
    EXPECT_NEAR(next->speed, 1.5 * max_accel + max_accel / c.control_hz, 1e-12);
  }
}

// The torque goes away while the car drives. The command comes down with
// max_decel and not at once, so one wrong sample costs one small step.
TEST(MeasuredSpeed, TheCommandFollowsACarThatLosesItsTorque)
{
  const auto c = launch_config();
  const auto path = straight(30);
  EXPECT_NEAR(command_at(c, path, 0.0, 5.0, 3.51).speed, 5.0, 1e-12);
  EXPECT_NEAR(command_at(c, path, 0.0, 5.0, 3.45).speed, 4.95, 1e-12);
  EXPECT_NEAR(command_at(c, path, 0.0, 5.0, 0.0).speed, 4.9, 1e-12);
}

// A closed path has the floor v_min, so a car at rest gets it at once.
TEST(MeasuredSpeed, AClosedPathStillStartsAtTheMinimumSpeed)
{
  auto c = launch_config();
  c.closed_path = true;
  c.v_min = 2.0;
  EXPECT_EQ(command_at(c, straight(30), 0.0, 0.0, 0.0).speed, 2.0);
}

TEST(MeasuredSpeed, TheCarStartsFromRestWithASlowSpeedLoop)
{
  // Seconds to drive 20 m from rest.
  const auto start = [](const Plant & plant, bool measured) {
    PursuitCore core(launch_config());
    const auto path = straight(60);
    Car car(plant, 0.0);
    std::int64_t k = 0;
    for (; k < 1000 && car.x() < 20.0; ++k) {
      core.centerline(path, k * 50'000'000);
      set_state(core, car.x(), 0.0, 0.0, measured ? std::optional(car.speed()) : std::nullopt);
      car.drive(core.tick(k * 50'000'000).value_or(PursuitCommand{}).speed, 0.0);
    }
    return static_cast<double>(k) * 0.05;
  };
  for (const auto & plant : {kIdeal, kFmu, kLongDelay, Plant{"1.4 s", 0.3, 1.4, 0.0}}) {
    EXPECT_EQ(start(plant, true), start(plant, false)) << plant.name;
  }
  // A car with twice that delay is slower, but it drives.
  const Plant slow{"3 s", 0.3, 3.0, 0.0};
  EXPECT_LE(start(slow, true), 1.15 * start(slow, false));
}

TEST(MeasuredSpeed, ANonFiniteSpeedGivesNoCommand)
{
  for (const double bad : {kNan, kInf, -kInf}) {
    PursuitCore core(launch_config());
    core.centerline(straight(30), 0);
    set_state(core, 0.0, 0.0, 0.0, 0.0);
    const auto first = core.tick(0);
    ASSERT_TRUE(first);
    set_state(core, 0.0, 0.0, 0.0, bad);
    EXPECT_FALSE(core.tick(0));
    EXPECT_EQ(core.non_finite_input(), "odom");
    // The next good speed goes on from the last command.
    set_state(core, 0.0, 0.0, 0.0, 0.0);
    const auto next = core.tick(0);
    ASSERT_TRUE(next);
    EXPECT_NEAR(next->speed, first->speed + 0.05, 1e-12);
  }
}

double lateral(double speed, const PursuitCommand & command, const PursuitConfig & c)
{
  return speed * speed * std::fabs(curvature_of(command.steering_angle, c));
}

// The last point of the path is beside the car, so the steering wants full
// lock. At 4.9 m/s that is 9.5 m/s^2. The limit is 1.5 times a_lat_max.
TEST(SteeringLimit, APathThatEndsBesideTheCarDoesNotGiveFullLockAtSpeed)
{
  const auto c = launch_config();
  for (const double side : {1.0, -1.0}) {
    const Path path{{-1.0, 0.0}, {0.0, 0.0}, {0.15, side * 0.4}};
    const auto fast = command_at(c, path, 0.0, 5.0, std::nullopt);
    EXPECT_NEAR(fast.speed, 4.9, 1e-12);
    EXPECT_NEAR(lateral(fast.speed, fast, c), 4.5, 1e-9);
    EXPECT_GT(fast.steering_angle * side, 0.0);
    // Full lock gives 4.5 m/s^2 at 3.3726 m/s.
    const double most = std::sqrt(4.5 * c.wheelbase / std::tan(c.max_steer));
    EXPECT_EQ(
      command_at(c, path, 0.0, most + 0.099, std::nullopt).steering_angle, side * c.max_steer);
    EXPECT_LT(
      std::fabs(command_at(c, path, 0.0, most + 0.101, std::nullopt).steering_angle), c.max_steer);
  }
}

// The car can be faster than its command. The limit then uses the speed of the
// car, but not more than 1.2 times the command.
TEST(SteeringLimit, UsesTheMeasuredSpeedUpToAFifthAboveTheCommand)
{
  const auto c = launch_config();
  const Path path{{-1.0, 0.0}, {0.0, 0.0}, {0.15, 0.4}};
  const auto limit_speed = [&](double measured) {
    const auto command = command_at(c, path, 0.0, 4.15, measured);
    EXPECT_NEAR(command.speed, 4.0, 1e-12) << measured;
    return std::sqrt(4.5 / curvature_of(command.steering_angle, c));
  };
  EXPECT_NEAR(limit_speed(4.5), 4.5, 1e-9);
  EXPECT_NEAR(limit_speed(4.79), 4.79, 1e-9);
  EXPECT_NEAR(limit_speed(4.81), 4.8, 1e-9);
  EXPECT_NEAR(limit_speed(410.0), 4.8, 1e-9);
}

// A stop sets the command to 0, but the car still rolls, so the limit must use
// the measured speed. It uses no more than 1.2 times what max_decel left of the
// last command. So a wrong speed cannot hold the steering for long.
TEST(SteeringLimit, HoldsWhileTheCarStillRollsAfterAStop)
{
  const auto c = launch_config();
  for (const bool complete : {false, true}) {
    PursuitCore core(c);
    set_state(core, 0.0, 0.0, 0.0, 4.0);
    core.centerline(straight(30), 0);
    for (int k = 0; k < 80; ++k) {
      ASSERT_TRUE(core.tick(0));
    }
    EXPECT_NEAR(core.previous_speed(), 4.0, 1e-9);
    // One path is empty. Then the path ends beside the car. The measured speed
    // stays at 4 m/s. The command goes on from what max_decel left, and it falls
    // faster than that. After the finish it stays at 0.
    core.mission_complete(complete);
    core.centerline(Path{}, 0);
    ASSERT_TRUE(core.tick(0));
    core.centerline(Path{{-1.0, 0.0}, {0.0, 0.0}, {0.15, 0.4}}, 0);
    for (int k = 2; k < 20; ++k) {
      const auto command = core.tick(0);
      ASSERT_TRUE(command && command->target);
      EXPECT_LE(command->speed, complete ? 0.0 : 4.0 - 0.1 * k);
      // Full lock is free below 3.37 m/s, which is 1.2 times 2.81 m/s.
      const double speed = std::min(4.0, 1.2 * (4.0 - 0.1 * k));
      EXPECT_NEAR(
        curvature_of(command->steering_angle, c),
        std::min(4.5 / (speed * speed), std::tan(c.max_steer) / c.wheelbase), 1e-9)
        << complete << " " << k;
    }
  }
}

// The car can drive a radius of 2.5 m. At the speed of the plan and below, no
// measured speed changes the steering of a turn.
TEST(SteeringLimit, NeverTouchesATurnAtThePlannedSpeed)
{
  for (const double radius : {2.6, 3.4, 4.5, 6.0, 9.0}) {
    Path path;
    for (int k = 0; k < 15; ++k) {
      path.push_back({radius * std::sin(k / radius), radius * (1.0 - std::cos(k / radius))});
    }
    auto free = launch_config(20.0);
    free.a_lat_max = 1e6;
    const double wanted = command_at(free, path, 0.0, 1.0, std::nullopt).steering_angle;
    const auto c = launch_config(20.0);
    const double planned = std::sqrt(c.a_lat_max / curvature_of(wanted, c));
    for (const double part : {0.1, 0.5, 0.9, 1.0}) {
      for (const double measured : {0.0, 0.8, 1.0, 1.2, 1.5, 100.0}) {
        const auto command = command_at(c, path, 0.0, part * planned, measured * part * planned);
        EXPECT_EQ(command.steering_angle, wanted) << radius << " " << part << " " << measured;
      }
    }
  }
}

}  // namespace
}  // namespace lhr_control
