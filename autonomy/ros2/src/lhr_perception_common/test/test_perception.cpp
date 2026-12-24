#include <gtest/gtest.h>

#include <Eigen/Geometry>
#include <Eigen/LU>
#include <array>
#include <cmath>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

#include "lhr_perception_common/perception.hpp"
#include "lhr_perception_common/transforms.hpp"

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

TEST(ConeMap, MatchGivesTheConeOfEachDetectionAndAddsNone)
{
  std::vector<Cone> cones{{0., 0., 1.}, {5., 0., 1.}};
  const auto matches = match_detections({{9., 0.}, {5.2, 0.}, {.2, 0.}}, cones, 1.);
  EXPECT_EQ(matches, (std::vector<std::optional<std::size_t>>{std::nullopt, 1U, 0U}));
  EXPECT_EQ(cones, (std::vector<Cone>{{.1, 0., 2.}, {5.1, 0., 2.}}));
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

TEST(StableLabels, AnErasedConeTakesItsLabelAndItsVotesWithIt)
{
  StableSideLabels labels(2);
  labels.update({1, -1, 0});
  EXPECT_EQ(labels.update({1, -1, 1}), (std::vector<int>{1, -1, 0}));
  labels.erase(0);
  // The second cone keeps its label at its new index, and the third keeps its one vote.
  EXPECT_EQ(labels.labels(2), (std::vector<int>{-1, 0}));
  EXPECT_EQ(labels.update({-1, 1}), (std::vector<int>{-1, 1}));
  // A new cone at the end starts with no votes.
  EXPECT_EQ(labels.update({-1, 1, 1}), (std::vector<int>{-1, 1, 0}));
}

TEST(RigidTransform, RotatesTranslatesAndNormalizes)
{
  const auto matrix = rigid_transform_matrix({0., 0., 1., 1.}, {1., 2., 3.});
  const Eigen::Vector4d moved = matrix * Eigen::Vector4d(2., 0., 0., 1.);
  EXPECT_NEAR(moved[0], 1., 1e-15);
  EXPECT_NEAR(moved[1], 4., 1e-15);
  EXPECT_EQ(moved[2], 3.);
  EXPECT_EQ(moved[3], 1.);
  EXPECT_EQ(matrix.row(3), Eigen::RowVector4d(0., 0., 0., 1.));
  // A power-of-two scale divides out exactly.
  EXPECT_EQ(rigid_transform_matrix({0., 0., 4., 4.}, {1., 2., 3.}), matrix);
  EXPECT_EQ(rigid_transform_matrix({0., 0., 0., -2.}, {0., 0., 0.}), Eigen::Matrix4d::Identity());
  const auto tilted = rigid_transform_matrix({.1, -.7, .3, .2}, {0., 0., 0.});
  const Eigen::Matrix3d rotation = tilted.topLeftCorner<3, 3>();
  EXPECT_TRUE((rotation * rotation.transpose()).isIdentity(1e-15));
  EXPECT_NEAR(rotation.determinant(), 1., 1e-15);
}

TEST(RigidTransform, RpyQuaternionIsAFixedAxisXyzRotation)
{
  const auto matrix = rigid_transform_matrix(rpy_quaternion(.3, -.7, 2.1), {0., 0., 0.});
  const Eigen::Matrix3d expected = (Eigen::AngleAxisd(2.1, Eigen::Vector3d::UnitZ()) *
                                    Eigen::AngleAxisd(-.7, Eigen::Vector3d::UnitY()) *
                                    Eigen::AngleAxisd(.3, Eigen::Vector3d::UnitX()))
                                     .toRotationMatrix();
  EXPECT_TRUE((matrix.topLeftCorner<3, 3>() - expected).isZero(1e-15));
  EXPECT_EQ(rpy_quaternion(0., 0., 0.), (std::array<double, 4>{0., 0., 0., 1.}));
}

TEST(RigidTransform, RejectsZeroAndNonFiniteInput)
{
  const auto message =
    [](const std::array<double, 4> & quaternion, const std::array<double, 3> & translation) {
      try {
        rigid_transform_matrix(quaternion, translation);
      } catch (const std::invalid_argument & error) {
        return std::string(error.what());
      }
      return std::string();
    };
  const double nan = std::numeric_limits<double>::quiet_NaN();
  const double inf = std::numeric_limits<double>::infinity();
  const std::string quaternion_error = "Transform quaternion must be finite and nonzero";
  for (const std::array<double, 4> & quaternion : std::vector<std::array<double, 4>>{
         {0., 0., 0., 0.},
         {nan, 0., 0., 1.},
         {0., inf, 0., 1.},
         {0., 0., 1e200, 1.},
         {1e-200, 0., 0., 0.}}) {
    EXPECT_EQ(message(quaternion, {0., 0., 0.}), quaternion_error);
  }
  for (const std::array<double, 3> & translation :
       std::vector<std::array<double, 3>>{{nan, 0., 0.}, {0., inf, 0.}, {0., 0., -inf}}) {
    EXPECT_EQ(message({0., 0., 0., 1.}, translation), "Transform translation must be finite");
  }
  EXPECT_EQ(message({1e-150, 0., 0., 0.}, {1e300, 0., 0.}), "");
}

}  // namespace lhr_perception_common
