#include <gtest/gtest.h>

#include <Eigen/Geometry>
#include <array>
#include <cmath>
#include <functional>
#include <limits>
#include <numbers>
#include <utility>
#include <vector>

#include "lhr_lidar_cone_detector/detector.hpp"

using lhr_lidar_cone_detector::Deskew;
using lhr_lidar_cone_detector::DetectorConfig;
using lhr_lidar_cone_detector::DetectorCore;

TEST(Detector, FiltersAndMapsWithFullPose)
{
  DetectorConfig config;
  config.min_cluster_points = 1;
  config.min_cone_sightings = 1;
  config.classify_sides = false;
  DetectorCore core(config);
  Eigen::Isometry3d mount = Eigen::Isometry3d::Identity();
  mount.translation().z() = 0.2;
  Eigen::Isometry3d pose = Eigen::Isometry3d::Identity();
  pose.translation().x() = 3.0;
  const std::vector<float> points{
    7.F,
    2.F,
    0.F,
    7.F,
    1.F,
    -0.3F,
    0.F,
    0.F,
    0.F,
    50.F,
    2.F,
    0.F,
    std::numeric_limits<float>::infinity(),
    0.F,
    0.F};
  EXPECT_EQ(core.process(points, 1000000000, mount, pose), 1);
  ASSERT_EQ(core.cone_map.size(), 1U);
  EXPECT_DOUBLE_EQ(core.cone_map[0][0], 10.0);
  EXPECT_DOUBLE_EQ(core.cone_map[0][1], 2.0);
  EXPECT_EQ(core.cone_sides, std::vector<int>{0});
  EXPECT_TRUE(core.side_votes.empty());
}

TEST(Detector, SparseScansAccumulateButDuplicatesDoNot)
{
  DetectorCore core(DetectorConfig{});
  const std::vector<DetectorCore::Point> points{{7., 2., .1}};
  core.stack_scan(1000000000, points);
  auto stacked = core.stack_scan(1000000000, points);
  EXPECT_EQ(stacked.size(), 1U);
  EXPECT_TRUE(core.cluster(stacked).empty());
  core.stack_scan(1100000000, points);
  stacked = core.stack_scan(1200000000, points);
  EXPECT_EQ(core.cluster(stacked).size(), 1U);
  EXPECT_TRUE(core.stack_scan(1800000000, {}).empty());
}

TEST(Detector, ReplayResetClearsMapAndSideEvidence)
{
  DetectorCore core(DetectorConfig{});
  core.stack_scan(2000000000, {{7., 2., .1}});
  core.cone_map = {{7., 2., 1.}};
  core.side_votes = {1.};
  core.cone_sides = {1};
  EXPECT_EQ(core.stack_scan(1000000000, {{8., 2., .1}}).size(), 1U);
  EXPECT_TRUE(core.cone_map.empty());
  EXPECT_TRUE(core.cone_sides.empty());
  EXPECT_TRUE(core.side_votes.empty());
}

TEST(Detector, ClustersTransitiveNeighborsInInputOrder)
{
  DetectorCore core(DetectorConfig{});
  const std::vector<DetectorCore::Point> points{
    {0., 0., .1}, {.3, 0., .1}, {.6, 0., .1}, {3., 0., .1}};
  const auto clusters = core.cluster(points);
  ASSERT_EQ(clusters.size(), 1U);
  EXPECT_EQ(clusters[0], (std::vector<DetectorCore::Point>{points[0], points[1], points[2]}));
  EXPECT_FALSE(core.is_cone(clusters[0]));
}

TEST(Detector, MotionAndNewTimestampsAreRequiredForSideConfirmation)
{
  DetectorCore core(DetectorConfig{});
  core.cone_map = {{2., 1.5, 1.}, {2., -1.5, 1.}};
  for (int stamp = 1; stamp < 6; ++stamp) {
    core.update_side_classification({stamp, 0., 0., 0.});
  }
  EXPECT_EQ(core.cone_sides, (std::vector<int>{0, 0}));
  core.update_side_classification({6, 1., 0., 0.});
  core.update_side_classification({6, 2., 0., 0.});
  EXPECT_EQ(core.cone_sides, (std::vector<int>{0, 0}));
  core.update_side_classification({7, 2., 0., 0.});
  EXPECT_EQ(core.cone_sides, (std::vector<int>{1, -1}));
}

