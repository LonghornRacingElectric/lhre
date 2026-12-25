// The cases of test_chaining.py, test_boundary.py and test_centerline.py in
// C++, so that they also run under the sanitizers. The other cases are only
// in this file.
#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <map>
#include <numbers>
#include <optional>
#include <set>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_track_builder/track_builder.hpp"

namespace lhr_track_builder
{
namespace
{

using Points = std::vector<Point>;
using PairList = std::vector<std::optional<ConePair>>;
using ConeMap = std::map<std::int32_t, Point>;

constexpr double kPi = std::numbers::pi;

double radians(double degrees) { return degrees * (kPi / 180.0); }

struct Options
{
  TrackBuilderConfig config;
  bool have_odom = true;
  double x = 0.0;
  double y = 0.0;
  double yaw = 0.0;
};

TrackBuilderCore make_builder(const Options & setup = Options{})
{
  TrackBuilderCore builder(setup.config);
  if (setup.have_odom) {
    builder.odom(setup.x, setup.y, setup.yaw);
  }
  return builder;
}

Options no_odom()
{
  Options options;
  options.have_odom = false;
  return options;
}

Options at(double x, double y, double yaw)
{
  Options options;
  options.x = x;
  options.y = y;
  options.yaw = yaw;
  return options;
}

void set_cones(
  TrackBuilderCore & builder, const ConeMap & left, const ConeMap & right = {},
  const ConeMap & unknown = {})
{
  std::vector<ConeObservation> observations;
  for (const auto & [side, cones] :
       {std::pair{ConeSide::kLeft, &left}, std::pair{ConeSide::kRight, &right},
        std::pair{ConeSide::kUnknown, &unknown}}) {
    for (const auto & [id, position] : *cones) {
      observations.push_back({side, id, position.x, position.y});
    }
  }
  builder.cones(observations);
}

ConeMap unknown_in_order(const Points & points)
{
  ConeMap cones;
  for (std::size_t i = 0; i < points.size(); ++i) {
    cones[static_cast<std::int32_t>(i)] = points[i];
  }
  return cones;
}

ConePair pair(Point axis, double width, std::optional<Point> forward = std::nullopt)
{
  return {.axis = axis, .width = width, .forward = forward, .colored = false};
}

TEST(Chaining, ForwardPrefixStopsAtGap)
{
  auto builder = make_builder();
  const Points points{{2.0, 0.0}, {-1.0, 0.0}, {0.0, 0.0}, {4.0, 0.0}, {9.0, 0.0}};
  EXPECT_EQ(
    builder.chain_path_from_vehicle(points, std::nullopt),
    (Points{{0.0, 0.0}, {2.0, 0.0}, {4.0, 0.0}}));
}

TEST(Chaining, SectorRotatesAroundBend)
{
  Options setup;
  setup.config.max_step_m = 1.5;
  auto builder = make_builder(setup);
  const Points points{{0.0, 0.0}, {1.0, 0.0}, {2.0, 1.0}, {2.0, 2.0}, {1.0, 3.0}};
  EXPECT_EQ(builder.constrained_greedy(points, 0, std::nullopt), points);
}

TEST(Chaining, HeadingWeightChangesChoice)
{
  const Points points{{0.0, 0.0}, {0.5, 0.8}, {1.5, 0.0}};
  for (const auto & [weight, expected] :
       {std::pair{0.0, std::size_t{1}}, std::pair{1.0, std::size_t{2}}}) {
    Options setup;
    setup.config.heading_weight = weight;
    auto builder = make_builder(setup);
    EXPECT_EQ(builder.constrained_greedy(points, 0, std::nullopt)[1], points[expected]);
  }
}

TEST(Chaining, SectorRejectsSharpTurn)
{
  Options setup;
  setup.config.heading_weight = 0.0;
  auto builder = make_builder(setup);
  const Points points{{0.0, 0.0}, {0.0, 1.0}, {2.0, 0.0}};
  EXPECT_EQ(builder.constrained_greedy(points, 0, std::nullopt), (Points{points[0], points[2]}));
}

TEST(Chaining, HeadingWrapAndStartArePreserved)
{
  Options setup;
  setup.yaw = radians(179.0);
  auto builder = make_builder(setup);
  const Points points{{0.0, 0.0}, {-1.0, -0.02}, {-2.0, -0.04}};
  EXPECT_EQ(builder.chain_path_from_vehicle(points, std::nullopt), points);
}

TEST(Chaining, ClosePointsCannotRejoin)
{
  Options setup;
  setup.config.max_turn_deg = 180.0;
  setup.config.heading_weight = 0.0;
  auto builder = make_builder(setup);
  const Points points{{0.0, 0.0}, {0.0, 0.0}, {0.1, 0.0}, {1.0, 0.0}};
  EXPECT_EQ(builder.constrained_greedy(points, 0, std::nullopt), (Points{points[0], points[3]}));
}

TEST(Chaining, StepOfExactlyTheMaximumIsNormal)
{
  // Without pairs there is no fallback, so the path ends at the first step that is too long.
  auto builder = make_builder();
  EXPECT_EQ(
    builder.constrained_greedy(Points{{0.0, 0.0}, {4.0, 0.0}, {8.001, 0.0}}, 0, std::nullopt),
    (Points{{0.0, 0.0}, {4.0, 0.0}}));
}

TEST(Chaining, DistanceCostIsAShareOfTheMaximumStep)
{
  // 1 m away at 50 degrees costs 1 / 4 + (50 / 70)^2 = 0.76. 2 m straight ahead costs 2 / 4.
  auto builder = make_builder();
  const double turn = radians(50.0);
  const Points points{{0.0, 0.0}, {std::cos(turn), std::sin(turn)}, {2.0, 0.0}};
  EXPECT_EQ(builder.constrained_greedy(points, 0, std::nullopt)[1], points[2]);
}

TEST(Chaining, GreedyTurnsThePathToTheHeadingOfTheCar)
{
  Options setup;
  setup.config.chaining_alg = "greedy";
  auto builder = make_builder(setup);
  const Points behind{{0.0, 0.0}, {-1.0, 0.0}, {-2.0, 0.0}};
  EXPECT_EQ(
    builder.chain_path_from_vehicle(behind, std::nullopt),
    (Points{behind[2], behind[1], behind[0]}));
  // A heading of 179 degrees and a path at -179 degrees are 2 degrees apart.
  builder.odom(0.0, 0.0, radians(179.0));
  const Points ahead{{0.0, 0.0}, {-1.0, -0.02}, {-2.0, -0.04}};
  EXPECT_EQ(builder.chain_path_from_vehicle(ahead, std::nullopt), ahead);
}

TEST(Chaining, NoOdometryUsesSeparatedNeighbor)
{
  auto builder = make_builder(no_odom());
  const Points points{{0.0, 0.0}, {0.0, 0.0}, {0.1, 0.0}, {0.0, 1.0}, {0.0, 2.0}};
  EXPECT_EQ(
    builder.chain_path_without_vehicle(points, std::nullopt),
    (Points{points[0], points[3], points[4]}));
}

TEST(Chaining, EqualScoresUseInputIndex)
{
  auto builder = make_builder();
  const Points points{{0.0, 0.0}, {1.0, 1.0}, {1.0, -1.0}};
  EXPECT_EQ(builder.constrained_greedy(points, 0, std::nullopt)[1], points[1]);
}

TEST(Chaining, EmptyAndSinglePoint)
{
  auto builder = make_builder(no_odom());
  EXPECT_TRUE(builder.constrained_greedy({}, 0, std::nullopt).empty());
  EXPECT_TRUE(builder.fixed_width_beam_search({}, 0, std::nullopt).empty());
  const Points single{{0.0, 0.0}};
  EXPECT_EQ(builder.constrained_greedy(single, 0, std::nullopt), single);
  EXPECT_EQ(builder.fixed_width_beam_search(single, 0, std::nullopt), single);
  EXPECT_THROW(builder.constrained_greedy(single, 1, std::nullopt), std::out_of_range);
}

TEST(Chaining, ZeroMinimumStillSuppressesDuplicates)
{
  Options setup;
  setup.config.min_step_m = 0.0;
  auto builder = make_builder(setup);
  const Points points{{0.0, 0.0}, {0.0, 0.0}, {1.0, 0.0}};
  EXPECT_EQ(builder.constrained_greedy(points, 0, std::nullopt), (Points{points[0], points[2]}));
}

TEST(Pairing, EveryStrategyFiltersTwoMidpoints)
{
  for (const char * strategy : {"nearest", "boundary", "classified"}) {
    for (const char * algorithm : {"constrained_greedy", "fixed_width_beam_search"}) {
      Options setup;
      setup.x = 2.0;
      setup.config.chaining_alg = algorithm;
      setup.config.track_width_tolerance = 0.1;
      setup.config.pairing_strategy = strategy;
      auto builder = make_builder(setup);
      set_cones(
        builder, {{0, {0.0, 1.75}}, {1, {2.0, 1.75}}}, {{0, {0.0, -1.75}}, {1, {2.0, -1.75}}});
      EXPECT_EQ(builder.tick(), (Points{{2.0, 0.0}})) << strategy << " " << algorithm;
    }
  }
}

TEST(Pairing, NearestGivesARightConeOnlyToTheLowestLeftId)
{
  Options setup;
  setup.config.pairing_strategy = "nearest";
  auto builder = make_builder(setup);
  // ID 5 comes first in the map and is nearer, but ID 2 takes the one right cone.
  const std::vector<ConeObservation> observations{
    {ConeSide::kLeft, 5, 0.0, 1.75},
    {ConeSide::kLeft, 2, 1.0, 1.75},
    {ConeSide::kRight, 0, 0.25, -1.75}};
  builder.cones(observations);
  EXPECT_EQ(builder.tick(), (Points{{0.625, 0.0}}));
}

TEST(Pairing, CapsPathAfterVehicleStart)
{
  struct Case
  {
    const char * strategy;
    int cone_count;
    int vehicle_x;
    int step;
  };
  for (const auto & [strategy, cone_count, vehicle_x, step] :
       {Case{"boundary", 111, 200, 1}, Case{"nearest", 221, 400, 2},
        Case{"classified", 221, 400, 2}}) {
    for (const char * algorithm : {"constrained_greedy", "fixed_width_beam_search"}) {
      for (const std::int64_t max_points : {200, 5}) {
        Options setup;
        setup.x = vehicle_x;
        setup.config.chaining_alg = algorithm;
        setup.config.max_points = max_points;
        setup.config.beam_depth = 40;
        setup.config.pairing_strategy = strategy;
        auto builder = make_builder(setup);
        ConeMap left;
        ConeMap right;
        for (int i = 0; i < cone_count; ++i) {
          left[i] = {2.0 * i, 1.75};
          right[i] = {2.0 * i, -1.75};
        }
        set_cones(builder, left, right);
        Points expected;
        for (int x = vehicle_x;
             x < 2 * cone_count - 1 && std::cmp_less(expected.size(), max_points); x += step) {
          expected.push_back({static_cast<double>(x), 0.0});
        }
        EXPECT_EQ(builder.tick(), expected) << strategy << " " << algorithm << " " << max_points;
      }
    }
  }
}

TEST(Pairing, NegativeMaxPointsDropsFromTheEnd)
{
  for (const auto & [max_points, expected] : {std::pair{-1, 2}, std::pair{-5, 0}}) {
    Options setup;
    setup.config.max_points = max_points;
    setup.config.pairing_strategy = "classified";
    setup.config.chaining_alg = "greedy";
    auto builder = make_builder(setup);
    set_cones(
      builder, {{0, {0.0, 1.75}}, {1, {2.0, 1.75}}, {2, {4.0, 1.75}}},
      {{0, {0.0, -1.75}}, {1, {2.0, -1.75}}, {2, {4.0, -1.75}}});
    EXPECT_EQ(builder.tick().size(), static_cast<std::size_t>(expected));
  }
}

TEST(Beam, KeepsAlternativeToGreedyDeadEnd)
{
  Options setup;
  setup.config.beam_width = 2;
  setup.config.beam_depth = 3;
  setup.config.max_step_m = 1.5;
  auto builder = make_builder(setup);
  const Points points{{0.0, 0.0}, {1.0, 0.0}, {1.0, 1.0}, {1.0, 2.0}, {1.0, 3.0}};
  EXPECT_EQ(builder.constrained_greedy(points, 0, std::nullopt), (Points{points[0], points[1]}));
  EXPECT_EQ(
    builder.fixed_width_beam_search(points, 0, std::nullopt),
    (Points{points[0], points[2], points[3], points[4]}));
}

TEST(Beam, PrunesGloballyAndCanKeepTwoSiblings)
{
  const Points points{{0.0, 0.0}, {1.0, 0.0}, {1.0, 1.0}, {2.0, -0.2},
                      {2.0, 0.2}, {1.0, 2.0}, {1.0, 3.0}};
  Options setup;
  setup.config.beam_width = 2;
  setup.config.beam_depth = 3;
  setup.config.max_step_m = 1.5;
  auto narrow = make_builder(setup);
  EXPECT_EQ(
    narrow.fixed_width_beam_search(points, 0, std::nullopt),
    (Points{points[0], points[1], points[3]}));
  setup.config.beam_width = 3;
  auto wide = make_builder(setup);
  EXPECT_EQ(
    wide.fixed_width_beam_search(points, 0, std::nullopt),
    (Points{points[0], points[2], points[5], points[6]}));
}

TEST(Beam, UsesAccumulatedCost)
{
  Options setup;
  setup.config.beam_width = 4;
  setup.config.beam_depth = 2;
  setup.config.heading_weight = 0.0;
  auto builder = make_builder(setup);
  const Points points{{0.0, 0.0}, {1.0, 0.0}, {2.0, 0.0}, {2.0, 1.0}, {2.0, 1.4}};
  EXPECT_EQ(
    builder.fixed_width_beam_search(points, 0, std::nullopt),
    (Points{points[0], points[1], points[2]}));
}

TEST(Beam, DepthCountsAddedPoints)
{
  const Points points{{0.0, 0.0}, {1.0, 0.0}, {2.0, 0.0}, {3.0, 0.0}, {4.0, 0.0}};
  for (const std::int64_t depth : {1, 2, 10}) {
    Options setup;
    setup.config.beam_depth = depth;
    setup.config.max_step_m = 1.1;
    auto builder = make_builder(setup);
    const auto count = std::min<std::size_t>(static_cast<std::size_t>(depth) + 1, points.size());
    EXPECT_EQ(
      builder.fixed_width_beam_search(points, 0, std::nullopt),
      Points(points.begin(), points.begin() + static_cast<std::ptrdiff_t>(count)));
  }
}

TEST(Beam, WidthOneMatchesConstrainedGreedy)
{
  const std::vector<Points> cases{
    {},
    {{0.0, 0.0}},
    {{0.0, 0.0}, {0.0, 0.0}},
    {{0.0, 0.0}, {0.1, 0.0}, {1.0, 0.0}, {2.0, 0.0}, {7.0, 0.0}},
    {{0.0, 0.0}, {1.0, 0.0}, {2.0, 1.0}, {2.0, 2.0}, {1.0, 3.0}}};
  for (const bool have_odom : {false, true}) {
    for (const auto & points : cases) {
      Options setup;
      setup.have_odom = have_odom;
      setup.config.beam_width = 1;
      setup.config.max_step_m = 1.5;
      auto builder = make_builder(setup);
      EXPECT_EQ(
        builder.fixed_width_beam_search(points, 0, std::nullopt),
        builder.constrained_greedy(points, 0, std::nullopt));
    }
  }
}

TEST(Beam, KeepsStartEvenWithWideSector)
{
  Options setup;
  setup.config.chaining_alg = "fixed_width_beam_search";
  setup.config.beam_width = 1;
  setup.config.max_turn_deg = 180.0;
  setup.config.heading_weight = 0.0;
  auto builder = make_builder(setup);
  const Points points{{0.0, 0.0}, {-1.0, 0.0}, {-2.0, 0.0}};
  EXPECT_EQ(builder.chain_path_from_vehicle(points, std::nullopt), points);
}

TEST(Beam, EqualCostsUsePathIndices)
{
  Options setup;
  setup.config.beam_depth = 1;
  auto builder = make_builder(setup);
  const Points points{{0.0, 0.0}, {1.0, 1.0}, {1.0, -1.0}};
  EXPECT_EQ(
    builder.fixed_width_beam_search(points, 0, std::nullopt), (Points{points[0], points[1]}));
}

TEST(Beam, TakesANormalPathOverABridgedOne)
{
  Options setup;
  setup.config.beam_depth = 2;
  auto builder = make_builder(setup);
  Points points{{0.0, 0.0}, {2.0, 0.0}, {1.0, 1.4}, {2.0, 3.5}, {6.5, 0.0}};
  // Each pair faces the path through points 0, 2 and 3, which turns left.
  PairList pairs;
  for (const double turn_deg : {0.0, 0.0, 30.0, 60.0, 0.0}) {
    pairs.emplace_back(pair({-std::sin(radians(turn_deg)), std::cos(radians(turn_deg))}, 3.5));
  }
  const Points expected{points[0], points[2], points[3]};
  EXPECT_EQ(builder.fixed_width_beam_search(points, 0, std::nullopt), expected);
  EXPECT_EQ(builder.fixed_width_beam_search(points, 0, Pairs{pairs}), expected);
  points.erase(points.begin() + 2, points.begin() + 4);
  pairs.erase(pairs.begin() + 2, pairs.begin() + 4);
  EXPECT_EQ(builder.fixed_width_beam_search(points, 0, Pairs{pairs}), points);
}

TEST(Boundary, GeometryOnlyRetainsSameColorPairs)
{
  for (const bool use_color : {true, false}) {
    Options setup;
    setup.config.boundary_use_color = use_color;
    setup.config.track_width_tolerance = 0.1;
    setup.config.chaining_alg = "greedy";
    auto builder = make_builder(setup);
    set_cones(builder, {{0, {0.0, 1.75}}, {1, {0.0, -1.75}}, {2, {2.0, 1.75}}, {3, {2.0, -1.75}}});
    EXPECT_EQ(builder.tick(), (use_color ? Points{} : Points{{0.0, 0.0}, {2.0, 0.0}}));
  }
}

TEST(Boundary, AcceptsUnknownColorEdges)
{
  for (const bool use_color : {false, true}) {
    for (const bool known_color : {false, true}) {
      Options setup;
      setup.config.boundary_use_color = use_color;
      setup.config.track_width_tolerance = 0.1;
      setup.config.chaining_alg = "greedy";
      auto builder = make_builder(setup);
      ConeMap left;
      ConeMap unknown{{0, {0.0, -1.75}}, {1, {2.0, -1.75}}};
      if (known_color) {
        left = {{0, {0.0, 1.75}}, {1, {2.0, 1.75}}};
      } else {
        unknown[2] = {0.0, 1.75};
        unknown[3] = {2.0, 1.75};
      }
      set_cones(builder, left, {}, unknown);
      const auto path = builder.tick();
      std::set<std::pair<double, double>> got;
      for (const auto & point : path) {
        got.emplace(point.x, point.y);
      }
      EXPECT_EQ(got, (std::set<std::pair<double, double>>{{0.0, 0.0}, {2.0, 0.0}}));
    }
  }
}

TEST(Boundary, DegenerateInputsGiveNoPath)
{
  for (const auto & points :
       {Points{}, Points{{0.0, 0.0}, {1.0, 0.0}}, Points{{0.0, 0.0}, {1.0, 0.0}, {2.0, 0.0}}}) {
    Options setup;
    setup.config.boundary_use_color = false;
    auto builder = make_builder(setup);
    set_cones(builder, {}, {}, unknown_in_order(points));
    EXPECT_TRUE(builder.tick().empty());
  }
}

// #555: these cones threw from tick() on every call, and the exception
// escaped the timer. Each strategy now builds the track from the others.
TEST(NonFiniteCones, AreDroppedAndTheOthersGiveTheTrack)
{
  constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
  constexpr double kInf = std::numeric_limits<double>::infinity();
  ConeMap left;
  ConeMap right;
  std::vector<ConeObservation> good;
  for (std::int32_t i = 0; i < 6; ++i) {
    left[i] = {3.0 * i, 1.75};
    right[i] = {3.0 * i, -1.75};
    good.push_back({ConeSide::kLeft, i, 3.0 * i, 1.75});
  }
  for (std::int32_t i = 0; i < 6; ++i) {
    good.push_back({ConeSide::kRight, i, 3.0 * i, -1.75});
  }
  // NaN, NaN in x only, +inf in y and -inf in x, among the good cones.
  const std::vector<ConeObservation> bad{
    {ConeSide::kLeft, 90, kNan, kNan},
    {ConeSide::kRight, 91, kNan, -1.75},
    {ConeSide::kUnknown, 92, 3.0, kInf},
    {ConeSide::kLeft, 93, -kInf, 1.75}};
  auto mixed = good;
  mixed.insert(mixed.begin() + 4, bad.begin(), bad.end());
  for (const char * strategy : {"boundary", "boundary_graph", "nearest", "classified"}) {
    Options setup;
    setup.config.pairing_strategy = strategy;
    auto clean = make_builder(setup);
    set_cones(clean, left, right);
    const auto want = clean.tick();
    EXPECT_GT(want.size(), 3U) << strategy;
    auto builder = make_builder(setup);
    builder.cones(mixed);
    EXPECT_EQ(builder.dropped_cones(), bad.size()) << strategy;
    EXPECT_EQ(builder.left_cones().size(), 6U) << strategy;
    EXPECT_EQ(builder.right_cones().size(), 6U) << strategy;
    EXPECT_TRUE(builder.unknown_cones().empty()) << strategy;
    EXPECT_EQ(builder.tick(), want) << strategy;
    EXPECT_EQ(builder.tick(), want) << strategy;
    builder.cones(good);
    EXPECT_EQ(builder.dropped_cones(), 0U) << strategy;
    EXPECT_EQ(builder.tick(), want) << strategy;
  }
}

TEST(NonFiniteCones, ARepeatOfAnIdKeepsItsFinitePosition)
{
  auto builder = make_builder();
  const std::vector<ConeObservation> observations{
    {ConeSide::kLeft, 4, 2.0, 0.0},
    {ConeSide::kLeft, 4, std::numeric_limits<double>::quiet_NaN(), 0.0},
    {ConeSide::kRight, 5, std::numeric_limits<double>::infinity(), 1.0},
    {ConeSide::kRight, 5, 3.0, 0.0}};
  builder.cones(observations);
  ASSERT_EQ(builder.left_cones().size(), 1U);
  EXPECT_EQ(builder.left_cones()[0].position, (Point{2.0, 0.0}));
  ASSERT_EQ(builder.right_cones().size(), 1U);
  EXPECT_EQ(builder.right_cones()[0].position, (Point{3.0, 0.0}));
  EXPECT_EQ(builder.dropped_cones(), 2U);
}

TEST(NonFiniteCones, ABadSideStillThrowsAndKeepsTheCount)
{
  auto builder = make_builder();
  const std::vector<ConeObservation> one_bad{
    {ConeSide::kLeft, 1, std::numeric_limits<double>::quiet_NaN(), 0.0}};
  builder.cones(one_bad);
  ASSERT_EQ(builder.dropped_cones(), 1U);
  const std::vector<ConeObservation> bad_side{
    {ConeSide::kLeft, 2, std::numeric_limits<double>::quiet_NaN(), 0.0},
    {ConeSide::kLeft, 3, std::numeric_limits<double>::quiet_NaN(), 0.0},
    {static_cast<ConeSide>(3), 0, 0.0, 0.0}};
  EXPECT_THROW(builder.cones(bad_side), std::invalid_argument);
  EXPECT_EQ(builder.dropped_cones(), 1U);
}

TEST(Boundary, PairColorsGiveTheTravelDirection)
{
  struct Case
  {
    int north;
    int south;
    std::optional<double> forward;
  };
  // 0 blue, 1 yellow, 2 unknown.
  for (const auto & [north, south, forward] :
       {Case{0, 1, 1.0}, Case{1, 0, -1.0}, Case{0, 2, 1.0}, Case{2, 1, 1.0}, Case{1, 2, -1.0},
        Case{2, 0, -1.0}, Case{2, 2, std::nullopt}}) {
    for (const bool use_color : {true, false}) {
      Options setup;
      setup.config.boundary_use_color = use_color;
      auto builder = make_builder(setup);
      std::array<ConeMap, 3> cones;
      cones[static_cast<std::size_t>(north)][0] = {0.0, 1.75};
      cones[static_cast<std::size_t>(south)][1] = {0.0, -1.75};
      cones[2][2] = {30.0, 0.0};
      set_cones(builder, cones[0], cones[1], cones[2]);
      const auto candidates = builder.boundary_candidates();
      ASSERT_EQ(candidates.pairs.size(), 1u);
      EXPECT_EQ(candidates.pairs.front()->width, 3.5);
      // Without boundary_use_color, the colors give no direction.
      const auto & result = candidates.pairs.front()->forward;
      if (!forward || !use_color) {
        EXPECT_FALSE(result);
      } else {
        ASSERT_TRUE(result);
        EXPECT_NEAR(result->x, *forward, 1e-12);
        EXPECT_NEAR(result->y, 0.0, 1e-12);
      }
    }
  }
}

// Sparse and wide gates (#225), as in test_chaining.py.
constexpr double kSparseSpacing = 4.4;
constexpr double kSparseWidth = 3.9;

std::vector<double> sparse_corridor(
  TrackBuilderCore & builder, double width = kSparseWidth, double spacing = kSparseSpacing)
{
  Points cones;
  std::vector<double> gates;
  for (int i = 0; i < 6; ++i) {
    gates.push_back(spacing * i);
    cones.push_back({spacing * i, width / 2.0});
    cones.push_back({spacing * i, -width / 2.0});
  }
  set_cones(builder, {}, {}, unknown_in_order(cones));
  return gates;
}

void expect_on_centerline(const Points & path, const std::vector<double> & gates)
{
  ASSERT_FALSE(path.empty());
  for (std::size_t i = 0; i < path.size(); ++i) {
    EXPECT_EQ(path[i].y, 0.0);
    if (i > 0) {
      EXPECT_GT(path[i].x - path[i - 1].x, 0.0);
      EXPECT_LE(path[i].x - path[i - 1].x, 1.5);
    }
  }
  EXPECT_EQ(path.front().x, gates.front());
  EXPECT_EQ(path.back().x, gates.back());
  for (const double gate : gates) {
    EXPECT_TRUE(std::ranges::any_of(path, [gate](const Point & p) { return p.x == gate; }));
  }
}

TEST(SparseGates, UncoloredGatesFollowTheCenterline)
{
  for (const char * algorithm : {"constrained_greedy", "fixed_width_beam_search"}) {
    Options setup;
    setup.config.chaining_alg = algorithm;
    auto builder = make_builder(setup);
    const auto gates = sparse_corridor(builder);
    expect_on_centerline(builder.tick(), gates);
  }
}

TEST(SparseGates, BoundaryPairNearTheCarIsNotTheStart)
{
  auto builder = make_builder(at(kSparseSpacing / 2.0 + 0.3, -1.0, 0.0));
  const auto gates = sparse_corridor(builder);
  expect_on_centerline(builder.tick(), gates);
}

TEST(SparseGates, ThePathStartsAtTheLastGateWithinOneStep)
{
  struct Case
  {
    double x;
    double yaw;
    std::size_t start;
  };
  const Points points{{0.0, 0.0}, {4.4, 0.0}, {8.8, 0.0}};
  const PairList pairs(3, pair({0.0, 1.0}, 3.5));
  for (const auto & [x, yaw, start] :
       {Case{1.0, 0.0, 0}, Case{3.9, 0.0, 0}, Case{4.1, 0.0, 1}, Case{4.4, 0.0, 1},
        Case{4.3, 0.0, 1}, Case{5.5, kPi, 2}, Case{3.9, radians(31.0), 1}}) {
    SCOPED_TRACE(testing::Message() << x << " m, yaw " << yaw);
    auto builder = make_builder(at(x, 0.0, yaw));
    EXPECT_EQ(builder.chain_path_from_vehicle(points, Pairs{pairs}).front(), points[start]);
  }
}

TEST(SparseGates, TheStepFromTheLastGateGoesForward)
{
  struct Case
  {
    Point last;
    Point first;
    bool used;
  };
  const PairList pairs(2, pair({0.0, 1.0}, 3.5));
  for (const auto & [last, first, used] :
       {// The step turns 29 degrees and then 31 degrees from the car.
        Case{{-1.0, -0.3}, {0.5, -0.3 + 1.5 * std::tan(radians(29.0))}, true},
        Case{{-1.0, -0.3}, {0.5, -0.3 + 1.5 * std::tan(radians(31.0))}, false},
        // The two gates are closer together than the shortest step.
        Case{{-0.17, 0.0}, {0.14, 0.0}, true}, Case{{-0.15, 0.0}, {0.14, 0.0}, false}}) {
    SCOPED_TRACE(testing::Message() << first.x << ", " << first.y);
    auto builder = make_builder();
    EXPECT_EQ(
      builder.chain_path_from_vehicle(Points{last, first}, Pairs{pairs}),
      used ? (Points{last, first}) : Points{first});
  }
}

TEST(SparseGates, TheChainFollowsTheStepFromTheLastGate)
{
  // The second step turns 80 degrees from the car, but only 55 degrees from the first step.
  const auto along = [](const Point & from, double distance, double degrees) {
    return Point{
      from.x + distance * std::cos(radians(degrees)),
      from.y + distance * std::sin(radians(degrees))};
  };
  const auto gate = [](double degrees) {
    return pair({-std::sin(radians(degrees)), std::cos(radians(degrees))}, 3.5);
  };
  const Point last{-1.0, -0.2};
  const Point first = along(last, 1.5, 25.0);
  const Points points{last, first, along(first, 2.0, 80.0)};
  const PairList pairs{gate(0.0), gate(25.0), gate(70.0)};
  for (const char * algorithm : {"constrained_greedy", "fixed_width_beam_search"}) {
    SCOPED_TRACE(algorithm);
    Options setup;
    setup.config.chaining_alg = algorithm;
    auto builder = make_builder(setup);
    EXPECT_EQ(builder.chain_path_from_vehicle(points, Pairs{pairs}), points);
    // Without the last gate, the chain follows the car and ends.
    EXPECT_EQ(
      builder.chain_path_from_vehicle(
        Points{points.begin() + 1, points.end()}, PairList{pairs.begin() + 1, pairs.end()}),
      Points{first});
  }
}

TEST(SparseGates, BoundaryPairNearATurnedCarIsNotTheStart)
{
  // The corridor, the car and the path of the test above, turned by 90 degrees.
  auto builder = make_builder(at(1.0, kSparseSpacing / 2.0 + 0.3, kPi / 2.0));
  const auto gates = sparse_corridor(builder);
  ConeMap turned;
  for (const auto & cone : builder.unknown_cones()) {
    turned[cone.id] = {-cone.position.y, cone.position.x};
  }
  set_cones(builder, {}, {}, turned);
  auto path = builder.tick();
  for (auto & point : path) {
    point = {point.y, -point.x};
  }
  expect_on_centerline(path, gates);
}

TEST(SparseGates, WiderGatesAreAFallback)
{
  for (const bool use_color : {false, true}) {
    const auto corridor = [use_color](TrackBuilderCore & builder, double width) {
      auto gates = sparse_corridor(builder, width, 2.0);
      if (use_color) {
        ConeMap left;
        ConeMap right;
        for (std::size_t i = 0; i < gates.size(); ++i) {
          left[static_cast<std::int32_t>(i)] = {gates[i], width / 2.0};
          right[static_cast<std::int32_t>(i)] = {gates[i], -width / 2.0};
        }
        set_cones(builder, left, right);
      }
      return gates;
    };
    Options setup;
    setup.config.boundary_use_color = use_color;
    auto wide = make_builder(setup);
    const auto gates = corridor(wide, 5.2);
    expect_on_centerline(wide.tick(), gates);
    setup.config.track_width_tolerance = 0.5;
    auto narrow = make_builder(setup);
    corridor(narrow, 5.2);
    EXPECT_TRUE(narrow.tick().empty());
    corridor(wide, 5.7);
    EXPECT_TRUE(wide.tick().empty());
  }
}

TEST(SparseGates, FallbackWaitsForNormalCandidates)
{
  auto builder = make_builder();
  const auto normal = pair({0.0, 1.0}, 3.5);
  const auto wide = pair({0.0, 1.0}, 5.0);
  Points points{{0.0, 0.0}, {2.0, 0.0}, {3.5, 0.0}, {7.6, 0.0}};
  PairList pairs{normal, wide, normal, normal};
  EXPECT_EQ(
    builder.constrained_greedy(points, 0, Pairs{pairs}), (Points{points[0], points[2], points[3]}));
  points.erase(points.begin() + 2);
  pairs.erase(pairs.begin() + 2);
  EXPECT_EQ(builder.constrained_greedy(points, 0, Pairs{pairs}), points);
  points = {{0.0, 0.0}, {2.0, 0.0}, {3.5, 0.0}, {7.6, 0.0}};
  EXPECT_EQ(
    builder.constrained_greedy(points, 0, std::nullopt), (Points{points[0], points[1], points[2]}));
  const PairList two{normal, normal};
  EXPECT_EQ(
    builder.constrained_greedy(Points{{0.0, 0.0}, {8.1, 0.0}}, 0, Pairs{two}),
    (Points{{0.0, 0.0}}));
}

TEST(SparseGates, SparseArcFollowsTheCenterlineWhateverTheLabels)
{
  const std::vector<bool (*)(int, int)> labels{
    [](int, int) { return false; }, [](int gate, int) { return gate % 2 == 1; },
    [](int, int side) { return side == 0; },
    [](int gate, int side) { return (7 * gate + 3 * side) % 4 < 2; },
    [](int, int) { return true; }};
  for (const char * algorithm : {"constrained_greedy", "fixed_width_beam_search"}) {
    Options setup;
    setup.config.chaining_alg = algorithm;
    auto builder = make_builder(setup);
    std::optional<Points> first_path;
    for (const auto label : labels) {
      constexpr double kRadius = 5.0;
      constexpr double kStep = 3.5 / kRadius;
      constexpr double kWidth = 3.5;
      ConeMap left;
      ConeMap right;
      ConeMap unknown;
      Points gates;
      for (int i = 0; i < 5; ++i) {
        const double angle = -kPi / 2.0 + i * kStep;
        gates.push_back({kRadius * std::cos(angle), kRadius * std::sin(angle)});
        for (int k = 0; k < 2; ++k) {
          const double offset = k == 0 ? -kWidth / 2.0 : kWidth / 2.0;
          const Point cone{
            (kRadius + offset) * std::cos(angle), (kRadius + offset) * std::sin(angle)};
          auto & side = label(i, k) ? (k == 0 ? left : right) : unknown;
          side[2 * i + k] = cone;
        }
      }
      set_cones(builder, left, right, unknown);
      builder.odom(gates[0].x, gates[0].y, 0.0);
      const auto path = builder.tick();
      Points reached;
      for (const auto & point : path) {
        if (std::ranges::any_of(
              gates, [&](const Point & g) { return python_dist(point, g) < 1e-6; })) {
          reached.push_back(point);
        }
        EXPECT_LT(std::fabs(std::hypot(point.x, point.y) - 5.0), 0.3);
      }
      ASSERT_EQ(reached.size(), gates.size());
      for (std::size_t i = 0; i < gates.size(); ++i) {
        EXPECT_LT(python_dist(reached[i], gates[i]), 1e-6);
      }
      if (!first_path) {
        first_path = path;
      }
      EXPECT_EQ(path, *first_path);
    }
  }
}

TEST(SparseGates, BoundaryPairBesideTheCurrentGateIsNotAStep)
{
  auto builder = make_builder();
  for (const auto & [turn, step] : {std::pair{90.0, 65.2}, std::pair{55.0, -40.0}}) {
    const auto gate = pair({0.0, 1.0}, 5.0);
    const auto rail = pair({std::sin(radians(turn)), std::cos(radians(turn))}, 3.5);
    const Points points{
      {0.0, 0.0}, {2.5 * std::cos(radians(step)), 2.5 * std::sin(radians(step))}, {4.0, 0.0}};
    const PairList pairs{gate, rail, gate};
    EXPECT_EQ(builder.constrained_greedy(points, 0, Pairs{pairs}), (Points{points[0], points[2]}));
  }
}

TEST(SparseGates, AGateThatCrossesTheStepTurnsAtMost50Degrees)
{
  // The step is 60 degrees from the heading of the car. The next gate leans 20 degrees from the step,
  // but 50 degrees from the direction halfway to it. So only the turn between the gates decides.
  // One color that agrees with the travel direction does not change that.
  const auto gate = [](double direction_deg, bool colored) {
    const Point forward{std::cos(radians(direction_deg)), std::sin(radians(direction_deg))};
    return pair(
      {-forward.y, forward.x}, 3.5, colored ? std::optional<Point>(forward) : std::nullopt);
  };
  for (const double side : {1.0, -1.0}) {
    const Points points{{0.0, 0.0}, {1.0, side * std::sqrt(3.0)}};
    for (const auto & [turn_deg, reached] : {std::pair{49.9, true}, {50.1, false}}) {
      for (const bool colored : {false, true}) {
        SCOPED_TRACE(testing::Message() << side * turn_deg << (colored ? " colored" : ""));
        auto builder = make_builder();
        const PairList pairs{gate(side * 30.0, colored), gate(side * (30.0 + turn_deg), colored)};
        EXPECT_EQ(
          builder.constrained_greedy(points, 0, Pairs{pairs}),
          reached ? points : Points{points.front()});
      }
    }
  }
}

TEST(SparseGates, ABridgeTurnsAtMost45Degrees)
{
  // The step is 5 m long and 25 degrees from the heading. The next gate leans 20 degrees from it.
  const Points points{{0.0, 0.0}, {5.0 * std::cos(radians(25.0)), 5.0 * std::sin(radians(25.0))}};
  for (const auto & [turn_deg, reached] : {std::pair{44.9, true}, {45.1, false}}) {
    SCOPED_TRACE(turn_deg);
    auto builder = make_builder();
    const PairList pairs{
      pair({0.0, 1.0}, 3.5),
      pair({-std::sin(radians(turn_deg)), std::cos(radians(turn_deg))}, 3.5)};
    EXPECT_EQ(
      builder.constrained_greedy(points, 0, Pairs{pairs}),
      reached ? points : Points{points.front()});
  }
}

TEST(SparseGates, ParallelGateOffsetSidewaysIsAStepNotAFallback)
{
  auto builder = make_builder();
  const PairList pairs(2, pair({0.0, 1.0}, 3.5));
  for (const auto & [x, expected] : {std::pair{3.0, 2u}, std::pair{5.0, 1u}}) {
    const Points points{{0.0, 0.0}, {x, 0.6 * x}};
    EXPECT_EQ(builder.constrained_greedy(points, 0, Pairs{pairs}).size(), expected);
  }
}

TEST(SparseGates, StartIgnoresPairsBeyondOneBridgedStep)
{
  auto builder = make_builder();
  const PairList pairs{pair({1.0, 0.0}, 3.5), pair({0.0, 1.0}, 3.5)};
  for (const auto & [far, expected] :
       {std::pair{7.5, std::size_t{1}}, std::pair{8.5, std::size_t{0}}}) {
    const Points points{{0.5, 1.0}, {far, 0.0}};
    EXPECT_EQ(builder.chain_path_from_vehicle(points, Pairs{pairs}).front(), points[expected]);
  }
}

TEST(SparseGates, YawedCarWithoutAFacingPairStartsNearest)
{
  for (const bool far_pair : {false, true}) {
    auto builder = make_builder(at(kSparseSpacing, 0.0, radians(35.0)));
    const auto gates = sparse_corridor(builder);
    if (far_pair) {
      ConeMap unknown;
      for (const auto & cone : builder.unknown_cones()) {
        unknown[cone.id] = cone.position;
      }
      set_cones(builder, {{0, {gates[2], 26.75}}}, {{0, {gates[2], 23.25}}}, unknown);
    }
    expect_on_centerline(builder.tick(), {gates.begin() + 1, gates.end()});
  }
}

TEST(SparseGates, FallbackDoesNotBridgeToTheFarLegOfAHairpin)
{
  struct Case
  {
    double separation;
    double spacing;
    bool colored;
  };
  for (const char * algorithm : {"constrained_greedy", "fixed_width_beam_search"}) {
    for (const auto & [separation, spacing, colored] :
         {Case{5.0, 2.0, true}, Case{5.0, 3.5, true}, Case{6.0, 2.0, true}, Case{6.0, 3.5, true},
          Case{7.0, 2.0, false}}) {
      Options setup;
      setup.config.chaining_alg = algorithm;
      setup.yaw = kPi / 2.0;
      auto builder = make_builder(setup);
      std::vector<double> ends;
      for (int i = 0; i <= static_cast<int>(10.0 / spacing); ++i) {
        ends.push_back(spacing * i);
      }
      std::vector<double> back;
      for (int i = 0; i <= static_cast<int>(20.0 / spacing); ++i) {
        back.push_back(spacing * i);
      }
      Points left;
      Points right;
      for (const double y : ends) {
        left.push_back({-1.75, y});
        right.push_back({1.75, y});
      }
      for (const double y : back) {
        left.push_back({separation + 1.75, y});
        right.push_back({separation - 1.75, y});
      }
      if (colored) {
        set_cones(builder, unknown_in_order(left), unknown_in_order(right));
      } else {
        Points all = left;
        all.insert(all.end(), right.begin(), right.end());
        set_cones(builder, {}, {}, unknown_in_order(all));
      }
      const auto path = builder.tick();
      ASSERT_FALSE(path.empty());
      EXPECT_EQ(path.back(), (Point{0.0, ends.back()}));
      for (const auto & point : path) {
        EXPECT_EQ(point.x, 0.0);
      }
    }
  }
}

TEST(SparseGates, FallbackStepsTakeTheFacingAndColorTests)
{
  auto builder = make_builder();
  const double lean = radians(40.0);
  const PairList leaning{
    std::nullopt, pair({std::sin(lean), std::cos(lean)}, 3.5, Point{1.0, 0.0})};
  for (const double x : {2.0, 6.0}) {
    EXPECT_EQ(
      builder.constrained_greedy(Points{{0.0, 0.0}, {x, 0.0}}, 0, Pairs{leaning}).size(), 1u);
  }
  struct Case
  {
    double x;
    std::optional<Point> forward;
    std::size_t expected;
  };
  for (const auto & [x, forward, expected] :
       {Case{6.0, Point{1.0, 0.0}, 2}, Case{6.0, Point{-1.0, 0.0}, 1}, Case{6.0, std::nullopt, 2},
        Case{2.0, Point{-1.0, 0.0}, 2}}) {
    const PairList pairs{std::nullopt, pair({0.0, -1.0}, 3.5, forward)};
    EXPECT_EQ(
      builder.constrained_greedy(Points{{0.0, 0.0}, {x, 0.0}}, 0, Pairs{pairs}).size(), expected);
  }
}

TEST(SparseGates, LeaningPairIsNotAStepWhateverItsColors)
{
  auto builder = make_builder();
  const double lean = radians(35.0);
  const Points points{{0.0, 0.0}, {2.0, 0.0}};
  for (const auto & forward : {std::optional<Point>{}, std::optional{Point{1.0, 0.0}}}) {
    const PairList pairs{std::nullopt, pair({std::sin(lean), std::cos(lean)}, 3.5, forward)};
    EXPECT_EQ(builder.constrained_greedy(points, 0, Pairs{pairs}).size(), 1u);
  }
  const PairList upright{
    std::nullopt, pair({std::sin(radians(25.0)), std::cos(radians(25.0))}, 3.5)};
  EXPECT_EQ(builder.constrained_greedy(points, 0, Pairs{upright}).size(), 2u);
}

// A straight corridor along +x with colored cones. A cone is {side, gate}, and side 0 is the left.
using ConeName = std::pair<int, int>;
constexpr int kCorridorGates = 7;

TrackBuilderCore colored_corridor(
  const char * algorithm, double spacing, std::optional<ConeName> flipped,
  const std::vector<ConeName> & gone)
{
  std::array<ConeMap, 2> cones;
  for (int gate = 0; gate < kCorridorGates; ++gate) {
    for (int side = 0; side < 2; ++side) {
      const ConeName name{side, gate};
      if (std::ranges::find(gone, name) == gone.end()) {
        const int color = flipped == name ? 1 - side : side;
        cones[static_cast<std::size_t>(color)][2 * gate + side] = {
          spacing * gate, side == 0 ? 1.75 : -1.75};
      }
    }
  }
  Options setup;
  setup.config.chaining_alg = algorithm;
  auto builder = make_builder(setup);
  set_cones(builder, cones[0], cones[1]);
  return builder;
}

TEST(LoneCone, OneWrongColorDoesNotMoveThePathToABoundary)
{
  for (const char * algorithm : {"constrained_greedy", "fixed_width_beam_search"}) {
    for (const double spacing : {3.0, 4.0, 5.0}) {
      for (int side = 0; side < 2; ++side) {
        for (int gate = 1; gate < kCorridorGates - 1; ++gate) {
          SCOPED_TRACE(testing::Message() << algorithm << " " << spacing << " " << side << gate);
          auto builder = colored_corridor(algorithm, spacing, ConeName{side, gate}, {});
          const auto path = builder.tick();
          ASSERT_FALSE(path.empty());
          EXPECT_EQ(path.back(), (Point{(kCorridorGates - 1) * spacing, 0.0}));
          EXPECT_TRUE(
            std::ranges::all_of(path, [](const Point & p) { return std::fabs(p.y) < 0.5; }));
        }
      }
    }
  }
}

TEST(LoneCone, OneMissingConeDoesNotEndThePathButAMissingGateDoes)
{
  constexpr double kSpacing = 4.4;
  for (const char * algorithm : {"constrained_greedy", "fixed_width_beam_search"}) {
    SCOPED_TRACE(algorithm);
    for (int side = 0; side < 2; ++side) {
      auto builder = colored_corridor(algorithm, kSpacing, std::nullopt, {{side, 3}});
      const auto path = builder.tick();
      ASSERT_FALSE(path.empty());
      EXPECT_EQ(path.back(), (Point{(kCorridorGates - 1) * kSpacing, 0.0}));
      EXPECT_TRUE(std::ranges::all_of(path, [](const Point & p) { return p.y == 0.0; }));
    }
    auto builder = colored_corridor(algorithm, kSpacing, std::nullopt, {{0, 3}, {1, 3}});
    const auto path = builder.tick();
    ASSERT_FALSE(path.empty());
    EXPECT_EQ(path.back(), (Point{2.0 * kSpacing, 0.0}));
  }
}

TEST(LoneCone, StepGoesHalfALaneBesideTheCone)
{
  struct Case
  {
    Points cones;
    double end;
    std::optional<Point> via;
  };
  const std::vector<Case> cases{
    {{{4.5, 1.75}}, 9.0, Point{4.5, 0.0}},
    {{{4.5, -1.75}}, 9.0, Point{4.5, 0.0}},
    {{}, 9.0, std::nullopt},
    // The longest step.
    {{{5.0, 1.75}}, 9.9, Point{5.0, 0.0}},
    {{{5.0, 1.75}}, 10.1, std::nullopt},
    // The distance of the cone from the line between the gate cones.
    {{{4.5, 3.4}}, 9.0, Point{4.5, 1.65}},
    {{{4.5, 3.6}}, 9.0, std::nullopt},
    {{{4.5, 0.8}}, 9.0, Point{4.5, -0.95}},
    // A cone in the lane, and a cone near the path.
    {{{3.0, 1.75}, {6.0, 0.0}}, 9.0, std::nullopt},
    {{{4.5, 1.75}, {0.2, 1.3}}, 9.0, Point{4.5, 0.0}},
    {{{4.5, 1.75}, {0.2, 1.2}}, 9.0, std::nullopt},
    // One half of the step is longer than a bridge.
    {{{8.2, 1.75}}, 9.9, std::nullopt},
  };
  for (const auto & [cones, end, via] : cases) {
    const Points points{{0.0, 0.0}, {end, 0.0}};
    const PairList pairs(2, pair({0.0, 1.0}, 3.5));
    Points all{{0.0, 1.75}, {0.0, -1.75}, {end, 1.75}, {end, -1.75}};
    all.insert(all.end(), cones.begin(), cones.end());
    auto builder = make_builder();
    set_cones(builder, {}, {}, unknown_in_order(all));
    for (const auto & path :
         {builder.constrained_greedy(points, 0, Pairs{pairs}),
          builder.fixed_width_beam_search(points, 0, Pairs{pairs})}) {
      SCOPED_TRACE(testing::Message() << "end " << end << ", " << cones.size() << " cones");
      ASSERT_EQ(path.size(), via ? 3u : 1u);
      if (via) {
        EXPECT_NEAR(path[1].x, via->x, 1e-9);
        EXPECT_NEAR(path[1].y, via->y, 1e-9);
      }
    }
  }
}

TEST(LoneCone, StepTurnsAtMost60Degrees)
{
  constexpr double kRadius = 8.0;
  const auto corner = [](double angle, double radius) {
    return Point{radius * std::sin(angle), kRadius - radius * std::cos(angle)};
  };
  for (const auto & [turn_deg, reached] : {std::pair{59.0, true}, {61.0, false}}) {
    const double turn = radians(turn_deg);
    const Points points{{0.0, 0.0}, corner(turn, kRadius)};
    const PairList pairs{pair({0.0, 1.0}, 3.5), pair({-std::sin(turn), std::cos(turn)}, 3.5)};
    auto builder = make_builder();
    set_cones(
      builder, {}, {},
      unknown_in_order(
        {{0.0, 1.75},
         {0.0, -1.75},
         corner(turn, kRadius - 1.75),
         corner(turn, kRadius + 1.75),
         corner(turn / 2.0, kRadius + 1.75)}));
    const auto path = builder.constrained_greedy(points, 0, Pairs{pairs});
    ASSERT_EQ(path.size(), reached ? 3u : 1u);
    if (reached) {
      EXPECT_LT(python_dist(path[1], corner(turn / 2.0, kRadius)), 1e-9);
    }
  }
}

TEST(LoneCone, ConeIsOnItsSideStraightAheadOfBothGates)
{
  constexpr double kRadius = 8.0;
  constexpr double kOuter = kRadius + 1.75;
  const auto corner = [](double angle, double radius) {
    return Point{radius * std::sin(angle), kRadius - radius * std::cos(angle)};
  };
  const double turn = radians(59.0);
  // The middle line of the first gate meets the outer boundary here.
  const double limit = std::acos(kRadius / kOuter);
  const Points points{{0.0, 0.0}, corner(turn, kRadius)};
  const PairList pairs{pair({0.0, 1.0}, 3.5), pair({-std::sin(turn), std::cos(turn)}, 3.5)};
  for (const double past : {-0.01, 0.01}) {
    for (const double angle : {limit + past, turn - limit - past}) {
      auto builder = make_builder();
      set_cones(
        builder, {}, {},
        unknown_in_order(
          {{0.0, 1.75},
           {0.0, -1.75},
           corner(turn, kRadius - 1.75),
           corner(turn, kOuter),
           corner(angle, kOuter)}));
      EXPECT_EQ(builder.constrained_greedy(points, 0, Pairs{pairs}).size(), past < 0.0 ? 3u : 1u);
    }
  }
}

// Two colored gates on a circle, and the pairs of their midpoints.
struct TightTurn
{
  double turn_deg = 55.0;
  double radius = 4.0;
  double width = 3.5;
  double direction = 1.0;
  bool colored = true;
  bool against = false;

