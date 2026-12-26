// mission_manager's C++ shell: name, topics, QoS and parameters around
// MissionCore (ADR-020). Messages in, core calls, the tick's state,
// completion and plot number out; the logic is all in the core.
#pragma once

#include <chrono>
#include <cstdint>
#include <geometry_msgs/msg/pose_stamped.hpp>
#include <memory>
#include <nav_msgs/msg/odometry.hpp>
#include <nav_msgs/msg/path.hpp>
#include <rclcpp/rclcpp.hpp>
#include <std_msgs/msg/bool.hpp>
#include <std_msgs/msg/float32.hpp>
#include <std_msgs/msg/string.hpp>
#include <std_msgs/msg/u_int32.hpp>
#include <string>
#include <vector>
#include <visualization_msgs/msg/marker_array.hpp>

#include "lhr_cpp/fixed_parameters.hpp"
#include "lhr_cpp/node_clock.hpp"
#include "lhr_cpp/publisher_watch.hpp"
#include "lhr_mission_manager/mission_core.hpp"

namespace lhr_mission_manager
{

// A double as Python's str() writes it (5.0, 0.25, 1e+16), so the log lines
// read as they did when the node was in Python.
std::string python_float(double value);

class MissionShell : public rclcpp::Node
{
public:
  // A test gives its own clock in place of the steady clock (lhr_cpp/node_clock.hpp).
  explicit MissionShell(
    const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock = nullptr);

  const MissionCore & core() const { return *core_; }
  // The topics this node subscribes to, for tests.
  std::vector<std::string> subscribed_topics() const;
  // The timer's period, for tests.
  std::chrono::nanoseconds tick_period() const { return tick_period_; }

  // The message handlers and the timer's tick. Public so the gtests drive
  // them directly instead of spinning; the subscriptions and the timer call
  // nothing else.
  void on_select(const std_msgs::msg::String::ConstSharedPtr & msg);
  void on_go(const std_msgs::msg::Bool::ConstSharedPtr & msg);
  void on_emergency(const std_msgs::msg::Bool::ConstSharedPtr & msg);
  void on_reset(const std_msgs::msg::Bool::ConstSharedPtr & msg);
  void on_centerline(const nav_msgs::msg::Path::ConstSharedPtr & path);
  void on_odom(const nav_msgs::msg::Odometry::ConstSharedPtr & odom);
  void on_layout(const geometry_msgs::msg::PoseStamped::ConstSharedPtr & layout);
  void on_cones(const visualization_msgs::msg::MarkerArray::ConstSharedPtr & markers);
  void on_heartbeat(const std_msgs::msg::UInt32::ConstSharedPtr & heartbeat);
  void on_shutdown_closed(const std_msgs::msg::Bool::ConstSharedPtr & msg);
  void on_brake_applied(const std_msgs::msg::Bool::ConstSharedPtr & msg);
  Tick tick();

private:
  // The time of the heartbeat and of every hold. A step of the system clock does not change it.
  std::int64_t now_ns() const;
  void log(const std::vector<Note> & notes);

  lhr_cpp::NodeClock clock_;
  lhr_cpp::FixedParameters fixed_parameters_{*this};
  std::unique_ptr<MissionCore> core_;
  std::chrono::nanoseconds tick_period_{0};
  // Throttles the warnings on the steady clock, not on sim time.
  rclcpp::Clock steady_clock_{RCL_STEADY_TIME};
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr status_pub_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr selected_pub_;
  rclcpp::Publisher<std_msgs::msg::Bool>::SharedPtr complete_pub_;
  rclcpp::Publisher<std_msgs::msg::Bool>::SharedPtr hold_brake_pub_;
  rclcpp::Publisher<std_msgs::msg::Float32>::SharedPtr state_num_pub_;
  lhr_cpp::PublisherWatch publisher_watch_{*this};
  std::vector<rclcpp::SubscriptionBase::SharedPtr> subscriptions_;
  rclcpp::TimerBase::SharedPtr timer_;
};

}  // namespace lhr_mission_manager
