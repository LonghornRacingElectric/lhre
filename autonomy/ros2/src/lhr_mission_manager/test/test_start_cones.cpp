// StartCones: the place of the car from the cones around it. Each limit in
// start_cones.hpp has a case here that fails without it.
#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <random>
#include <vector>

#include "lhr_mission_manager/start_cones.hpp"

namespace lhr_mission_manager
{
namespace
{

using Point = StartCones::Point;

// A start on a straight, in the frame of the start pose: two rows with a cone
// each 4 m, and the four large cones before and after the line.
std::vector<Point> start(double from = 2.0)
{
  std::vector<Point> cones{{5.0, 2.8}, {7.0, 2.8}, {5.0, -2.8}, {7.0, -2.8}};
  for (int i = 0; from + 4.0 * i < 30.0; ++i) {
    const double x = from + 4.0 * i;
    cones.push_back({x, 1.8});
    cones.push_back({x + 1.0, -1.7});
  }
  return cones;
}

// What the car sees from a place.
std::vector<Point> seen_from(const std::vector<Point> & cones, const Pose & place)
{
  std::vector<Point> seen;
  for (const auto & cone : cones) {
    const Pose local = to_layout({cone[0], cone[1], 0.0}, place);
    seen.push_back({local.x, local.y});
  }
  return seen;
}

std::optional<Pose> find(
  const std::vector<Point> & known, const std::vector<Point> & now, const Pose & place)
{
  StartCones start_cones;
  start_cones.learn(known);
  return start_cones.find(seen_from(now, place));
}

void expect_at(const std::optional<Pose> & found, const Pose & place, double within = 1e-6)
{
  if (!found) {
    FAIL() << "found nothing";
  }
  EXPECT_NEAR(found->x, place.x, within);
  EXPECT_NEAR(found->y, place.y, within);
  EXPECT_NEAR(found->yaw, place.yaw, within);
}

TEST(StartCones, FindsThePlaceAndTheHeading)
{
  for (const double x : {-7.0, 0.0, 6.0, 14.0}) {
    for (const double y : {-1.0, 0.0, 1.0}) {
      for (const double yaw : {-0.5, -0.1, 0.0, 0.1, 0.5}) {
        SCOPED_TRACE(testing::Message() << x << " " << y << " " << yaw);
        expect_at(find(start(), start(), {x, y, yaw}), {x, y, yaw});
      }
    }
  }
}

TEST(StartCones, FindsNothingOutsideThePlacesOfAStart)
{
  // Past the end of the search, beside the lane, and across it.
  EXPECT_FALSE(find(start(), start(), {StartCones::kAheadM + 0.5, 0.0, 0.0}));
  const auto longer = start(-26.0);
  EXPECT_TRUE(find(longer, longer, {-StartCones::kBehindM + 0.5, 0.0, 0.0}));
  EXPECT_FALSE(find(longer, longer, {-StartCones::kBehindM - 0.5, 0.0, 0.0}));
  EXPECT_FALSE(find(start(), start(), {5.0, StartCones::kBesideM + 0.5, 0.0}));
  EXPECT_FALSE(find(start(), start(), {5.0, 0.0, StartCones::kMaxHeading + 0.1}));
}

TEST(StartCones, NeedsAShape)
{
  // One cone fewer than the limit, at the start and now.
  std::vector<Point> cones = start();
  cones.resize(7);
  expect_at(find(cones, cones, {4.0, 0.0, 0.0}), {4.0, 0.0, 0.0});
  auto fewer = cones;
  fewer.pop_back();
  EXPECT_FALSE(find(fewer, cones, {4.0, 0.0, 0.0}));
  EXPECT_FALSE(find(cones, fewer, {4.0, 0.0, 0.0}));
  EXPECT_FALSE(find(fewer, fewer, {4.0, 0.0, 0.0}));
  EXPECT_FALSE(StartCones().known());
}

TEST(StartCones, OneMissingOrFalseConeAtTheLineIsNoProblem)
{
  const Pose place{1.0, 0.3, 0.2};
  for (std::size_t i = 0; i < 4; ++i) {
    auto missing = start();
    missing.erase(missing.begin() + static_cast<std::ptrdiff_t>(i));
    expect_at(find(start(), missing, place), place);
    expect_at(find(missing, start(), place), place);
  }
  auto extra = start();
  extra.push_back({6.0, 3.6});
  expect_at(find(start(), extra, place), place);
  expect_at(find(extra, start(), place), place);
}

TEST(StartCones, AnEvenRowIsNotAStartWithLargeCones)
{
  // The same straight without the four cones. It agrees with the rows of the
  // start at each fourth meter, but not with the line.
  auto rows = start(-26.0);
  rows.erase(rows.begin(), rows.begin() + 4);
  for (int i = -14; i < 28; ++i) {
    EXPECT_FALSE(find(start(), rows, {0.5 * i, 0.0, 0.0})) << 0.5 * i;
  }
}

TEST(StartCones, AConeInTheWrongPlaceIsNotTheSameCone)
{
  // All cones of one row stand 0.9 m farther ahead. A wide tolerance takes
  // that for the start.
  auto moved = start();
  for (auto & cone : moved) {
    if (cone[1] < 0.0) {
      cone[0] += 0.9;
    }
  }
  EXPECT_FALSE(find(start(), moved, {2.0, 0.0, 0.0}));
}

TEST(StartCones, UsesAllConesAgainstTheNoise)
{
  // Up to 0.15 m of noise on each cone. The best two cones alone give a mean
  // error that is a third larger.
  constexpr int kMaps = 400;
  std::mt19937 random(1);
  const auto noise = [&random]() {
    return 0.3 * static_cast<double>(random() % 1000) / 999.0 - 0.15;
  };
  double error = 0.0;
  for (int i = 0; i < kMaps; ++i) {
    auto noisy = start();
    for (auto & cone : noisy) {
      cone = {cone[0] + noise(), cone[1] + noise()};
    }
    const auto found = find(start(), noisy, {2.0, 0.0, 0.0});
    if (!found) {
      FAIL() << "found nothing";
    }
    error += std::hypot(found->x - 2.0, found->y) / kMaps;
  }
  EXPECT_LT(error, 0.054);  // measured 0.044 m, and 0.064 m from two cones
}

TEST(StartCones, OnlyTheConesAroundTheCarCount)
{
  // Old cones of the map far from the car can be anywhere.
  auto now = start();
  for (int i = 18; i < 30; ++i) {
    now.push_back({static_cast<double>(i), 0.5});
  }
  expect_at(find(start(), now, {1.0, 0.0, 0.0}), {1.0, 0.0, 0.0});
  EXPECT_FALSE(find(start(), now, {10.0, 0.0, 0.0}));
}

TEST(StartCones, IgnoresAConeThatIsNotFinite)
{
  auto cones = start();
  cones.push_back({std::numeric_limits<double>::quiet_NaN(), 1.0});
  cones.push_back({std::numeric_limits<double>::infinity(), 1.0});
  expect_at(find(cones, cones, {3.0, 0.0, 0.1}), {3.0, 0.0, 0.1});
}

TEST(StartCones, LearnsTheNewestMap)
{
  StartCones start_cones;
  start_cones.learn(start());
  start_cones.learn({{1.0, 1.0}});
  EXPECT_FALSE(start_cones.known());
  start_cones.learn(start());
  EXPECT_TRUE(start_cones.known());
}

}  // namespace
}  // namespace lhr_mission_manager