  Point at(double turn, double offset) const
  {
    return {
      (radius + offset) * std::sin(turn),
      direction * (radius - (radius + offset) * std::cos(turn))};
  }
  ConePair gate(double turn) const
  {
    const Point forward{std::cos(turn), direction * std::sin(turn)};
    const double sign = against ? -1.0 : 1.0;
    ConePair result =
      pair({-forward.y, forward.x}, width, Point{sign * forward.x, sign * forward.y});
    result.colored = colored;
    return result;
  }
  Points points() const { return {{0.0, 0.0}, at(radians(turn_deg), 0.0)}; }
  PairList pairs() const { return {gate(0.0), gate(radians(turn_deg))}; }
  Points cones() const
  {
    const double turn = radians(turn_deg);
    const double half = width / 2.0;
    return {at(0.0, half), at(0.0, -half), at(turn, half), at(turn, -half)};
  }
};

std::array<Points, 2> chains(const Points & points, const PairList & pairs, const Points & cones)
{
  auto builder = make_builder();
  set_cones(builder, {}, {}, unknown_in_order(cones));
  return {
    builder.constrained_greedy(points, 0, Pairs{pairs}),
    builder.fixed_width_beam_search(points, 0, Pairs{pairs})};
}

TEST(TightTurn, StepGoesToTheNextColoredGateInsideTheLimits)
{
  const std::vector<std::pair<TightTurn, bool>> cases{
    {{}, true},
    {{.direction = -1.0}, true},
    {{.turn_deg = 59.9}, true},
    {{.turn_deg = 60.1}, false},
    // The next cones of one boundary can stand 5 m apart (#669).
    {{.radius = 5.4}, true},
    {{.radius = 5.5}, false},
    // Not a wide gate.
    {{.width = 4.4}, true},
    {{.width = 4.6}, false},
    // With one color or none, the gate can be a pair on a boundary.
    {{.colored = false}, false},
    {{.against = true}, false},
  };
  for (const auto & [turn, reached] : cases) {
    SCOPED_TRACE(
      testing::Message() << turn.turn_deg << " deg, radius " << turn.radius << ", width "
                         << turn.width << (turn.colored ? "" : ", no colors")
                         << (turn.against ? ", against the colors" : ""));
    for (const auto & path : chains(turn.points(), turn.pairs(), turn.cones())) {
      EXPECT_EQ(path, reached ? turn.points() : Points{turn.points().front()});
    }
  }
}

TEST(TightTurn, StepKeepsHalfOfTheNarrowestGateFromACone)
{
  const TightTurn turn;
  const double middle = radians(turn.turn_deg / 2.0);
  const double line = turn.radius * std::cos(middle) - turn.radius;
  for (const auto & [distance, reached] : {std::pair{1.3, true}, {1.2, false}}) {
    for (const double side : {1.0, -1.0}) {
      SCOPED_TRACE(side * distance);
      auto cones = turn.cones();
      cones.push_back(turn.at(middle, line + side * distance));
      for (const auto & path : chains(turn.points(), turn.pairs(), cones)) {
        // On the inside, a cone too near is a lone cone that the path can pass.
        EXPECT_EQ(path == turn.points(), reached);
      }
    }
  }
}

TEST(TightTurn, StepTurnsAtMost60Degrees)
{
  // The step turns 45 degrees, so the next gate leans only 15 degrees from it.
  const double half = std::sqrt(0.5);
  const Points points{{0.0, 0.0}, {2.5 * half, 2.5 * half}};
  for (const auto & [turn_deg, reached] : {std::pair{59.9, true}, {60.1, false}}) {
    SCOPED_TRACE(turn_deg);
    const PairList pairs{TightTurn{}.gate(0.0), TightTurn{}.gate(radians(turn_deg))};
    for (const auto & path : chains(points, pairs, {})) {
      EXPECT_EQ(path, reached ? points : Points{points.front()});
    }
  }
}

TEST(TightTurn, APairWithAConeOfTheCurrentGateIsNotTheNextGate)
{
  // The left cone is in the two pairs. One wrong color gives this pair a blue and a yellow cone.
  // The lane is less than 3 m wide, so the step to a gate that keeps one cone does not go there.
  const Point left{0.0, 1.75};
  for (const double turn_deg : {51.0, 59.0}) {
    SCOPED_TRACE(turn_deg);
    const double turn = radians(turn_deg);
    const Point axis{-std::sin(turn), std::cos(turn)};
    const Points points{{0.0, 0.0}, {left.x - 1.55 * axis.x, left.y - 1.55 * axis.y}};
    PairList pairs{
      pair({0.0, 1.0}, 3.5, Point{1.0, 0.0}),
      pair(axis, 3.1, Point{std::cos(turn), std::sin(turn)})};
    pairs[0]->colored = pairs[1]->colored = true;
    const Points cones{left, {0.0, -1.75}, {left.x - 3.1 * axis.x, left.y - 3.1 * axis.y}};
    for (const auto & path : chains(points, pairs, cones)) {
      EXPECT_EQ(path, Points{points.front()});
    }
  }
}

TEST(TightTurn, AStepInsideTheNormalLimitsAlwaysWins)
{
  // The other gate is straight ahead: as a normal step, as a bridge and as a wide gate. It has a
  // higher score than the tight turn, because it is farther away.
  const TightTurn turn{.turn_deg = 55.0, .radius = 3.0};
  ASSERT_EQ(chains(turn.points(), turn.pairs(), turn.cones())[0].size(), 2u);
  for (const auto & [distance, width] : {std::pair{3.9, 3.5}, {7.9, 3.5}, {3.9, 5.4}}) {
    SCOPED_TRACE(testing::Message() << distance << " m ahead, width " << width);
    auto points = turn.points();
    auto pairs = turn.pairs();
    auto cones = turn.cones();
    points.push_back({distance, 0.0});
    pairs.emplace_back(pair({0.0, 1.0}, width));
    for (const auto & path : chains(points, pairs, cones)) {
      ASSERT_GE(path.size(), 2u);
      EXPECT_EQ(path[1], points[2]);
    }
  }
}

TEST(TightTurn, StepWinsOverAStepPastALoneCone)
{
  // The lone cone leads to a gate 9 m ahead.
  const TightTurn turn{.turn_deg = 55.0, .radius = 3.0};
  auto points = turn.points();
  auto pairs = turn.pairs();
  points.push_back({9.0, 0.0});
  pairs.emplace_back(pair({0.0, 1.0}, 3.5));
  const Points cones{{0.0, 1.75}, {0.0, -1.75}, {4.5, -1.75}, {9.0, 1.75}, {9.0, -1.75}};
  for (const auto & path : chains(points, pairs, cones)) {
    ASSERT_GE(path.size(), 2u);
    EXPECT_EQ(path[1], points[1]);
  }
  pairs[1]->colored = false;
  for (const auto & path : chains(points, pairs, cones)) {
    EXPECT_EQ(path, (Points{points[0], {4.5, 0.0}, points[2]}));
  }
}

// A gate with its left cone first.
struct TwoCones
{
  Point left;
  Point right;

