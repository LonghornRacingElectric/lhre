#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <numbers>
#include <stdexcept>
#include <string_view>
#include <vector>

#include "lhr_skidpad_planner/skidpad_route.hpp"

namespace lhr_skidpad_planner
{
namespace
{

constexpr double kPi = std::numbers::pi;
constexpr double kNorth = kPi / 2.0;

void drive_entry(SkidpadRoute & route, double lateral = 0.0, double heading = kNorth)
{
  for (int i = -64; i <= 0; ++i) {
    route.update({lateral, 0.25 * i, heading});
  }
}

void drive_lap(SkidpadRoute & route, bool right, double lateral = 0.0)
{
  const double direction = right ? 1.0 : -1.0;
  constexpr int kSamples = 250;
  for (int i = 1; i <= kSamples; ++i) {
    const double angle = 2.0 * kPi * i / kSamples;
    const double radius = kMidRadius + direction * lateral;
    const double x = direction * (kMidRadius - radius * std::cos(angle));
    const double y = i == kSamples ? 0.0 : radius * std::sin(angle);
    route.update({x, y, kNorth - direction * angle});
    ASSERT_TRUE(route.fault().empty()) << route.fault();
    EXPECT_NEAR(route.cte(), std::abs(lateral), 0.02);
    // The path stays at the car on the second lap of a circle too.
    const Point start = route.window(10.0).front();
    EXPECT_LT(std::hypot(start.x - x, start.y - y), 1.0) << i;
  }
}

TEST(SkidpadRoute, FollowsFourTimedLapsAndFinishesOnTheExit)
{
  SkidpadRoute route(-17.0, 15.0, 1.0);
  EXPECT_EQ(route.label(), "ENTRY");
  drive_entry(route, -0.3);
  ASSERT_TRUE(route.fault().empty()) << route.fault();
  EXPECT_EQ(route.label(), "RIGHT_1");
  drive_lap(route, true, 0.3);
  EXPECT_EQ(route.label(), "RIGHT_2");
  drive_lap(route, true, 0.3);
  EXPECT_EQ(route.label(), "LEFT_1");
  drive_lap(route, false, 0.3);
  EXPECT_EQ(route.label(), "LEFT_2");
  drive_lap(route, false, 0.3);
  EXPECT_EQ(route.label(), "EXIT");
  EXPECT_TRUE(route.laps().complete());
  EXPECT_FALSE(route.done());
  // The car can stop in the last 0.3 m of the path, but not before.
  for (int i = 1; i <= 59; ++i) {
    route.update({-0.3, 0.25 * i, kNorth});
    EXPECT_EQ(route.done(), i == 59) << 0.25 * i << " m after the timing line";
  }
  EXPECT_TRUE(route.fault().empty()) << route.fault();
}

TEST(SkidpadRoute, WindowDoesNotJumpBackToTheStartOfARepeatedCircle)
{
  SkidpadRoute route(-17.0, 15.0, 1.0);
  drive_entry(route);
  drive_lap(route, true);
  EXPECT_EQ(route.label(), "RIGHT_2");
  const auto window = route.window(10.0);
  ASSERT_GT(window.size(), 1U);
  double length = 0.0;
  for (std::size_t i = 1; i < window.size(); ++i) {
    const double step = std::hypot(window[i].x - window[i - 1].x, window[i].y - window[i - 1].y);
    EXPECT_LT(step, 0.25);
    length += step;
  }
  EXPECT_NEAR(length, 10.5, 0.3);
}

TEST(SkidpadRoute, CrossingTheTimingLineAdvancesTheSegment)
{
  SkidpadRoute route(-17.0, 15.0, 1.0);
  for (int i = -64; i < 0; ++i) {
    route.update({0.0, 0.25 * i, kNorth});
  }
  EXPECT_EQ(route.label(), "ENTRY");
  route.update({0.0, 0.0, kNorth});
  EXPECT_EQ(route.label(), "RIGHT_1");
  drive_lap(route, true);
  EXPECT_EQ(route.label(), "RIGHT_2");
  EXPECT_EQ(route.laps().laps(), (std::vector<std::string_view>{"right"}));
}

TEST(SkidpadRoute, LeavingTheRouteLatchesAFault)
{
  SkidpadRoute route(-17.0, 15.0, 1.0);
  route.update({0.0, -16.0, kNorth});
  route.update({1.0, -15.5, kNorth});
  EXPECT_TRUE(route.fault().empty()) << "at the limit: " << route.fault();
  route.update({1.2, -15.0, kNorth});
  EXPECT_EQ(route.fault(), "1.20 m off the route on ENTRY");
  route.update({0.0, -15.0, kNorth});
  EXPECT_EQ(route.fault(), "1.20 m off the route on ENTRY");
}

TEST(SkidpadRoute, FacingOrMovingBackwardFaults)
{
  SkidpadRoute spun(-17.0, 15.0, 1.0);
  spun.update({0.0, -16.0, kNorth});
  ASSERT_TRUE(spun.fault().empty()) << spun.fault();
  spun.update({0.0, -16.0, -kNorth});
  EXPECT_FALSE(spun.fault().empty());

  SkidpadRoute reversed(-17.0, 15.0, 1.0);
  for (int i = 0; i <= 24; ++i) {
    reversed.update({0.0, -16.0 + 0.25 * i, kNorth});
  }
  ASSERT_TRUE(reversed.fault().empty()) << reversed.fault();
  for (int i = 1; i <= 12; ++i) {
    reversed.update({0.0, -10.0 - 0.25 * i, kNorth});
  }
  EXPECT_FALSE(reversed.fault().empty());
}

TEST(SkidpadRoute, ASmallStepBackOfThePoseIsNotAnErrorAcrossTheRoute)
{
  // The localization can put the car a short distance behind its last pose, on the same line.
  for (const double back : {0.9, 1.5}) {
    SCOPED_TRACE(back);
    SkidpadRoute route(-17.0, 15.0, 1.0);
    for (int i = 0; i <= 24; ++i) {
      route.update({0.0, -16.0 + 0.25 * i, kNorth});
    }
    route.update({0.0, -10.0 - back, kNorth});
    ASSERT_TRUE(route.fault().empty()) << route.fault();
    if (back < 1.0) {
      EXPECT_NEAR(route.cte(), 0.0, 1e-9);
    }
    // The car drives on, and the path is at the car again.
    for (int i = 1; i <= 12; ++i) {
      route.update({0.0, -10.0 - back + 0.25 * i, kNorth});
    }
    ASSERT_TRUE(route.fault().empty()) << route.fault();
    EXPECT_NEAR(route.window(10.0).front().y, -7.0 - back, 1.0);
  }
}

TEST(SkidpadRoute, HeadingOutsideTheTimingGateDoesNotAdvanceTheRoute)
{
  SkidpadRoute route(-17.0, 15.0, 1.0);
  const double heading = kNorth + 1.2;
  drive_entry(route, 0.0, heading);
  const double angle = 0.16;
  route.update({kMidRadius * (1.0 - std::cos(angle)), kMidRadius * std::sin(angle), heading});
  EXPECT_EQ(route.fault(), "passed the timing line on ENTRY without a lap");
  EXPECT_FALSE(route.laps().started());
}

TEST(SkidpadRoute, TurningLeftFirstFaults)
{
  SkidpadRoute route(-17.0, 15.0, 1.0);
  drive_entry(route);
  constexpr int kSamples = 24;
  for (int i = 1; i <= kSamples; ++i) {
    const double angle = 0.02 * i;
    route.update(
      {kMidRadius * (std::cos(angle) - 1.0), kMidRadius * std::sin(angle), kNorth + angle});
  }
  EXPECT_FALSE(route.fault().empty());
}

TEST(SkidpadRoute, RejectsInvalidStartsEndsAndSpacing)
{
  EXPECT_THROW(SkidpadRoute(0.0, 15.0, 1.0), std::invalid_argument);
  EXPECT_THROW(SkidpadRoute(-17.0, 0.0, 1.0), std::invalid_argument);
  EXPECT_THROW(SkidpadRoute(-17.0, 15.0, 1.0, 0.0), std::invalid_argument);
  EXPECT_THROW(SkidpadRoute(-17.0, 15.0, 1.0, 1.1), std::invalid_argument);
  EXPECT_THROW(SkidpadRoute(-17.0, 15.0, 1.0, 1e-12), std::length_error);
  EXPECT_THROW(
    SkidpadRoute(-17.0, 15.0, 1.0, std::numeric_limits<double>::quiet_NaN()),
    std::invalid_argument);
}

}  // namespace
}  // namespace lhr_skidpad_planner
