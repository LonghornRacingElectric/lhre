// safety_node: topics, QoS and parameters around SafetyCore (ADR-020).
// Messages in, core calls, the tick's emergency, heartbeat and status out; the
// logic is all in the core.
#pragma once

#include <ackermann_msgs/msg/ackermann_drive_stamped.hpp>
#include <array>
#include <diagnostic_msgs/msg/diagnostic_status.hpp>
#include <memory>
#include <nav_msgs/msg/odometry.hpp>
#include <nav_msgs/msg/path.hpp>
#include <optional>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/imu.hpp>
#include <sensor_msgs/msg/joint_state.hpp>
#include <sensor_msgs/msg/point_cloud2.hpp>
#include <std_msgs/msg/bool.hpp>
#include <std_msgs/msg/string.hpp>
#include <std_msgs/msg/u_int32.hpp>
#include <string>
#include <vector>
#include <visualization_msgs/msg/marker_array.hpp>

#include "lhr_cpp/fixed_parameters.hpp"
#include "lhr_cpp/node_clock.hpp"
#include "lhr_cpp/publisher_watch.hpp"
#include "lhr_safety/safety_core.hpp"

namespace lhr_safety
{

// The newest stamp among a cone map's ADD markers, in seconds, or nullopt
// without one. A DELETEALL marker comes first in every map and carries no
// cone, so it doesn't count.
std::optional<double> newest_cone_stamp(const visualization_msgs::msg::MarkerArray & map);

// Whether a cloud has kMinLidarReturns returns from kLidarNearM to kLidarFarM.
// The Mid-360 puts a beam without a return at the origin. A cloud that the
// detector cannot read, for example one without x, y and z, sees nothing.
bool lidar_sees(const sensor_msgs::msg::PointCloud2 & cloud);

// The status message for one tick.
diagnostic_msgs::msg::DiagnosticStatus status_message(const Tick & tick);

class SafetyShell : public rclcpp::Node
{
public:
  // A test gives its own clock in place of the steady clock (lhr_cpp/node_clock.hpp).
  explicit SafetyShell(
    const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock = nullptr);

  const SafetyConfig & config() const { return config_; }
  // The topics this node subscribes to, for tests.
  std::vector<std::string> subscribed_topics() const;

  // The message handlers and the timer's tick. Public so the gtests drive
  // them directly instead of spinning; the subscriptions and the timer call
  // nothing else.
  void on_lidar(const sensor_msgs::msg::PointCloud2::ConstSharedPtr & cloud);
  void on_cones(const visualization_msgs::msg::MarkerArray & map);
  void on_imu(const sensor_msgs::msg::Imu & imu);
  void on_wheels(const sensor_msgs::msg::JointState::ConstSharedPtr & wheels);
  void on_command(const ackermann_msgs::msg::AckermannDriveStamped & cmd);
  void on_path(const nav_msgs::msg::Path::ConstSharedPtr & path);
  void on_steering(const sensor_msgs::msg::JointState & steering);
  void on_odom(const nav_msgs::msg::Odometry & odom);
  void on_status(const std_msgs::msg::String & status);
  void on_reset(const std_msgs::msg::Bool & reset);
  Tick tick();

private:
  // The time that every check uses. A step of the system clock does not change it.
  double now_s() const;

  lhr_cpp::NodeClock clock_;
  lhr_cpp::FixedParameters fixed_parameters_{*this};
  SafetyConfig config_;
  std::vector<std::string> rear_wheel_names_;
  std::array<double, 3> lidar_rpy_rad_{};
  std::unique_ptr<SafetyCore> core_;
  rclcpp::Publisher<std_msgs::msg::Bool>::SharedPtr emergency_pub_;
  rclcpp::Publisher<std_msgs::msg::UInt32>::SharedPtr heartbeat_pub_;
  rclcpp::Publisher<diagnostic_msgs::msg::DiagnosticStatus>::SharedPtr status_pub_;
  lhr_cpp::PublisherWatch publisher_watch_{*this};
  std::vector<rclcpp::SubscriptionBase::SharedPtr> subscriptions_;
  rclcpp::TimerBase::SharedPtr timer_;
};

}  // namespace lhr_safety