  Point middle() const { return {(left.x + right.x) / 2.0, (left.y + right.y) / 2.0}; }
  ConePair gate(bool against = false) const
  {
    const Point across{left.x - right.x, left.y - right.y};
    const double width = std::sqrt(across.x * across.x + across.y * across.y);
    const Point axis{across.x / width, across.y / width};
    ConePair result = pair(axis, width);
    if (against) {
      result.forward = Point{-axis.y, axis.x};
    }
    return result;
  }
};

// The paths from the first gate along +x. constrained_greedy is the first one.
std::array<Points, 2> chains_along_x(
  const std::vector<TwoCones> & gates, const std::set<std::size_t> & against = {},
  const Points & other_cones = {})
{
  Points points;
  PairList pairs;
  Points cones;
  for (std::size_t i = 0; i < gates.size(); ++i) {
    points.push_back(gates[i].middle());
    pairs.emplace_back(gates[i].gate(against.contains(i)));
    cones.push_back(gates[i].left);
    cones.push_back(gates[i].right);
  }
  cones.insert(cones.end(), other_cones.begin(), other_cones.end());
  auto builder = make_builder();
  set_cones(builder, {}, {}, unknown_in_order(cones));
  return {
    builder.constrained_greedy(points, 0, Pairs{pairs}, 0.0),
    builder.fixed_width_beam_search(points, 0, Pairs{pairs}, 0.0)};
}

constexpr TwoCones kGateAtZero{{0.0, 1.75}, {0.0, -1.75}};

Point step_from(const Point & from, double length, double direction_deg)
{
  return {
    from.x + length * std::cos(radians(direction_deg)),
    from.y + length * std::sin(radians(direction_deg))};
}

// The cones of the right side after a gate at zero. The last one has a partner, square to the
// line from the cone before it or turned by lean_deg.
struct RightSide
{
  std::vector<double> directions_deg;
  double spacing = 4.4;
  double lean_deg = 0.0;
  double width = 3.5;