TEST(Detector, RejectsIncompletePointTriples)
{
  DetectorCore core(DetectorConfig{});
  const std::vector<float> bad{1.F, 2.F};
  EXPECT_THROW(
    core.process(bad, 1, Eigen::Isometry3d::Identity(), Eigen::Isometry3d::Identity()),
    std::invalid_argument);
}

TEST(Detector, RejectsDeskewWithoutOneTimePerPointOrWithReversedTimes)
{
  DetectorCore core(DetectorConfig{});
  const auto identity = Eigen::Isometry3d::Identity();
  const std::vector<float> point{3.F, 0.F, .25F};
  const std::vector<double> two_times{1.0, 2.0};
  const std::vector<double> one_time{1.0};
  EXPECT_THROW(
    core.process(point, 1, identity, identity, Deskew{two_times, 1, identity, 2, identity}),
    std::invalid_argument);
  EXPECT_THROW(
    core.process(point, 1, identity, identity, Deskew{one_time, 2, identity, 1, identity}),
    std::invalid_argument);
  EXPECT_THROW(
    core.process(point, 1, identity, identity, Deskew{one_time, -1, identity, 1, identity}),
    std::invalid_argument);
}

TEST(Detector, StrictHeightAndRangeLimits)
{
  DetectorConfig config;
  config.ground_z_min = 0.125;
  config.ground_z_max = 0.5;
  config.min_range = 2.0;
  config.max_range = 8.0;
  config.min_cluster_points = 1;
  config.min_cone_sightings = 1;
  config.classify_sides = false;
  config.stack_window_sec = 0.0;
  const auto identity = Eigen::Isometry3d::Identity();
  for (const std::vector<float> & point :
       {std::vector<float>{3.F, 0.F, .125F}, {3.F, 0.F, .5F}, {2.F, 0.F, .25F}, {8.F, 0.F, .25F}}) {
    DetectorCore core(config);
    EXPECT_EQ(core.process(point, 1, identity, identity), 0);
  }
  DetectorCore core(config);
  EXPECT_EQ(core.process(std::vector<float>{3.F, 0.F, .25F}, 1, identity, identity), 1);
}

TEST(Detector, SensorHeightLimitsCompareInFloat32)
{
  // 0.15F is above the double 0.15 and 0.45F is below the double 0.45. The
  // limits round to float32, so both points are on a limit and drop.
  DetectorConfig config;
  config.ground_model = "band";
  config.height_filter_frame = "sensor";
  config.ground_z_min = 0.15;
  config.ground_z_max = 0.45;
  config.min_cluster_points = 1;
  config.min_cone_sightings = 1;
  config.classify_sides = false;
  config.stack_window_sec = 0.0;
  const auto identity = Eigen::Isometry3d::Identity();
  for (const float z : {.15F, .45F}) {
    DetectorCore core(config);
    EXPECT_EQ(core.process(std::vector<float>{3.F, 0.F, z}, 1, identity, identity), 0) << z;
  }
  DetectorCore core(config);
  EXPECT_EQ(core.process(std::vector<float>{3.F, 0.F, .25F}, 1, identity, identity), 1);
}

TEST(Detector, HeightFrameAndBodyExclusionAreIndependent)
{
  DetectorConfig config;
  config.min_cluster_points = 1;
  config.min_cone_sightings = 1;
  config.classify_sides = false;
  config.car_x_min = -1.0;
  config.car_x_max = 2.0;
  config.car_half_width = 1.0;
  config.min_range = 0.0;
  auto mount = Eigen::Isometry3d::Identity();
  mount.translation().z() = 1.0;
  const std::vector<float> points{1.F, 0.F, .25F, 4.F, 2.F, .25F};
  DetectorCore base(config);
  EXPECT_EQ(base.process(points, 1, mount, Eigen::Isometry3d::Identity()), 0);
  // A sensor-frame cut needs the band since the plane became the default.
  config.ground_model = "band";
  config.height_filter_frame = "sensor";
  DetectorCore sensor(config);
  EXPECT_EQ(sensor.process(points, 1, mount, Eigen::Isometry3d::Identity()), 1);
  EXPECT_EQ(sensor.cone_map[0][0], 4.0);
}

