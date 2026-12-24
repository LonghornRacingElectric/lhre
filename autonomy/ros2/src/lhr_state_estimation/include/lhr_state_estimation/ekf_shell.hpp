// ekf_node's C++ shell: topics, parameters, clock and transforms around
// EkfCore (ADR-020). The filter and the sensor updates are in the core.
#pragma once

#include <array>
#include <memory>
#include <nav_msgs/msg/odometry.hpp>
#include <optional>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/imu.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <string>
#include <tf2_ros/transform_broadcaster.hpp>
#include <vector>

#include "lhr_cpp/node_clock.hpp"
#include "lhr_state_estimation/ekf.hpp"

namespace lhr_state_estimation
{

// The rates (rad/s) of the first two names in rear_names, or nothing if the
// message lacks a configured name or its velocity.
std::optional<std::array<double, 2>> rear_wheel_rates(
  const sensor_msgs::msg::JointState & msg, const std::vector<std::string> & rear_names);

// The estimate as odometry. The twist is in the body frame (REP-103).
nav_msgs::msg::Odometry make_odometry(
  const EkfEstimate & estimate, const rclcpp::Time & stamp, const std::string & frame_id,
  const std::string & child_frame_id);

class EkfShell : public rclcpp::Node
{
public:
  // A test gives its own clock in place of the steady clock (lhr_cpp/node_clock.hpp).
  explicit EkfShell(
    const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock = nullptr);

private:
  void on_init_pose(const nav_msgs::msg::Odometry::ConstSharedPtr & msg);
  void on_wheels(const sensor_msgs::msg::JointState::ConstSharedPtr & msg);
  void publish_estimate();

  lhr_cpp::NodeClock clock_;
  std::unique_ptr<EkfCore> core_;
  std::string frame_id_;
  std::string child_frame_id_;
  std::vector<std::string> rear_names_;
  bool publish_tf_ = true;
  bool warned_wheels_ = false;
  rclcpp::Subscription<nav_msgs::msg::Odometry>::SharedPtr init_sub_;
  rclcpp::Subscription<sensor_msgs::msg::Imu>::SharedPtr imu_sub_;
  rclcpp::Subscription<sensor_msgs::msg::JointState>::SharedPtr wheel_sub_;
  rclcpp::Publisher<nav_msgs::msg::Odometry>::SharedPtr odom_pub_;
  std::unique_ptr<tf2_ros::TransformBroadcaster> tf_broadcaster_;
  rclcpp::TimerBase::SharedPtr timer_;
};

}  // namespace lhr_state_estimation
