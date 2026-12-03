#include "lhr_cpp_example/range_count_shell.hpp"

#include <cstdint>
#include <rclcpp_components/register_node_macro.hpp>
#include <sensor_msgs/point_cloud2_iterator.hpp>
#include <stdexcept>

namespace lhr_cpp_example {

void cloud_to_xyz(const sensor_msgs::msg::PointCloud2& cloud,
                  std::vector<float>& out) {
  out.clear();
  out.reserve(static_cast<std::size_t>(cloud.width) * cloud.height * 3U);
  for (sensor_msgs::PointCloud2ConstIterator<float> it(cloud, "x");
       it != it.end(); ++it) {
    out.insert(out.end(), {it[0], it[1], it[2]});
  }
}

RangeCountShell::RangeCountShell(const rclcpp::NodeOptions& options)
    : rclcpp::Node("range_count", options),
      // Defaults come from the core's struct, so the two can't drift apart.
      config_{
          .min_range = declare_parameter("min_range", RangeConfig{}.min_range),
          .max_range =
              declare_parameter("max_range", RangeConfig{}.max_range)} {
  count_pub_ = create_publisher<std_msgs::msg::UInt32>("count", 10);
  // A const shared pointer lets intra-process delivery hand over the
  // driver's cloud without a copy when both are in one container.
  cloud_sub_ = create_subscription<sensor_msgs::msg::PointCloud2>(
      "points", rclcpp::SensorDataQoS(),
      [this](sensor_msgs::msg::PointCloud2::ConstSharedPtr cloud) {
        on_cloud(*cloud);
      });
}

void RangeCountShell::on_cloud(const sensor_msgs::msg::PointCloud2& cloud) {
  try {
    cloud_to_xyz(cloud, xyz_);
  } catch (const std::runtime_error& error) {
    RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 5000,
                         "Skipping a cloud without x, y, z: %s", error.what());
    return;
  }
  std_msgs::msg::UInt32 count;
  count.data = static_cast<std::uint32_t>(
      count_in_range(xyz_, config_, Eigen::Isometry3d::Identity()));
  count_pub_->publish(count);
}

}  // namespace lhr_cpp_example

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_cpp_example::RangeCountShell)