TEST(Detector, HistoryBoundAndZeroWindow)
{
  DetectorConfig config;
  config.stack_max_frames = 2;
  DetectorCore core(config);
  for (int i = 0; i < 30; ++i) {
    core.stack_scan(i, {{7., 2., .1}});
  }
  EXPECT_EQ(core.history_size(), 2U);
  config.stack_window_sec = 0.0;
  DetectorCore single(config);
  single.stack_scan(1, {{7., 2., .1}});
  EXPECT_EQ(single.stack_scan(2, {{8., 2., .1}}).size(), 1U);
}

TEST(Detector, ZeroRadiusConnectsOnlyCoincidentPoints)
{
  DetectorConfig config;
  config.cluster_radius = 0.0;
  config.min_cluster_points = 2;
  DetectorCore core(config);
  const auto clusters = core.cluster({{1., 2., .1}, {1., 2., .2}, {1.1, 2., .1}});
  ASSERT_EQ(clusters.size(), 1U);
  EXPECT_EQ(clusters[0].size(), 2U);
}

TEST(Detector, ConeLimitsAreInclusiveAndStateIsIndependent)
{
  DetectorConfig config;
  config.max_cluster_points = 2;
  DetectorCore first(config);
  DetectorCore second(config);
  EXPECT_TRUE(first.is_cone({{0., 0., .1}, {.5, .5, .2}}));
  EXPECT_FALSE(first.is_cone({{0., 0., .1}, {.51, 0., .2}}));
  EXPECT_FALSE(first.is_cone({{0., 0., .1}, {0., .51, .2}}));
  // The order of the points in the scan does not matter.
  EXPECT_FALSE(first.is_cone({{.51, 0., .2}, {0., 0., .1}}));
  EXPECT_FALSE(first.is_cone({{0., .51, .2}, {0., 0., .1}}));
  EXPECT_FALSE(first.is_cone({{0., 0., .1}, {.1, 0., .2}, {.2, 0., .3}}));
  first.cone_map = {{7., 2., 1.}};
  first.stack_scan(1, {{7., 2., .1}});
  EXPECT_TRUE(second.cone_map.empty());
  EXPECT_EQ(second.history_size(), 0U);
}

TEST(Detector, ConstructorRefusesAStackThatCannotHoldAScan)
{
  const std::vector<std::function<void(DetectorConfig &)>> changes{
    [](auto & c) { c.stack_max_frames = 0; },
    [](auto & c) { c.stack_window_sec = -0.1; },
    [](auto & c) { c.stack_window_sec = std::numeric_limits<double>::quiet_NaN(); },
  };
  for (std::size_t i = 0; i < changes.size(); ++i) {
    SCOPED_TRACE(i);
    DetectorConfig config;
    changes[i](config);
    EXPECT_THROW(DetectorCore{config}, std::invalid_argument);
  }
}

TEST(Detector, MeasuresRangesFromTheSensor)
{
  DetectorConfig config;
  config.min_cluster_points = 1;
  config.min_cone_sightings = 1;
  config.classify_sides = false;
  config.min_range = 0.9;
  config.max_range = 20.0;
  config.ground_fit.min_inliers = 3;
  config.ground_fit.max_range = 15.0;
  DetectorCore core(config);
  Eigen::Isometry3d mount = Eigen::Isometry3d::Identity();
  mount.translation() = Eigen::Vector3d(2., 0., 1.);
  // In the sensor frame: four ground returns 14.5 m away, then cones at 0.5 m and 19.5 m.
  const std::vector<float> points{14.5F, 0.F,    -1.F, -14.5F, 0.F, -1.F,   0.F,   14.5F, -1.F,
                                  0.F,   -14.5F, -1.F, 0.5F,   0.F, -0.75F, 19.5F, 0.F,   -0.75F};
  EXPECT_EQ(core.process(points, 1, mount, Eigen::Isometry3d::Identity()), 1);
  EXPECT_EQ(core.cone_map, (std::vector<DetectorCore::Point>{{21.5, 0., 1.}}));
  ASSERT_TRUE(core.last_ground.has_value());
  EXPECT_EQ(core.last_ground->candidates, 4);
  EXPECT_TRUE(core.last_ground->valid());
}

