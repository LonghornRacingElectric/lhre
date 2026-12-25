#pragma once

#include <array>
#include <builtin_interfaces/msg/time.hpp>
#include <cstddef>
#include <cstdint>
#include <nav_msgs/msg/odometry.hpp>
#include <nav_msgs/msg/path.hpp>
#include <optional>
#include <rclcpp/rclcpp.hpp>
#include <span>
#include <std_msgs/msg/string.hpp>
#include <string>
#include <vector>
#include <visualization_msgs/msg/marker_array.hpp>

#include "lhr_cpp/cone_map_stamp.hpp"
#include "lhr_cpp/fixed_parameters.hpp"
#include "lhr_cpp/node_clock.hpp"
#include "lhr_track_builder/track_builder.hpp"

namespace lhr_track_builder
{

// Added markers in the left_cones, right_cones and cones namespaces, in order.
// Returns their common stamp when tracing is on, and 0 if they have none.
std::int64_t cone_observations(
  const visualization_msgs::msg::MarkerArray & msg, std::vector<ConeObservation> & observations,
  bool trace_replay_lineage = false);

// x, y and yaw of the odometry pose. A NaN or an infinity in the quaternion
// gives a NaN yaw.
std::array<double, 3> odom_pose(const nav_msgs::msg::Odometry & msg);

// What the node does with uncolored cones under a pairing strategy.
std::string uncolored_handling(const std::string & pairing_strategy);
std::string uncolored_warning(std::size_t count, const std::string & handling);

nav_msgs::msg::Path make_path(
  std::span<const Point> points, const builtin_interfaces::msg::Time & stamp,
  const std::string & frame_id);

visualization_msgs::msg::MarkerArray make_markers(
  std::span<const Point> points, const builtin_interfaces::msg::Time & stamp,
  const std::string & frame_id);

class TrackBuilderShell : public rclcpp::Node
{
public:
  // A test gives its own clock in place of the steady clock (lhr_cpp/node_clock.hpp).
  explicit TrackBuilderShell(
    const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock = nullptr);

  void on_cones(const visualization_msgs::msg::MarkerArray::ConstSharedPtr & msg);
  void on_odom(const nav_msgs::msg::Odometry::ConstSharedPtr & msg);
  void on_selected(const std_msgs::msg::String::ConstSharedPtr & msg);
  // The timer's work. Returns the path it published, or nullopt for none.
  std::optional<nav_msgs::msg::Path> publish_centerline();
  // The cones that the callbacks stored, for the tests.
  const TrackBuilderCore & core() const { return core_; }

private:
  lhr_cpp::NodeClock clock_;
  lhr_cpp::FixedParameters fixed_parameters_{*this};
  TrackBuilderConfig config_;
  TrackBuilderCore core_;
  std::string uncolored_handling_;
  const bool trace_replay_lineage_;
  const std::string mission_;  // empty for each mission
  bool active_;                // it is selected, so this planner sends the path
  std::int64_t map_stamp_ns_ = 0;
  std::vector<ConeObservation> observations_;
  rclcpp::Clock steady_clock_{RCL_STEADY_TIME};
  rclcpp::Subscription<visualization_msgs::msg::MarkerArray>::SharedPtr cone_sub_;
  rclcpp::Subscription<nav_msgs::msg::Odometry>::SharedPtr odom_sub_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr selected_sub_;
  rclcpp::Publisher<nav_msgs::msg::Path>::SharedPtr path_pub_;
  rclcpp::Publisher<visualization_msgs::msg::MarkerArray>::SharedPtr marker_pub_;
  lhr_cpp::ConeMapStamp cone_map_stamp_{*this, active_};
  rclcpp::TimerBase::SharedPtr timer_;
};

}  // namespace lhr_track_builder