  Points cones() const
  {
    Points result;
    Point last = kGateAtZero.right;
    for (const double direction : directions_deg) {
      last = step_from(last, spacing, direction);
      result.push_back(last);
    }
    return result;
  }
  TwoCones gate() const
  {
    const Point right = cones().back();
    return {step_from(right, width, directions_deg.back() + lean_deg + 90.0), right};
  }
};

struct SideOptions
{
  // Cones with no color, in addition to the two gates and the cones of the side.
  Points others = {};
  bool against = false;
  bool colored = true;
};

// Whether both chains go beside the cones to the gate at the last one.
bool passes(const RightSide & side, const SideOptions & options = {})
{
  const TwoCones gate = side.gate();
  const Points points{{0.0, 0.0}, gate.middle()};
  const PairList pairs{kGateAtZero.gate(), gate.gate(options.against)};
  Points left{kGateAtZero.left, gate.left};
  Points right = side.cones();
  right.push_back(kGateAtZero.right);
  auto builder = make_builder();
  if (options.colored) {
    set_cones(
      builder, unknown_in_order(left), unknown_in_order(right), unknown_in_order(options.others));
  } else {
    left.insert(left.end(), right.begin(), right.end());
    set_cones(builder, {}, {}, unknown_in_order(left));
  }
  const auto greedy = builder.constrained_greedy(points, 0, Pairs{pairs}, 0.0);
  EXPECT_EQ(greedy, builder.fixed_width_beam_search(points, 0, Pairs{pairs}, 0.0));
  if (greedy.size() == 1) {
    return false;
  }
  // At least one point beside each cone without a partner.
  EXPECT_GE(greedy.size(), side.directions_deg.size() + 1);
  EXPECT_EQ(greedy.back(), gate.middle());
  return true;
}

TEST(SideStep, GoesHalfALaneBesideTheConesToTheNextGate)
{
  const auto paths =
    chains_along_x({kGateAtZero, {{13.2, 1.75}, {13.2, -1.75}}}, {}, {{4.4, -1.75}, {8.8, -1.75}});
  for (const auto & path : paths) {
    ASSERT_EQ(path.size(), 4u);
    for (std::size_t i = 0; i < path.size(); ++i) {
      EXPECT_NEAR(path[i].x, 4.4 * static_cast<double>(i), 1e-9);
      EXPECT_NEAR(path[i].y, 0.0, 1e-9);
    }
  }
}

TEST(SideStep, TheWidthIsTheMeanOfTheTwoGates)
{
  // The gates are 3.5 m and 4.4 m wide.
  const auto paths =
    chains_along_x({kGateAtZero, {{13.2, 2.65}, {13.2, -1.75}}}, {}, {{4.4, -1.75}, {8.8, -1.75}});
  for (const auto & path : paths) {
    ASSERT_EQ(path.size(), 4u);
    EXPECT_NEAR(path[1].y, 0.225, 1e-9);
    EXPECT_NEAR(path[2].y, 0.225, 1e-9);
  }
}

TEST(SideStep, EachLimitEndsThePath)
{
  // The distance between two cones.
  EXPECT_TRUE(passes({.directions_deg = {0.0, 0.0, 0.0}, .spacing = 7.9}));
  EXPECT_FALSE(passes({.directions_deg = {0.0, 0.0, 0.0}, .spacing = 8.1}));
  // The turn at a cone.
  EXPECT_TRUE(passes({.directions_deg = {-22.0, -66.0, -110.0}, .spacing = 7.0}));
  EXPECT_FALSE(passes({.directions_deg = {-22.0, -68.0, -112.0}, .spacing = 7.0}));
  EXPECT_TRUE(passes({.directions_deg = {-44.0, -58.0, -72.0}, .spacing = 7.0}));
  EXPECT_FALSE(passes({.directions_deg = {-46.0, -58.0, -72.0}, .spacing = 7.0}));
  // The turn of the path, which is 3 degrees more than the turn of the inner cones here.
  EXPECT_TRUE(passes({.directions_deg = {0.0, 0.0, 40.0}}));
  EXPECT_FALSE(passes({.directions_deg = {0.0, 0.0, 43.0}}));
  // The number of cones.
  EXPECT_TRUE(passes({.directions_deg = std::vector<double>(8, 0.0), .spacing = 3.0}));
  EXPECT_FALSE(passes({.directions_deg = std::vector<double>(9, 0.0), .spacing = 3.0}));
  // The lean and the width of the gate at the end.
  for (const double sign : {-1.0, 1.0}) {
    EXPECT_TRUE(passes({.directions_deg = {0.0, 0.0, 0.0}, .lean_deg = sign * 29.0}));
    EXPECT_FALSE(passes({.directions_deg = {0.0, 0.0, 0.0}, .lean_deg = sign * 31.0}));
  }
  for (const auto & [width, reached] :
       {std::pair{2.4, false}, {2.6, true}, {4.4, true}, {4.6, false}}) {
    EXPECT_EQ(passes({.directions_deg = {0.0, 0.0, 0.0}, .width = width}), reached) << width;
  }
  // A cone near the path.
  EXPECT_TRUE(passes({.directions_deg = {0.0, 0.0, 0.0}}, {.others = {{6.6, 1.3}}}));
  EXPECT_FALSE(passes({.directions_deg = {0.0, 0.0, 0.0}}, {.others = {{6.6, 1.2}}}));
  // A gate against its colors.
  EXPECT_FALSE(passes({.directions_deg = {0.0, 0.0, 0.0}}, {.against = true}));
}

TEST(SideStep, ALineThatTurnsAndTurnsBackLeadsToTheNextLane)
{
  EXPECT_TRUE(passes({.directions_deg = {0.0, 19.0, 0.0}}));
  EXPECT_FALSE(passes({.directions_deg = {0.0, 21.0, 0.0}}));
  EXPECT_FALSE(passes({.directions_deg = {0.0, -21.0, 0.0}}));
  EXPECT_TRUE(passes({.directions_deg = {0.0, 21.0, 42.0}}));
  // The gate at the end can be the turn back.
  EXPECT_TRUE(passes({.directions_deg = {0.0, 0.0, 21.0}, .lean_deg = 21.0}));
  EXPECT_FALSE(passes({.directions_deg = {0.0, 0.0, 21.0}, .lean_deg = -21.0}));
  EXPECT_TRUE(passes({.directions_deg = {0.0, 0.0, 21.0}, .lean_deg = -19.0}));
}

TEST(SideStep, AnyOtherStepComesFirst)
{
  // The right cones lead around a corner to a lane. The score of this step is lower than that of
  // the step past the lone cone. Neither path is 2 m longer, so constrained greedy keeps the first.
  const RightSide side{.directions_deg = {-30.0, -60.0, -90.0}, .spacing = 1.5};
  const TwoCones gate = side.gate();
  const TwoCones next{{gate.left.x, gate.left.y - 3.0}, {gate.right.x, gate.right.y - 3.0}};
  Points cones = side.cones();
  for (const auto & path : chains_along_x({kGateAtZero, gate, next}, {}, cones)) {
    EXPECT_EQ(path.back(), next.middle());
  }
  cones.push_back({5.0, 1.75});
  const TwoCones ahead{{9.9, 1.75}, {9.9, -1.75}};
  for (const auto & path : chains_along_x({kGateAtZero, gate, next, ahead}, {}, cones)) {
    EXPECT_EQ(path, (Points{{0.0, 0.0}, {5.0, 0.0}, {9.9, 0.0}}));
  }
}

TEST(SideStep, AConeAheadOfTheOtherConeOfTheGateIsNotOnThisSide)
{
  // A cone 19 degrees to the left of the right cone is nearer to it. A cone 31 degrees to the
  // left is nearer to the left cone and straighter ahead of it.
  const RightSide near{.directions_deg = {19.0, 19.0, 19.0}, .spacing = 5.0};
  const RightSide far{.directions_deg = {31.0, 31.0, 31.0}, .spacing = 5.0};
  EXPECT_TRUE(passes(near, {.colored = false}));
  EXPECT_FALSE(passes(far, {.colored = false}));
  // A color shows the side.
  EXPECT_TRUE(passes(far));
}

TEST(SideStep, ConesOfTheOtherColorDoNotLeadAnywhere)
{
  const RightSide side{.directions_deg = {0.0, 0.0, 0.0}};
  const Points points{{0.0, 0.0}, side.gate().middle()};
  const PairList pairs{kGateAtZero.gate(), side.gate().gate()};
  for (const bool yellow : {true, false}) {
    const ConeMap cones = unknown_in_order(side.cones());
    auto builder = make_builder();
    set_cones(
      builder, yellow ? ConeMap{} : cones, yellow ? cones : ConeMap{},
      {{10, kGateAtZero.left}, {11, kGateAtZero.right}, {12, side.gate().left}});
    EXPECT_EQ(builder.constrained_greedy(points, 0, Pairs{pairs}, 0.0).size(), yellow ? 4u : 1u);
  }
}

// The path from two gates along cones of the right side that lead to no gate.
Points open_path(double gate_spacing, const RightSide & side, std::vector<TwoCones> gates = {})
{
  gates.insert(gates.begin(), {{{-gate_spacing, 1.75}, {-gate_spacing, -1.75}}, kGateAtZero});
  return chains_along_x(gates, {}, side.cones())[0];
}

TEST(OpenSide, GoesBesideTheConesButNotBesideTheLastOne)
{
  for (const auto & [cones, points] : {std::pair{1u, 2u}, {2u, 3u}, {3u, 4u}, {4u, 5u}, {8u, 5u}}) {
    const auto path = open_path(4.4, {.directions_deg = std::vector<double>(cones, 0.0)});
    // The path ends after 15 m.
    ASSERT_EQ(path.size(), points) << cones;
    EXPECT_NEAR(path.back().x, 4.4 * (points - 2.0), 1e-9);
    EXPECT_NEAR(path.back().y, 0.0, 1e-9);
  }
}

TEST(OpenSide, TheWidthIsThatOfTheLastGate)
{
  // The gate behind is 3.5 m wide, and the last gate is 4.4 m wide.
  const auto paths = chains_along_x(
    {{{0.0, 2.65}, {0.0, -1.75}}, {{-4.4, 1.75}, {-4.4, -1.75}}}, {}, {{4.4, -1.75}, {8.8, -1.75}});
  ASSERT_EQ(paths[0].size(), 2u);
  EXPECT_NEAR(paths[0][1].y, 0.45, 1e-9);
}

TEST(OpenSide, EachLimitEndsThePath)
{
  // The spacing is at most 1.5 times the spacing of the two gates, and at most 8 m.
  EXPECT_EQ(open_path(4.0, {.directions_deg = {0.0, 0.0}, .spacing = 5.9}).size(), 3u);
  EXPECT_EQ(open_path(4.0, {.directions_deg = {0.0, 0.0}, .spacing = 6.1}).size(), 2u);
  EXPECT_EQ(open_path(5.5, {.directions_deg = {0.0, 0.0}, .spacing = 7.9}).size(), 3u);
  EXPECT_EQ(open_path(5.5, {.directions_deg = {0.0, 0.0}, .spacing = 8.1}).size(), 2u);
  // The turn at a cone.
  EXPECT_EQ(open_path(4.4, {.directions_deg = {-29.0, -29.0}}).size(), 3u);
  EXPECT_EQ(open_path(4.4, {.directions_deg = {-31.0, -31.0}}).size(), 2u);
}

TEST(OpenSide, NeedsAGateBehindTheCones)
{
  // The cone at -4.4 m is on the same line, but it has no partner.
  const auto paths =
    chains_along_x({kGateAtZero}, {}, {{-4.4, -1.75}, {4.4, -1.75}, {8.8, -1.75}, {13.2, -1.75}});
  EXPECT_EQ(paths[0], (Points{{0.0, 0.0}}));
}

TEST(OpenSide, EndsAtAConeOfTheNextLane)
{
  const RightSide side{.directions_deg = {0.0, 0.0, 0.0, 0.0}};
  EXPECT_EQ(open_path(4.4, side).size(), 5u);
  // The cone at 13.2 m is the left cone of a gate, so the lane of that gate is on the other side.
  EXPECT_EQ(open_path(4.4, side, {{{13.2, -1.75}, {13.2, -5.25}}}).size(), 3u);
}

TEST(StartInAHole, TheCarIsBetweenTheSidesAndAlongTheCones)
{
  for (const char * algorithm : {"constrained_greedy", "fixed_width_beam_search"}) {
    for (const auto & [y, yaw_deg, beside] :
         {std::tuple{1.7, 0.0, true},
          {1.8, 0.0, false},
          {-1.7, 0.0, true},
          {-1.8, 0.0, false},
          {0.0, 29.0, true},
          {0.0, 31.0, false},
          {0.0, -29.0, true},
          {0.0, -31.0, false}}) {
      SCOPED_TRACE(testing::Message() << algorithm << " " << y << " " << yaw_deg);
      ConeMap left;
      ConeMap right;
      for (int i = 0; i < 11; ++i) {
        right[2 * i] = {4.4 * i, -1.75};
        if (i < 3 || i > 6) {
          left[2 * i + 1] = {4.4 * i, 1.75};
        }
      }
      Options setup = at(18.0, y, radians(yaw_deg));
      setup.config.chaining_alg = algorithm;
      auto builder = make_builder(setup);
      set_cones(builder, left, right);
      const auto path = builder.tick();
      ASSERT_FALSE(path.empty());
      // If not beside the cones, the path starts at the nearest gate.
      EXPECT_NEAR(path.front().x, beside ? 17.6 : 8.8, 1e-9);
      EXPECT_NEAR(path.back().x, 44.0, 1e-9);
    }
  }
}

TEST(StartInAHole, TheFirstConeIsAtMost8MetersAway)
{
  for (const double x : {0.9, 1.4}) {
    ConeMap left;
    ConeMap right;
    for (int i = 0; i < 6; ++i) {
      right[2 * i] = {9.0 + 4.0 * i, -1.75};
      if (i > 2) {
        left[2 * i + 1] = {9.0 + 4.0 * i, 1.75};
      }
    }
    // The first cone is 8.3 m or 7.8 m away. The nearest pair is at 19 m.
    auto builder = make_builder(at(x, 0.0, 0.0));
    set_cones(builder, left, right);
    const auto path = builder.tick();
    ASSERT_FALSE(path.empty());
    EXPECT_NEAR(path.front().x, x < 1.0 ? 19.0 : 9.0, 1e-9);
  }
}

TEST(StartInAHole, AConeOfTheOtherColorIsNotTheStart)
{
  for (const bool wrong_color : {false, true}) {
    ConeMap left;
    ConeMap right;
    for (int i = 0; i < 12; ++i) {
      // The last cone that the car passed is at 17.5 m.
      (wrong_color && i == 5 ? left : right)[2 * i] = {3.5 * i, -1.75};
      if (i < 3 || i > 6) {
        left[2 * i + 1] = {3.5 * i, 1.75};
      }
    }
    auto builder = make_builder(at(18.0, 0.0, 0.0));
    set_cones(builder, left, right);
    const auto path = builder.tick();
    ASSERT_FALSE(path.empty());
    EXPECT_NEAR(path.front().x, wrong_color ? 14.0 : 17.5, 1e-9);
    EXPECT_NEAR(path.back().x, 38.5, 1e-9);
  }
}

TEST(StartInAHole, ACarPastTheEndOfTheLaneDoesNotGetAPathBesideTheCones)
{
  ConeMap left;
  ConeMap right;
  for (int i = 0; i < 6; ++i) {
    left[2 * i + 1] = {3.0 * i, 1.75};
    right[2 * i] = {3.0 * i, -1.75};
  }
  // The last gate is 4.5 m behind the car.
  auto builder = make_builder(at(19.5, 0.0, 0.0));
  set_cones(builder, left, right);
  EXPECT_EQ(builder.tick(), (Points{{15.0, 0.0}}));
}

TEST(AdjacentGate, StepKeepsOneConeInsideTheLimits)
{
  struct Case
  {
    const char * limit;
    TwoCones from;
    TwoCones to;
    bool reached;
  };
  // A step of 1 m at an angle to the heading, from a 5 m wide gate that leans 45 degrees.
  const auto turned = [](double turn_deg) {
    const double half = 2.5 * std::sqrt(0.5);
    const double turn = radians(turn_deg);
    const Point left{-half, half};
    return std::pair{
      TwoCones{left, {half, -half}},
      TwoCones{left, {half + 2.0 * std::cos(turn), -half + 2.0 * std::sin(turn)}}};
  };
  const Point left{0.0, 1.75};
  const Point right{0.0, -1.75};
  const std::vector<Case> cases{
    // atan(4.1 / 3.5) is 49.5 degrees, and atan(4.25 / 3.5) is 50.5 degrees.
    {"lean 50 deg", {left, right}, {left, {4.1, -1.75}}, true},
    {"lean 50 deg", {left, right}, {left, {4.25, -1.75}}, false},
    {"lean 50 deg, left", {left, right}, {{4.1, 1.75}, right}, true},
    {"lean 50 deg, left", {left, right}, {{4.25, 1.75}, right}, false},
    {"lane 3 m", {{0.0, 1.55}, {0.0, -1.5}}, {{0.0, 1.55}, {2.5, -1.5}}, true},
    {"lane 3 m", {{0.0, 1.45}, {0.0, -1.5}}, {{0.0, 1.45}, {2.5, -1.5}}, false},
    {"step 4 m", {left, {-4.1, -1.75}}, {left, {3.8, -1.75}}, true},
    {"step 4 m", {left, {-4.1, -1.75}}, {left, {4.0, -1.75}}, false},
    {"turn 70 deg", turned(69.0).first, turned(69.0).second, true},
    {"turn 70 deg", turned(71.0).first, turned(71.0).second, false},
    // The cone maps give one cone the same place in both pairs.
    {"no shared cone", {{0.4, 1.75}, right}, {left, {4.1, -1.75}}, false},
  };
  for (const auto & [limit, from, to, reached] : cases) {
    SCOPED_TRACE(testing::Message() << limit << (reached ? ", inside" : ", outside"));
    for (const auto & path : chains_along_x({from, to})) {
      EXPECT_EQ(path, reached ? (Points{from.middle(), to.middle()}) : Points{from.middle()});
    }
  }
}

TEST(AdjacentGate, StepDoesNotGoAgainstTheColors)
{
  const TwoCones from{{0.0, 1.75}, {0.0, -1.75}};
  const TwoCones to{from.left, {4.0, -1.75}};
  for (const auto & path : chains_along_x({from, to}, {1})) {
    EXPECT_EQ(path, Points{from.middle()});
  }
}

TEST(AdjacentGate, EachOtherStepWins)
{
  // The left cone at 4 m is missing.
  const TwoCones from{{0.0, 1.75}, {0.0, -1.75}};
  const TwoCones adjacent{from.left, {4.0, -1.75}};
  for (const auto & path : chains_along_x({from, adjacent})) {
    ASSERT_EQ(path, (Points{{0.0, 0.0}, {2.0, 0.0}}));
  }
  // As a normal step, as a bridge, and past the cone at 4 m.
  for (const double ahead : {3.9, 7.9, 9.0}) {
    SCOPED_TRACE(ahead);
    const TwoCones gate{{ahead, 1.75}, {ahead, -1.75}};
    for (const auto & path : chains_along_x({from, adjacent, gate})) {
      ASSERT_EQ(path.size(), ahead > 8.0 ? 3u : 2u);
      EXPECT_EQ(path.back(), gate.middle());
      EXPECT_NEAR(path[1].y, 0.0, 1e-9);
    }
  }
}

// A straight lane with one pair that ends the path, as a start gate cone and a lane cone do.
struct DeadEnd
{
  // The gate before the dead end is this far along the lane.
  double after = 3.0;
  double step = 2.0;
  double turn_deg = 45.0;
  Points points{{0.0, 0.0}};
  PairList pairs{pair({0.0, 1.0}, 3.5)};

