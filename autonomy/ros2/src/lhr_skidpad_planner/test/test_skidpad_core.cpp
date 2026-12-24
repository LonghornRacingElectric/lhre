#include <gtest/gtest.h>

#include <cmath>
#include <numbers>
#include <stdexcept>
#include <vector>

#include "lhr_skidpad_planner/skidpad_core.hpp"

namespace lhr_skidpad_planner
{
namespace
{

constexpr double kNorth = std::numbers::pi / 2.0;
constexpr double kLayoutX = 5.0;
const Pose kStaged{kLayoutX, -15.0, kNorth};

std::vector<Point> rings(double dx = 0.0)
{
  std::vector<Point> points;
  for (const double center : {-kMidRadius, kMidRadius}) {
    for (const double radius : {kInnerConeRadius, kOuterConeRadius}) {
      for (int i = 0; i < 16; ++i) {
        const double angle = std::numbers::pi * i / 8.0;
        points.push_back(
          {kLayoutX + dx + center + radius * std::cos(angle), radius * std::sin(angle)});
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

TEST(SkidpadCore, StaleOdometryWithholdsThePath)
{
  SkidpadCore core(config());
  acquire(core);
  EXPECT_FALSE(core.tick(1.5).path.empty());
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

TEST(SkidpadCore, InvalidLimitsRefuseToStart)
{
  PlannerConfig limits = config();
  limits.refit_gain = 1.5;
  EXPECT_THROW(SkidpadCore{limits}, std::invalid_argument);
  limits = config();
  limits.max_cte_m = 0.0;
  EXPECT_THROW(SkidpadCore{limits}, std::invalid_argument);
  limits = config();
  limits.fit_min_cones_per_circle = 2;
  EXPECT_THROW(SkidpadCore{limits}, std::invalid_argument);
}

}  // namespace
}  // namespace lhr_skidpad_planner
