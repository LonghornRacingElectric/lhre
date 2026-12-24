#include <gtest/gtest.h>

#include <Eigen/Geometry>
#include <limits>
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
  EXPECT_FALSE(first.is_cone({{0., 0., .1}, {.1, 0., .2}, {.2, 0., .3}}));
  first.cone_map = {{7., 2., 1.}};
  first.stack_scan(1, {{7., 2., .1}});
  EXPECT_TRUE(second.cone_map.empty());
  EXPECT_EQ(second.history_size(), 0U);
}
