// SkidpadLaps and to_layout: lhr_trackgen's test_skidpad.py lap cases,
// ported, plus the edges. test_cpp_skidpad.py checks the same counter
// against the Python one pose by pose.
#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <limits>
#include <numbers>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "lhr_mission_manager/skidpad_laps.hpp"

namespace lhr_mission_manager
{
namespace
{

constexpr double kPi = std::numbers::pi;
constexpr double kCenterSeparation = 18.25;
constexpr double kMidRadius = (kInnerRadius + kOuterRadius) / 2.0;

using Point = std::pair<double, double>;

// skidpad_geometry.route_points(start_y, end_y) at its default 0.2 m
// spacing: the entry lane, the right circle twice clockwise, the left
// circle twice counterclockwise, the exit lane.
std::vector<Point> route(double start_y, double end_y)
{
  constexpr double kSpacing = 0.2;
  std::vector<Point> points;
  const auto add = [&points](const std::vector<Point> & piece) {
    points.insert(points.end(), points.empty() ? piece.begin() : piece.begin() + 1, piece.end());
  };
  const auto straight = [](double y0, double y1) {
    const int n = std::max(1, static_cast<int>(std::ceil((y1 - y0) / kSpacing)));
    std::vector<Point> piece;
    for (int i = 0; i <= n; ++i) {
      piece.emplace_back(0.0, y0 + (y1 - y0) * i / n);
    }
    return piece;
  };
  const auto circle = [](bool right) {
    const double cx = right ? kCenterSeparation / 2.0 : -kCenterSeparation / 2.0;
    const int n = std::max(8, static_cast<int>(std::ceil(2 * kPi * kMidRadius / kSpacing)));
    const double start = right ? kPi : 0.0;
    const double step = right ? -2 * kPi / n : 2 * kPi / n;
    std::vector<Point> piece;
    for (int i = 0; i <= n; ++i) {
      piece.emplace_back(
        cx + kMidRadius * std::cos(start + step * i), kMidRadius * std::sin(start + step * i));
    }
    return piece;
  };
  add(straight(start_y, 0.0));
  for (const bool right : {true, true, false, false}) {
    add(circle(right));
  }
  add(straight(0.0, end_y));
  return points;
}

// One full circle of 300 points after the line, as test_skidpad.py's
// wrong-order case drives it.
std::vector<Point> circle_of(double sign)
{
  std::vector<Point> points;
  for (int i = 1; i <= 300; ++i) {
    const double a = 2 * kPi * i / 300;
    points.emplace_back(
      sign * (kCenterSeparation / 2 - kMidRadius * std::cos(a)), kMidRadius * std::sin(a));
  }
  return points;
}

// Feed each point with the heading from the one before it.
std::vector<std::string> drive(SkidpadLaps & laps, const std::vector<Point> & points)
{
  std::vector<std::string> events;
  for (std::size_t i = 1; i < points.size(); ++i) {
    const auto & [ax, ay] = points[i - 1];
    const auto & [bx, by] = points[i];
    if (const auto event = laps.update(bx, by, std::atan2(by - ay, bx - ax))) {
      events.emplace_back(*event);
    }
  }
  return events;
}

TEST(SkidpadLaps, CountsTheRulesSequenceAndCompletesOnTheLastCrossing)
{
  const auto points = route(-16.0, 12.0);
  SkidpadLaps laps;
  std::vector<std::string> seen;
  for (std::size_t i = 1; i < points.size(); ++i) {
    const auto & [ax, ay] = points[i - 1];
    const auto & [bx, by] = points[i];
    if (const auto event = laps.update(bx, by, std::atan2(by - ay, bx - ax))) {
      seen.emplace_back(*event);
      // Complete exactly on the crossing that ends the fourth lap.
      EXPECT_EQ(laps.complete(), seen.size() == 5) << seen.size();
    }
  }
  EXPECT_EQ(seen, (std::vector<std::string>{"start", "right", "right", "left", "left"}));
  EXPECT_TRUE(laps.complete());
  EXPECT_TRUE(laps.failed().empty());
}

TEST(SkidpadLaps, WrongOrderFailsAndNeverCompletes)
{
  std::vector<Point> path;
  for (const auto & point : route(-16.0, 12.0)) {
    if (point.first == 0.0 && point.second <= 0.0) {
      path.push_back(point);
    }
  }
  for (const double sign : {1.0, -1.0, 1.0, -1.0}) {
    const auto circle = circle_of(sign);
    path.insert(path.end(), circle.begin(), circle.end());
  }
  path.emplace_back(0.0, 1.0);
  SkidpadLaps laps;
  EXPECT_EQ(drive(laps, path), (std::vector<std::string>{"start", "right", "left"}));
  EXPECT_EQ(laps.failed(), "lap 2 went left, the sequence needs right");
  EXPECT_FALSE(laps.complete());
  // Laps after a failure are not counted.
  EXPECT_EQ(laps.laps().size(), 2U);
}

TEST(SkidpadLaps, JitterOnTheLineAndReversingDoNotCount)
{
  SkidpadLaps laps;
  const double up = kPi / 2;
  for (const double y : {-1.0, 0.1, -0.05, 0.05, -0.02, 0.2}) {
    laps.update(0.0, y, up);
  }
  EXPECT_TRUE(laps.started());
  EXPECT_TRUE(laps.laps().empty());
  // Backing up over the line and driving forward again is not a lap.
  for (const double y : {0.5, -0.5, 0.5}) {
    laps.update(0.0, y, up);
  }
  EXPECT_TRUE(laps.laps().empty());
}

TEST(SkidpadLaps, CrossingsOutsideTheLaneOrSidewaysDoNotCount)
{
  SkidpadLaps laps;
  laps.update(2.0, -0.5, kPi / 2);
  laps.update(2.0, 0.5, kPi / 2);
  EXPECT_FALSE(laps.started());
  laps.update(0.0, -0.5, 0.0);
  laps.update(0.2, 0.5, 0.0);
  EXPECT_FALSE(laps.started());
}

TEST(SkidpadLaps, TheGateEdgeCountsAndTheHeadingLimitHolds)
{
  // Crossing exactly on the lane edge counts; just past it doesn't.
  SkidpadLaps edge;
  edge.update(kLaneHalfWidth, -1.0, kPi / 2);
  EXPECT_EQ(edge.update(kLaneHalfWidth, 1.0, kPi / 2), std::optional<std::string_view>(kStart));
  SkidpadLaps wide;
  wide.update(kLaneHalfWidth + 0.01, -1.0, kPi / 2);
  EXPECT_FALSE(wide.update(kLaneHalfWidth + 0.01, 1.0, kPi / 2));
  // Either side of a 0.5 rad heading limit.
  SkidpadLaps tilted(kLaneHalfWidth, 0.5);
  tilted.update(0.0, -1.0, kPi / 2 - 0.49);
  EXPECT_EQ(tilted.update(0.0, 1.0, kPi / 2 - 0.49), std::optional<std::string_view>(kStart));
  SkidpadLaps past(kLaneHalfWidth, 0.5);
  past.update(0.0, -1.0, kPi / 2 + 0.51);
  EXPECT_FALSE(past.update(0.0, 1.0, kPi / 2 + 0.51));
}

TEST(SkidpadLaps, TheLaneLimitAppliesWhereTheCarCrossesTheLine)
{
  // A quarter of the way between the two poses: at x = 1.0 m, then at x = 1.8 m.
  SkidpadLaps inside;
  inside.update(0.0, -1.0, kPi / 2);
  EXPECT_TRUE(inside.update(4.0, 3.0, kPi / 2));
  SkidpadLaps outside;
  outside.update(2.4, -1.0, kPi / 2);
  EXPECT_FALSE(outside.update(0.0, 3.0, kPi / 2));
}

TEST(SkidpadLaps, TheHeadingLimitAppliesAfterTheLine)
{
  // The limit is 60 degrees to each side of the lane. The car turns over it at the line.
  const auto crossed = [](double degrees_before, double degrees_after) {
    SkidpadLaps laps;
    laps.update(0.0, -0.1, kPi / 2 + degrees_before * kPi / 180.0);
    return laps.update(0.0, 0.1, kPi / 2 + degrees_after * kPi / 180.0).has_value();
  };
  for (const double side : {1.0, -1.0}) {
    EXPECT_TRUE(crossed(side * 62.0, side * 58.0)) << side;
    EXPECT_FALSE(crossed(side * 58.0, side * 62.0)) << side;
  }
}

TEST(SkidpadLaps, ASwerveOnTheLineIsNotALap)
{
  SkidpadLaps laps;
  laps.update(0.0, -1.0, kPi / 2 - 0.9);
  EXPECT_TRUE(laps.update(0.0, 1.0, kPi / 2 - 0.9));
  laps.update(0.0, -1.0, kPi / 2 + 0.9);
  EXPECT_FALSE(laps.update(0.0, 1.0, kPi / 2 + 0.9));
}

TEST(SkidpadLaps, TheTurnBeforeTheLineIsNotPartOfALap)
{
  // A half turn to the left, over the line, then the right circle.
  std::vector<Point> path = {{-3.0, -1.0}, {-3.0, -3.0}, {-1.5, -4.0},
                             {0.0, -3.0},  {0.0, -1.0},  {0.0, 0.1}};
  const auto circle = circle_of(1.0);
  path.insert(path.end(), circle.begin(), circle.end());
  path.emplace_back(0.0, 1.0);
  SkidpadLaps laps;
  EXPECT_EQ(drive(laps, path), (std::vector<std::string>{"start", "right"}));
}

TEST(SkidpadLaps, LandingOnTheLineCountsAndLeavingItDoesNot)
{
  // y goes from below zero to exactly zero: a crossing. From zero up: not.
  SkidpadLaps laps;
  laps.update(0.0, -0.5, kPi / 2);
  EXPECT_TRUE(laps.update(0.0, 0.0, kPi / 2));
  SkidpadLaps on_line;
  on_line.update(0.0, 0.0, kPi / 2);
  EXPECT_FALSE(on_line.update(0.0, 0.5, kPi / 2));
}

TEST(SkidpadLaps, NanPosesCountForNothing)
{
  SkidpadLaps laps;
  laps.update(0.0, -1.0, kPi / 2);
  EXPECT_FALSE(laps.update(std::nan(""), 1.0, kPi / 2));
  EXPECT_FALSE(laps.update(0.0, std::nan(""), kPi / 2));
  EXPECT_FALSE(laps.started());
}

TEST(SkidpadLaps, NonFinitePosesAfterTheStartChangeNoLap)
{
  // One NaN yaw made the turn NaN, so the next crossing was a left lap (#406).
  constexpr double kInf = std::numeric_limits<double>::infinity();
  const auto points = route(-16.0, 12.0);
  for (const double bad : {std::nan(""), kInf, -kInf}) {
    for (int field = 0; field < 3; ++field) {
      SkidpadLaps laps;
      std::vector<std::string> seen;
      for (std::size_t i = 1; i < points.size(); ++i) {
        const auto & [ax, ay] = points[i - 1];
        const auto & [bx, by] = points[i];
        const double yaw = std::atan2(by - ay, bx - ax);
        if (const auto event = laps.update(bx, by, yaw)) {
          seen.emplace_back(*event);
        }
        EXPECT_FALSE(
          laps.update(field == 0 ? bad : bx, field == 1 ? bad : by, field == 2 ? bad : yaw));
      }
      EXPECT_EQ(seen, (std::vector<std::string>{"start", "right", "right", "left", "left"}));
      EXPECT_TRUE(laps.complete());
    }
  }
}

TEST(SkidpadLaps, ANanPoseOnTheLineDoesNotHideTheCrossing)
{
  SkidpadLaps laps;
  laps.update(0.0, -0.1, kPi / 2);
  EXPECT_FALSE(laps.update(std::nan(""), std::nan(""), std::nan("")));
  EXPECT_EQ(laps.update(0.0, 0.1, kPi / 2), kStart);
}

TEST(SkidpadLaps, DefaultsAreTheLaneAndASixtyDegreeHeading)
{
  const SkidpadLaps laps;
  EXPECT_EQ(laps.gate_half_width(), 1.5);
  EXPECT_EQ(laps.max_heading_error(), kPi / 3.0);
  EXPECT_FALSE(laps.complete());
  EXPECT_TRUE(laps.failed().empty());
}

TEST(Wrap, WrapsIntoPlusMinusPi)
{
  EXPECT_EQ(wrap(0.0), 0.0);
  EXPECT_NEAR(wrap(3 * kPi / 2), -kPi / 2, 1e-15);
  EXPECT_NEAR(wrap(-3 * kPi / 2), kPi / 2, 1e-15);
  EXPECT_NEAR(wrap(7.0), 7.0 - 2 * kPi, 1e-15);
}

TEST(ToLayout, IsTheInverseOfTheLayoutPose)
{
  for (const Pose & layout : {Pose{0.0, 0.0, 0.0}, Pose{20.0, -10.0, 1.3}, Pose{-5.0, 7.0, -2.9}}) {
    // from_layout(3, -4): the layout pose applied to a layout-frame point.
    const double c = std::cos(layout.yaw);
    const double s = std::sin(layout.yaw);
    const Pose map{layout.x + c * 3.0 - s * -4.0, layout.y + s * 3.0 + c * -4.0, 0.3};
    const Pose local = to_layout(map, layout);
    EXPECT_NEAR(local.x, 3.0, 1e-12);
    EXPECT_NEAR(local.y, -4.0, 1e-12);
    EXPECT_NEAR(local.yaw, wrap(0.3 - layout.yaw), 1e-15);
  }
}

}  // namespace
}  // namespace lhr_mission_manager