  double length() const { return after + step; }
  void add_gate(double x, double y = 0.0)
  {
    points.push_back({x, y});
    pairs.emplace_back(pair({0.0, 1.0}, 3.5));
  }
  // The pair turns 48 degrees, so no bridge leaves it.
  Point add_dead_end(double turn)
  {
    points.push_back({after + step * std::cos(radians(turn)), -step * std::sin(radians(turn))});
    pairs.emplace_back(pair({std::sin(radians(48.0)), std::cos(radians(48.0))}, 3.5));
    return points.back();
  }
  // The gates up to the dead end, at most 4 m apart.
  void build()
  {
    const int steps = static_cast<int>(std::ceil(after / 4.0));
    for (int i = 1; i <= steps; ++i) {
      add_gate(after * i / steps);
    }
    add_dead_end(turn_deg);
  }
  Points path() const
  {
    auto builder = make_builder();
    return builder.constrained_greedy(points, 0, Pairs{pairs}, 0.0);
  }
};

TEST(Retry, AShortPathTakesTheStepThatItDidNotTake)
{
  DeadEnd lane;
  lane.build();
  const Point dead_end = lane.points.back();
  EXPECT_EQ(lane.path(), (Points{{0.0, 0.0}, {3.0, 0.0}, dead_end}));
  for (int i = 1; i <= 6; ++i) {
    lane.add_gate(lane.after + 3.95 * i);
  }
  const auto path = lane.path();
  // It also goes on after 15 m.
  ASSERT_EQ(path.size(), 8u);
  EXPECT_EQ(path.back(), lane.points.back());
  EXPECT_EQ(std::ranges::find(path, dead_end), path.end());
  // Without pairs, the path has no lean that shows a dead end.
  auto builder = make_builder();
  EXPECT_EQ(builder.constrained_greedy(lane.points, 0, std::nullopt, 0.0).at(2), dead_end);
}

TEST(Retry, APathOf15MetersStays)
{
  for (const auto & [length, retried] : {std::pair{14.9, true}, {15.1, false}}) {
    SCOPED_TRACE(length);
    DeadEnd lane{.after = length - 2.0};
    lane.build();
    const Point dead_end = lane.points.back();
    lane.add_gate(lane.after + 3.95);
    lane.add_gate(lane.after + 7.9);
    EXPECT_EQ(lane.path().back() == dead_end, !retried);
  }
}

TEST(Retry, TheOtherPathIsAtLeast2MetersLonger)
{
  for (const auto & [longer, retried] : {std::pair{2.1, true}, {1.9, false}}) {
    SCOPED_TRACE(longer);
    DeadEnd lane{.step = 2.5, .turn_deg = 40.0};
    lane.build();
    const Point dead_end = lane.points.back();
    lane.add_gate(lane.after + 3.95);
    lane.add_gate(lane.length() + longer);
    EXPECT_EQ(lane.path().back() == dead_end, !retried);
  }
}

TEST(Retry, TheOtherStepTurnsLessThanTwoTimesTheSharpestTurnOfThePath)
{
  // The dead end turns 20 degrees.
  for (const auto & [turn_deg, retried] : {std::pair{39.0, true}, {41.0, false}}) {
    SCOPED_TRACE(turn_deg);
    DeadEnd lane{.step = 2.5, .turn_deg = 20.0};
    lane.build();
    const Point dead_end = lane.points.back();
    const double x = lane.after + 3.9 * std::cos(radians(turn_deg));
    const double y = 3.9 * std::sin(radians(turn_deg));
    for (int i = 0; i < 3; ++i) {
      lane.add_gate(x + 3.9 * i, y);
    }
    EXPECT_EQ(lane.path().back() == dead_end, !retried);
  }
}

TEST(Retry, NoStepIsLongerThan5Meters)
{
  for (const auto & [step, retried] : {std::pair{4.9, true}, {5.1, false}}) {
    SCOPED_TRACE(step);
    // The first step of the other path, and a later one.
    for (const double first : {step, 3.95}) {
      DeadEnd lane{.step = first == step ? 2.5 : 2.0};
      lane.build();
      const Point dead_end = lane.points.back();
      lane.add_gate(lane.after + first);
      lane.add_gate(lane.after + first + step);
      EXPECT_EQ(lane.path().back() == dead_end, !retried);
    }
  }
}

TEST(Retry, ThePathChangesAsLateAsPossible)
{
  DeadEnd lane;
  lane.build();
  for (int i = 1; i <= 4; ++i) {
    lane.add_gate(lane.after + 3.95 * i);
    // A second lane that leaves the first one at the start.
    lane.add_gate(3.6 * i, 1.2);
  }
  const auto path = lane.path();
  EXPECT_EQ(path.at(1), (Point{3.0, 0.0}));
  EXPECT_EQ(path.back(), (Point{lane.after + 15.8, 0.0}));
}

TEST(Retry, ThereAreAtMost50Retries)
{
  // The dead ends have a better score than the lane, so the lane comes last.
  for (const auto & [dead_ends, retried] : {std::pair{49, true}, {50, false}}) {
    SCOPED_TRACE(dead_ends);
    DeadEnd lane{.turn_deg = 42.0};
    lane.build();
    for (int i = 1; i <= dead_ends; ++i) {
      lane.add_dead_end(42.0 + 0.05 * i);
    }
    lane.add_gate(lane.after + 3.95);
    lane.add_gate(lane.after + 7.9);
    EXPECT_EQ(lane.path().back() == lane.points.back(), retried);
  }
}

TEST(SparseGates, ColoredSparseBoundariesMatchUncolored)
{
  auto builder = make_builder();
  ConeMap left;
  ConeMap right;
  std::vector<double> gates;
  for (int i = 0; i < 6; ++i) {
    gates.push_back(kSparseSpacing * i);
    left[i] = {kSparseSpacing * i, kSparseWidth / 2.0};
    right[i] = {kSparseSpacing * i, -kSparseWidth / 2.0};
  }
  set_cones(builder, left, right);
  expect_on_centerline(builder.tick(), gates);
}

TEST(Steps, LongStepsAreSplitEvenly)
{
  EXPECT_TRUE(split_long_steps({}).empty());
  EXPECT_EQ(split_long_steps(Points{{1.0, 2.0}}), (Points{{1.0, 2.0}}));
  EXPECT_EQ(
    split_long_steps(Points{{0.0, 0.0}, {1.5, 0.0}, {4.5, 0.0}}),
    (Points{{0.0, 0.0}, {1.5, 0.0}, {3.0, 0.0}, {4.5, 0.0}}));
  const auto split = split_long_steps(Points{{0.0, 0.0}, {0.0, -3.2}});
  ASSERT_EQ(split.size(), 4u);
  EXPECT_NEAR(split[1].y, -3.2 / 3.0, 1e-12);
  EXPECT_NEAR(split[2].y, -6.4 / 3.0, 1e-12);
  EXPECT_THROW(
    split_long_steps(Points{{0.0, 0.0}, {std::numeric_limits<double>::infinity(), 0.0}}),
    std::invalid_argument);
}

TEST(Steps, LapLongPathEndsBeforeReturningToTheCar)
{
  for (const char * algorithm : {"constrained_greedy", "fixed_width_beam_search"}) {
    for (const double radius : {10.0, 4.5}) {
      Options setup;
      setup.config.chaining_alg = algorithm;
      setup.config.beam_depth = 200;
      setup.x = radius;
      setup.yaw = kPi / 2.0;
      auto builder = make_builder(setup);
      ConeMap left;
      ConeMap right;
      for (int i = 0; i < 32; ++i) {
        const double angle = 2.0 * kPi * i / 32;
        left[i] = {(radius - 1.75) * std::cos(angle), (radius - 1.75) * std::sin(angle)};
        right[i] = {(radius + 1.75) * std::cos(angle), (radius + 1.75) * std::sin(angle)};
      }
      set_cones(builder, left, right);
      const auto path = builder.tick();
      ASSERT_FALSE(path.empty());
      double travelled = 0.0;
      for (std::size_t i = 1; i < path.size(); ++i) {
        travelled += python_dist(path[i - 1], path[i]);
        if (travelled > 16.0) {
          EXPECT_GE(python_dist(path[i], path[0]), 4.0);
        }
      }
      EXPECT_GT(travelled, 0.75 * 2.0 * kPi * radius);
      EXPECT_LT(python_dist(path.back(), path.front()), 6.0);
    }
  }
}

TEST(Steps, EndBeforeLoopCutsWhereThePathReturns)
{
  const auto builder = make_builder();
  const Points square{{0.0, 0.0}, {5.0, 0.0}, {5.0, 5.0}, {0.0, 5.0}, {0.0, 3.5}, {0.0, 1.0}};
  const Points first_four(square.begin(), square.begin() + 4);
  EXPECT_EQ(builder.end_before_loop(square), first_four);
  EXPECT_EQ(builder.end_before_loop(first_four), first_four);
}

TEST(Graph, PathStaysBetweenConesAndAdvancesForward)
{
  Options setup;
  setup.config.pairing_strategy = "boundary_graph";
  auto builder = make_builder(setup);
  Points cones;
  for (int x = -4; x < 25; x += 2) {
    cones.push_back({static_cast<double>(x), -1.75});
    cones.push_back({static_cast<double>(x), 1.75});
  }
  set_cones(builder, {}, {}, unknown_in_order(cones));
  const auto path = builder.tick();
  ASSERT_GE(path.size(), 10u);
  for (std::size_t i = 0; i < path.size(); ++i) {
    EXPECT_LT(std::fabs(path[i].y), 1e-6);
    if (i > 0) {
      EXPECT_GT(path[i].x - path[i - 1].x, 0.0);
      EXPECT_LE(python_dist(path[i], path[i - 1]), 4.0);
    }
  }
  // Without odometry, or with fewer than four cones, there is no path.
  setup.have_odom = false;
  auto blind = make_builder(setup);
  set_cones(blind, {}, {}, unknown_in_order(cones));
  EXPECT_TRUE(blind.tick().empty());
  set_cones(builder, {}, {}, unknown_in_order({cones[0], cones[1], cones[2]}));
  EXPECT_TRUE(builder.tick().empty());
}

TEST(Graph, DisconnectedSectionIsNotJoinedByALongJump)
{
  Options setup;
  setup.config.pairing_strategy = "boundary_graph";
  auto builder = make_builder(setup);
  Points cones;
  for (const double x : {0.0, 2.0, 4.0, 20.0, 22.0, 24.0}) {
    cones.push_back({x, -1.75});
    cones.push_back({x, 1.75});
  }
  set_cones(builder, {}, {}, unknown_in_order(cones));
  const auto path = builder.tick();
  ASSERT_GE(path.size(), 2u);
  for (const auto & point : path) {
    EXPECT_LE(point.x, 4.0);
  }
}

TEST(Graph, CurvedCorridorFollowsForward)
{
  Options setup;
  setup.config.pairing_strategy = "boundary_graph";
  setup.x = 12.0;
  setup.yaw = kPi / 2.0;
  auto builder = make_builder(setup);
  Points cones;
  for (int i = 0; -0.4 + 0.15 * i < 1.61; ++i) {
    const double angle = -0.4 + 0.15 * i;
    for (const double radius : {10.25, 13.75}) {
      cones.push_back({radius * std::cos(angle), radius * std::sin(angle)});
    }
  }
  set_cones(builder, {}, {}, unknown_in_order(cones));
  const auto path = builder.tick();
  ASSERT_GE(path.size(), 5u);
  double previous = -kPi;
  for (const auto & point : path) {
    EXPECT_LT(std::fabs(std::hypot(point.x, point.y) - 12.0), 0.2);
    const double angle = std::atan2(point.y, point.x);
    EXPECT_GT(angle, previous);
    previous = angle;
  }
}

// The boundary_graph path between uncolored cones at y = 1.75 m (left) and y = -1.75 m (right),
// for a car on the x axis. Full gates each 2 m, and the diagonals between them, give a path point
// on each meter.
Points graph_path(
  Options setup, const std::vector<double> & left, const std::vector<double> & right)
{
  setup.config.pairing_strategy = "boundary_graph";
  auto builder = make_builder(setup);
  Points cones;
  for (const double x : left) {
    cones.push_back({x, 1.75});
  }
  for (const double x : right) {
    cones.push_back({x, -1.75});
  }
  set_cones(builder, {}, {}, unknown_in_order(cones));
  return builder.tick();
}

Points meters(int first, int last, double y = 0.0)
{
  Points points;
  for (int x = first; x <= last; ++x) {
    points.push_back({static_cast<double>(x), y});
  }
  return points;
}

TEST(Graph, EachLimitEndsTheRoute)
{
  const std::vector<double> gates{0.0, 2.0, 4.0, 6.0, 8.0, 10.0};
  EXPECT_EQ(graph_path(Options{}, gates, gates), meters(0, 10));
  Options horizon;
  horizon.config.planning_horizon_m = 5.0;
  EXPECT_EQ(graph_path(horizon, gates, gates), meters(0, 5));
  Options cap;
  cap.config.max_points = 4;
  EXPECT_EQ(graph_path(cap, gates, gates), meters(0, 3));
  // From x = 2 m the points are 1 m apart, not 0.5 m.
  Options gap;
  gap.config.max_path_gap_m = 0.8;
  const std::vector<double> sparser{0.0, 1.0, 2.0, 4.0, 6.0};
  EXPECT_EQ(
    graph_path(gap, sparser, sparser),
    (Points{{0.0, 0.0}, {0.5, 0.0}, {1.0, 0.0}, {1.5, 0.0}, {2.0, 0.0}}));
}

TEST(Graph, RouteMustBeAheadAndInsideTheTurnLimit)
{
  const std::vector<double> gates{0.0, 2.0, 4.0};
  EXPECT_EQ(graph_path(at(3.0, 0.0, 0.0), gates, gates), meters(3, 4));
  EXPECT_TRUE(graph_path(at(6.0, 0.0, 0.0), gates, gates).empty());
  // The default max_path_turn_deg is 60.
  EXPECT_EQ(graph_path(at(0.0, 0.0, radians(55.0)), gates, gates), meters(0, 4));
  EXPECT_TRUE(graph_path(at(0.0, 0.0, radians(65.0)), gates, gates).empty());
}

TEST(Graph, RouteDoesNotEndOnABoundary)
{
  // The left cones at x = 2 m and x = 8 m are neighbors on one boundary, not a gate.
  EXPECT_EQ(graph_path(Options{}, {0.0, 2.0, 8.0}, {0.0, 2.0}), meters(0, 2));
}

TEST(Graph, LongRouteBeatsANearerDeadEnd)
{
  // Two lanes share the cones at y = 1.75 m. The car is 0.3 m nearer to the center of the right
  // lane, but that lane has only two gates.
  Options setup = at(0.0, 1.6, 0.0);
  setup.config.pairing_strategy = "boundary_graph";
  auto builder = make_builder(setup);
  Points cones{{0.0, -1.75}, {2.0, -1.75}};
  for (int i = 0; i < 6; ++i) {
    cones.push_back({2.0 * i, 1.75});
    cones.push_back({2.0 * i, 5.25});
  }
  set_cones(builder, {}, {}, unknown_in_order(cones));
  EXPECT_EQ(builder.tick(), meters(0, 10, 3.5));
}

TEST(Cones, RepeatedIdKeepsItsFirstPlaceAndLastPosition)
{
  auto builder = make_builder();
  const std::vector<ConeObservation> observations{
    {ConeSide::kLeft, 4, 0.0, 0.0},  {ConeSide::kUnknown, 4, 9.0, 9.0},
    {ConeSide::kLeft, 1, 1.0, 0.0},  {ConeSide::kLeft, 4, 2.0, 0.0},
    {ConeSide::kRight, 4, 3.0, 0.0}, {ConeSide::kLeft, 4, 5.0, 0.0}};
  builder.cones(observations);
  ASSERT_EQ(builder.left_cones().size(), 2u);
  EXPECT_EQ(builder.left_cones()[0].id, 4);
  EXPECT_EQ(builder.left_cones()[0].position, (Point{5.0, 0.0}));
  EXPECT_EQ(builder.left_cones()[1].id, 1);
  ASSERT_EQ(builder.right_cones().size(), 1u);
  ASSERT_EQ(builder.unknown_cones().size(), 1u);
  builder.cones({});
  EXPECT_TRUE(builder.left_cones().empty());
  const std::vector<ConeObservation> bad{{static_cast<ConeSide>(7), 0, 0.0, 0.0}};
  EXPECT_THROW(builder.cones(bad), std::invalid_argument);
}

TEST(Cones, BadSideLeavesTheMapUnchanged)
{
  auto builder = make_builder();
  set_cones(builder, {{0, {0.0, 1.75}}, {1, {3.0, 1.75}}}, {{2, {0.0, -1.75}}, {3, {3.0, -1.75}}});
  const auto before = builder.tick();
  ASSERT_FALSE(before.empty());
  const std::vector<ConeObservation> bad{
    {ConeSide::kLeft, 9, 50.0, 50.0}, {static_cast<ConeSide>(3), 0, 0.0, 0.0}};
  EXPECT_THROW(builder.cones(bad), std::invalid_argument);
  ASSERT_EQ(builder.left_cones().size(), 2u);
  EXPECT_EQ(builder.left_cones()[0].id, 0);
  EXPECT_EQ(builder.right_cones().size(), 2u);
  EXPECT_EQ(builder.tick(), before);
}

TEST(Cones, NewConesReplaceTheCachedCandidates)
{
  auto builder = make_builder();
  set_cones(builder, {{0, {0.0, 1.75}}}, {{1, {0.0, -1.75}}}, {{2, {30.0, 0.0}}});
  ASSERT_EQ(builder.boundary_candidates().midpoints, (Points{{0.0, 0.0}}));
  EXPECT_EQ(builder.boundary_candidates().midpoints, (Points{{0.0, 0.0}}));
  set_cones(builder, {{0, {5.0, 1.75}}}, {{1, {5.0, -1.75}}}, {{2, {30.0, 0.0}}});
  EXPECT_EQ(builder.boundary_candidates().midpoints, (Points{{5.0, 0.0}}));
  set_cones(builder, {{0, {5.0, 1.75}}}, {{1, {5.0, -1.75}}});
  EXPECT_TRUE(builder.boundary_candidates().midpoints.empty());
}

TEST(Config, DefaultsAreTheDocumentedOnes)
{
  const TrackBuilderConfig config;
  EXPECT_EQ(config.frame_id, "map");
  EXPECT_EQ(config.publish_hz, 5.0);
  EXPECT_EQ(config.max_points, 200);
  EXPECT_EQ(config.pairing_strategy, "boundary");
  EXPECT_EQ(config.cone_topic, "/lhr/sensor/cones_detected");
  EXPECT_EQ(config.track_width, 3.5);
  EXPECT_EQ(config.track_width_tolerance, 1.0);
  EXPECT_EQ(config.planning_horizon_m, 30.0);
  EXPECT_EQ(config.max_path_gap_m, 4.0);
  EXPECT_EQ(config.max_path_turn_deg, 60.0);
  EXPECT_TRUE(config.boundary_use_color);
  EXPECT_EQ(config.chaining_alg, "constrained_greedy");
  EXPECT_EQ(config.min_step_m, 0.3);
  EXPECT_EQ(config.max_step_m, 4.0);
  EXPECT_EQ(config.max_turn_deg, 70.0);
  EXPECT_EQ(config.distance_weight, 1.0);
  EXPECT_EQ(config.heading_weight, 1.0);
  EXPECT_EQ(config.beam_width, 3);
  EXPECT_EQ(config.beam_depth, 10);
}

TEST(Config, InvalidSettingsAreRefused)
{
  const auto refused = [](auto && change) {
    TrackBuilderConfig config;
    change(config);
    EXPECT_THROW(TrackBuilderCore{config}, std::invalid_argument);
  };
  refused([](auto & c) { c.min_step_m = std::numeric_limits<double>::quiet_NaN(); });
  refused([](auto & c) { c.distance_weight = std::numeric_limits<double>::quiet_NaN(); });
  refused([](auto & c) { c.heading_weight = std::numeric_limits<double>::infinity(); });
  refused([](auto & c) { c.min_step_m = 4.0; });
  refused([](auto & c) { c.min_step_m = -0.1; });
  refused([](auto & c) { c.max_turn_deg = 0.0; });
  refused([](auto & c) { c.max_turn_deg = 180.5; });
  refused([](auto & c) { c.distance_weight = -1.0; });
  refused([](auto & c) {
    c.distance_weight = 0.0;
    c.heading_weight = 0.0;
  });
  refused([](auto & c) { c.beam_width = 0; });
  refused([](auto & c) { c.beam_depth = -2; });
  refused([](auto & c) { c.pairing_strategy = "closest"; });
  refused([](auto & c) { c.chaining_alg = "spiral"; });
}

TEST(Config, EveryNonFiniteParameterIsRefusedByName)
{
  using Field = double TrackBuilderConfig::*;
  const std::vector<std::pair<std::string, Field>> fields{
    {"publish_hz", &TrackBuilderConfig::publish_hz},
    {"track_width", &TrackBuilderConfig::track_width},
    {"track_width_tolerance", &TrackBuilderConfig::track_width_tolerance},
    {"planning_horizon_m", &TrackBuilderConfig::planning_horizon_m},
    {"max_path_gap_m", &TrackBuilderConfig::max_path_gap_m},
    {"max_path_turn_deg", &TrackBuilderConfig::max_path_turn_deg},
    {"min_step_m", &TrackBuilderConfig::min_step_m},
    {"max_step_m", &TrackBuilderConfig::max_step_m},
    {"max_turn_deg", &TrackBuilderConfig::max_turn_deg},
    {"distance_weight", &TrackBuilderConfig::distance_weight},
    {"heading_weight", &TrackBuilderConfig::heading_weight}};
  constexpr double kInf = std::numeric_limits<double>::infinity();
  for (const auto & [name, field] : fields) {
    for (const double value : {std::numeric_limits<double>::quiet_NaN(), kInf, -kInf}) {
      TrackBuilderConfig config;
      config.*field = value;
      std::string message;
      try {
        const TrackBuilderCore builder(config);
      } catch (const std::invalid_argument & error) {
        message = error.what();
      }
      EXPECT_EQ(message, "Set " + name + " to a finite value.") << value;
    }
  }
}

TEST(NonFiniteOdometry, EveryStrategyGivesNoPathUntilAFinitePose)
{
  constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
  constexpr double kInf = std::numeric_limits<double>::infinity();
  for (const char * strategy : {"boundary", "boundary_graph", "nearest", "classified"}) {
    Options setup;
    setup.config.pairing_strategy = strategy;
    auto builder = make_builder(setup);
    ConeMap left;
    ConeMap right;
    for (std::int32_t i = 0; i < 6; ++i) {
      left[i] = {3.0 * i, 1.75};
      right[i] = {3.0 * i, -1.75};
    }
    set_cones(builder, left, right);
    const auto want = builder.tick();
    EXPECT_GT(want.size(), 3u) << strategy;
    for (const auto & bad : std::vector<std::array<double, 3>>{
           {kNan, kNan, kNan},
           {kNan, 0.0, 0.0},
           {0.0, kInf, 0.0},
           {-kInf, 0.0, 0.0},
           {0.0, 0.0, kNan}}) {
      builder.odom(bad[0], bad[1], bad[2]);
      EXPECT_FALSE(builder.odom_finite());
      EXPECT_TRUE(builder.tick().empty()) << strategy;
    }
    builder.odom(0.0, 0.0, 0.0);
    EXPECT_TRUE(builder.odom_finite());
    EXPECT_EQ(builder.tick(), want) << strategy;
  }
}

TEST(Classified, PairsEachConeAtMostOnce)
{
  const Points left{{0.0, 1.75}, {2.0, 1.75}, {4.0, 1.75}};
  const Points right{{0.0, -1.75}, {2.0, -1.75}, {4.0, -1.75}};
  EXPECT_EQ(
    pair_classified_cones(left, right, 3.5, 1.0), (Points{{0.0, 0.0}, {2.0, 0.0}, {4.0, 0.0}}));
}

TEST(Classified, IgnoresUnmatchedPartialBoundaryCones)
{
  const Points left{{0.0, 1.75}, {2.0, 1.75}, {20.0, 1.75}};
  const Points right{{0.0, -1.75}, {2.0, -1.75}};
  EXPECT_EQ(pair_classified_cones(left, right, 3.5, 1.0), (Points{{0.0, 0.0}, {2.0, 0.0}}));
}

TEST(Classified, WidthGateRejectsImplausiblePair)
{
  EXPECT_TRUE(pair_classified_cones(Points{{0.0, 1.75}}, Points{{0.0, -8.0}}, 3.5, 1.0).empty());
}

TEST(Classified, WidthGateIncludesBothLimits)
{
  for (const auto & [width, pairs] :
       {std::pair{2.4, 0U}, std::pair{2.5, 1U}, std::pair{4.5, 1U}, std::pair{4.6, 0U}}) {
    EXPECT_EQ(
      pair_classified_cones(Points{{0.0, width}}, Points{{0.0, 0.0}}, 3.5, 1.0).size(), pairs)
      << width;
  }
}

TEST(Classified, EmptyBoundaryHasNoCenterline)
{
  EXPECT_TRUE(pair_classified_cones({}, Points{{0.0, 0.0}}, 3.5, 1.0).empty());
  EXPECT_THROW(
    pair_classified_cones(
      Points{{0.0, 0.0}}, Points{{0.0, 3.5}}, std::numeric_limits<double>::quiet_NaN(), 1.0),
    std::invalid_argument);
}

TEST(PythonMath, HypotHandlesZerosNansInfinitiesAndExtremes)
{
  EXPECT_EQ(python_hypot(3.0, 4.0), 5.0);
  EXPECT_EQ(python_hypot(-3.0, 0.0), 3.0);
  EXPECT_EQ(python_hypot(0.0, 0.0), 0.0);
  EXPECT_TRUE(std::isnan(python_hypot(std::numeric_limits<double>::quiet_NaN(), 1.0)));
  EXPECT_EQ(
    python_hypot(std::numeric_limits<double>::quiet_NaN(), std::numeric_limits<double>::infinity()),
    std::numeric_limits<double>::infinity());
  const double tiny = std::numeric_limits<double>::denorm_min();
  EXPECT_EQ(python_hypot(3.0 * tiny, 4.0 * tiny), 5.0 * tiny);
  EXPECT_TRUE(std::isfinite(python_hypot(1e308, 1e308)));
}

TEST(PythonMath, SquareIsPow)
{
  for (const double x : {0.0, -1.5, 3.0, 1e-200, 7.123456789}) {
    EXPECT_EQ(python_square(x), std::pow(x, 2.0));
  }
}

}  // namespace
}  // namespace lhr_track_builder
