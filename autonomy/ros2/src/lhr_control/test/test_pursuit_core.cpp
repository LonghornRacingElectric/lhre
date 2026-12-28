// The cases of the Python tests in C++, so they also run under the
// sanitizers, and the arithmetic edges: the modulo, the hypot and the sum
// that round as Python's, and the index bounds.
#include <gtest/gtest.h>

#include <algorithm>
#include <cfloat>
#include <cmath>
#include <cstdint>
#include <limits>
#include <numbers>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_control/pursuit.hpp"

namespace lhr_control
{
namespace
{

constexpr double kPi = std::numbers::pi;
// Test geometry, not the car's: the core gets the car's from its shell.
constexpr double kWheelbase = 1.55;
constexpr double kMaxSteer = 0.45;

PursuitConfig config()
{
  PursuitConfig c;
  c.wheelbase = kWheelbase;
  c.max_steer = kMaxSteer;
  return c;
}

PursuitConfig open_config()
{
  auto c = config();
  c.closed_path = false;
  return c;
}

void set_pose(PursuitCore & core, double x = 0.0, double y = 0.0, double yaw = 0.0)
{
  core.odom(x, y, 0.0, 0.0, std::sin(yaw / 2.0), std::cos(yaw / 2.0));
}

// DRIVING, with the first tick 3 s before time 0. So the hold at the start of
// DRIVING is over at 0, the time of the other ticks (test_start_hold.cpp).
void start_driving(PursuitCore & core)
{
  core.mission_status("DRIVING");
  EXPECT_EQ(core.tick(-3'000'000'000).value().speed, 0.0);
}

std::vector<Point> circle_points(
  double radius, int direction = 1, Point origin = {0.0, 0.0}, double angle = 0.0)
{
  std::vector<Point> points;
  for (int i = 0; i < 100; ++i) {
    const double theta = angle + direction * i * 2.0 * kPi / 100.0;
    points.push_back({origin.x + radius * std::cos(theta), origin.y + radius * std::sin(theta)});
  }
  return points;
}

// Use curvature_window = 2 with it.
void set_circle(
  PursuitCore & core, double radius, int direction = 1, Point origin = {0.0, 0.0},
  double angle = 0.0)
{
  const auto points = circle_points(radius, direction, origin, angle);
  core.centerline(points, 0);
  set_pose(core, points[0].x, points[0].y, angle + direction * kPi / 2.0);
}

PursuitConfig circle_config()
{
  auto c = config();
  c.curvature_window = 2;
  return c;
}

// The sides of the polygon are up to 5 mm inside a circle of 10 m radius, and
// the goal can be on a side. With the lookahead of 3.1 m, the curvature is then
// up to 1.03% higher, so the speed is up to 0.52% lower. It is never higher.
void expect_circle_speed(double speed, const PursuitConfig & c, double radius)
{
  const double expected = std::sqrt(c.a_lat_max * radius);
  EXPECT_LE(speed, expected + 1e-9);
  EXPECT_GE(speed, 0.9948 * expected);
}

PursuitCommand command(PursuitCore & core, std::int64_t stamp_ns = 0)
{
  const auto out = core.tick(stamp_ns);
  EXPECT_TRUE(out.has_value());
  return out.value_or(PursuitCommand{});
}

std::vector<Point> straight(int count)
{
  std::vector<Point> points;
  for (int x = 0; x < count; ++x) {
    points.push_back({static_cast<double>(x), 0.0});
  }
  return points;
}

// An open path from the pose, with a point on each metre: a straight, then a corner. Side 1 turns
// left and side -1 turns right.
std::vector<Point> corner(
  int count, double straight_length, double radius, int side, Point origin, double yaw)
{
  std::vector<Point> points;
  for (int s = 0; s < count; ++s) {
    const double angle = std::max(0.0, s - straight_length) / radius;
    const double x = std::min<double>(s, straight_length) + radius * std::sin(angle);
    const double y = side * radius * (1.0 - std::cos(angle));
    points.push_back(
      {origin.x + x * std::cos(yaw) - y * std::sin(yaw),
       origin.y + x * std::sin(yaw) + y * std::cos(yaw)});
  }
  return points;
}

TEST(Geometry, ReadsYawFromAQuaternion)
{
  EXPECT_DOUBLE_EQ(yaw_from_quaternion(0.0, 0.0, 0.0, 1.0), 0.0);
  EXPECT_DOUBLE_EQ(
    yaw_from_quaternion(0.0, 0.0, std::sin(kPi / 4.0), std::cos(kPi / 4.0)), kPi / 2.0);
  EXPECT_DOUBLE_EQ(yaw_from_quaternion(0.0, 0.0, 1.0, 0.0), kPi);
  // With roll and pitch. This rotation turns the x axis to (4, 28, -10) / 30.
  const double s = 1.0 / std::sqrt(30.0);
  EXPECT_NEAR(yaw_from_quaternion(s, 2.0 * s, 3.0 * s, 4.0 * s), std::atan(7.0), 1e-12);
}

TEST(Geometry, PythonHypotHandlesSpecialValues)
{
  constexpr double kInf = std::numeric_limits<double>::infinity();
  constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
  EXPECT_EQ(python_hypot(0.0, 0.0), 0.0);
  EXPECT_FALSE(std::signbit(python_hypot(-0.0, -0.0)));
  EXPECT_EQ(python_hypot(3.0, -4.0), 5.0);
  EXPECT_EQ(python_hypot(kInf, kNan), kInf);
  EXPECT_EQ(python_hypot(kNan, -kInf), kInf);
  EXPECT_TRUE(std::isnan(python_hypot(kNan, 1.0)));
  // Subnormal inputs take the rescaled branch.
  const double tiny = std::numeric_limits<double>::denorm_min();
  EXPECT_EQ(python_hypot(3.0 * tiny, 4.0 * tiny), 5.0 * tiny);
  EXPECT_EQ(python_hypot(DBL_MAX, 0.0), DBL_MAX);
}

TEST(Geometry, ClosestIndexIsZeroForNoPathAndTakesTheFirstTie)
{
  EXPECT_EQ(closest_index({}, 1.0, 1.0), 0U);
  const std::vector<Point> path{{-1.0, 0.0}, {1.0, 0.0}, {5.0, 0.0}};
  EXPECT_EQ(closest_index(path, 0.0, 0.0), 0U);
  EXPECT_EQ(closest_index(path, 4.0, 1.0), 2U);
}

TEST(Geometry, CircumcircleCurvatureIsTheSignedInverseRadius)
{
  for (const int direction : {-1, 1}) {
    for (const double radius : {5.0, 10.0, 20.0}) {
      const auto path = circle_points(radius, direction);
      for (const std::size_t index : {0U, 1U, 50U, 99U}) {
        EXPECT_NEAR(estimate_curvature(path, index, 2, true), direction / radius, 1e-6 / radius);
      }
    }
  }
}

TEST(Geometry, FewCollinearOrDuplicatePointsHaveZeroCurvature)
{
  const std::vector<std::vector<Point>> cases{
    {},
    {{0.0, 0.0}},
    {{0.0, 0.0}, {1.0, 0.0}},
    {{0.0, 0.0}, {1.0, 0.0}, {2.0, 0.0}},
    {{0.0, 0.0}, {0.0, 0.0}, {1.0, 0.0}}};
  for (const auto & path : cases) {
    EXPECT_EQ(estimate_curvature(path, 0, 1, true), 0.0);
  }
}

TEST(Geometry, OpenCurvatureDoesNotConnectThePathEnds)
{
  const std::vector<Point> path{{0.0, 0.0}, {1.0, 0.0}, {2.0, 0.0}, {100.0, 100.0}};
  EXPECT_EQ(estimate_curvature(path, 0, 1, false), 0.0);
  // An open path clamps an index past its end.
  EXPECT_NE(estimate_curvature(path, 50, 1, false), 0.0);
}

TEST(Geometry, ClosedCurvatureWrapsWithPythonModuloAndChecksTheIndex)
{
  const auto path = circle_points(10.0);
  // A window longer than the path, and a negative one, wrap as Python's %.
  EXPECT_NEAR(estimate_curvature(path, 3, 102, true), 0.1, 1e-6);
  EXPECT_NEAR(estimate_curvature(path, 3, -2, true), -0.1, 1e-6);
  EXPECT_THROW(static_cast<void>(estimate_curvature(path, 100, 2, true)), std::out_of_range);
}

TEST(Geometry, ClosedLookaheadWrapsForwardFromTheNearestVertex)
{
  const std::vector<Point> path{{0.0, 0.0}, {5.0, 0.0}, {5.0, 5.0}, {0.0, 5.0}};
  EXPECT_EQ(closest_index(path, 0.0, 4.5), 3U);
  const auto goal = find_lookahead(path, 0.0, 4.5, -kPi / 2.0, 4.0, true);
  ASSERT_TRUE(goal);
  EXPECT_EQ(goal->index, 0U);
  EXPECT_EQ(goal->x, 0.0);
  EXPECT_EQ(goal->y, 0.5);
}

TEST(Geometry, LookaheadIsBetweenTwoPathPoints)
{
  // Points 5 m apart. The car drives along them in steps of 1 mm.
  std::vector<Point> path;
  for (int i = 0; i < 12; ++i) {
    path.push_back({5.0 * i, i % 2 == 0 ? 0.0 : 1.0});
  }
  for (const bool closed : {true, false}) {
    std::optional<Lookahead> last;
    for (int step = 0; step < 40000; ++step) {
      const double x = 0.001 * step;
      const auto goal = find_lookahead(path, x, 0.5, 0.0, 4.0, closed);
      ASSERT_TRUE(goal);
      ASSERT_NEAR(std::hypot(goal->x - x, goal->y - 0.5), 4.0, 1e-9) << x;
      if (last) {
        // From point to point, the goal jumped by 5 m.
        ASSERT_LT(std::hypot(goal->x - last->x, goal->y - last->y), 0.002) << x;
      }
      last = goal;
    }
  }
}

TEST(Geometry, LookaheadFromFarAwayIsTheClosestPoint)
{
  const std::vector<Point> path{{0.0, 0.0}, {2.0, 0.0}, {4.0, 0.0}, {6.0, 0.0}};
  for (const bool closed : {true, false}) {
    const auto goal = find_lookahead(path, 2.0, 9.0, -kPi / 2.0, 4.0, closed);
    ASSERT_TRUE(goal);
    EXPECT_EQ(goal->index, 1U);
    EXPECT_EQ(goal->x, 2.0);
    EXPECT_EQ(goal->y, 0.0);
  }
}

TEST(Geometry, OpenLookaheadBetweenPointsIsAheadOfTheCar)
{
  // The path crosses the circle beside the car, 0.25 m behind it. So the goal
  // is the next point, which is ahead. A closed path has no such rule.
  const std::vector<Point> path{{-1.0, 1.0}, {1.0, 9.0}};
  const auto open = find_lookahead(path, 0.0, 0.0, 0.0, 4.0, false);
  ASSERT_TRUE(open);
  EXPECT_EQ(open->x, 1.0);
  EXPECT_EQ(open->y, 9.0);
  const auto closed = find_lookahead(path, 0.0, 0.0, 0.0, 4.0, true);
  ASSERT_TRUE(closed);
  EXPECT_NEAR(closed->x, -0.252, 1e-3);
  EXPECT_NEAR(std::hypot(closed->x, closed->y), 4.0, 1e-12);
}

TEST(Geometry, LookaheadOnAHugeStepIsThePathPoint)
{
  const std::vector<Point> path{{0.0, 0.0}, {1e200, 1.0}};
  const auto goal = find_lookahead(path, 0.0, 0.0, 0.0, 4.0, false);
  ASSERT_TRUE(goal);
  EXPECT_EQ(goal->x, 1e200);
  EXPECT_EQ(goal->y, 1.0);
}

TEST(Geometry, ClosedLookaheadFallsBackHalfwayRound)
{
  const std::vector<Point> path{{0.0, 0.0}, {1.0, 0.0}, {1.0, 1.0}, {0.0, 1.0}};
  const auto goal = find_lookahead(path, 0.0, 0.0, 0.0, 10.0, true);
  ASSERT_TRUE(goal);
  EXPECT_EQ(goal->index, 2U);
}

TEST(Geometry, OpenLookaheadNeverWrapsBehindTheCar)
{
  const std::vector<Point> path{{0.0, 0.0}, {2.0, 0.0}, {4.0, 0.0}};
  EXPECT_FALSE(find_lookahead(path, 5.0, 0.0, 0.0, 4.0, false));
  EXPECT_FALSE(find_lookahead({}, 0.0, 0.0, 0.0, 4.0, true));
  // Past the end of a hairpin, the start of the path is ahead of the car again.
  const std::vector<Point> hairpin{{0.0, 0.0}, {10.0, 0.0}, {10.0, 4.0}, {5.0, 4.0}};
  EXPECT_FALSE(find_lookahead(hairpin, 4.0, 4.0, kPi, 4.0, false));
}

TEST(Geometry, LookaheadTakesAPointAtExactlyItsDistance)
{
  for (const bool closed : {true, false}) {
    const auto goal = find_lookahead(straight(20), 0.0, 0.0, 0.0, 4.0, closed);
    ASSERT_TRUE(goal);
    EXPECT_EQ(goal->index, 4U);
  }
}

TEST(Geometry, ShortOpenPathUsesItsForwardEndpoint)
{
  const std::vector<Point> path{{0.0, 0.0}, {1.0, 0.0}, {2.0, 0.0}};
  const auto goal = find_lookahead(path, 1.5, 0.0, 0.0, 4.0, false);
  ASSERT_TRUE(goal);
  EXPECT_EQ(goal->index, 2U);
  EXPECT_EQ(goal->x, 2.0);
}

TEST(PursuitCore, RequiresFinitePositiveGeometryAndRate)
{
  EXPECT_THROW(PursuitCore{PursuitConfig{}}, std::invalid_argument);
  auto c = config();
  c.max_steer = 0.0;
  EXPECT_THROW(PursuitCore{c}, std::invalid_argument);
  c = config();
  c.wheelbase = std::numeric_limits<double>::infinity();
  EXPECT_THROW(PursuitCore{c}, std::invalid_argument);
  c = config();
  c.control_hz = 0.0;
  EXPECT_THROW(PursuitCore{c}, std::invalid_argument);
  EXPECT_NO_THROW(PursuitCore{config()});
}

// The text of the core's error, or empty if it takes the parameters.
std::string refusal(const PursuitConfig & c)
{
  try {
    const PursuitCore core(c);
  } catch (const std::invalid_argument & error) {
    return error.what();
  }
  return {};
}

TEST(PursuitCore, RefusesEveryNonFiniteParameterByName)
{
  using Field = double PursuitConfig::*;
  const std::vector<std::pair<std::string, Field>> fields{
    {"lookahead_dist", &PursuitConfig::lookahead_dist},
    {"lookahead_min", &PursuitConfig::lookahead_min},
    {"lookahead_curvature_gain", &PursuitConfig::lookahead_curvature_gain},
    {"max_steer", &PursuitConfig::max_steer},
    {"wheelbase", &PursuitConfig::wheelbase},
    {"control_hz", &PursuitConfig::control_hz},
    {"path_timeout_sec", &PursuitConfig::path_timeout_sec},
    {"a_lat_max", &PursuitConfig::a_lat_max},
    {"v_min", &PursuitConfig::v_min},
    {"v_max", &PursuitConfig::v_max},
    {"kappa_eps", &PursuitConfig::kappa_eps},
    {"max_accel", &PursuitConfig::max_accel},
    {"max_decel", &PursuitConfig::max_decel}};
  constexpr double kInf = std::numeric_limits<double>::infinity();
  for (const auto & [name, field] : fields) {
    for (const double value : {std::numeric_limits<double>::quiet_NaN(), kInf, -kInf}) {
      auto c = config();
      c.*field = value;
      EXPECT_EQ(refusal(c).rfind("Set " + name + " to a finite ", 0), 0U) << name << " " << value;
    }
  }
}

TEST(PursuitCore, RefusesSpeedParametersThatFailOpen)
{
  using Field = double PursuitConfig::*;
  for (const Field field :
       {&PursuitConfig::a_lat_max, &PursuitConfig::kappa_eps, &PursuitConfig::max_accel,
        &PursuitConfig::max_decel}) {
    for (const double value : {0.0, -3.0}) {
      auto c = config();
      c.*field = value;
      EXPECT_FALSE(refusal(c).empty());
    }
  }
  auto c = config();
  c.v_min = 5.0;
  c.v_max = 4.9;
  EXPECT_EQ(refusal(c), "Require 0 <= v_min <= v_max.");
  c.v_max = 5.0;
  EXPECT_EQ(refusal(c), "");
  c.v_min = -0.1;
  EXPECT_EQ(refusal(c), "Require 0 <= v_min <= v_max.");
}

// Without the int64 guard on the window, idx - window overflows, which the
// UBSan job reports.
TEST(PursuitCore, TakesTheLargestAndSmallestCurvatureWindows)
{
  const auto path = circle_points(10.0);
  for (const std::int64_t window :
       {std::numeric_limits<std::int64_t>::max(), std::numeric_limits<std::int64_t>::min()}) {
    for (const bool closed : {true, false}) {
      for (const std::size_t index : {std::size_t{0}, std::size_t{50}, std::size_t{99}}) {
        EXPECT_TRUE(std::isfinite(estimate_curvature(path, index, window, closed)));
      }
    }
  }
}

class MissionGate : public ::testing::Test
{
protected:
  explicit MissionGate(PursuitConfig c = config()) : core(c)
  {
    core.centerline(straight(40), 0);
    set_pose(core);
    core.set_previous_speed(5.0);
  }

  PursuitCore core;
};

TEST_F(MissionGate, DrivesWhileDriving)
{
  start_driving(core);
  EXPECT_GT(command(core).speed, 0.0);
}

TEST_F(MissionGate, BrakesOnceTheMissionIsCompleteAndKeepsSteering)
{
  std::vector<Point> arc;
  for (int a = 0; a < 40; ++a) {
    arc.push_back({20.0 * std::sin(a / 20.0), 20.0 * (1.0 - std::cos(a / 20.0))});
  }
  core.centerline(arc, 0);
  start_driving(core);
  core.set_previous_speed(5.0);
  core.mission_complete(true);
  const auto cmd = command(core);
  EXPECT_EQ(cmd.speed, 0.0);
  EXPECT_GT(cmd.steering_angle, 0.05);
  EXPECT_TRUE(cmd.target);
  EXPECT_EQ(core.previous_speed(), 0.0);
}

TEST_F(MissionGate, BrakingWithoutAPathStillCommandsAStop)
{
  core.centerline({}, 0);
  start_driving(core);
  core.mission_complete(true);
  const auto cmd = command(core);
  EXPECT_EQ(cmd.speed, 0.0);
  EXPECT_FALSE(cmd.target);
}

TEST_F(MissionGate, StopsAndResetsOutsideDriving)
{
  for (const char * status : {"READY", "BRAKING", "FINISHED", "FAULT"}) {
    core.set_previous_speed(8.0);
    core.mission_status(status);
    const auto cmd = command(core);
    EXPECT_EQ(cmd.speed, 0.0);
    EXPECT_EQ(cmd.steering_angle, 0.0);
    EXPECT_FALSE(cmd.target);
    EXPECT_EQ(core.previous_speed(), 0.0);
  }
}

TEST_F(MissionGate, WithoutAManagerItRunsFreely)
{
  core.set_previous_speed(0.0);
  EXPECT_GT(command(core).speed, 0.0);
  // An empty status is no manager too.
  core.mission_status("");
  EXPECT_GT(command(core).speed, 0.0);
}

TEST(PursuitCore, WaitsForTheMissionManagerBeforeMoving)
{
  auto c = config();
  c.wait_for_mission = true;
  PursuitCore core(c);
  core.centerline(straight(40), 0);
  set_pose(core);
  EXPECT_EQ(command(core).speed, 0.0);
  start_driving(core);
  EXPECT_GT(command(core).speed, 0.0);
}

// The first run ends at the finish. The second one ends in an emergency, with no completion.
TEST(PursuitCore, EachRunDrivesAndThenStops)
{
  PursuitCore core(open_config());
  core.centerline(straight(40), 0);
  set_pose(core);
  for (const auto & [end, complete] :
       {std::pair{"FINISHED", true}, std::pair{"EMERGENCY", false}}) {
    core.mission_status("READY");
    core.mission_complete(false);
    EXPECT_EQ(command(core).speed, 0.0) << end;
    start_driving(core);
    EXPECT_GT(command(core).speed, 0.0) << end;
    core.mission_complete(complete);
    core.mission_status(end);
    EXPECT_EQ(command(core).speed, 0.0) << end;
  }
}

TEST(PursuitCore, ClosedPathDoesNotExpire)
{
  PursuitCore core(config());
  core.centerline(straight(40), 0);
  set_pose(core);
  EXPECT_GT(command(core, 100'000'000'000).speed, 0.0);
}

TEST(PursuitCore, ClosedPathWithoutPathOrOdomPublishesNothing)
{
  PursuitCore core(config());
  EXPECT_FALSE(core.tick(0));
  core.centerline(straight(5), 0);
  EXPECT_FALSE(core.tick(0));
  PursuitCore open(open_config());
  EXPECT_EQ(command(open).speed, 0.0);
}

TEST(PursuitCore, StandingOnTheGoalPublishesNothingUnlessBraking)
{
  PursuitCore core(config());
  core.centerline(std::vector<Point>{{0.0, 0.0}}, 0);
  set_pose(core);
  EXPECT_FALSE(core.tick(0));
  core.mission_complete(true);
  EXPECT_EQ(command(core).speed, 0.0);
}

TEST(OpenPath, DoesNotWrapToAPointBehindTheCar)
{
  PursuitCore core(open_config());
  core.centerline(std::vector<Point>{{0.0, 0.0}, {2.0, 0.0}, {4.0, 0.0}}, 0);
  set_pose(core, 5.0);
  EXPECT_EQ(command(core).speed, 0.0);
}

TEST(OpenPath, StopsUntilTheFirstOdometry)
{
  PursuitCore core(open_config());
  core.centerline(straight(40), 0);
  for (int tick = 0; tick < 3; ++tick) {
    const auto cmd = command(core);
    EXPECT_EQ(cmd.speed, 0.0);
    EXPECT_FALSE(cmd.target);
  }
  set_pose(core);
  EXPECT_GT(command(core).speed, 0.0);
}

TEST(OpenPath, TheSpeedStartsFromZeroAfterAStopWithNoPointAhead)
{
  PursuitCore core(open_config());
  core.centerline(straight(5), 0);
  set_pose(core, 5.0);
  core.set_previous_speed(8.0);
  EXPECT_EQ(command(core).speed, 0.0);
  core.centerline(straight(40), 0);
  // One tick of acceleration: 2 m/s^2 for 1/20 s.
  EXPECT_NEAR(command(core).speed, 0.1, 1e-12);
}

TEST(OpenPath, EmptyPathStopsInsteadOfKeepingTheLastCommand)
{
  PursuitCore core(open_config());
  set_pose(core);
  core.set_previous_speed(8.0);
  core.centerline({}, 0);
  EXPECT_EQ(command(core).speed, 0.0);
  EXPECT_EQ(core.previous_speed(), 0.0);
}

TEST(OpenPath, StalePathStopsAfterTheTimeoutOnly)
{
  PursuitCore core(open_config());
  set_pose(core);
  core.centerline(std::vector<Point>{{0.0, 0.0}, {5.0, 0.0}, {10.0, 0.0}}, 1'000'000'000);
  EXPECT_GT(command(core, 2'000'000'000).speed, 0.0);
  EXPECT_EQ(command(core, 2'000'000'001).speed, 0.0);
  EXPECT_EQ(core.previous_speed(), 0.0);
}

TEST(OpenPath, APathFromTheFutureStops)
{
  PursuitCore core(open_config());
  set_pose(core);
  core.centerline(std::vector<Point>{{0.0, 0.0}, {5.0, 0.0}, {10.0, 0.0}}, 1'000'000'000);
  EXPECT_GT(command(core, 1'000'000'000).speed, 0.0);
  EXPECT_EQ(command(core, 999'999'999).speed, 0.0);
}

TEST(OpenPath, AcceleratesWithoutJumpingToMinimumSpeed)
{
  PursuitCore core(open_config());
  set_pose(core);
  core.centerline(std::vector<Point>{{0.0, 0.0}, {5.0, 0.0}, {10.0, 0.0}}, 0);
  EXPECT_NEAR(command(core).speed, 0.1, 1e-12);
}

// The highest speed with which a car stops in this distance, if it starts to
// brake with max_decel one tick and 0.3 s late.
double stop_speed(const PursuitConfig & c, double left)
{
  const double lost = c.max_decel * (1.0 / c.control_hz + 0.3);
  return std::sqrt(lost * lost + 2.0 * c.max_decel * left) - lost;
}

TEST(OpenPath, EndpointSpeedCanFallBelowMinimumToStop)
{
  PursuitCore core(open_config());
  set_pose(core);
  core.centerline(std::vector<Point>{{0.0, 0.0}, {0.2, 0.0}}, 0);
  core.set_previous_speed(0.5);
  EXPECT_NEAR(command(core).speed, stop_speed(core.config(), 0.2), 1e-12);
}

TEST(OpenPath, StraightSpeedIsCappedAndEpsilonAvoidsDivisionByZero)
{
  PursuitCore core(open_config());
  set_pose(core);
  core.centerline(std::vector<Point>{{0.0, 0.0}, {100.0, 0.0}, {200.0, 0.0}}, 0);
  core.set_previous_speed(core.config().v_max);
  EXPECT_EQ(command(core).speed, core.config().v_max);
}

TEST(OpenPath, AccelerationIsBoundedOnEachTick)
{
  PursuitCore core(open_config());
  set_pose(core);
  core.centerline(std::vector<Point>{{0.0, 0.0}, {100.0, 0.0}, {200.0, 0.0}}, 0);
  const double step = core.config().max_accel / core.config().control_hz;
  for (int n = 1; n <= 10; ++n) {
    EXPECT_NEAR(command(core).speed, step * n, 1e-12);
  }
}

TEST(OpenPath, FollowsAnArcInEachDirectionAndMapHeading)
{
  constexpr double kRadius = 10.0;
  constexpr Point kOrigin{13.0, -7.0};
  // The distance to the point after 4 m of arc.
  const double chord = 2.0 * kRadius * std::sin(4.0 / (2.0 * kRadius));
  auto c = open_config();
  c.lookahead_dist = chord + 9.0 / kRadius;
  c.lookahead_min = 2.0;
  c.lookahead_curvature_gain = 9.0;
  for (const int side : {-1, 1}) {
    for (const double yaw : {0.0, 2.0, -2.5}) {
      SCOPED_TRACE(testing::Message() << "side " << side << ", yaw " << yaw);
      const auto path = corner(16, 0.0, kRadius, side, kOrigin, yaw);
      PursuitCore core(c);
      set_pose(core, kOrigin.x, kOrigin.y, yaw);
      core.centerline(path, 0);
      const auto cmd = command(core);
      EXPECT_NEAR(core.lookahead(), chord, 1e-9);
      ASSERT_TRUE(cmd.target);
      EXPECT_NEAR(cmd.target->x, path[4].x, 1e-9);
      EXPECT_NEAR(cmd.target->y, path[4].y, 1e-9);
      EXPECT_NEAR(cmd.target->curvature, side / kRadius, 1e-9);
      EXPECT_NEAR(cmd.steering_angle, side * std::atan(kWheelbase / kRadius), 1e-9);
    }
  }
}

// The car is on a straight and the goal is in a corner near the end of the path. A curvature window
// that wraps to the other end of the path reads the wrong curvature at both places.
TEST(OpenPath, ReadsTheCurvatureOfTheCornerAheadAndTheLookaheadOfTheStraight)
{
  constexpr double kRadius = 3.0;
  auto c = open_config();
  c.curvature_window = 2;
  c.lookahead_dist = 3.5;
  for (const int side : {-1, 1}) {
    const auto path = corner(6, 2.0, kRadius, side, {0.0, 0.0}, 0.0);
    PursuitCore core(c);
    set_pose(core);
    core.centerline(path, 0);
    const auto cmd = command(core);
    EXPECT_NEAR(core.lookahead(), 3.5, 1e-9) << side;
    ASSERT_TRUE(cmd.target);
    EXPECT_NEAR(std::hypot(cmd.target->x, cmd.target->y), 3.5, 1e-9) << side;
    EXPECT_GT(cmd.target->x, path[3].x) << side;
    EXPECT_LT(cmd.target->x, path[4].x) << side;
    EXPECT_NEAR(cmd.target->curvature, side / kRadius, 1e-9) << side;
  }
}

TEST(OpenPath, EndpointSpeedCountsTheDistanceFromTheCar)
{
  PursuitCore core(open_config());
  // Between two points, 1.1 m before the end.
  set_pose(core, 2.9);
  core.centerline(straight(5), 0);
  core.set_previous_speed(1.8);
  EXPECT_NEAR(command(core).speed, stop_speed(core.config(), 1.1), 1e-12);
}

// A noisy path is a zigzag. A window of 2 reads each second point, and these are on a line. The car
// is at a point in the middle, so that the ends of the path do not count.
TEST(OpenPath, ZigzagKeepsTheMinimumLookaheadUnlessTheWindowSkipsIt)
{
  std::vector<Point> zigzag;
  for (int x = 0; x < 40; ++x) {
    zigzag.push_back({static_cast<double>(x), x % 2 == 0 ? 0.0 : 1.0});
  }
  auto c = open_config();
  for (const auto & [window, expected] :
       {std::pair{1, c.lookahead_min}, std::pair{2, c.lookahead_dist}}) {
    c.curvature_window = window;
    PursuitCore core(c);
    set_pose(core, 10.0);
    core.centerline(zigzag, 0);
    static_cast<void>(command(core));
    EXPECT_NEAR(core.lookahead(), expected, 1e-12) << window;
  }
}

TEST(Steering, StraightAheadIsZeroInEachMapHeading)
{
  for (const double yaw : {0.0, kPi / 2.0, -kPi / 2.0, kPi}) {
    PursuitCore core(config());
    const double x = 13.0;
    const double y = -7.0;
    set_pose(core, x, y, yaw);
    std::vector<Point> path;
    for (const double d : {0.0, 5.0, 10.0}) {
      path.push_back({x + d * std::cos(yaw), y + d * std::sin(yaw)});
    }
    core.centerline(path, 0);
    EXPECT_NEAR(command(core).steering_angle, 0.0, 1e-12) << yaw;
  }
}

TEST(Steering, CircleHasTheAnalyticMagnitudeAndSign)
{
  constexpr double kRadius = 10.0;
  // The goal is the fifth point after the car, so it is on the circle and not
  // on a side of the polygon.
  auto c = circle_config();
  c.lookahead_dist = 2.0 * kRadius * std::sin(5.0 * kPi / 100.0);
  c.lookahead_curvature_gain = 0.0;
  for (const int direction : {-1, 1}) {
    for (const auto & [origin, angle] :
         {std::pair{Point{0.0, 0.0}, 0.0}, std::pair{Point{13.0, -7.0}, 1.2}}) {
      PursuitCore core(c);
      set_circle(core, kRadius, direction, origin, angle);
      EXPECT_NEAR(command(core).steering_angle, direction * std::atan(kWheelbase / kRadius), 1e-10);
    }
  }
}

TEST(Steering, SharpTargetSaturatesAtTheSteeringLimit)
{
  for (const int direction : {-1, 1}) {
    PursuitCore core(config());
    set_pose(core);
    core.centerline(std::vector<Point>{{0.2, direction * 0.2}}, 0);
    EXPECT_DOUBLE_EQ(command(core).steering_angle, direction * kMaxSteer);
  }
}

TEST(Speed, CircleObeysTheLateralAccelerationBudget)
{
  constexpr double kRadius = 10.0;
  for (const int direction : {-1, 1}) {
    auto c = circle_config();
    c.max_accel = 1000.0;
    c.max_decel = 1000.0;
    PursuitCore core(c);
    set_circle(core, kRadius, direction);
    core.set_previous_speed(8.0);
    expect_circle_speed(command(core).speed, c, kRadius);
  }
}

TEST(Speed, AClosedPathDoesNotBrakeAtTheEndOfItsPoints)
{
  // The car is at the last point, and the first point is the next one.
  constexpr double kRadius = 10.0;
  auto c = circle_config();
  c.max_accel = 1000.0;
  c.max_decel = 1000.0;
  PursuitCore core(c);
  const auto points = circle_points(kRadius);
  core.centerline(points, 0);
  set_pose(core, points.back().x, points.back().y, kPi / 2.0 - 2.0 * kPi / 100.0);
  core.set_previous_speed(8.0);
  expect_circle_speed(command(core).speed, c, kRadius);
}

TEST(Speed, TightCircleKeepsTheMinimumSpeed)
{
  PursuitCore core(circle_config());
  set_circle(core, 0.1);
  core.set_previous_speed(core.config().v_min);
  EXPECT_EQ(command(core).speed, core.config().v_min);
}

TEST(Speed, CurveTransitionDeceleratesAtTheConfiguredRate)
{
  PursuitCore core(circle_config());
  set_circle(core, 1.0);
  core.set_previous_speed(10.0);
  const double step = core.config().max_decel / core.config().control_hz;
  for (int n = 1; n <= 10; ++n) {
    EXPECT_NEAR(command(core).speed, 10.0 - step * n, 1e-12);
  }
}

TEST(Speed, AdaptiveLookaheadShortensOnCurvesAndRespectsItsMinimum)
{
  for (const auto & [radius, expected] : {std::pair{10.0, 3.1}, std::pair{1.0, 2.0}}) {
    PursuitCore core(circle_config());
    set_circle(core, radius);
    static_cast<void>(command(core));
    EXPECT_NEAR(core.lookahead(), expected, 1e-6) << radius;
  }
}

TEST(Speed, NonDrivingStopResetsTheRateLimitHistory)
{
  auto c = circle_config();
  c.closed_path = false;
  PursuitCore core(c);
  set_circle(core, 10.0);
  core.set_previous_speed(8.0);
  core.mission_status("READY");
  EXPECT_EQ(command(core).speed, 0.0);
  start_driving(core);
  EXPECT_NEAR(command(core).speed, c.max_accel / c.control_hz, 1e-12);
}

double stadium_offset(double x, double y, double radius, double straight_length)
{
  if (x >= 0.0 && x <= straight_length) {
    return std::fabs(std::fabs(y) - radius);
  }
  return std::fabs(std::hypot(x - (x > straight_length ? straight_length : 0.0), y) - radius);
}

// DD.4.4.1's tightest legal course: 4.5 m turns in a 3 m wide lane. A
// kinematic car on the Gazebo launch's speed and lookahead settings keeps a
// test footprint (body 2.0 m by 1.4 m around the rear axle) in the lane.
TEST(Steering, MinimumRadiusTurnsKeepTheCarInAMinimumWidthLane)
{
  constexpr double kRadius = 4.5;
  constexpr double kStraight = 30.0;
  constexpr double kHalfWidth = 1.5;
  for (const int direction : {-1, 1}) {
    auto c = config();
    c.lookahead_dist = 5.0;
    c.a_lat_max = 3.0;
    c.v_min = 1.0;
    c.v_max = 5.0;
    c.max_accel = 1.0;
    c.max_decel = 2.0;
    PursuitCore core(c);
    const int count = 30;
    const int arc = static_cast<int>(std::ceil(kPi * kRadius));
    std::vector<Point> path;
    for (int k = 0; k < count; ++k) {
      path.push_back({kStraight * k / count, -kRadius});
    }
    for (int k = 0; k < arc; ++k) {
      path.push_back(
        {kStraight + kRadius * std::sin(kPi * k / arc), -kRadius * std::cos(kPi * k / arc)});
    }
    for (int k = 0; k < count; ++k) {
      path.push_back({kStraight * (1.0 - static_cast<double>(k) / count), kRadius});
    }
    for (int k = 0; k < arc; ++k) {
      path.push_back({-kRadius * std::sin(kPi * k / arc), kRadius * std::cos(kPi * k / arc)});
    }
    for (auto & p : path) {
      p.y *= direction;
    }
    core.centerline(path, 0);
    const double dt = 1.0 / c.control_hz;
    double x = 5.0;
    double y = -direction * kRadius;
    double yaw = 0.0;
    double travelled = 0.0;
    double worst = 0.0;
    const double lap = 2.0 * kStraight + 2.0 * kPi * kRadius;
    while (travelled < 1.2 * lap) {
      set_pose(core, x, y, yaw);
      const auto drive = command(core);
      const double step = drive.speed * dt;
      x += step * std::cos(yaw);
      y += step * std::sin(yaw);
      yaw += step * std::tan(drive.steering_angle) / kWheelbase;
      travelled += step;
      for (const double u : {-0.3, 1.7}) {
        for (const double v : {-0.7, 0.7}) {
          worst = std::max(
            worst, stadium_offset(
                     x + u * std::cos(yaw) - v * std::sin(yaw),
                     y + u * std::sin(yaw) + v * std::cos(yaw), kRadius, kStraight));
        }
      }
    }
    EXPECT_LT(worst, kHalfWidth) << direction;
  }
}

// #554: a NaN or an infinity gives no command. Before the fix, std::min and
// std::max turned the NaN steering angle of a NaN pose into full left lock.
constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
constexpr double kInf = std::numeric_limits<double>::infinity();

struct Pose
{
  double x;
  double y;
  double qx;
  double qy;
  double qz;
  double qw;
};

constexpr Pose kGoodPose{2.0, 0.0, 0.0, 0.0, 0.0, 1.0};

void set_odom(PursuitCore & core, const Pose & p) { core.odom(p.x, p.y, p.qx, p.qy, p.qz, p.qw); }

PursuitCore on_straight(PursuitConfig c = config())
{
  PursuitCore core(c);
  core.centerline(straight(31), 0);
  set_odom(core, kGoodPose);
  return core;
}

TEST(NonFinite, PoseSendsNoCommandWhileDrivingOrBraking)
{
  const std::vector<Pose> bad{
    {kNan, kNan, 0.0, 0.0, 0.0, 1.0},
    {kNan, 0.0, 0.0, 0.0, 0.0, 1.0},
    {2.0, kInf, 0.0, 0.0, 0.0, 1.0},
    {-kInf, 0.0, 0.0, 0.0, 0.0, 1.0},
    {2.0, 0.0, 0.0, 0.0, kNan, 1.0},
    // The yaw of these is finite, because atan2 takes an infinity. Each one
    // needs the check of its own quaternion component.
    {2.0, 0.0, kInf, 0.3, 0.0, 1.0},
    {2.0, 0.0, 0.3, kInf, 0.0, 1.0},
    {2.0, 0.0, 0.0, 0.0, kInf, 1.0},
    {2.0, 0.0, 0.0, 0.0, 0.3, kInf}};
  for (const bool closed : {true, false}) {
    for (const bool braking : {false, true}) {
      for (const auto & pose : bad) {
        auto c = config();
        c.closed_path = closed;
        auto core = on_straight(c);
        core.mission_complete(braking);
        ASSERT_TRUE(core.tick(0).has_value());
        set_odom(core, pose);
        EXPECT_FALSE(core.tick(0).has_value()) << closed << braking << pose.x << pose.qz;
        EXPECT_EQ(core.non_finite_input(), "odom");
      }
    }
  }
}

TEST(NonFinite, PathPointSendsNoCommand)
{
  for (const bool closed : {true, false}) {
    for (const std::size_t index : {0U, 6U, 30U}) {
      for (const Point point :
           {Point{kNan, kNan}, Point{kNan, 0.0}, Point{6.0, kInf}, Point{-kInf, 0.0}}) {
        auto c = config();
        c.closed_path = closed;
        auto core = on_straight(c);
        auto path = straight(31);
        path[index] = point;
        // Both ways in: the copy and the buffer swap that the shell uses.
        core.centerline(path, 0);
        EXPECT_FALSE(core.tick(0).has_value()) << closed << index;
        EXPECT_EQ(core.non_finite_input(), "centerline");
        core.centerline(straight(31), 0);
        ASSERT_TRUE(core.tick(0).has_value());
        core.swap_centerline(path, 0);
        EXPECT_FALSE(core.tick(0).has_value()) << closed << index;
        EXPECT_EQ(core.non_finite_input(), "centerline");
        // A bad path does not block the good ones after it.
        path = straight(31);
        core.swap_centerline(path, 0);
        EXPECT_TRUE(core.tick(0).has_value()) << closed << index;
      }
    }
  }
}

TEST(NonFinite, PreviousSpeedSendsNoCommand)
{
  for (const double speed : {kNan, kInf, -kInf}) {
    auto core = on_straight();
    core.set_previous_speed(speed);
    EXPECT_FALSE(core.tick(0).has_value()) << speed;
    EXPECT_EQ(core.non_finite_input(), "previous_speed");
  }
}

TEST(NonFinite, FiniteInputsGiveTheCommandAgain)
{
  for (const bool closed : {true, false}) {
    auto c = config();
    c.closed_path = closed;
    auto fresh = on_straight(c);
    const auto want = fresh.tick(0);
    ASSERT_TRUE(want && want->target);
    auto core = on_straight(c);
    set_odom(core, {kNan, kNan, 0.0, 0.0, 0.0, 1.0});
    EXPECT_FALSE(core.tick(0).has_value());
    set_odom(core, kGoodPose);
    auto path = straight(31);
    path[6] = {kNan, 0.0};
    core.centerline(path, 0);
    EXPECT_FALSE(core.tick(0).has_value());
    core.centerline(straight(31), 0);
    const auto got = core.tick(0);
    ASSERT_TRUE(got && got->target);
    EXPECT_EQ(core.non_finite_input(), "");
    EXPECT_EQ(got->speed, want->speed);
    EXPECT_EQ(got->steering_angle, want->steering_angle);
    EXPECT_EQ(got->target->x, want->target->x);
    EXPECT_EQ(got->target->y, want->target->y);
    EXPECT_EQ(got->target->curvature, want->target->curvature);
    EXPECT_EQ(core.previous_speed(), want->speed);
  }
}

TEST(NonFinite, StopsThatReadNoPoseStillGoOut)
{
  auto c = config();
  c.wait_for_mission = true;
  auto gated = on_straight(c);
  set_odom(gated, {kNan, kNan, 0.0, 0.0, 0.0, 1.0});
  const auto stop = command(gated);
  EXPECT_EQ(stop.speed, 0.0);
  EXPECT_EQ(stop.steering_angle, 0.0);
  EXPECT_FALSE(stop.target);
  EXPECT_EQ(gated.non_finite_input(), "");
  start_driving(gated);
  EXPECT_FALSE(gated.tick(0).has_value());
  EXPECT_EQ(gated.non_finite_input(), "odom");

  auto stale = on_straight(open_config());
  set_odom(stale, {kNan, kNan, 0.0, 0.0, 0.0, 1.0});
  const auto stale_stop = command(stale, 2'000'000'000);
  EXPECT_EQ(stale_stop.speed, 0.0);
  EXPECT_EQ(stale_stop.steering_angle, 0.0);
  EXPECT_EQ(stale.non_finite_input(), "");
}

// A corner of 8 m radius that starts at the origin. Side 1 turns left and
// side -1 turns right.
std::vector<Point> corner(int side)
{
  std::vector<Point> points;
  for (int a = 0; a < 13; ++a) {
    points.push_back({8.0 * std::sin(a / 10.0), side * 8.0 * (1.0 - std::cos(a / 10.0))});
  }
  return points;
}

PursuitCore in_corner(int side, const PursuitConfig & c = open_config())
{
  PursuitCore core(c);
  start_driving(core);
  core.centerline(corner(side), 0);
  set_pose(core);
  return core;
}

struct StopCause
{
  const char * name;
  void (*apply)(PursuitCore & core);
};

const std::vector<StopCause> kStopCauses{
  {"off", [](PursuitCore & core) { core.mission_status("OFF"); }},
  {"ready", [](PursuitCore & core) { core.mission_status("READY"); }},
  {"finished", [](PursuitCore & core) { core.mission_status("FINISHED"); }},
  {"emergency", [](PursuitCore & core) { core.mission_status("EMERGENCY"); }},
  {"empty path", [](PursuitCore & core) { core.centerline({}, 0); }},
  {"old path", [](PursuitCore & core) { core.centerline(corner(1), -2'000'000'000); }},
  // The car faces away from the path.
  {"no point ahead", [](PursuitCore & core) { set_pose(core, 0.0, 0.0, kPi); }}};

TEST(StopSteering, EveryStopInACornerHoldsTheLastAngle)
{
  for (const auto & cause : kStopCauses) {
    for (const int side : {1, -1}) {
      SCOPED_TRACE(cause.name);
      auto core = in_corner(side);
      const auto drive = command(core);
      ASSERT_TRUE(drive.target);
      ASSERT_GT(side * drive.steering_angle, 0.1);
      cause.apply(core);
      for (int tick = 0; tick < 3; ++tick) {
        const auto stop = command(core);
        EXPECT_EQ(stop.speed, 0.0);
        EXPECT_EQ(stop.steering_angle, drive.steering_angle);
        EXPECT_FALSE(stop.target);
        EXPECT_EQ(core.previous_speed(), 0.0);
      }
    }
  }
}

TEST(StopSteering, BeforeTheFirstDriveCommandTheAngleIsZero)
{
  for (const auto & cause : kStopCauses) {
    SCOPED_TRACE(cause.name);
    auto core = in_corner(1);
    cause.apply(core);
    const auto stop = command(core);
    EXPECT_EQ(stop.speed, 0.0);
    EXPECT_EQ(stop.steering_angle, 0.0);
    EXPECT_FALSE(stop.target);
  }
}

TEST(StopSteering, AStopAfterTheFinishHoldsTheLastBrakeAngle)
{
  // On a closed path, only a car that brakes after the finish stops for these.
  // One point at the car gives a goal at no distance.
  const std::vector<std::vector<Point>> lost_paths{{}, {{0.0, -0.3}}};
  for (const auto & path : lost_paths) {
    SCOPED_TRACE(path.size());
    auto core = in_corner(1, config());
    const auto drive = command(core);
    core.mission_complete(true);
    set_pose(core, 0.0, -0.3);
    const auto brake = command(core);
    ASSERT_TRUE(brake.target);
    ASSERT_NE(brake.steering_angle, drive.steering_angle);
    core.centerline(path, 0);
    const auto stop = command(core);
    EXPECT_FALSE(stop.target);
    EXPECT_EQ(stop.speed, 0.0);
    EXPECT_EQ(stop.steering_angle, brake.steering_angle);
  }
}

TEST(StopSteering, AResetHoldsTheAngleUntilTheNextDriveCommand)
{
  auto core = in_corner(1);
  const auto drive = command(core);
  for (const char * status : {"EMERGENCY", "OFF", "READY"}) {
    core.mission_status(status);
    EXPECT_EQ(command(core).steering_angle, drive.steering_angle) << status;
  }
  // The next run starts in a right corner, with nothing left of the last one.
  start_driving(core);
  core.centerline(corner(-1), 0);
  auto fresh = in_corner(-1);
  const auto want = command(fresh);
  const auto got = command(core);
  EXPECT_LT(got.steering_angle, -0.1);
  EXPECT_EQ(got.steering_angle, want.steering_angle);
  EXPECT_EQ(got.speed, want.speed);
}

TEST(StopSteering, APathThatComesBackSteersAgain)
{
  auto core = in_corner(1);
  const auto drive = command(core);
  core.centerline({}, 0);
  EXPECT_EQ(command(core).steering_angle, drive.steering_angle);
  core.centerline(corner(-1), 0);
  auto fresh = in_corner(-1);
  const auto want = command(fresh);
  const auto got = command(core);
  EXPECT_TRUE(got.target);
  EXPECT_EQ(got.steering_angle, want.steering_angle);
  EXPECT_EQ(got.speed, want.speed);
}

TEST(StopSteering, ATickThatSendsNothingKeepsTheHeldAngle)
{
  auto core = in_corner(1);
  const auto drive = command(core);
  set_odom(core, {kNan, kNan, 0.0, 0.0, 0.0, 1.0});
  EXPECT_FALSE(core.tick(0).has_value());
  core.mission_status("EMERGENCY");
  EXPECT_EQ(command(core).steering_angle, drive.steering_angle);
}

}  // namespace
}  // namespace lhr_control
