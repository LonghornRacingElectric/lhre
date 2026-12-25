#pragma once

#include <cstdint>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/camera_info.hpp>
#include <sensor_msgs/msg/image.hpp>
#include <tf2_ros/buffer.hpp>
#include <tf2_ros/transform_listener.hpp>
#include <vector>
#include <visualization_msgs/msg/marker_array.hpp>

#include "lhr_camera_lidar_fusion/fusion.hpp"
#include "lhr_cpp/fixed_parameters.hpp"
#include "lhr_cpp/node_clock.hpp"

namespace lhr_camera_lidar_fusion
{

std::vector<MapMarker> map_markers(const visualization_msgs::msg::MarkerArray & msg);

// Queues the image as a view into msg. msg stays alive while the core holds the image.
CameraImage camera_image(const sensor_msgs::msg::Image::ConstSharedPtr & msg);

CameraInfo camera_info(const sensor_msgs::msg::CameraInfo & msg);

// Builds the published MarkerArray: a DELETEALL, then the deletions and adds of snapshot.
visualization_msgs::msg::MarkerArray to_message(
  const Snapshot & snapshot, const visualization_msgs::msg::MarkerArray * source,
  std::int64_t now_ns);

// The shell drops a camera message whose stamp is more than this ahead of its clock. The README
// has the reason for the value.
inline constexpr std::int64_t kMaxCameraLeadNs = 100'000'000;

class FusionShell : public rclcpp::Node
{
public:
  // A test gives its own clock in place of the steady clock (lhr_cpp/node_clock.hpp).
  explicit FusionShell(
    const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock = nullptr);

  void on_map(visualization_msgs::msg::MarkerArray::ConstSharedPtr msg);
  void on_image(const sensor_msgs::msg::Image::ConstSharedPtr & msg);
  void on_info(const sensor_msgs::msg::CameraInfo & msg);
  void process();

  const FusionCore & core() const { return core_; }
  tf2_ros::Buffer & tf_buffer() { return *tf_buffer_; }
  const rclcpp::PublisherBase & fused_publisher() const { return *fused_pub_; }
  const rclcpp::PublisherBase & classified_publisher() const { return *classified_pub_; }
  const rclcpp::SubscriptionBase & map_subscription() const { return *map_sub_; }
  const rclcpp::SubscriptionBase & image_subscription() const { return *image_sub_; }
  const rclcpp::SubscriptionBase & info_subscription() const { return *info_sub_; }
  rclcpp::TimerBase & timer() { return *timer_; }

private:
  std::int64_t now_ns();
  // Whether to drop a camera message for a stamp in the future. Logs a warning if so.
  bool ahead_of_clock(const std_msgs::msg::Header & header, std::int64_t now);
  void apply(const Outputs & outputs, std::int64_t now);

  lhr_cpp::NodeClock clock_;
  lhr_cpp::FixedParameters fixed_parameters_{*this};
  FusionCore core_;
  std::unique_ptr<tf2_ros::Buffer> tf_buffer_;
  std::unique_ptr<tf2_ros::TransformListener> tf_listener_;
  // The accepted map. Output markers are copies of its markers.
  visualization_msgs::msg::MarkerArray::ConstSharedPtr source_;
  rclcpp::Publisher<visualization_msgs::msg::MarkerArray>::SharedPtr fused_pub_;
  rclcpp::Publisher<visualization_msgs::msg::MarkerArray>::SharedPtr classified_pub_;
  rclcpp::Subscription<visualization_msgs::msg::MarkerArray>::SharedPtr map_sub_;
  rclcpp::Subscription<sensor_msgs::msg::Image>::SharedPtr image_sub_;
  rclcpp::Subscription<sensor_msgs::msg::CameraInfo>::SharedPtr info_sub_;
  rclcpp::TimerBase::SharedPtr timer_;
  rclcpp::Clock log_clock_{RCL_SYSTEM_TIME};
};

}  // namespace lhr_camera_lidar_fusion
