#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <map>
#include <memory>
#include <nav_msgs/msg/odometry.hpp>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/point_cloud2.hpp>
#include <std_msgs/msg/header.hpp>
#include <std_msgs/msg/string.hpp>
#include <string>
#include <tf2_ros/buffer.hpp>
#include <tf2_ros/transform_listener.hpp>
#include <vector>
#include <visualization_msgs/msg/marker_array.hpp>

#include "lhr_cpp/fixed_parameters.hpp"
#include "lhr_cpp/node_clock.hpp"
#include "lhr_lidar_cone_detector/detector.hpp"

namespace lhr_lidar_cone_detector
{

Eigen::Isometry3d transform_matrix(const geometry_msgs::msg::Transform & transform);

// Validate the cloud before decoding finite XYZ points into reusable storage. With times, also
// decode each kept point's float64 "timestamp" field, the Mid-360 driver's time in ns, and drop
// points whose time is not finite. A cloud without the field leaves times empty.
void cloud_to_xyz(
  const sensor_msgs::msg::PointCloud2 & cloud, std::vector<float> & out,
  std::vector<double> * times = nullptr);

// The whole map as markers with the cones' ids. published has the namespace of each cone in the
// last map. The new map deletes the ones that left it, and an empty map deletes all.
visualization_msgs::msg::MarkerArray make_markers(
  const std::vector<std::array<double, 3>> & cones, const std::vector<std::int32_t> & ids,
  const std::vector<int> & sides, std::map<std::int32_t, std::string> & published,
  const builtin_interfaces::msg::Time & stamp, bool debug);

class DetectorShell : public rclcpp::Node
{
public:
  // A test gives its own clock in place of the steady clock (lhr_cpp/node_clock.hpp).
  explicit DetectorShell(
    const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock = nullptr);

  void on_cloud(sensor_msgs::msg::PointCloud2::ConstSharedPtr cloud);
  void on_odom(const nav_msgs::msg::Odometry & odom);
  void on_mission(const std_msgs::msg::String & status);
  void on_selected(const std_msgs::msg::String & mission);
  void process();
  const DetectorCore & core() const { return core_; }
  tf2_ros::Buffer & tf_buffer() { return *tf_buffer_; }
  std::size_t pending_count() const { return pending_.size(); }
  const rclcpp::PublisherBase & detected_publisher() const { return *detected_pub_; }
  const rclcpp::PublisherBase & debug_publisher() const { return *debug_pub_; }
  const rclcpp::PublisherBase & scan_publisher() const { return *scan_pub_; }
  // Null with ground_model band.
  const rclcpp::PublisherBase * ground_publisher() const { return ground_pub_.get(); }
  const rclcpp::SubscriptionBase & cloud_subscription() const { return *cloud_sub_; }
  const rclcpp::SubscriptionBase & odom_subscription() const { return *odom_sub_; }
  const rclcpp::SubscriptionBase & mission_subscription() const { return *mission_sub_; }
  const rclcpp::SubscriptionBase & selected_subscription() const { return *selected_sub_; }
  rclcpp::TimerBase & timer() { return *timer_; }

private:
  struct PendingScan
  {
    sensor_msgs::msg::PointCloud2::ConstSharedPtr cloud;
    lhr_cpp::ClockReading received;
  };

  void publish_ground(const GroundPlane & plane, std::int64_t stamp_ns);
  // Returns the stamp of the published map in ns, or 0 if there was nothing to publish.
  std::int64_t publish_map();
  // Tells the consumers that the core forgot the map.
  void announce_clear(const char * reason);

  lhr_cpp::NodeClock clock_;
  lhr_cpp::FixedParameters fixed_parameters_{*this};
  Eigen::Isometry3d configured_mount_ = Eigen::Isometry3d::Identity();
  DetectorCore core_;
  const bool trace_replay_lineage_;
  std::unique_ptr<tf2_ros::Buffer> tf_buffer_;
  std::unique_ptr<tf2_ros::TransformListener> tf_listener_;
  std::int64_t last_odom_ns_ = 0;
  std::deque<PendingScan> pending_;
  std::vector<float> xyz_;
  std::vector<double> times_;
  std::map<std::int32_t, std::string> published_;
  rclcpp::Publisher<visualization_msgs::msg::MarkerArray>::SharedPtr detected_pub_;
  rclcpp::Publisher<visualization_msgs::msg::MarkerArray>::SharedPtr debug_pub_;
  rclcpp::Publisher<std_msgs::msg::Header>::SharedPtr scan_pub_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr ground_pub_;
  rclcpp::Clock steady_clock_{RCL_STEADY_TIME};
  rclcpp::Subscription<sensor_msgs::msg::PointCloud2>::SharedPtr cloud_sub_;
  rclcpp::Subscription<nav_msgs::msg::Odometry>::SharedPtr odom_sub_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr mission_sub_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr selected_sub_;
  rclcpp::TimerBase::SharedPtr timer_;
};

}  // namespace lhr_lidar_cone_detector
