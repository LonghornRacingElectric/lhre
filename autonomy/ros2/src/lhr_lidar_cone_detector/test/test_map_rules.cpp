// When a cone enters the map, when it leaves it and when the whole map goes.

#include <gtest/gtest.h>

#include <Eigen/Geometry>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <numbers>
#include <optional>
#include <stdexcept>
#include <string>
#include <tuple>
#include <vector>

#include "lhr_lidar_cone_detector/detector.hpp"

namespace lhr_lidar_cone_detector
{
namespace
{

// A return in base_link, metres.
using Return = std::array<double, 3>;

constexpr Return kCone{8.0, 0.0, 0.2};
// The beam to this ground return passes the middle of kCone's place 0.11 m above the ground.
constexpr Return kGroundBehind{9.0, 0.0, 0.0};
constexpr std::int64_t kScanNs = 100000000;

DetectorConfig single_scans()
{
  DetectorConfig config;
  config.ground_model = "band";
  config.min_cluster_points = 1;
  config.stack_window_sec = 0.0;
  config.classify_sides = false;
  return config;
}

// A detector with its sensor 1 m above base_link, which gets one scan every 0.1 s.
class Drive
{
public:
  explicit Drive(const DetectorConfig & config = single_scans()) : core(config) {}

  int scan(const std::vector<Return> & returns, int times = 1)
  {
    std::vector<float> xyz;
    for (const auto & point : returns) {
      xyz.insert(
        xyz.end(), {static_cast<float>(point[0]), static_cast<float>(point[1]),
                    static_cast<float>(point[2] - 1.0)});
    }
    Eigen::Isometry3d mount = Eigen::Isometry3d::Identity();
    mount.translation().z() = 1.0;
    int added = 0;
    for (int i = 0; i < times; ++i) {
      stamp_ns += kScanNs;
      added += core.process(xyz, stamp_ns, mount, base_to_map);
    }
    return added;
  }

  // Puts the car at a place of map. The next scan starts there.
  void put(double x, double y) { base_to_map.translation() = Eigen::Vector3d(x, y, 0.0); }

