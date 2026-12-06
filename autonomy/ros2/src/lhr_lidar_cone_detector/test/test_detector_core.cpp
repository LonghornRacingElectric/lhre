#include <gtest/gtest.h>

#include <Eigen/Geometry>
#include <limits>
#include <vector>

#include "lhr_lidar_cone_detector/detector.hpp"

using lhr_lidar_cone_detector::DetectorConfig;
using lhr_lidar_cone_detector::DetectorCore;

TEST(Detector, FiltersAndMapsWithFullPose)
{
  DetectorConfig config;
  config.min_cluster_points = 1;
  config.classify_sides = false;
  DetectorCore core(config);
  Eigen::Isometry3d mount = Eigen::Isometry3d::Identity();
  mount.translation().z() = 0.2;
  Eigen::Isometry3d pose = Eigen::Isometry3d::Identity();
  pose.translation().x() = 3.0;
  const std::vector<float> points{7.F, 2.F, 0.F, 7.F, 1.F, -0.3F,
    0.F, 0.F, 0.F, 50.F, 2.F, 0.F,
    std::numeric_limits<float>::infinity(), 0.F, 0.F};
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
  const std::vector<DetectorCore::Point> points{{0., 0., .1}, {.3, 0., .1},
    {.6, 0., .1}, {3., 0., .1}};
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
  EXPECT_THROW(core.process(bad, 1, Eigen::Isometry3d::Identity(),
    Eigen::Isometry3d::Identity()), std::invalid_argument);
}
