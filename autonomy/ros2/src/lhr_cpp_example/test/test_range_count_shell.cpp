// The shell: parameter names, defaults and overrides, and cloud decoding.
// Nothing here spins an executor or waits on discovery, so it can't flake.
#include <gtest/gtest.h>

#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/point_cloud2_iterator.hpp>
#include <stdexcept>
#include <string>
#include <vector>

#include "lhr_cpp_example/range_count_shell.hpp"

namespace lhr_cpp_example {
namespace {

class RangeCountShellTest : public ::testing::Test {
 protected:
  static void SetUpTestSuite() { rclcpp::init(0, nullptr); }
  static void TearDownTestSuite() { rclcpp::shutdown(); }
};

TEST_F(RangeCountShellTest, DeclaresParametersWithTheCoreDefaults) {
  RangeCountShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(shell.get_name(), std::string("range_count"));
  EXPECT_EQ(shell.get_parameter("min_range").as_double(),
            RangeConfig{}.min_range);
  EXPECT_EQ(shell.get_parameter("max_range").as_double(),
            RangeConfig{}.max_range);
  EXPECT_EQ(shell.config(), RangeConfig{});
}

TEST_F(RangeCountShellTest, TakesParameterOverrides) {
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"min_range", 1.0}, {"max_range", 10.0}});
  RangeCountShell shell(options);
  EXPECT_EQ(shell.config(), (RangeConfig{.min_range = 1.0, .max_range = 10.0}));
}

sensor_msgs::msg::PointCloud2 padded_cloud() {
  // x, y, z plus intensity, like the Mid-360's layout.
  sensor_msgs::msg::PointCloud2 cloud;
  sensor_msgs::PointCloud2Modifier modifier(cloud);
  modifier.setPointCloud2Fields(
      4, "x", 1, sensor_msgs::msg::PointField::FLOAT32, "y", 1,
      sensor_msgs::msg::PointField::FLOAT32, "z", 1,
      sensor_msgs::msg::PointField::FLOAT32, "intensity", 1,
      sensor_msgs::msg::PointField::FLOAT32);
  modifier.resize(2);
  sensor_msgs::PointCloud2Iterator<float> it(cloud, "x");
  sensor_msgs::PointCloud2Iterator<float> intensity(cloud, "intensity");
  for (float base : {1.0F, 4.0F}) {
    it[0] = base;
    it[1] = base + 1.0F;
    it[2] = base + 2.0F;
    *intensity = 99.0F;
    ++it;
    ++intensity;
  }
  return cloud;
}

TEST(CloudToXyz, ReadsXyzFromPaddedPoints) {
  std::vector<float> out;
  cloud_to_xyz(padded_cloud(), out);
  EXPECT_EQ(out, (std::vector<float>{1, 2, 3, 4, 5, 6}));
}

TEST(CloudToXyz, ReusesTheBufferWithoutGrowing) {
  std::vector<float> out;
  cloud_to_xyz(padded_cloud(), out);
  const auto* data = out.data();
  cloud_to_xyz(padded_cloud(), out);
  EXPECT_EQ(out.data(), data);
}

TEST(CloudToXyz, ThrowsWhenTheCloudHasNoXyz) {
  sensor_msgs::msg::PointCloud2 cloud;
  sensor_msgs::PointCloud2Modifier modifier(cloud);
  modifier.setPointCloud2Fields(1, "intensity", 1,
                                sensor_msgs::msg::PointField::FLOAT32);
  modifier.resize(1);
  std::vector<float> out;
  EXPECT_THROW(cloud_to_xyz(cloud, out), std::runtime_error);
}

}  // namespace
}  // namespace lhr_cpp_example
