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

TEST(SkidpadFit, MovesFromAStartAtTheMapOrigin)
{
  // A car that is staged straight gives a start that is only a rounding error from the origin.
  const Pose layout{0.05, -0.04, 0.003};
  const auto points = world(layout, true);
  for (const double x : {0.0, 1e-15, 1e-12, 1e-6}) {
    const auto fit = fit_layout(points, {x, 0.0, 0.0}, {});
    ASSERT_TRUE(fit) << x;
    EXPECT_NEAR(fit->pose.x, layout.x, 1e-6) << x;
    EXPECT_NEAR(fit->pose.y, layout.y, 1e-6) << x;
    EXPECT_NEAR(fit->pose.yaw, layout.yaw, 1e-6) << x;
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
  EXPECT_FALSE(fit_layout(points, offset, limits));
  limits.fit_max_heading_deg = 2.0;
  EXPECT_FALSE(fit_layout(points, {0.0, 0.0, 5.0 * kPi / 180.0}, limits));
}

// The cones up to 20 m from the car, as the planner uses them.
std::vector<Point> seen_from(const Pose & car, const Pose & layout)
{
  auto points = world(layout, true);
  std::erase_if(points, [&car](const Point & point) {
    return std::hypot(point.x - car.x, point.y - car.y) > 20.0;
  });
  return points;
}

// The staged car of a layout, moved to the right and to the front, and turned to the left.
Pose staged_car(const Pose & layout, double right, double front, double left_deg)
{
  const auto [x, y] = to_map({right, front - kStagingDistance}, layout);
  return {x, y, layout.yaw + kPi / 2.0 + left_deg * kPi / 180.0};
}

TEST(FindLayout, FindsTheLayoutAtEachStagingAngle)
{
  const Pose layout{40.0, -25.0, 1.1};
  // 20 degrees is twice the limit of the staging, so that the crew can read the angle.
  for (int angle = -20; angle <= 20; ++angle) {
    for (const auto & [right, front] :
         {std::pair(0.0, 0.0), {0.7, 0.7}, {-0.7, 0.7}, {0.7, -0.7}}) {
      const Pose car = staged_car(layout, right, front, angle);
      const auto fit = find_layout(seen_from(car, layout), car, kStagingDistance, {});
      ASSERT_TRUE(fit) << angle << " degrees, " << right << ", " << front;
      EXPECT_NEAR(fit->pose.x, layout.x, 1e-6);
      EXPECT_NEAR(fit->pose.y, layout.y, 1e-6);
      EXPECT_NEAR(lhr_mission_manager::wrap(fit->pose.yaw - layout.yaw), 0.0, 1e-6);
    }
  }
}

TEST(FindLayout, NeedsAClearPath)
{
  const Pose car = staged_car({}, 0.0, 0.0, 0.0);
  const auto rings = world({}, false);
  // 60 cones are on the rings, so 15 cones on the path are permitted. The lane starts at the
  // car, and it is 3 m wide less the inlier distance of 0.3 m on each side.
  const auto find = [&](int count, double x, double first_y) {
    auto points = rings;
    for (int i = 0; i < count; ++i) {
      points.push_back({x, first_y - 0.6 * i});
    }
    return find_layout(points, car, kStagingDistance, {}).has_value();
  };
  EXPECT_TRUE(find(15, 0.0, -6.0));
  EXPECT_FALSE(find(16, 0.0, -6.0));
  EXPECT_FALSE(find(16, 1.15, -6.0));
  EXPECT_TRUE(find(16, 1.25, -6.0));
  EXPECT_TRUE(find(16, 0.0, -kStagingDistance - 0.1)) << "behind the car";

  const auto find_on_circles = [&](int count, double from_middle) {
    auto points = rings;
    for (int i = 0; i < count; ++i) {
      // The two circles meet at the origin, so no cone of either stands there.
      const double angle = kPi * i / 8.0 + 0.2;
      const double radius = kMidRadius + from_middle;
      const double center = i < 8 ? -kMidRadius : kMidRadius;
      points.push_back({center + radius * std::cos(angle), radius * std::sin(angle)});
    }
    return find_layout(points, car, kStagingDistance, {}).has_value();
  };
  EXPECT_TRUE(find_on_circles(15, 0.0));
  EXPECT_FALSE(find_on_circles(16, 0.0));
  EXPECT_FALSE(find_on_circles(16, -1.15));
  EXPECT_TRUE(find_on_circles(16, -1.25));
}

// Two starts of the random study in the README, in the frame of the car. Half of the cones are
// missing, and 12 detections are false. In each, a layout 2 to 4 m from the correct one passes the
// checks of the cones.
TEST(FindLayout, RefusesAWrongLayoutThatItsConesProve)
{
  constexpr double kAhead = 17.5544;
  // The path of the wrong layout goes across the cones.
  const std::vector<Point> blocked{
    {9.82, 9.24},    {14.91, 3.24},  {9.22, 17.48},  {7.06, 14.06},  {6.42, 9.74},   {7.73, 5.84},
    {18.64, 4.67},   {18.01, -0.43}, {15.09, -1.04}, {13.01, -2.62}, {10.06, -0.72}, {8.64, -12.44},
    {11.28, -15.84}, {16.87, -2.01}, {19.01, -1.91}, {8.05, 2.37},   {0.01, 1.82},   {-1.89, 1.66},
    {8.21, -0.79},   {6.28, -0.99},  {2.22, -1.37},  {-1.62, -1.52}, {-3.76, -1.61}, {9.22, -17.65},
    {9.58, -0.70},   {0.81, -14.70}, {-6.34, 10.63}, {5.27, -17.36}, {18.08, -2.58}, {4.96, -9.40},
    {14.69, 1.32},   {3.87, 19.20},  {-4.18, 14.20}, {7.19, -1.14},  {-9.22, -4.90},
  };
  EXPECT_FALSE(find_layout(blocked, {}, kAhead, {}));
  // Another layout holds more cones, and does not pass the checks.
  const std::vector<Point> second_best{
    {11.03, 14.86},  {11.04, 7.06},   {15.26, 3.85},  {6.98, 14.22},  {7.86, 6.01},
    {15.54, -0.56},  {12.00, -4.38},  {8.70, -4.21},  {8.33, -8.31},  {9.51, -12.22},
    {12.18, -15.28}, {8.41, 2.68},    {6.34, 2.42},   {2.50, 2.06},   {-1.53, 1.73},
    {4.73, -0.93},   {-1.24, -1.48},  {-6.89, -0.61}, {15.94, -0.20}, {-2.23, 2.16},
    {-11.81, 10.37}, {9.67, -2.23},   {-7.95, 13.75}, {6.02, -0.63},  {7.27, 2.06},
    {13.36, 12.73},  {-16.34, -7.56}, {16.63, -0.67}, {8.36, -3.23},
  };
  EXPECT_FALSE(find_layout(second_best, {}, kAhead, {}));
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
