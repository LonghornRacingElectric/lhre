// A cloud with the layout of the Livox driver, for the tests of the shell.
#pragma once

#include <array>
#include <cstdint>
#include <cstring>
#include <rclcpp/time.hpp>
#include <sensor_msgs/msg/point_cloud2.hpp>
#include <sensor_msgs/msg/point_field.hpp>
#include <string>

namespace lhr_safety
{

// This many returns straight ahead at this range (m), and then beams without a
// return, which the sensor puts at the origin.
inline sensor_msgs::msg::PointCloud2 make_cloud(
  std::int64_t stamp_ns, std::uint32_t returns = 1000, float range = 10.0F,
  std::uint32_t no_returns = 0)
{
  constexpr std::uint32_t kStep = 26;
  sensor_msgs::msg::PointCloud2 cloud;
  cloud.header.stamp = rclcpp::Time(stamp_ns);
  cloud.header.frame_id = "livox_frame";
  cloud.height = 1;
  cloud.width = returns + no_returns;
  cloud.point_step = kStep;
  cloud.row_step = kStep * cloud.width;
  const std::array<std::string, 3> names{"x", "y", "z"};
  for (std::uint32_t axis = 0; axis < names.size(); ++axis) {
    sensor_msgs::msg::PointField field;
    field.name = names[axis];
    field.offset = 4 * axis;
    field.datatype = sensor_msgs::msg::PointField::FLOAT32;
    field.count = 1;
    cloud.fields.push_back(field);
  }
  cloud.data.resize(cloud.row_step);
  for (std::uint32_t point = 0; point < returns; ++point) {
    std::memcpy(&cloud.data[point * kStep], &range, sizeof(range));
  }
  return cloud;
}

}  // namespace lhr_safety
