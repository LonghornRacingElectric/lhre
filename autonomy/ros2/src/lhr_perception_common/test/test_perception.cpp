#include <gtest/gtest.h>

#include <cmath>
#include <stdexcept>
#include <vector>

#include "lhr_perception_common/perception.hpp"

namespace lhr_perception_common
{

TEST(ConeMap, NearestMatchAndOneUsePerScan)
{
  std::vector<Cone> cones{{0., 0., 3.}, {1., 0., 1.}};
  EXPECT_EQ(update_cone_map({{.9, 0.}, {-.1, 0.}, {.4, 0.}}, cones, 1.5), 1);
  ASSERT_EQ(cones.size(), 3U);
  EXPECT_DOUBLE_EQ(cones[0][0], -.025);
  EXPECT_DOUBLE_EQ(cones[1][0], .95);
  EXPECT_EQ(cones[2], (Cone{.4, 0., 1.}));
}

TEST(ConeMap, RadiusIsStrictAndTiesUseIndices)
{
  std::vector<Cone> cones{{0., 0., 1.}};
  EXPECT_EQ(update_cone_map({{1., 0.}}, cones, 1.), 1);
  EXPECT_EQ(update_cone_map({}, cones, 1.), 0);
  cones = {{-1., 0., 1.}, {1., 0., 1.}};
  EXPECT_EQ(update_cone_map({{0., 0.}}, cones, 2.), 0);
  EXPECT_DOUBLE_EQ(cones[0][0], -.5);
  EXPECT_DOUBLE_EQ(cones[1][0], 1.);
}

TEST(SideVote, CorridorLimitsAndRotation)
{
  const Pose2D pose{0, 0., 0., 0.};
  EXPECT_GT(vehicle_relative_side_vote(0., .8, pose), 0.);
  EXPECT_GT(vehicle_relative_side_vote(3., 5., pose), 0.);
  EXPECT_EQ(vehicle_relative_side_vote(3.01, 2., pose), 0.);
  EXPECT_EQ(vehicle_relative_side_vote(0., 5.01, pose), 0.);
  EXPECT_EQ(vehicle_relative_side_vote(0., .79, pose), 0.);
  EXPECT_EQ(vehicle_relative_side_vote(-.01, 2., pose), 0.);
  EXPECT_EQ(vehicle_relative_side_vote(1., .49, pose), 0.);
  EXPECT_GT(vehicle_relative_side_vote(1., .5, pose), 0.);
  EXPECT_GT(vehicle_relative_side_vote(-2., 2.5, {0, 0., 0., std::acos(-1.) / 2}), 0.);
  EXPECT_LT(vehicle_relative_side_vote(2., 2.5, {0, 0., 0., std::acos(-1.) / 2}), 0.);
}

TEST(Sides, DegenerateMapsAndLengthValidation)
{
  EXPECT_TRUE(classify_cone_sides({}, {}).empty());
  EXPECT_EQ(classify_cone_sides({{0., 0., 1.}}, {-1.}), (std::vector<int>{-1}));
  const std::vector<Cone> line{{0., 0., 1.}, {1., 0., 1.}, {2., 0., 1.}};
  // Qhull fails on collinear cones. Its report must not reach the node log.
  testing::internal::CaptureStderr();
  EXPECT_EQ(classify_cone_sides(line, {1., -1., 0.}), (std::vector<int>{1, -1, 0}));
  EXPECT_EQ(testing::internal::GetCapturedStderr(), "");
  EXPECT_THROW(classify_cone_sides(line, {}), std::invalid_argument);
  EXPECT_THROW(
    classify_cone_sides(line, {1., 1., 1.}, 3., 3.3, .7, std::vector<double>{}),
    std::invalid_argument);
}

TEST(Sides, AlignedGapAndFreshEvidence)
{
  const std::vector<Cone> cones{{0., 1.75, 1.},  {2., 1.75, 1.},  {4., 1.75, 1.},
                                {7.1, 1.75, 1.}, {0., -1.75, 1.}, {2., -1.75, 1.},
                                {4., -1.75, 1.}, {7.1, -1.75, 1.}};
  const std::vector<double> votes{1., 1., 1., -.05, -1., -1., -1., -1.};
  EXPECT_EQ(classify_cone_sides(cones, votes), (std::vector<int>{1, 1, 1, 1, -1, -1, -1, -1}));
  EXPECT_EQ(
    classify_cone_sides(
      cones, votes, 3., 3.3, .6981317007977318,
      std::vector<double>{1., 0., 0., 0., 0., 0., 0., 0.}),
    (std::vector<int>{1, 1, 1, 1, 0, 0, 0, 0}));
}

TEST(StableLabels, ConfirmationReversalResetAndGrowth)
{
  EXPECT_THROW(StableSideLabels(0), std::invalid_argument);
  StableSideLabels labels(1);
  EXPECT_EQ(labels.update({1}), (std::vector<int>{1}));
  EXPECT_EQ(labels.update({-1}), (std::vector<int>{1}));
  EXPECT_EQ(labels.update({0}), (std::vector<int>{1}));
  EXPECT_EQ(labels.update({-1}), (std::vector<int>{1}));
  EXPECT_EQ(labels.update({-1}), (std::vector<int>{-1}));
  EXPECT_EQ(labels.labels(2), (std::vector<int>{-1, 0}));
  EXPECT_THROW(labels.labels(1), std::invalid_argument);
}

}  // namespace lhr_perception_common