TEST(Detector, TheCarBoxReachesPastTheNoseAndTheWheels)
{
  // Wheel radius 0.2 m, body front at 2.5 m, half track 0.6 m, wheel width 0.15 m.
  const auto box = lhr_lidar_cone_detector::car_box(0.2, 2.5, 0.6, 0.15);
  EXPECT_NEAR(box.x_min, -0.5, 1e-12);
  EXPECT_NEAR(box.x_max, 2.75, 1e-12);
  EXPECT_NEAR(box.half_width, 0.795, 1e-12);
}

TEST(Detector, DeskewsAScanWhosePointsShareOneTime)
{
  // A driver can give each point the time of its scan. The scan then has no duration.
  DetectorConfig config;
  config.min_cluster_points = 1;
  config.min_cone_sightings = 1;
  config.classify_sides = false;
  DetectorCore core(config);
  const auto identity = Eigen::Isometry3d::Identity();
  Eigen::Isometry3d pose = identity;
  pose.translation().x() = 10.0;
  const std::vector<double> times{5.0};
  EXPECT_EQ(
    core.process(
      std::vector<float>{7.F, 2.F, .25F}, 5, identity, pose, Deskew{times, 5, pose, 5, pose}),
    1);
  ASSERT_EQ(core.cone_map.size(), 1U);
  EXPECT_DOUBLE_EQ(core.cone_map[0][0], 17.0);
  EXPECT_DOUBLE_EQ(core.cone_map[0][1], 2.0);
}

TEST(Detector, DeskewsATurnOfAPitchedOrRolledCar)
{
  DetectorConfig config;
  config.min_cluster_points = 1;
  config.min_cone_sightings = 1;
  config.classify_sides = false;
  // The car turns by 0.2 rad about its own vertical axis during the scan.
  const std::array<Eigen::Vector3d, 2> tilt_axes{
    Eigen::Vector3d::UnitX(), Eigen::Vector3d::UnitY()};
  for (const auto & axis : tilt_axes) {
    SCOPED_TRACE(axis.transpose());
    const auto car = [&axis](double turn) -> Eigen::Isometry3d {
      return Eigen::Translation3d(10.0, -3.0, 0.5) * Eigen::AngleAxisd(0.2, axis) *
             Eigen::AngleAxisd(turn, Eigen::Vector3d::UnitZ());
    };
    // One return, in the middle of the scan.
    const std::vector<double> times{2.0};
    const Eigen::Vector3d expected = car(0.1) * Eigen::Vector3d(6.0, 3.0, 0.25);
    DetectorCore core(config);
    EXPECT_EQ(
      core.process(
        std::vector<float>{6.F, 3.F, .25F}, 1, Eigen::Isometry3d::Identity(), car(0.0),
        Deskew{times, 1, car(0.0), 3, car(0.2)}),
      1);
    ASSERT_EQ(core.cone_map.size(), 1U);
    EXPECT_NEAR(core.cone_map[0][0], expected.x(), 1e-9);
    EXPECT_NEAR(core.cone_map[0][1], expected.y(), 1e-9);
  }
}

TEST(Detector, LinksPointsUpToTheClusterRadiusInEveryDirection)
{
  DetectorConfig config;
  config.cluster_radius = 0.35;
  config.min_cluster_points = 2;
  const DetectorCore core(config);
  for (int start = 0; start < 14; ++start) {
    for (int step = 0; step < 24; ++step) {
      SCOPED_TRACE(testing::Message() << "start " << start << ", direction " << step);
      const double x = 0.025 * start;
      const double angle = step * std::numbers::pi / 12.0;
      const auto pair = [&](double distance) {
        return std::vector<DetectorCore::Point>{
          {x, x, .1}, {x + distance * std::cos(angle), x + distance * std::sin(angle), .1}};
      };
      EXPECT_EQ(core.cluster(pair(0.349)).size(), 1U);
      EXPECT_TRUE(core.cluster(pair(0.351)).empty());
    }
  }
}

