// pure_pursuit's C++ shell: topics, parameters and the control timer around
// PursuitCore (ADR-020). The steering and speed logic is in the core.
#pragma once

#include <ackermann_msgs/msg/ackermann_drive_stamped.hpp>
#include <cstdint>
#include <nav_msgs/msg/odometry.hpp>
#include <nav_msgs/msg/path.hpp>
#include <rclcpp/rclcpp.hpp>
#include <std_msgs/msg/bool.hpp>
#include <std_msgs/msg/float32.hpp>
#include <std_msgs/msg/string.hpp>
#include <vector>
#include <visualization_msgs/msg/marker.hpp>

#include "lhr_control/pursuit.hpp"
#include "lhr_cpp/fixed_parameters.hpp"
#include "lhr_cpp/node_clock.hpp"

namespace lhr_control
{

// Replaces points with the path's (x, y) positions, reusing its buffer.
void path_points(const nav_msgs::msg::Path & msg, std::vector<Point> & points);

ackermann_msgs::msg::AckermannDriveStamped make_command(
  const PursuitCommand & command, const rclcpp::Time & stamp);

// The magenta sphere that marks the goal point.
visualization_msgs::msg::Marker make_lookahead_marker(
  const PursuitTarget & target, const rclcpp::Time & stamp);

class PursuitShell : public rclcpp::Node
{
public:
  // A test gives its own clock in place of the steady clock (lhr_cpp/node_clock.hpp).
  explicit PursuitShell(
    const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock = nullptr);

  [[nodiscard]] const PursuitConfig & config() const { return core_.config(); }

private:
  void on_path(const nav_msgs::msg::Path::ConstSharedPtr & msg);
  void on_timer();

  lhr_cpp::NodeClock clock_;
  lhr_cpp::FixedParameters fixed_parameters_{*this};
  PursuitCore core_;
  const bool trace_replay_lineage_;
  std::int64_t path_header_ns_{0};
  std::vector<Point> points_;
  // Throttles the warnings on the steady clock, not on sim time.
  rclcpp::Clock steady_clock_{RCL_STEADY_TIME};
  rclcpp::Subscription<nav_msgs::msg::Path>::SharedPtr path_sub_;
  rclcpp::Subscription<nav_msgs::msg::Odometry>::SharedPtr odom_sub_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr status_sub_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr selected_sub_;
  rclcpp::Subscription<std_msgs::msg::Bool>::SharedPtr complete_sub_;
  rclcpp::Publisher<ackermann_msgs::msg::AckermannDriveStamped>::SharedPtr cmd_pub_;
  rclcpp::Publisher<visualization_msgs::msg::Marker>::SharedPtr lookahead_pub_;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr curvature_pub_;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr v_cmd_pub_;
  rclcpp::TimerBase::SharedPtr timer_;
};

}  // namespace lhr_control
