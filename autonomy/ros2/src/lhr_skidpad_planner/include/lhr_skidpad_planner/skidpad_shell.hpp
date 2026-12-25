#pragma once

#include <cstdint>
#include <geometry_msgs/msg/pose_stamped.hpp>
#include <memory>
#include <nav_msgs/msg/odometry.hpp>
#include <nav_msgs/msg/path.hpp>
#include <optional>
#include <rclcpp/rclcpp.hpp>
#include <std_msgs/msg/bool.hpp>
#include <std_msgs/msg/header.hpp>
#include <std_msgs/msg/string.hpp>
#include <string>
#include <vector>
#include <visualization_msgs/msg/marker_array.hpp>

#include "lhr_cpp/cone_map_stamp.hpp"
#include "lhr_cpp/fixed_parameters.hpp"
#include "lhr_cpp/node_clock.hpp"
#include "lhr_skidpad_planner/skidpad_core.hpp"

namespace lhr_skidpad_planner
{

struct DecodedCones
{
  std::vector<Point> points;
  std::vector<int> colors;
};

std::optional<Pose> decode_odometry(const nav_msgs::msg::Odometry & message);
DecodedCones decode_cones(const visualization_msgs::msg::MarkerArray & message, bool colors_only);
visualization_msgs::msg::MarkerArray layout_markers(
  const Pose & layout, const std_msgs::msg::Header & header);

// The ROS side of SkidpadCore: parameters, topics, timers and logs.
class SkidpadShell : public rclcpp::Node
{
public:
  // A test gives its own clock in place of the steady clock (lhr_cpp/node_clock.hpp).
  explicit SkidpadShell(
    const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock = nullptr);

  void on_odometry(const nav_msgs::msg::Odometry::ConstSharedPtr & message);
  void on_mission(const std_msgs::msg::String::ConstSharedPtr & status);
  void on_selected(const std_msgs::msg::String::ConstSharedPtr & selected);
  void on_cones(const visualization_msgs::msg::MarkerArray::ConstSharedPtr & message);
  void on_colors(const visualization_msgs::msg::MarkerArray::ConstSharedPtr & message);
  // Publishes nothing and returns an empty path while another mission is selected.
  Tick tick();
  std::vector<std::string> subscribed_topics() const;

private:
  void publish_layout(const Pose & layout);
  void report();

  lhr_cpp::NodeClock clock_;
  lhr_cpp::FixedParameters fixed_parameters_{*this};
  const bool trace_replay_lineage_;
  const std::string mission_;  // empty for each mission
  bool active_;                // it is selected, so this planner sends the path
  int64_t layout_map_stamp_ns_ = 0;
  PlannerConfig config_;
  std::unique_ptr<SkidpadCore> core_;
  rclcpp::Publisher<nav_msgs::msg::Path>::SharedPtr path_pub_;
  rclcpp::Publisher<geometry_msgs::msg::PoseStamped>::SharedPtr layout_pub_;
  rclcpp::Publisher<visualization_msgs::msg::MarkerArray>::SharedPtr markers_pub_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr status_pub_;
  rclcpp::Publisher<std_msgs::msg::Bool>::SharedPtr emergency_pub_;
  lhr_cpp::ConeMapStamp cone_map_stamp_{*this, active_};
  std::vector<rclcpp::SubscriptionBase::SharedPtr> subscriptions_;
  rclcpp::TimerBase::SharedPtr tick_timer_;
  rclcpp::TimerBase::SharedPtr report_timer_;
};

}  // namespace lhr_skidpad_planner
