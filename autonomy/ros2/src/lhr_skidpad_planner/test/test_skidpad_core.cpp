#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <numbers>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <tuple>
#include <utility>
#include <vector>

#include "lhr_skidpad_planner/skidpad_core.hpp"

namespace lhr_skidpad_planner
{
namespace
{

constexpr double kNorth = std::numbers::pi / 2.0;
constexpr double kLayoutX = 5.0;
constexpr double kDegree = std::numbers::pi / 180.0;
const Pose kStaged{kLayoutX, -15.0, kNorth};

// The cones of a layout at (kLayoutX + dx, 0) with the heading yaw.
std::vector<Point> rings(double dx = 0.0, double yaw = 0.0)
{
  std::vector<Point> points;
  for (const double center : {-kMidRadius, kMidRadius}) {
    for (const double radius : {kInnerConeRadius, kOuterConeRadius}) {
      for (int i = 0; i < 16; ++i) {
        const double angle = yaw + std::numbers::pi * i / 8.0;
        points.push_back(
          {kLayoutX + dx + center * std::cos(yaw) + radius * std::cos(angle),
           center * std::sin(yaw) + radius * std::sin(angle)});
      }
    }
  }
  return points;
}

PlannerConfig config()
{
  PlannerConfig config;
  config.fit_range_m = 40.0;
  config.fit_stable_frames = 2;
  return config;
}

void acquire(SkidpadCore & core)
{
  core.odom(kStaged, 1.0);
  const auto cones = rings();
  EXPECT_FALSE(core.cones(cones));
  ASSERT_TRUE(core.cones(cones));
}

TEST(SkidpadCore, HoldsPathUntilTheFitIsStable)
{
  SkidpadCore core(config());
  EXPECT_FALSE(core.cones(rings()));
  EXPECT_TRUE(core.tick(0.0).path.empty());
  core.odom(kStaged, 1.0);
  EXPECT_FALSE(core.cones(rings()));
  EXPECT_TRUE(core.tick(1.0).path.empty());
  const auto layout = core.cones(rings());
  ASSERT_TRUE(layout);
  EXPECT_NEAR(layout->x, kLayoutX, 1e-6);
  EXPECT_NEAR(layout->y, 0.0, 1e-6);
  const auto tick = core.tick(1.0);
  EXPECT_GT(tick.path.size(), 40U);
  EXPECT_FALSE(tick.emergency);
}

TEST(SkidpadCore, ConesBeforeTheFirstOdometryChangeNothing)
{
  SkidpadCore core(config());
  SkidpadCore no_cones(config());
  EXPECT_FALSE(core.cones(rings()));
  EXPECT_EQ(core.tick(0.0).status_json, no_cones.tick(0.0).status_json);
}

TEST(SkidpadCore, OnlyConsecutiveFitsAtOnePlaceAreSteady)
{
  SkidpadCore core(config());
  core.odom(kStaged, 1.0);
  EXPECT_FALSE(core.cones(rings()));
  EXPECT_FALSE(core.cones({}));
  EXPECT_FALSE(core.cones(rings()));
  EXPECT_FALSE(core.cones(rings(0.2)));
  EXPECT_FALSE(core.cones(rings(0.2, 2.0 * kDegree)));
  EXPECT_TRUE(core.cones(rings(0.2, 2.0 * kDegree)));
}

TEST(SkidpadCore, TheStagingPoseIsWhereTheCarStandsNow)
{
  // The software starts in the paddock, and then the crew pushes the car to the line.
  PlannerConfig limits = config();
  limits.nose_m = 2.5;
  limits.fit_max_offset_m = 0.5;
  SkidpadCore core(limits);
  core.mission("OFF");
  core.odom({std::numeric_limits<double>::quiet_NaN(), -17.5, kNorth}, 1.0);
  for (double y = -37.5; y <= -17.5; y += 1.0) {
    core.odom({kLayoutX + 0.2 * (y + 17.5), y, kNorth + 0.01 * (y + 17.5)}, 1.0);
    EXPECT_FALSE(core.cones(rings())) << y;
    EXPECT_TRUE(core.tick(1.0).path.empty());
  }
  // The nose is 15 m from the line.
  EXPECT_TRUE(core.cones(rings()));
  EXPECT_FALSE(core.tick(1.0).path.empty());
}

TEST(SkidpadCore, TheFitWaitsUntilTheCarStandsStill)
{
  // Both cars roll at a constant speed. The default limit is 0.1 m from the first steady fit.
  for (const auto & [step, acquires] : {std::pair(0.024, true), std::pair(0.026, false)}) {
    PlannerConfig limits = config();
    limits.fit_stable_frames = 5;
    SkidpadCore core(limits);
    bool acquired = false;
    for (int i = 0; i < 5; ++i) {
      core.odom({kLayoutX, -15.0 + step * i, kNorth}, 1.0);
      acquired = core.cones(rings()).has_value();
    }
    EXPECT_EQ(acquired, acquires) << step;
  }
}

TEST(SkidpadCore, TheSideLimitIsForTheNoseAndForBaseLink)
{
  // The nose of a car that is turned 8 degrees is 0.35 m to the side of its base_link.
  PlannerConfig limits = config();
  limits.nose_m = 2.5;
  for (const auto & [right, left_deg, starts] :
       {std::tuple(0.63, -8.0, true),
        {0.67, -8.0, false},
        {-0.63, 8.0, true},
        {-0.67, 8.0, false},
        {0.97, 8.0, true},
        {1.03, 8.0, false},
        {-0.97, -8.0, true},
        {-1.03, -8.0, false}}) {
    SkidpadCore core(limits);
    core.odom({kLayoutX + right, -17.5, kNorth + left_deg * kDegree}, 1.0);
    EXPECT_FALSE(core.cones(rings()));
    EXPECT_EQ(core.cones(rings()).has_value(), starts) << right << ", " << left_deg;
    EXPECT_FALSE(core.tick(1.0).emergency);
  }
}

struct Staging
{
  double right;
  double front;
  double left_deg;
  bool starts;
  std::string says;
};

TEST(SkidpadCore, TellsTheCrewHowToMoveACarThatIsNotAtTheStagingSpot)
{
  // The defaults permit 10 degrees, 1.5 m, and 1 m to the side, where the route would fault.
  const std::vector<Staging> cases{
    {0.0, 0.0, 9.9, true, ""},
    {0.0, 0.0, -9.9, true, ""},
    {0.0, 0.0, 10.1, false, "turned 10.1 degrees to the left"},
    {0.0, 0.0, -10.1, false, "turned 10.1 degrees to the right"},
    {0.0, 0.0, -20.0, false, "turned 20.0 degrees to the right"},
    {0.95, 0.0, 0.0, true, ""},
    {-0.95, 0.0, 0.0, true, ""},
    {1.06, 0.0, 0.0, false, "1.1 m too far right"},
    {-1.06, 0.0, 0.0, false, "1.1 m too far left"},
    {0.0, 1.45, 0.0, true, ""},
    {0.0, -1.45, 0.0, true, ""},
    {0.0, 1.56, 0.0, false, "1.6 m too far forward"},
    {0.0, -1.56, 0.0, false, "1.6 m too far back"},
    {0.9, 1.3, 0.0, false, "0.9 m too far right and 1.3 m too far forward"},
  };
  for (const auto & [right, front, left_deg, starts, says] : cases) {
    SCOPED_TRACE(says + " " + std::to_string(left_deg));
    SkidpadCore core(config());
    core.odom({kLayoutX + right, -15.0 + front, kNorth + left_deg * kDegree}, 1.0);
    EXPECT_FALSE(core.cones(rings()));
    EXPECT_EQ(core.cones(rings()).has_value(), starts);
    const auto tick = core.tick(1.0);
    EXPECT_EQ(tick.path.empty(), !starts);
    EXPECT_FALSE(tick.emergency);
    if (!starts) {
      const auto report = core.report().value_or("");
      EXPECT_NE(report.find(says), std::string::npos) << report;
      EXPECT_NE(tick.status_json.find(says), std::string::npos) << tick.status_json;
    }
  }
}

TEST(SkidpadCore, TheOffsetLimitIsFromTheCarAndNotFromTheLastFit)
{
  // The default limit to the side is 1 m. Each fit is 0.9 m from the one before it.
  SkidpadCore core(config());
  core.odom(kStaged, 1.0);
  EXPECT_FALSE(core.cones(rings(0.9)));
  EXPECT_FALSE(core.cones(rings(1.8)));
  EXPECT_FALSE(core.cones(rings(1.8)));
  EXPECT_FALSE(core.cones(rings(0.9)));
  EXPECT_TRUE(core.cones(rings(0.9)));
}

TEST(SkidpadCore, FitsALayoutWithAHeadingNear180Degrees)
{
  // The heading changes from -179.8 to 179.8 degrees between two fits.
  constexpr double kHalfTurn = std::numbers::pi;
  SkidpadCore core(config());
  core.odom({kLayoutX, 15.0, -kNorth}, 1.0);
  EXPECT_FALSE(core.cones(rings(0.0, kHalfTurn + 0.2 * kDegree)));
  ASSERT_TRUE(core.cones(rings(0.0, kHalfTurn - 0.2 * kDegree)));
  const auto layout = core.cones(rings(0.0, kHalfTurn + 0.2 * kDegree));
  ASSERT_TRUE(layout);
  // The default gain is 0.3, so the refit turns the layout by 0.12 of the 0.4 degrees.
  const double expected = kHalfTurn - 0.08 * kDegree;
  EXPECT_NEAR(lhr_mission_manager::wrap(layout->yaw - expected), 0.0, 1e-6);
}

TEST(SkidpadCore, IgnoresConesOutOfRange)
{
  PlannerConfig limits = config();
  // The nearest cone is about 7 m from the car.
  limits.fit_range_m = 5.0;
  SkidpadCore core(limits);
  core.odom(kStaged, 1.0);
  EXPECT_FALSE(core.cones(rings()));
  EXPECT_FALSE(core.cones(rings()));
}

TEST(SkidpadCore, ACarPastTheTimingLineWaitsWithNoFault)
{
  SkidpadCore core(config());
  core.odom(kStaged, 1.0);
  EXPECT_FALSE(core.cones(rings()));
  core.odom({kLayoutX, 1.5, kNorth}, 1.0);
  EXPECT_FALSE(core.cones(rings()));
  EXPECT_FALSE(core.cones(rings()));
  const auto tick = core.tick(1.0);
  EXPECT_TRUE(tick.path.empty());
  EXPECT_FALSE(tick.emergency);
}

TEST(SkidpadCore, StaleOdometryWithholdsThePath)
{
  SkidpadCore core(config());
  acquire(core);
  EXPECT_FALSE(core.tick(1.5).path.empty());
  core.odom({std::numeric_limits<double>::quiet_NaN(), -15.0, kNorth}, 1.5);
  const auto stale = core.tick(1.501);
  EXPECT_TRUE(stale.path.empty());
  EXPECT_FALSE(stale.emergency);
}

TEST(SkidpadCore, OdometryFromTheFutureWithholdsThePath)
{
  SkidpadCore core(config());
  acquire(core);
  EXPECT_FALSE(core.tick(1.0).path.empty());
  const auto rewound = core.tick(0.999);
  EXPECT_TRUE(rewound.path.empty());
  EXPECT_FALSE(rewound.emergency);
}

TEST(SkidpadCore, RouteFaultPublishesEmergencyOnEveryTick)
{
  SkidpadCore core(config());
  acquire(core);
  core.odom({kLayoutX + 2.0, -14.5, kNorth}, 1.1);
  const auto fault = core.tick(1.1);
  EXPECT_TRUE(fault.path.empty());
  EXPECT_TRUE(fault.emergency);
  EXPECT_TRUE(fault.new_fault);
  EXPECT_TRUE(core.tick(1.2).emergency);
  EXPECT_FALSE(core.tick(1.3).new_fault);
  EXPECT_FALSE(core.cones(rings())) << "a refit after the fault";
}

TEST(SkidpadCore, TheEmergencyStaysWhenTheOdometryStopsAfterAFault)
{
  SkidpadCore core(config());
  acquire(core);
  core.odom({kLayoutX + 2.0, -14.5, kNorth}, 1.1);
  ASSERT_TRUE(core.tick(1.1).emergency);
  // The default timeout is 0.5 s.
  const auto stale = core.tick(3.0);
  EXPECT_TRUE(stale.emergency);
  EXPECT_TRUE(stale.path.empty());
}

TEST(SkidpadCore, StatusIsReadableWithNoRouteNearTheCar)
{
  SkidpadCore core(config());
  acquire(core);
  core.odom({kStaged.x, kStaged.y, -kNorth}, 1.0);
  const auto tick = core.tick(1.0);
  EXPECT_TRUE(tick.emergency);
  // The json module of Python reads Infinity, but not inf.
  EXPECT_NE(tick.status_json.find("\"cte_m\": Infinity"), std::string::npos) << tick.status_json;
}

TEST(SkidpadCore, RefitsFollowSmallMapDrift)
{
  SkidpadCore core(config());
  acquire(core);
  const auto next = core.cones(rings(0.1));
  ASSERT_TRUE(next);
  EXPECT_NEAR(next->x, kLayoutX + 0.03, 0.005);
  EXPECT_FALSE(core.cones(rings(1.0)));
}

TEST(SkidpadCore, RefitsTurnTheLayoutAndThePathInSmallSteps)
{
  SkidpadCore core(config());
  acquire(core);
  // The default limit is 2 degrees and the default gain is 0.3.
  EXPECT_FALSE(core.cones(rings(0.0, 3.0 * kDegree)));
  const auto layout = core.cones(rings(0.0, 1.0 * kDegree));
  ASSERT_TRUE(layout);
  EXPECT_NEAR(layout->yaw, 0.3 * kDegree, 1e-6);
  const auto path = core.tick(1.0).path;
  ASSERT_FALSE(path.empty());
  // The entry lane is the line x = 0 of the turned layout.
  for (const Point point : path) {
    EXPECT_NEAR(
      std::cos(layout->yaw) * (point.x - kLayoutX) + std::sin(layout->yaw) * point.y, 0.0, 1e-6);
  }
}

TEST(SkidpadCore, ContradictoryColorsHoldThePlannerInAcquire)
{
  SkidpadCore core(config());
  core.odom(kStaged, 1.0);
  const auto cones = rings();
  std::vector<int> wrong_colors;
  for (const int color : kRingColors) {
    wrong_colors.insert(wrong_colors.end(), 16, 1 - color);
  }
  core.colors(cones, wrong_colors);
  EXPECT_FALSE(core.cones(cones));
  EXPECT_FALSE(core.cones(cones));
  EXPECT_TRUE(core.tick(1.0).path.empty());
  EXPECT_NE(core.report().value_or("").find("camera colors disagree"), std::string::npos);
}

TEST(SkidpadCore, AResetKeepsTheLatchedColors)
{
  // Fusion does not send the same map again after a reset.
  SkidpadCore core(config());
  core.odom(kStaged, 1.0);
  const auto cones = rings();
  std::vector<int> wrong_colors;
  for (const int color : kRingColors) {
    wrong_colors.insert(wrong_colors.end(), 16, 1 - color);
  }
  core.colors(cones, wrong_colors);
  core.mission("EMERGENCY");
  core.mission("OFF");
  EXPECT_FALSE(core.cones(cones));
  EXPECT_FALSE(core.cones(cones));
}

TEST(SkidpadCore, WrongColorsHoldThePlannerWhenTheyAreThreeAndTheMost)
{
  struct Case
  {
    std::size_t wrong;
    std::size_t right;
    bool acquires;
  };
  const auto cones = rings();
  for (const auto & [wrong, right, acquires] :
       std::vector<Case>{{2, 1, true}, {3, 2, false}, {3, 3, true}}) {
    SkidpadCore core(config());
    core.odom(kStaged, 1.0);
    // The first 16 cones are on one ring.
    std::vector<int> colors(wrong, 1 - kRingColors[0]);
    colors.insert(colors.end(), right, kRingColors[0]);
    core.colors(std::span(cones).first(colors.size()), colors);
    EXPECT_FALSE(core.cones(cones));
    EXPECT_EQ(core.cones(cones).has_value(), acquires) << wrong << " wrong, " << right << " right";
  }
}

// ----- the mission state -----

void acquire_in(SkidpadCore & core, std::string_view state)
{
  core.mission("OFF");
  acquire(core);
  core.mission(state);
}

TEST(SkidpadCore, InOffACarThatTheCrewMovesLosesItsPathWithNoFault)
{
  // Farther from the route than max_cte_m, then 0.5 m back, then across the line.
  for (const Pose moved :
       {Pose{kLayoutX + 2.0, -15.0, kNorth}, Pose{kLayoutX, -15.5, kNorth},
        Pose{kLayoutX, 1.0, kNorth}}) {
    SkidpadCore core(config());
    acquire_in(core, "OFF");
    ASSERT_FALSE(core.tick(1.0).path.empty());
    core.odom(moved, 1.1);
    EXPECT_FALSE(core.tick(1.1).emergency) << moved.x << ", " << moved.y;
    EXPECT_FALSE(core.cones(rings()));
    const auto tick = core.tick(1.1);
    EXPECT_TRUE(tick.path.empty());
    EXPECT_FALSE(tick.emergency);
    // Back at the staging spot, the car starts with no reset.
    core.odom(kStaged, 1.2);
    EXPECT_FALSE(core.cones(rings()));
    EXPECT_TRUE(core.cones(rings()));
    EXPECT_FALSE(core.tick(1.2).path.empty());
  }
}

TEST(SkidpadCore, InOffAMovedCarLosesItsPathBeforeTheNextConeMap)
{
  SkidpadCore core(config());
  acquire_in(core, "OFF");
  core.odom({kLayoutX + 2.0, -15.0, kNorth}, 1.1);
  const auto tick = core.tick(1.1);
  EXPECT_TRUE(tick.path.empty());
  EXPECT_FALSE(tick.emergency);
  EXPECT_NE(tick.status_json.find("the car moved after the fit"), std::string::npos);
}

TEST(SkidpadCore, FromReadyOnOnlyARefitMovesTheLayout)
{
  for (const char * state : {"READY", "DRIVING"}) {
    SkidpadCore core(config());
    acquire_in(core, state);
    // A pose that jumps 0.5 m, and cones that go with it.
    core.odom({kLayoutX + 0.5, -14.5, kNorth + 5.0 * kDegree}, 1.1);
    EXPECT_FALSE(core.cones(rings(0.5, 5.0 * kDegree))) << state;
    const auto path = core.tick(1.1).path;
    ASSERT_FALSE(path.empty()) << state;
    EXPECT_NEAR(path.front().x, kLayoutX, 1e-6) << state;
    // An empty map of a LiDAR that sees nothing takes nothing away.
    EXPECT_FALSE(core.cones({}));
    EXPECT_FALSE(core.tick(1.1).path.empty()) << state;
  }
}

TEST(SkidpadCore, NoLayoutStartsAfterTheGo)
{
  for (const char * state : {"DRIVING", "EMERGENCY", "FINISHED"}) {
    SkidpadCore core(config());
    core.odom(kStaged, 1.0);
    core.mission("OFF");
    core.mission(state);
    for (int i = 0; i < 4; ++i) {
      EXPECT_FALSE(core.cones(rings())) << state;
    }
    EXPECT_TRUE(core.tick(1.0).path.empty()) << state;
    EXPECT_NE(core.report().value_or("").find(state), std::string::npos);
  }
  // READY is before the go.
  SkidpadCore core(config());
  core.mission("READY");
  acquire(core);
}

TEST(SkidpadCore, AResetClearsTheRunAndGivesNoPathUntilTheCarIsAtTheStagingSpot)
{
  SkidpadCore core(config());
  acquire_in(core, "DRIVING");
  core.odom({kLayoutX + 2.0, -14.5, kNorth}, 1.1);
  ASSERT_TRUE(core.tick(1.1).emergency);
  core.mission("EMERGENCY");
  // The fault stays until the mission manager takes the reset.
  ASSERT_TRUE(core.tick(1.2).emergency);
  EXPECT_FALSE(core.cones(rings()));

  core.mission("OFF");
  auto tick = core.tick(1.2);
  EXPECT_FALSE(tick.emergency);
  EXPECT_TRUE(tick.path.empty());
  EXPECT_FALSE(core.cones(rings()));
  EXPECT_FALSE(core.cones(rings()));
  EXPECT_TRUE(core.tick(1.2).path.empty()) << "the car is 2 m from the staging spot";

  core.odom(kStaged, 1.3);
  EXPECT_FALSE(core.cones(rings()));
  EXPECT_TRUE(core.cones(rings()));
  tick = core.tick(1.3);
  EXPECT_FALSE(tick.path.empty());
  EXPECT_NE(tick.status_json.find("\"refits\": 0"), std::string::npos) << tick.status_json;
}

TEST(SkidpadCore, AResetInTheLapsStartsTheRouteAgain)
{
  SkidpadCore core(config());
  acquire_in(core, "DRIVING");
  for (double y = -15.0; y <= 1.0; y += 0.5) {
    core.odom({kLayoutX, y, kNorth}, 1.0);
    EXPECT_FALSE(core.tick(1.0).path.empty()) << y;
  }
  core.mission("EMERGENCY");
  // Each repeated status of one state changes nothing.
  core.mission("EMERGENCY");
  EXPECT_FALSE(core.tick(1.0).path.empty());
  core.mission("OFF");
  EXPECT_TRUE(core.tick(1.0).path.empty());
  EXPECT_FALSE(core.cones(rings()));
  EXPECT_FALSE(core.cones(rings()));
  core.odom(kStaged, 1.1);
  EXPECT_FALSE(core.cones(rings()));
  core.mission("OFF");
  EXPECT_TRUE(core.cones(rings()));
  const auto path = core.tick(1.1).path;
  ASSERT_FALSE(path.empty());
  EXPECT_NEAR(path.front().y, -15.4, 0.2) << "the route starts at the staging spot";
}

TEST(SkidpadCore, ACrossingBeforeTheGoIsAFault)
{
  // The mission manager counts the laps from the go, so its count would be one behind.
  for (const auto & [state, faults] : {std::pair("READY", true), std::pair("DRIVING", false)}) {
    SkidpadCore core(config());
    acquire_in(core, state);
    for (double y = -15.0; y < 0.0; y += 0.5) {
      core.odom({kLayoutX, y, kNorth}, 1.0);
      ASSERT_FALSE(core.tick(1.0).emergency) << state << ", " << y;
    }
    core.odom({kLayoutX, 0.1, kNorth}, 1.0);
    const auto tick = core.tick(1.0);
    EXPECT_EQ(tick.emergency, faults) << state;
    EXPECT_EQ(tick.path.empty(), faults) << state;
  }
}

TEST(SkidpadCore, InvalidLimitsRefuseToStart)
{
  constexpr std::array<double PlannerConfig::*, 14> kLimits{
    &PlannerConfig::fit_inlier_distance, &PlannerConfig::fit_rms_limit,
    &PlannerConfig::fit_min_arc_deg,     &PlannerConfig::fit_max_offset_m,
    &PlannerConfig::fit_max_heading_deg, &PlannerConfig::fit_stable_m,
    &PlannerConfig::fit_range_m,         &PlannerConfig::refit_max_step_m,
    &PlannerConfig::refit_max_step_deg,  &PlannerConfig::refit_gain,
    &PlannerConfig::route_ahead_m,       &PlannerConfig::exit_distance_m,
    &PlannerConfig::max_cte_m,           &PlannerConfig::odom_timeout_s};
  using Double = std::numeric_limits<double>;
  for (std::size_t i = 0; i < kLimits.size(); ++i) {
    for (const double value : {0.0, -1.0, Double::infinity(), Double::quiet_NaN()}) {
      PlannerConfig limits = config();
      limits.*kLimits[i] = value;
      EXPECT_THROW(SkidpadCore{limits}, std::invalid_argument) << "limit " << i << ": " << value;
    }
  }
  PlannerConfig limits = config();
  limits.fit_stable_frames = 0;
  EXPECT_THROW(SkidpadCore{limits}, std::invalid_argument);
  limits = config();
  limits.fit_min_cones_per_circle = 2;
  EXPECT_THROW(SkidpadCore{limits}, std::invalid_argument);
  limits = config();
  limits.refit_gain = 1.01;
  EXPECT_THROW(SkidpadCore{limits}, std::invalid_argument);
  limits.refit_gain = 1.0;
  EXPECT_NO_THROW(SkidpadCore{limits});
}

}  // namespace
}  // namespace lhr_skidpad_planner
