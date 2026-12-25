// Tells safety_node which cone map a planner has (#353). Header-only, so that
// only the planners link the message packages.
#pragma once

#include <builtin_interfaces/msg/time.hpp>
#include <optional>
#include <rclcpp/rclcpp.hpp>
#include <std_msgs/msg/header.hpp>
#include <tuple>
#include <visualization_msgs/msg/marker.hpp>
#include <visualization_msgs/msg/marker_array.hpp>

namespace lhr_cpp
{

// The newest stamp of the cones in a map, or nullopt for a map without cones. The
// detector stamps each map that it builds, and the fusion keeps that stamp. Only an
// ADD marker is a cone.
inline std::optional<builtin_interfaces::msg::Time> newest_cone_stamp(
  const visualization_msgs::msg::MarkerArray & map)
{
  std::optional<builtin_interfaces::msg::Time> newest;
  for (const auto & marker : map.markers) {
    const auto & stamp = marker.header.stamp;
    if (
      marker.action == visualization_msgs::msg::Marker::ADD &&
      (!newest || std::tie(newest->sec, newest->nanosec) < std::tie(stamp.sec, stamp.nanosec))) {
      newest = stamp;
    }
  }
  return newest;
}

// Each planner has one of these. Without it, PERCEPTION_STALE stops the car as soon
// as it drives.
class ConeMapStamp
{
public:
  // Latched, so that a safety_node that starts later also gets the last stamp.
  explicit ConeMapStamp(rclcpp::Node & node)
  : publisher_(node.create_publisher<std_msgs::msg::Header>(
      "/lhr/track/centerline/cone_map", rclcpp::QoS(1).reliable().transient_local()))
  {
  }

  // Call this for each map that the planner receives. The stamp of a map without
  // cones is 0, so that safety_node can tell an empty course from a dead detector.
  void publish(const visualization_msgs::msg::MarkerArray & map) const
  {
    publisher_->publish(std_msgs::msg::Header().set__stamp(
      newest_cone_stamp(map).value_or(builtin_interfaces::msg::Time())));
  }

private:
  rclcpp::Publisher<std_msgs::msg::Header>::SharedPtr publisher_;
};

}  // namespace lhr_cpp