TEST(Detector, MergesADetectionWithinTheDedupRadius)
{
  DetectorConfig config;
  config.cluster_radius = 0.35;
  config.dedup_radius = 0.6;
  config.min_cluster_points = 1;
  config.min_cone_sightings = 1;
  config.stack_window_sec = 0.0;
  config.classify_sides = false;
  DetectorCore core(config);
  const auto identity = Eigen::Isometry3d::Identity();
  EXPECT_EQ(core.process(std::vector<float>{7.F, 2.F, .25F}, 1, identity, identity), 1);
  EXPECT_EQ(core.process(std::vector<float>{7.5F, 2.F, .25F}, 2, identity, identity), 0);
  EXPECT_EQ(core.cone_map, (std::vector<DetectorCore::Point>{{7.25, 2., 2.}}));
  EXPECT_EQ(core.process(std::vector<float>{7.875F, 2.F, .25F}, 3, identity, identity), 1);
}

TEST(Detector, ATimeJumpBackStartsTheMapAndTheSidesAgain)
{
  DetectorConfig config;
  config.min_cluster_points = 1;
  config.min_cone_sightings = 1;
  config.side_confirmations = 3;
  DetectorCore core(config);
  // Drives along +y of the map, past a left and a right cone. Each scan after the first one is
  // evidence for the sides, so the fourth scan confirms them.
  const auto drive = [&core]() {
    std::vector<std::vector<int>> sides;
    for (int scan = 0; scan < 4; ++scan) {
      Eigen::Isometry3d pose = Eigen::Isometry3d::Identity();
      pose.linear() << 0., -1., 0., 1., 0., 0., 0., 0., 1.;
      pose.translation().y() = scan;
      const float ahead = 3.5F - static_cast<float>(scan);
      core.process(
        std::vector<float>{ahead, 2.F, .25F, ahead, -2.F, .25F}, (scan + 1) * 100'000'000LL,
        Eigen::Isometry3d::Identity(), pose);
      sides.push_back(core.cone_sides);
    }
    return sides;
  };
  const std::vector<std::vector<int>> expected{{0, 0}, {0, 0}, {0, 0}, {1, -1}};
  EXPECT_EQ(drive(), expected);
  // The simulation or the recording starts again.
  EXPECT_EQ(drive(), expected);
  EXPECT_EQ(core.cone_map, (std::vector<DetectorCore::Point>{{-2., 3.5, 4.}, {2., 3.5, 4.}}));
}

TEST(Detector, NewViewsReplaceAWrongSide)
{
  // Seven poses at y = -2 m see the cone on the left. Four poses at y = 2 m then see it on the
  // right. That is enough only if the old evidence decays.
  DetectorCore core(DetectorConfig{});
  core.cone_map = {{0., 0., 1.}};
  std::int64_t stamp = 0;
  const auto drive = [&](int poses, double y) {
    for (int i = 0; i < poses; ++i) {
      ++stamp;
      core.update_side_classification({stamp, stamp % 2 == 0 ? -1. : -2., y, 0.});
    }
  };
  drive(7, -2.);
  EXPECT_EQ(core.cone_sides, std::vector<int>{1});
  drive(4, 2.);
  EXPECT_EQ(core.cone_sides, std::vector<int>{-1});
}

TEST(Detector, ASideCrossesABoundaryGapOnlyWithinTheGapAngle)
{
  DetectorConfig config;
  config.side_confirmations = 2;
  config.boundary_link_distance = 3.0;
  config.boundary_gap_distance = 3.3;
  config.boundary_gap_angle_deg = 40.0;
  // Two left cones give the direction of the boundary. The third cone is 3.2 m after them and
  // too far ahead for its own side vote.
  for (const auto & [angle_deg, side] : {std::pair{20.0, 1}, {60.0, 0}}) {
    SCOPED_TRACE(angle_deg);
    const double angle = angle_deg * std::numbers::pi / 180.0;
    DetectorCore core(config);
    core.cone_map = {
      {2., 1.5, 1.},
      {4.5, 1.5, 1.},
      {4.5 + 3.2 * std::cos(angle), 1.5 + 3.2 * std::sin(angle), 1.}};
    for (int stamp = 0; stamp < 3; ++stamp) {
      core.update_side_classification({stamp, static_cast<double>(stamp), 0., 0.});
    }
    EXPECT_EQ(core.cone_sides, (std::vector<int>{1, 1, side}));
  }
}
