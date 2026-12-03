#include "lhr_cpp_example/range_count_shell.hpp"

#include <cstdint>
#include <rclcpp_components/register_node_macro.hpp>
#include <sensor_msgs/point_cloud2_iterator.hpp>
#include <stdexcept>
#include <string>

namespace lhr_cpp_example {

namespace {

// Throws unless the cloud has a float32 field of this name inside each point.
void require_float_field(const sensor_msgs::msg::PointCloud2& cloud,
                         const std::string& name) {
  for (const auto& field : cloud.fields) {
    if (field.name == name) {
      if (field.datatype != sensor_msgs::msg::PointField::FLOAT32 ||
          field.offset + sizeof(float) > cloud.point_step) {
        throw std::runtime_error("field " + name +
                                 " is not a float32 inside the point");
      }
      return;
    }
  }
  throw std::runtime_error("no " + name + " field");
}

}  // namespace

void cloud_to_xyz(const sensor_msgs::msg::PointCloud2& cloud,
                  std::vector<float>& out) {
  // The iterators check none of this. A wrong field type reads garbage, a
  // buffer that isn't whole points steps past its end, and an empty buffer
  // is undefined behavior.
  for (const char* name : {"x", "y", "z"}) {
    require_float_field(cloud, name);
  }
  const std::size_t row_bytes =
      static_cast<std::size_t>(cloud.width) * cloud.point_step;
  if (cloud.row_step != row_bytes ||
      cloud.data.size() != row_bytes * cloud.height) {
    throw std::runtime_error("cloud data doesn't match its width and height");
  }
  out.clear();
  if (cloud.data.empty()) {
    return;
  }
  out.reserve(static_cast<std::size_t>(cloud.width) * cloud.height * 3U);
  // One iterator per field: y and z need not follow x.
  sensor_msgs::PointCloud2ConstIterator<float> x(cloud, "x");
  sensor_msgs::PointCloud2ConstIterator<float> y(cloud, "y");
  sensor_msgs::PointCloud2ConstIterator<float> z(cloud, "z");
  for (; x != x.end(); ++x, ++y, ++z) {
    out.insert(out.end(), {*x, *y, *z});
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
                         "Skipping a cloud: %s", error.what());
    return;
  }
  std_msgs::msg::UInt32 count;
  count.data = static_cast<std::uint32_t>(
      count_in_range(xyz_, config_, Eigen::Isometry3d::Identity()));
  count_pub_->publish(count);
}

}  // namespace lhr_cpp_example

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_cpp_example::RangeCountShell)
