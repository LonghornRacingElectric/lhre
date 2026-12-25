// The shell: parameter names, defaults and overrides, cloud decoding, and one
// count for each cloud. Nothing here waits on discovery, so it can't flake:
// the counts travel inside the process (intra-process communication).
#include <gtest/gtest.h>

#include <array>
#include <chrono>
#include <cstdint>
#include <map>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/point_cloud2_iterator.hpp>
#include <stdexcept>
#include <string>
#include <vector>

#include "lhr_cpp/test_parameters.hpp"
#include "lhr_cpp_example/range_count_shell.hpp"

namespace lhr_cpp_example
{
namespace
{

class RangeCountShellTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() { rclcpp::init(0, nullptr); }
  static void TearDownTestSuite() { rclcpp::shutdown(); }
};

TEST_F(RangeCountShellTest, DeclaresParametersWithTheCoreDefaults)
{
  RangeCountShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(shell.get_name(), std::string("range_count"));
  EXPECT_EQ(shell.get_parameter("min_range").as_double(), RangeConfig{}.min_range);
  EXPECT_EQ(shell.get_parameter("max_range").as_double(), RangeConfig{}.max_range);
  EXPECT_EQ(shell.config(), RangeConfig{});
}

TEST_F(RangeCountShellTest, NoParameterChangesWhileTheNodeRuns)
{
  RangeCountShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(lhr_cpp::changeable_parameters(shell), std::vector<std::string>{});
}

TEST_F(RangeCountShellTest, TakesParameterOverrides)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"min_range", 1.0}, {"max_range", 10.0}});
  RangeCountShell shell(options);
  EXPECT_EQ(shell.config(), (RangeConfig{.min_range = 1.0, .max_range = 10.0}));
}

using sensor_msgs::msg::PointField;

// Two points, x, y, z = 1, 2, 3 and 4, 5, 6 with intensity 99, as float32
// fields in the order given.
sensor_msgs::msg::PointCloud2 cloud_with_fields(const std::vector<std::string> & order)
{
  sensor_msgs::msg::PointCloud2 cloud;
  std::uint32_t offset = 0;
  for (const auto & name : order) {
    PointField field;
    field.name = name;
    field.offset = offset;
    field.datatype = PointField::FLOAT32;
    field.count = 1;
    cloud.fields.push_back(field);
    offset += 4U;
  }
  cloud.point_step = offset;
  cloud.height = 1;
  cloud.width = 2;
  cloud.row_step = cloud.point_step * cloud.width;
  cloud.data.resize(cloud.row_step);
  const std::map<std::string, std::array<float, 2>> values{
    {"x", {1, 4}}, {"y", {2, 5}}, {"z", {3, 6}}, {"intensity", {99, 99}}};
  for (const auto & name : order) {
    sensor_msgs::PointCloud2Iterator<float> it(cloud, name);
    for (float value : values.at(name)) {
      *it = value;
      ++it;
    }
  }
  return cloud;
}

// x, y, z plus intensity, like the Mid-360's layout.
sensor_msgs::msg::PointCloud2 padded_cloud()
{
  return cloud_with_fields({"x", "y", "z", "intensity"});
}

std::vector<float> decode(const sensor_msgs::msg::PointCloud2 & cloud)
{
  std::vector<float> out;
  cloud_to_xyz(cloud, out);
  return out;
}

const std::vector<float> kXyz{1, 2, 3, 4, 5, 6};

TEST(CloudToXyz, ReadsXyzFromPaddedPoints) { EXPECT_EQ(decode(padded_cloud()), kXyz); }

TEST(CloudToXyz, ReadsEachFieldWhereverItSits)
{
  EXPECT_EQ(decode(cloud_with_fields({"x", "y", "intensity", "z"})), kXyz);
  EXPECT_EQ(decode(cloud_with_fields({"intensity", "z", "y", "x"})), kXyz);
}

TEST(CloudToXyz, ReadsXyzBehindAFieldOfAnotherType)
{
  // A uint16 ring ahead of x, y and z.
  sensor_msgs::msg::PointCloud2 cloud = cloud_with_fields({"intensity", "x", "y", "z"});
  cloud.fields[0].name = "ring";
  cloud.fields[0].datatype = PointField::UINT16;
  EXPECT_EQ(decode(cloud), kXyz);
}

TEST(CloudToXyz, ReusesTheBufferWithoutGrowing)
{
  std::vector<float> out;
  cloud_to_xyz(padded_cloud(), out);
  const auto * data = out.data();
  cloud_to_xyz(padded_cloud(), out);
  EXPECT_EQ(out.data(), data);
}