  DetectorCore core;
  Eigen::Isometry3d base_to_map = Eigen::Isometry3d::Identity();
  std::int64_t stamp_ns = 1000000000;
};

TEST(ConeEnters, WithItsSecondSighting)
{
  Drive drive;
  EXPECT_EQ(drive.scan({kCone}), 0);
  EXPECT_TRUE(drive.core.cone_map.empty());
  EXPECT_EQ(drive.scan({{8.1, 0.0, 0.2}}), 1);
  ASSERT_EQ(drive.core.cone_map.size(), 1U);
  // Its place is the mean of both sightings.
  EXPECT_NEAR(drive.core.cone_map[0][0], 8.05, 1e-6);
  EXPECT_EQ(drive.core.cone_map[0][2], 2.0);
}

TEST(ConeEnters, WithTheSetNumberOfSightings)
{
  for (const std::int64_t sightings : {1, 2, 3, 5}) {
    auto config = single_scans();
    config.min_cone_sightings = sightings;
    Drive drive(config);
    EXPECT_EQ(drive.scan({kCone}, static_cast<int>(sightings) - 1), 0) << sightings;
    EXPECT_EQ(drive.scan({kCone}), 1) << sightings;
  }
}

TEST(ConeEnters, AfterScansWithoutAReturnBetweenItsSightings)
{
  // A far cone gives a return in some scans only. A scan without one proves nothing.
  Drive drive;
  drive.scan({kCone});
  drive.scan({}, 50);
  EXPECT_EQ(drive.scan({kCone}), 1);
}

TEST(ConeEnters, ButOneStrayReturnDoesNot)
{
  Drive drive;
  EXPECT_EQ(drive.scan({kCone}), 0);
  EXPECT_EQ(drive.scan({kGroundBehind}, 30), 0);
  // The floor showed the place empty, so a second stray return there starts from zero.
  EXPECT_EQ(drive.scan({kCone}), 0);
  EXPECT_EQ(drive.scan({kGroundBehind}, 30), 0);
  EXPECT_TRUE(drive.core.cone_map.empty());
}

TEST(ConeEnters, ButOneReturnInStackedScansDoesNot)
{
  auto config = single_scans();
  config.stack_window_sec = 0.5;
  Drive stray(config);
  stray.scan({kCone});
  // The stacked clouds repeat the return in four more scans.
  stray.scan({}, 30);
  EXPECT_TRUE(stray.core.cone_map.empty());
  Drive cone(config);
  cone.scan({kCone}, 5);
  EXPECT_TRUE(cone.core.cone_map.empty());
  // The first scan leaves the 0.5 s window here.
  EXPECT_EQ(cone.scan({kCone}), 1);
}

TEST(ConeEnters, ButTheSameScanTwiceDoesNot)
{
  Drive drive;
  drive.scan({kCone});
  drive.stamp_ns -= kScanNs;
  EXPECT_EQ(drive.scan({kCone}), 0);
}

TEST(ConeEnters, WhenANearCandidateIsNotAMapCone)
{
  // Both places are within the radius of the detection. It belongs to the nearer one, so the
  // map cone does not move and the new cone enters.
  Drive drive;
  drive.scan({kCone}, 2);
  drive.scan({{8.0, 0.7, 0.2}}, 2);
  ASSERT_EQ(drive.core.cone_map.size(), 2U);
  drive.scan({{8.0, 0.5, 0.2}});
  EXPECT_EQ(drive.core.cone_map[0][1], 0.0);
  EXPECT_LT(drive.core.cone_map[1][1], 0.7);
}

TEST(ConeLeaves, WhenBeamsPassThroughItsPlace)
{
  // A person stands in the lane for 3 s and walks away.
  Drive drive;
  drive.scan({kCone, {5.0, 2.0, 0.2}}, 30);
  ASSERT_EQ(drive.core.cone_map.size(), 2U);
  drive.scan({kGroundBehind, {5.0, 2.0, 0.2}}, 9);
  EXPECT_EQ(drive.core.cone_map.size(), 2U);
  drive.scan({kGroundBehind, {5.0, 2.0, 0.2}});
  ASSERT_EQ(drive.core.cone_map.size(), 1U);
  EXPECT_NEAR(drive.core.cone_map[0][1], 2.0, 1e-6);
}

TEST(ConeLeaves, OnlyWithAReturnFromBehindItsPlace)
{
  struct Case
  {
    std::string name;
    Return cone;
    std::vector<Return> returns;
    bool leaves;
  };
  const std::vector<Case> cases{
    {"floor behind", kCone, {kGroundBehind}, true},
    {"dropped scan", kCone, {}, false},
    {"another cone in front", kCone, {{6.0, 0.0, 0.1}}, false},
    {"the car's own nose in front", kCone, {{1.0, 0.0, 0.05}}, false},
    // The return can be the cone itself up to 0.3 m behind the middle of its place. These
    // returns are too low to be a sighting, and their beams pass the place inside the band.
    {"just behind the place", kCone, {{8.25, 0.0, 0.04}}, false},
    {"far enough behind the place", kCone, {{8.35, 0.0, 0.04}}, true},
    // The height above the place is 1 - 8 / range for a return from the floor.
    {"over the cone", kCone, {{10.1, 0.0, 0.0}}, false},
    {"through the top of the band", kCone, {{9.9, 0.0, 0.0}}, true},
    {"below the band", kCone, {{8.4, 0.0, 0.0}}, false},
    {"beside the cone", kCone, {{9.0, 0.06, 0.0}}, false},
    {"at the edge of the middle", kCone, {{9.0, 0.054, 0.0}}, true},
    {"behind the sensor", kCone, {{-9.0, 0.0, 0.0}}, false},
    {"a cone in the evidence range", {14.9, 0.0, 0.2}, {{16.5, 0.0, 0.0}}, true},
    {"a cone out of the evidence range", {15.1, 0.0, 0.2}, {{16.7, 0.0, 0.0}}, false},
    // The beams near the car point down too little to reach the floor close to it.
    {"under the field of view", {1.5, 0.0, 0.2}, {{4.5, 0.0, 0.0}, {9.0, 0.0, 0.0}}, false},
  };
  for (const auto & [name, cone, returns, leaves] : cases) {
    Drive drive;
    drive.scan({cone}, 3);
    ASSERT_EQ(drive.core.cone_map.size(), 1U) << name;
    drive.scan(returns, 200);
    EXPECT_EQ(drive.core.cone_map.empty(), leaves) << name;
  }
}

TEST(ConeLeaves, OnlyIfNoSightingComesBetween)
{
  Drive drive;
  drive.scan({kCone}, 2);
  for (int i = 0; i < 20; ++i) {
    drive.scan({kGroundBehind}, 9);
    drive.scan({kCone});
  }
  ASSERT_EQ(drive.core.cone_map.size(), 1U);
  // Scans that show nothing do not reset the count.
  drive.scan({kGroundBehind}, 9);
  drive.scan({}, 20);
  EXPECT_EQ(drive.core.cone_map.size(), 1U);
  drive.scan({kGroundBehind});
  EXPECT_TRUE(drive.core.cone_map.empty());
}

TEST(ConeLeaves, NeverWhileItsPlaceGivesReturns)
{
  // Two cones stand 0.5 m apart. Their returns make one cluster, and its detection goes to the
  // other cone. The place of the first cone is 8 cm wrong, so a beam can pass through the place
  // and miss the cone.
  constexpr Return kOther{8.0, 0.51, 0.2};
  const std::vector<Return> one_cluster{{8.0, 0.08, 0.2}, {8.0, 0.32, 0.2}, kOther};
  auto with_beam = one_cluster;
  with_beam.push_back(kGroundBehind);
  Drive drive;
  drive.scan({kCone, kOther}, 3);
  ASSERT_EQ(drive.core.cone_map.size(), 2U);
  drive.scan(with_beam, 100);
  EXPECT_EQ(drive.core.last_scan->positions.size(), 1U);
  EXPECT_EQ(drive.core.cone_map.size(), 2U);
  EXPECT_EQ(drive.core.cone_map[0][2], 3.0);
  // A scan with a return from the place, but with no beam through it, sets the count to 0.
  drive.scan({kOther, kGroundBehind}, 9);
  drive.scan(one_cluster);
  drive.scan({kOther, kGroundBehind}, 9);
  EXPECT_EQ(drive.core.cone_map.size(), 2U);
  // A return 0.32 m beside the middle of the place is from something else.
  drive.scan({{8.0, 0.32, 0.2}, kOther, kGroundBehind});
  ASSERT_EQ(drive.core.cone_map.size(), 1U);
  EXPECT_GT(drive.core.cone_map[0][1], 0.3);
}

TEST(ConeLeaves, NotWhereTheDetectorUsesNoReturn)
{
  for (const auto & [min_range, max_range, leaves] :
       {std::tuple{0.9, 25.0, true}, {8.1, 25.0, false}, {0.9, 7.9, false}}) {
    auto config = single_scans();
    config.min_range = min_range;
    config.max_range = max_range;
    Drive drive(config);
    drive.core.cone_map = {{8.0, 0.0, 3.0}};
    drive.scan({kGroundBehind}, 50);
    EXPECT_EQ(drive.core.cone_map.empty(), leaves) << min_range << " to " << max_range;
  }
}

TEST(ConeLeaves, NeverWithZeroEmptyScans)
{
  auto config = single_scans();
  config.max_empty_scans = 0;
  Drive drive(config);
  drive.scan({kCone}, 2);
  drive.scan({kGroundBehind}, 200);
  EXPECT_EQ(drive.core.cone_map.size(), 1U);
}

TEST(ConeLeaves, WithItsSideAndItsIdOnly)
{
  auto config = single_scans();
  config.classify_sides = true;
  Drive drive(config);
  auto & core = drive.core;
  // A false cone, a left cone and a right cone. The car drives until both have a side.
  drive.scan({kCone, {2.0, 1.5, 0.2}, {2.0, -1.5, 0.2}}, 2);
  EXPECT_EQ(core.cone_ids, (std::vector<std::int32_t>{0, 1, 2}));
  std::int64_t stamp = 1;
  for (const double x : {0.0, 1.0, 2.0}) {
    core.update_side_classification({drive.stamp_ns + stamp++, x, 0.0, 0.0});
  }
  ASSERT_EQ(core.cone_sides, (std::vector<int>{0, 1, -1}));
  drive.scan({kGroundBehind}, 10);
  EXPECT_EQ(core.cone_ids, (std::vector<std::int32_t>{1, 2}));
  EXPECT_EQ(core.cone_sides, (std::vector<int>{1, -1}));
  ASSERT_EQ(core.side_votes.size(), 2U);
  EXPECT_GT(core.side_votes[0], 0.0);
  EXPECT_LT(core.side_votes[1], 0.0);
  // A new cone at the old place gets a new id and no side.
  drive.scan({kCone}, 2);
  EXPECT_EQ(core.cone_ids, (std::vector<std::int32_t>{1, 2, 3}));
  EXPECT_EQ(core.cone_sides, (std::vector<int>{1, -1, 0}));
}

TEST(ConeLeaves, ByTheBeamAtItsOwnTimeInADeskewedScan)
{
  // The car drives 1 m during the scan. The last beam starts 1 m further on, so it passes
  // through the place and ends 1 m behind it. With the pose of the cloud's stamp, it would
  // end at the place.
  Drive drive;
  drive.scan({kCone}, 2);
  Eigen::Isometry3d mount = Eigen::Isometry3d::Identity();
  mount.translation().z() = 1.0;
  Eigen::Isometry3d later = Eigen::Isometry3d::Identity();
  later.translation().x() = 1.0;
  const std::vector<float> ground{8.0F, 0.0F, -1.0F};
  const auto pass = [&](DetectorCore core, bool deskewed) {
    for (int i = 1; i <= 10; ++i) {
      const std::int64_t stamp = drive.stamp_ns + i * kScanNs;
      const std::vector<double> times{static_cast<double>(stamp + kScanNs)};
      core.process(
        ground, stamp, mount, Eigen::Isometry3d::Identity(),
        deskewed ? std::optional<Deskew>(
                     Deskew{times, stamp, Eigen::Isometry3d::Identity(), stamp + kScanNs, later})
                 : std::nullopt);
    }
    return core.cone_map.size();
  };
  EXPECT_EQ(pass(drive.core, false), 1U);
  EXPECT_EQ(pass(drive.core, true), 0U);
}

TEST(ConeLeaves, ByTheHeightAboveTheFittedGround)
{
  // The road climbs 2 cm for each metre. At the cone, the beam is 0.27 m above base_link, but
  // only 0.11 m above the road.
  auto config = single_scans();
  config.ground_model = "plane";
  config.ground_fit.min_inliers = 100;
  Drive drive(config);
  std::vector<Return> road;
  for (int x = 3; x < 14; ++x) {
    for (int y = -5; y < 6; ++y) {
      // No beam of the road passes through the place itself.
      if (y != 0) {
        road.push_back({static_cast<double>(x), static_cast<double>(y), 0.02 * x});
      }
    }
  }
  auto with_cone = road;
  with_cone.push_back({8.0, 0.0, 0.36});
  drive.scan(with_cone, 2);
  ASSERT_TRUE(drive.core.last_ground.has_value() && drive.core.last_ground->valid());
  ASSERT_EQ(drive.core.cone_map.size(), 1U);
  auto with_floor = road;
  with_floor.push_back({9.0, 0.0, 0.18});
  drive.scan(with_floor, 10);
  EXPECT_TRUE(drive.core.cone_map.empty());
}

TEST(OldCone, IsOneThatTheCarDidNotSeeFor30Metres)
{
  Drive drive;
  drive.scan({kCone}, 2);
  // 15 m away and back in steps of 0.5 m, with no scan that sees the cone.
  const auto drive_30_metres = [&drive] {
    for (int step = 1; step <= 60; ++step) {
      drive.put(0.0, 0.5 * (step <= 30 ? step : 60 - step));
      drive.scan({});
    }
  };
  drive_30_metres();
  EXPECT_EQ(drive.core.cone_map.size(), 1U);
  // A sighting starts the distance again.
  drive.scan({kCone});
  drive_30_metres();
  EXPECT_EQ(drive.core.cone_map.size(), 1U);
  drive.put(0.0, 1.0);
  drive.scan({});
  EXPECT_TRUE(drive.core.cone_map.empty());
}

TEST(OldCone, IsNoNewConeAfterALongDrive)
{
  Drive drive;
  drive.put(100.0, 0.0);
  drive.scan({kCone});
  drive.scan({});
  EXPECT_EQ(drive.scan({kCone}), 1);
  drive.scan({});
  EXPECT_EQ(drive.core.cone_map.size(), 1U);
}

TEST(OldCone, LeavesWhenTheCarComesNearAndDoesNotSeeIt)
{
  Drive drive;
  drive.scan({kCone}, 2);
  // The far part of the map stays, so the path of a known track can be a closed loop.
  for (const double y : {100.0, 50.0, 15.1}) {
    drive.put(8.0, y);
    drive.scan({}, 20);
    EXPECT_EQ(drive.core.cone_map.size(), 1U) << y;
  }
  drive.put(8.0, 14.9);
  drive.scan({});
  EXPECT_TRUE(drive.core.cone_map.empty());
  EXPECT_TRUE(drive.core.cone_ids.empty());
}

TEST(OldCone, NeverIsOneInFrontOfACarThatWaits)
{
  // The pose has noise of 0.9 m for 200 s. That is 1800 m of steps, but no driving.
  Drive drive;
  drive.scan({kCone}, 2);
  for (int i = 0; i < 1000; ++i) {
    drive.put(0.9, 0.0);
    drive.scan({});
    drive.put(0.0, 0.0);
    drive.scan({});
  }
  EXPECT_EQ(drive.core.cone_map.size(), 1U);
}

TEST(OldCone, GoesToItsNewPlaceWithItsNextSighting)
{
  auto config = single_scans();
  config.classify_sides = true;
  Drive drive(config);
  auto & core = drive.core;
  drive.scan({{2.0, 1.5, 0.2}}, 50);
  std::int64_t stamp = 1;
  for (const double x : {0.0, 1.0, 2.0}) {
    core.update_side_classification({drive.stamp_ns + stamp++, x, 0.0, 0.0});
  }
  ASSERT_EQ(core.cone_sides, std::vector<int>{1});
  // A cone that is not old moves by a part of the step only, because its place is a mean.
  drive.scan({{2.0, 2.01, 0.2}});
  ASSERT_EQ(core.cone_map.size(), 1U);
  EXPECT_NEAR(core.cone_map[0][1], 1.51, 1e-3);
  drive.put(100.0, 0.0);
  drive.scan({});
  drive.put(0.0, 0.0);
  drive.scan({{2.0, 2.01, 0.2}});
  ASSERT_EQ(core.cone_map.size(), 1U);
  EXPECT_NEAR(core.cone_map[0][1], 2.01, 1e-6);
  // The drift can put the other side of the lane here, so the side and the id do not stay.
  EXPECT_EQ(core.cone_ids, std::vector<std::int32_t>{1});
  EXPECT_EQ(core.cone_sides, std::vector<int>{0});
  // The next sightings make a mean again.
  drive.scan({{2.0, 2.21, 0.2}});
  EXPECT_NEAR(core.cone_map[0][1], 2.11, 1e-6);
  EXPECT_EQ(core.cone_ids, std::vector<std::int32_t>{1});
}

TEST(OldCone, KeepsItsIdWhenItIsStillAtItsPlace)
{
  // The colors and the sides belong to the id. So a lap with no drift must not change it.
  for (const double error : {0.0, 0.29, 0.31}) {
    Drive drive;
    drive.scan({kCone}, 9);
    drive.put(100.0, 0.0);
    drive.scan({});
    drive.put(0.0, 0.0);
    drive.scan({{kCone[0], kCone[1] + error, kCone[2]}});
    ASSERT_EQ(drive.core.cone_map.size(), 1U);
    const bool same = error < 0.3;
    EXPECT_EQ(drive.core.cone_ids, std::vector<std::int32_t>{same ? 0 : 1}) << error;
    const double mean = same ? error / 10.0 : error;
    EXPECT_NEAR(drive.core.cone_map[0][1], kCone[1] + mean, 1e-6);
  }
}

TEST(MapClears, OnAMissionResetOnly)
{
  Drive drive;
  auto & core = drive.core;
  EXPECT_FALSE(core.observe_mission("OFF"));
  drive.scan({kCone, {5.0, 2.0, 0.2}}, 2);
  for (const auto * state : {"OFF", "READY", "DRIVING", "FINISHED", "EMERGENCY"}) {
    EXPECT_FALSE(core.observe_mission(state)) << state;
    EXPECT_EQ(core.cone_map.size(), 2U);
  }
  EXPECT_TRUE(core.observe_mission("OFF"));
  EXPECT_TRUE(core.cone_map.empty());
  EXPECT_TRUE(core.cone_ids.empty());
  EXPECT_TRUE(core.cone_sides.empty());
  EXPECT_EQ(core.history_size(), 0U);
  // OFF again is no new reset.
  EXPECT_EQ(drive.scan({kCone}, 2), 1);
  EXPECT_FALSE(core.observe_mission("OFF"));
  // No id comes back, so no consumer can mix a new cone with an old one.
  EXPECT_EQ(core.cone_ids, std::vector<std::int32_t>{2});
}

TEST(MapClears, OnANewSelectionOnly)
{
  Drive drive;
  auto & core = drive.core;
  drive.scan({kCone}, 2);
  // What was selected before this node started is not new, and neither is a repeat.
  for (const auto * mission : {"autocross", "autocross", ""}) {
    EXPECT_FALSE(core.observe_selection(mission)) << mission;
    EXPECT_EQ(core.cone_map.size(), 1U);
  }
  EXPECT_TRUE(core.observe_selection("autocross"));
  EXPECT_TRUE(core.cone_map.empty());
  EXPECT_EQ(core.history_size(), 0U);
  EXPECT_EQ(drive.scan({kCone}, 2), 1);
  EXPECT_FALSE(core.observe_selection("autocross"));
  EXPECT_EQ(core.cone_map.size(), 1U);
  EXPECT_TRUE(core.observe_selection("skidpad"));
  EXPECT_TRUE(core.cone_map.empty());
}

TEST(MapClears, WithoutItsCandidates)
{
  Drive drive;
  drive.scan({kCone});
  drive.core.clear();
  EXPECT_EQ(drive.scan({kCone}), 0);
}

TEST(MapClears, AndTakesTheSameScanAgain)
{
  Drive drive;
  drive.scan({kCone}, 2);
  drive.core.clear();
  EXPECT_FALSE(drive.core.last_scan_ns.has_value());
  drive.stamp_ns -= kScanNs;
  EXPECT_EQ(drive.scan({kCone}, 2), 1);
}

constexpr double kInfinity = std::numeric_limits<double>::infinity();
constexpr double kNaN = std::numeric_limits<double>::quiet_NaN();

// Whether the second of two odometry messages clears the map.
bool jumps(const OdometrySample & first, const OdometrySample & second)
{
  Drive drive;
  drive.scan({kCone}, 2);
  EXPECT_FALSE(drive.core.observe_odometry(first));
  const bool cleared = drive.core.observe_odometry(second);
  EXPECT_EQ(drive.core.cone_map.empty(), cleared);
  return cleared;
}

TEST(MapClears, WhenTheOdometryMovesMoreThanItsSpeedExplains)
{
  constexpr std::int64_t dt = 20000000;
  // At rest: the limits are 0.3 m and 0.1 rad.
  EXPECT_FALSE(jumps({0, 1, 2, 0, 0, 0}, {dt, 1.29, 2, 0, 0, 0}));
  EXPECT_TRUE(jumps({0, 1, 2, 0, 0, 0}, {dt, 1, 1.69, 0, 0, 0}));
  EXPECT_FALSE(jumps({0, 1, 2, 0.5, 0, 0}, {dt, 1, 2, 0.41, 0, 0}));
  EXPECT_TRUE(jumps({0, 1, 2, 0.5, 0, 0}, {dt, 1, 2, 0.39, 0, 0}));
  // Across the wrap of the yaw.
  const double pi = std::numbers::pi;
  EXPECT_FALSE(jumps({0, 0, 0, pi - 0.04, 0, 0}, {dt, 0, 0, 0.04 - pi, 0, 0}));
  EXPECT_TRUE(jumps({0, 0, 0, pi - 0.06, 0, 0}, {dt, 0, 0, 0.06 - pi, 0, 0}));
  // At 20 m/s and 2 rad/s, in either direction and with the speed of either message.
  EXPECT_FALSE(jumps({0, 0, 0, 0, 20, 2}, {dt, 0.4, 0, 0.04, 20, 2}));
  EXPECT_FALSE(jumps({0, 0, 0, 0, -20, -2}, {dt, -0.69, 0, -0.13, 0, 0}));
  EXPECT_TRUE(jumps({0, 0, 0, 0, 20, 2}, {dt, 0.71, 0, 0, 20, 2}));
}

TEST(MapClears, WhenTheFilterStartsAgainAtItsOrigin)
{
  // The EKF node restarts 40 m into the run and is back after 3 s. Its speed would explain
  // 15 m of motion in that time.
  EXPECT_TRUE(jumps({0, 10, 0, 0, 5, 0}, {3000000000, 0, 0, 0, 5, 0}));
  // A gap of 0.4 s in the messages of a moving car is no jump.
  EXPECT_FALSE(jumps({0, 10, 0, 0, 5, 0}, {400000000, 12, 0, 0, 5, 0}));
  // The clock went back, so no time explains any motion.
  EXPECT_FALSE(jumps({3000000000, 10, 0, 0, 5, 0}, {0, 10.2, 0, 0, 5, 0}));
  EXPECT_TRUE(jumps({3000000000, 10, 0, 0, 5, 0}, {0, 10.4, 0, 0, 5, 0}));
}

TEST(MapClears, ButNotOnANonFiniteMessage)
{
  for (const double bad : {kNaN, kInfinity, -kInfinity}) {
    for (int field = 0; field < 5; ++field) {
      std::array<double, 5> values{1.0, 2.0, 0.0, 0.0, 0.0};
      values.at(static_cast<std::size_t>(field)) = bad;
      Drive drive;
      drive.scan({kCone}, 2);
      drive.core.observe_odometry({0, 1, 2, 0, 0, 0});
      EXPECT_FALSE(
        drive.core.observe_odometry({1, values[0], values[1], values[2], values[3], values[4]}));
      // The next message is compared with the last good one.
      EXPECT_FALSE(drive.core.observe_odometry({2, 1, 2, 0, 0, 0}));
      EXPECT_TRUE(drive.core.observe_odometry({3, 2, 2, 0, 0, 0})) << field;
    }
  }
}

TEST(MapRules, GiveAnIdToEachConeThatACallerPutInTheMap)
{
  Drive drive;
  drive.core.cone_map = {{4.0, 1.0, 1.0}, {4.0, -1.0, 1.0}};
  drive.scan({});
  EXPECT_EQ(drive.core.cone_ids, (std::vector<std::int32_t>{0, 1}));
  drive.core.cone_map = {{4.0, 1.0, 1.0}};
  drive.scan({kCone}, 2);
  EXPECT_EQ(drive.core.cone_ids, (std::vector<std::int32_t>{0, 2}));
}

TEST(MapRules, RefuseBadLimits)
{
  for (const std::int64_t sightings : {-1, 0}) {
    auto config = single_scans();
    config.min_cone_sightings = sightings;
    EXPECT_THROW(DetectorCore{config}, std::invalid_argument);
  }
  auto config = single_scans();
  config.max_empty_scans = -1;
  EXPECT_THROW(DetectorCore{config}, std::invalid_argument);
}

}  // namespace
}  // namespace lhr_lidar_cone_detector
