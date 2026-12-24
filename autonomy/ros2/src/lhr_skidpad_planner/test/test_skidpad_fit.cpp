#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <numbers>
#include <numeric>
#include <utility>
#include <vector>

#include "lhr_skidpad_planner/skidpad_fit.hpp"

namespace lhr_skidpad_planner
{
namespace
{

constexpr double kPi = std::numbers::pi;
constexpr double kNose = 1.8747;
constexpr double kStagingDistance = 15.0 + kNose;

Point to_map(Point point, const Pose & layout)
{
  return {
    layout.x + std::cos(layout.yaw) * point.x - std::sin(layout.yaw) * point.y,
    layout.y + std::sin(layout.yaw) * point.x + std::cos(layout.yaw) * point.y};
}

std::array<std::vector<Point>, 2> ring_points(const Pose & layout)
{
  std::array<std::vector<Point>, 2> by_color;
  const double half_separation = kCenterSeparation / 2.0;
  const double mouth_angle = std::acos((half_separation - 1.614) / kOuterConeRadius);
  for (std::size_t side = 0; side < by_color.size(); ++side) {
    const bool right = side == 1;
    const double center = right ? half_separation : -half_separation;
    for (int i = 0; i < 17; ++i) {
      const double angle = (right ? kPi : 0.0) + 2.0 * kPi * i / 17.0;
      by_color[side].push_back(to_map(
        {center + kInnerConeRadius * std::cos(angle), kInnerConeRadius * std::sin(angle)}, layout));
    }
    for (int i = 0; i < 13; ++i) {
      const double angle = mouth_angle - (right ? kPi : 0.0) + 2.0 * (kPi - mouth_angle) * i / 12.0;
      by_color[1 - side].push_back(to_map(
        {center + kOuterConeRadius * std::cos(angle), kOuterConeRadius * std::sin(angle)}, layout));
    }
  }
  return by_color;
}

std::vector<Point> world(const Pose & layout, bool orange)
{
  const auto rings = ring_points(layout);
  auto points = rings.front();
  points.insert(points.end(), rings.back().begin(), rings.back().end());
  if (orange) {
    for (double x : {-1.614, 1.614}) {
      for (double y = 9.6; y <= 25.6; y += 2.0) {
        points.push_back(to_map({x, y}, layout));
        if (y <= 21.6) {
          points.push_back(to_map({x, -y}, layout));
        }
      }
    }
    for (double direction : {-1.0, 1.0}) {
      const double x = direction * (kCenterSeparation / 2.0 - 6.0 * std::cos(kPi / 17.0));
      const double y = 6.0 * std::sin(kPi / 17.0);
      points.push_back(to_map({x, y}, layout));
      points.push_back(to_map({x, -y}, layout));
    }
  }
  return points;
}

TEST(SkidpadFit, RecoversLayoutsFromPartialNoisyCones)
{
  for (const Pose layout : {Pose{}, Pose{40.0, -25.0, 1.1}, Pose{-8.0, 3.0, -2.9}}) {
    const auto car = to_map({0.0, -kStagingDistance}, layout);
    auto points = world(layout, true);
    std::erase_if(points, [car](const Point & point) {
      return std::hypot(point.x - car.x, point.y - car.y) > 15.0;
    });
    for (std::size_t i = 0; i < points.size(); ++i) {
      const auto phase = static_cast<double>(i);
      points[i].x += 0.03 * std::cos(phase);
      points[i].y += 0.03 * std::sin(phase);
    }
    for (const Pose error : {Pose{}, Pose{0.4, -0.3, 0.05}}) {
      const double yaw = layout.yaw + kPi / 2.0 + error.yaw;
      const Pose prior{
        car.x + error.x + kStagingDistance * std::cos(yaw),
        car.y + error.y + kStagingDistance * std::sin(yaw),
        lhr_mission_manager::wrap(yaw - kPi / 2.0)};
      const auto fit = fit_layout(points, prior, {});
      ASSERT_TRUE(fit) << prior.x << ", " << prior.y << ", " << prior.yaw;
      EXPECT_NEAR(fit->pose.x, layout.x, 0.05);
      EXPECT_NEAR(fit->pose.y, layout.y, 0.05);
      EXPECT_NEAR(lhr_mission_manager::wrap(fit->pose.yaw - layout.yaw), 0.0, 0.01);
      EXPECT_GE(std::ranges::min(fit->support), 6);
      EXPECT_LT(fit->rms, 0.06);
    }
  }
}

TEST(SkidpadFit, RecoversFromALargeStagingError)
{
  auto points = world({}, true);
  // The planner uses the cones up to 20 m from the car.
  std::erase_if(points, [](const Point & point) {
    return std::hypot(point.x, point.y + kStagingDistance) > 20.0;
  });
  // The heading limit is 10 degrees. One coarse pass is not sufficient for these errors.
  for (const double side : {-1.0, 1.0}) {
    const auto fit = fit_layout(points, {side * 1.2, -0.3, -side * 8.0 * kPi / 180.0}, {});
    ASSERT_TRUE(fit) << side;
    EXPECT_NEAR(fit->pose.x, 0.0, 1e-6);
    EXPECT_NEAR(fit->pose.y, 0.0, 1e-6);
    EXPECT_NEAR(fit->pose.yaw, 0.0, 1e-6);
  }
}

TEST(SkidpadFit, RejectsOrangeConesClutterAndNonfinitePoints)
{
  const Pose layout{5.0, 5.0, 0.4};
  auto points = world(layout, true);
  points.insert(points.end(), {{30.0, 30.0}, {-30.0, 25.0}, {5.0, 5.0}});
  points.push_back({std::numeric_limits<double>::quiet_NaN(), 0.0});
  const auto fit = fit_layout(points, layout, {});
  ASSERT_TRUE(fit);
  EXPECT_EQ(fit->support, (std::array{30, 30}));
  EXPECT_EQ(fit->rings, (std::array{16, 14, 16, 14}));
  EXPECT_NEAR(fit->pose.x, layout.x, 1e-6);
  EXPECT_NEAR(fit->pose.y, layout.y, 1e-6);
  EXPECT_NEAR(fit->pose.yaw, layout.yaw, 1e-6);
}

TEST(SkidpadFit, DropsADisplacedCone)
{
  const Pose layout{2.0, -1.0, 0.3};
  auto points = world(layout, false);
  points[5].x += 0.9;
  const auto fit = fit_layout(points, layout, {});
  ASSERT_TRUE(fit);
  EXPECT_EQ(fit->support[0] + fit->support[1], 59);
  EXPECT_NEAR(fit->pose.x, layout.x, 1e-6);
  EXPECT_NEAR(fit->pose.y, layout.y, 1e-6);
  EXPECT_NEAR(fit->pose.yaw, layout.yaw, 1e-6);
}

TEST(SkidpadFit, RejectsDuplicateConesOneCircleAndWrongDimensions)
{
  auto points = world({}, false);
  const std::vector copies(40, points.front());
  EXPECT_FALSE(fit_layout(copies, {}, {}));
  EXPECT_FALSE(fit_layout(std::span(points).first(17), {}, {}));
  for (auto & point : points) {
    point.x *= 1.3;
    point.y *= 1.3;
  }
  EXPECT_FALSE(fit_layout(points, {}, {}));
}

TEST(SkidpadFit, EnforcesLimitsRelativeToThePrior)
{
  const auto points = world({}, false);
  const Pose offset{1.2, 0.8, 0.0};
  ASSERT_TRUE(fit_layout(points, offset, {}));
  FitConfig limits;
  limits.fit_max_offset_m = 0.5;
  EXPECT_FALSE(fit_layout(points, offset, limits, Pose{}));
  limits.fit_max_heading_deg = 2.0;
  EXPECT_FALSE(fit_layout(points, {0.0, 0.0, 5.0 * kPi / 180.0}, limits, Pose{}));
}

TEST(SkidpadFit, TheOffsetLimitIsACircleAroundThePrior)
{
  const auto points = world({}, false);
  FitConfig limits;
  limits.fit_max_offset_m = 0.5;
  for (int i = 0; i < 8; ++i) {
    const double angle = kPi * i / 4.0;
    const auto prior = [angle](double offset) {
      return Pose{offset * std::cos(angle), offset * std::sin(angle), 0.0};
    };
    EXPECT_TRUE(fit_layout(points, prior(0.49), limits)) << i;
    EXPECT_FALSE(fit_layout(points, prior(0.51), limits)) << i;
  }
}

TEST(SkidpadFit, RejectsNarrowArcs)
{
  std::vector<Point> points;
  for (double center : {-9.125, 9.125}) {
    for (double radius : {7.511, 10.739}) {
      for (int i = 0; i < 8; ++i) {
        const double angle = -0.15 + 0.30 * i / 7.0;
        points.push_back({center + radius * std::cos(angle), radius * std::sin(angle)});
      }
    }
  }
  EXPECT_FALSE(fit_layout(points, {}, {}));
}

// Eight cones on each ring of a layout at the origin. The two circles have different arcs around
// the same middle angle.
std::vector<Point> arcs(double left, double right, double middle)
{
  std::vector<Point> points;
  for (const auto & [center, arc] : {std::pair(-kMidRadius, left), std::pair(kMidRadius, right)}) {
    for (const double radius : {kInnerConeRadius, kOuterConeRadius}) {
      for (int i = 0; i < 8; ++i) {
        const double angle = middle + arc * (i / 7.0 - 0.5);
        points.push_back({center + radius * std::cos(angle), radius * std::sin(angle)});
      }
    }
  }
  return points;
}

TEST(SkidpadFit, NeedsAWideArcOnEachCircle)
{
  // The default limit is 60 degrees. The arcs are 69 and 52 degrees wide.
  constexpr double kWide = 1.2;
  constexpr double kNarrow = 0.9;
  for (const double middle : {0.0, -kPi / 2.0}) {
    EXPECT_TRUE(fit_layout(arcs(kWide, kWide, middle), {}, {})) << middle;
    EXPECT_FALSE(fit_layout(arcs(kNarrow, kWide, middle), {}, {})) << middle;
    EXPECT_FALSE(fit_layout(arcs(kWide, kNarrow, middle), {}, {})) << middle;
  }
}

TEST(SkidpadFit, NeedsEnoughConesOnEachCircle)
{
  const auto cones = arcs(1.2, 1.2, -kPi / 2.0);
  std::vector<Point> points(cones.begin() + 16, cones.end());
  // The left circle keeps four cones, at the ends of its arcs. Two detections of a cone are one
  // cone.
  for (const std::size_t i : {0U, 7U, 8U, 15U}) {
    points.push_back(cones[i]);
    points.push_back({cones[i].x + 0.05, cones[i].y});
  }
  FitConfig limits;
  limits.fit_min_cones_per_circle = 4;
  EXPECT_TRUE(fit_layout(points, {}, limits));
  limits.fit_min_cones_per_circle = 5;
  EXPECT_FALSE(fit_layout(points, {}, limits));
}

TEST(SkidpadFit, RejectsConesThatLeaveTheLayoutFreeToMove)
{
  // Each cone is straight ahead of or behind the center of its circle. The arcs are 180 degrees
  // wide, but no cone fixes the layout sideways.
  std::vector<Point> points;
  for (const double center : {-kMidRadius, kMidRadius}) {
    for (const double radius : {kInnerConeRadius, kOuterConeRadius}) {
      points.push_back({center, radius});
      points.push_back({center, -radius});
    }
  }
  FitConfig limits;
  limits.fit_min_cones_per_circle = 4;
  EXPECT_FALSE(fit_layout(points, {}, limits));
  points.push_back({kMidRadius + kOuterConeRadius, 0.0});
  EXPECT_TRUE(fit_layout(points, {}, limits));
}

TEST(SkidpadFit, NeedsConesOnEachRing)
{
  auto points = world({}, false);
  std::erase_if(points, [](const Point & point) {
    return std::abs(std::hypot(point.x - kMidRadius, point.y) - kInnerConeRadius) < 0.1;
  });
  EXPECT_FALSE(fit_layout(points, {}, {}));
}

TEST(SkidpadFit, RejectsALargeRmsErrorOfConesNearTheRings)
{
  std::vector<Point> points;
  for (const double center : {-kMidRadius, kMidRadius}) {
    for (const double radius : {kInnerConeRadius, kOuterConeRadius}) {
      for (int i = 0; i < 16; ++i) {
        const double angle = kPi * i / 8.0;
        const double distance = radius + (i % 2 == 0 ? 0.2 : -0.2);
        points.push_back({center + distance * std::cos(angle), distance * std::sin(angle)});
      }
    }
  }
  FitConfig limits;
  limits.fit_rms_limit = 0.25;
  EXPECT_TRUE(fit_layout(points, {}, limits));
  limits.fit_rms_limit = 0.15;
  EXPECT_FALSE(fit_layout(points, {}, limits));
}

TEST(SkidpadFit, AnalyticJacobianMatchesCentralDifferences)
{
  const Pose pose{3.0, -4.0, 0.6};
  const std::array<Point, 4> points{{{12.0, 5.0}, {-5.0, 3.0}, {15.0, -7.0}, {-10.0, -8.0}}};
  constexpr std::array<double Pose::*, 3> kVariables{&Pose::x, &Pose::y, &Pose::yaw};
  constexpr double kStep = 1e-6;
  for (std::size_t ring = 0; ring < points.size(); ++ring) {
    const auto radial = layout_residual(pose, points[ring], ring);
    for (std::size_t column = 0; column < kVariables.size(); ++column) {
      Pose plus = pose;
      Pose minus = pose;
      plus.*kVariables[column] += kStep;
      minus.*kVariables[column] -= kStep;
      const double delta = layout_residual(plus, points[ring], ring).residual -
                           layout_residual(minus, points[ring], ring).residual;
      EXPECT_NEAR(radial.jacobian[column], delta / (2.0 * kStep), 1e-7);
    }
  }
}

TEST(SkidpadFit, CameraColorChecksTheRingsAndIgnoresLaneCones)
{
  const Pose layout{0.0, 0.0, 0.2};
  auto points = world(layout, false);
  std::vector<int> colors(30, 0);
  colors.insert(colors.end(), 30, 1);
  EXPECT_EQ(color_check({0.0, 0.0, layout.yaw + kPi}, points, colors, 0.3), (std::array{0, 60}));
  points.push_back(to_map({1.614, -15.6}, layout));
  colors.push_back(0);
  EXPECT_EQ(color_check(layout, points, colors, 0.3), (std::array{60, 0}));
  for (auto & color : colors) {
    color = 1 - color;
  }
  EXPECT_EQ(color_check(layout, points, colors, 0.3), (std::array{0, 60}));
  EXPECT_EQ(color_check(layout, {}, {}, 0.3), (std::array{0, 0}));
}

}  // namespace
}  // namespace lhr_skidpad_planner