TEST(CloudToXyz, ReturnsNothingForAnEmptyCloud)
{
  sensor_msgs::msg::PointCloud2 cloud = padded_cloud();
  sensor_msgs::PointCloud2Modifier(cloud).resize(0);
  std::vector<float> out{7.0F};
  cloud_to_xyz(cloud, out);
  EXPECT_TRUE(out.empty());
}

TEST(CloudToXyz, ThrowsWhenAFieldIsMissing)
{
  EXPECT_THROW(decode(cloud_with_fields({"x"})), std::runtime_error);
  EXPECT_THROW(decode(cloud_with_fields({"x", "y", "intensity"})), std::runtime_error);
}

TEST(CloudToXyz, ThrowsWhenAFieldIsNotFloat32)
{
  sensor_msgs::msg::PointCloud2 cloud;
  sensor_msgs::PointCloud2Modifier(cloud).setPointCloud2Fields(
    3, "x", 1, PointField::FLOAT64, "y", 1, PointField::FLOAT32, "z", 1, PointField::FLOAT32);
  sensor_msgs::PointCloud2Modifier(cloud).resize(2);
  EXPECT_THROW(decode(cloud), std::runtime_error);
}

TEST(CloudToXyz, ThrowsWhenAFieldReachesPastThePoint)
{
  sensor_msgs::msg::PointCloud2 cloud = cloud_with_fields({"x", "y", "z"});
  cloud.fields[2].offset = cloud.point_step - 2U;
  EXPECT_THROW(decode(cloud), std::runtime_error);
}

TEST(CloudToXyz, ThrowsWhenTheDataIsNotWholePoints)
{
  sensor_msgs::msg::PointCloud2 short_cloud = padded_cloud();
  short_cloud.data.pop_back();
  EXPECT_THROW(decode(short_cloud), std::runtime_error);
  sensor_msgs::msg::PointCloud2 padded_rows = padded_cloud();
  padded_rows.row_step += 4U;
  padded_rows.data.resize(padded_rows.row_step);
  EXPECT_THROW(decode(padded_rows), std::runtime_error);
}

// The shell between a cloud publisher and a count subscriber, in one process.
class RangeCountTopicsTest : public RangeCountShellTest
{
protected:
  RangeCountTopicsTest()
  {
    executor_.add_node(shell_);
    executor_.add_node(peer_);
  }

  // Publishes a cloud and runs the callbacks that follow from it.
  void send(const sensor_msgs::msg::PointCloud2 & cloud)
  {
    clouds_->publish(cloud);
    executor_.spin_all(std::chrono::seconds(10));
  }

  std::vector<std::uint32_t> counts_;

private:
  rclcpp::NodeOptions options_ = rclcpp::NodeOptions().use_intra_process_comms(true);
  std::shared_ptr<RangeCountShell> shell_ = std::make_shared<RangeCountShell>(options_);
  rclcpp::Node::SharedPtr peer_ = std::make_shared<rclcpp::Node>("peer", options_);
  rclcpp::Publisher<sensor_msgs::msg::PointCloud2>::SharedPtr clouds_ =
    peer_->create_publisher<sensor_msgs::msg::PointCloud2>("points", rclcpp::SensorDataQoS());
  rclcpp::Subscription<std_msgs::msg::UInt32>::SharedPtr count_sub_ =
    peer_->create_subscription<std_msgs::msg::UInt32>(
      "count", 10, [this](const std_msgs::msg::UInt32 & count) { counts_.push_back(count.data); });
  rclcpp::executors::SingleThreadedExecutor executor_;
};

TEST_F(RangeCountTopicsTest, PublishesTheCountForEachCloud)
{
  // 2.2 m and 6.4 m from the car.
  send(padded_cloud());
  sensor_msgs::msg::PointCloud2 empty = padded_cloud();
  sensor_msgs::PointCloud2Modifier(empty).resize(0);
  send(empty);
  EXPECT_EQ(counts_, (std::vector<std::uint32_t>{2, 0}));
}

TEST_F(RangeCountTopicsTest, SkipsACloudItCannotRead)
{
  send(cloud_with_fields({"intensity"}));
  EXPECT_TRUE(counts_.empty());
  // And goes on with the next one.
  send(padded_cloud());
  EXPECT_EQ(counts_, (std::vector<std::uint32_t>{2}));
}

}  // namespace
}  // namespace lhr_cpp_example
