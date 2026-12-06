// The core alone: no ROS, so these run in microseconds.
#include <gtest/gtest.h>

#include <vector>

#include "lhr_cpp_example/range_count.hpp"

namespace lhr_cpp_example
{
namespace
{

const Eigen::Isometry3d kIdentity = Eigen::Isometry3d::Identity();

TEST(CountInRange, CountsOnlyPointsInsideTheBand)
{
  const std::vector<float> xyz{0.1F,  0.0F, 0.0F,   // inside the car
                               3.0F,  4.0F, 0.0F,   // 5 m, counted
                               30.0F, 0.0F, 0.0F};  // too far
  EXPECT_EQ(count_in_range(xyz, RangeConfig{}, kIdentity), 1U);
}

TEST(CountInRange, MinIsInclusiveAndMaxIsExclusive)
{
  const std::vector<float> xyz{0.5F, 0.0F, 0.0F, 25.0F, 0.0F, 0.0F};
  EXPECT_EQ(count_in_range(xyz, RangeConfig{}, kIdentity), 1U);
}

TEST(CountInRange, IgnoresHeight)
{
  const std::vector<float> xyz{2.0F, 0.0F, 40.0F};
  EXPECT_EQ(count_in_range(xyz, RangeConfig{}, kIdentity), 1U);
}

TEST(CountInRange, IgnoresATrailingPartialPoint)
{
  const std::vector<float> xyz{2.0F, 0.0F, 0.0F, 2.0F, 0.0F};
  EXPECT_EQ(count_in_range(xyz, RangeConfig{}, kIdentity), 1U);
}

TEST(CountInRange, CountsNothingInAnEmptyCloud)
{
  EXPECT_EQ(count_in_range({}, RangeConfig{}, kIdentity), 0U);
}

TEST(CountInRange, MovesPointsIntoTheVehicleFrameFirst)
{
  // A point at the sensor is inside the car until the sensor is 1 m ahead.
  const std::vector<float> xyz{0.0F, 0.0F, 0.0F};
  Eigen::Isometry3d sensor_to_vehicle = kIdentity;
  sensor_to_vehicle.translation() << 1.0, 0.0, 0.0;
  EXPECT_EQ(count_in_range(xyz, RangeConfig{}, kIdentity), 0U);
  EXPECT_EQ(count_in_range(xyz, RangeConfig{}, sensor_to_vehicle), 1U);
}

TEST(RangeConfig, ComparesByValue)
{
  EXPECT_EQ(RangeConfig{}, (RangeConfig{.min_range = 0.5, .max_range = 25.0}));
  EXPECT_NE(RangeConfig{}, RangeConfig{.min_range = 1.0});
}

}  // namespace
}  // namespace lhr_cpp_example
