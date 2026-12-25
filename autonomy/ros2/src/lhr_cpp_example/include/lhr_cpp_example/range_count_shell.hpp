// The example node's shell: ROS in, core call, ROS out (ADR-020).
#pragma once

#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/point_cloud2.hpp>
#include <std_msgs/msg/u_int32.hpp>
#include <vector>

#include "lhr_cpp/fixed_parameters.hpp"
#include "lhr_cpp_example/range_count.hpp"

namespace lhr_cpp_example
{

// Copies a cloud's x, y and z into out as packed floats, wherever those
// fields sit in the point. out keeps its capacity, so steady-state callbacks
// don't allocate. Throws std::runtime_error unless x, y and z are float32
// fields inside the point and the data is exactly width * height points.
void cloud_to_xyz(const sensor_msgs::msg::PointCloud2 & cloud, std::vector<float> & out);

// Publishes how many points of each cloud are in the configured range band.
class RangeCountShell : public rclcpp::Node
{
public:
  explicit RangeCountShell(const rclcpp::NodeOptions & options);

  const RangeConfig & config() const { return config_; }

private:
  void on_cloud(const sensor_msgs::msg::PointCloud2 & cloud);

  RangeConfig config_;
  std::vector<float> xyz_;
  rclcpp::Publisher<std_msgs::msg::UInt32>::SharedPtr count_pub_;
  rclcpp::Subscription<sensor_msgs::msg::PointCloud2>::SharedPtr cloud_sub_;
  lhr_cpp::FixedParameters fixed_parameters_{*this};
};

}  // namespace lhr_cpp_example
