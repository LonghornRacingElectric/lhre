#pragma once

#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/image.hpp>

#include "lhr_camera_color_classifier/classifier.hpp"
#include "lhr_cpp/fixed_parameters.hpp"

namespace lhr_camera_color_classifier
{

// A view into msg's bytes. msg must stay alive while the view is used.
lhr_perception_common::ImageView image_view(const sensor_msgs::msg::Image & msg);

// The published debug image for msg. Throws std::invalid_argument for a frame the node drops.
std::unique_ptr<sensor_msgs::msg::Image> debug_message(
  const sensor_msgs::msg::Image & msg, const ClassifierConfig & config);

class ClassifierShell : public rclcpp::Node
{
public:
  explicit ClassifierShell(const rclcpp::NodeOptions & options);

  void on_image(const sensor_msgs::msg::Image::ConstSharedPtr & msg);

  const ClassifierConfig & config() const { return config_; }
  const rclcpp::PublisherBase & debug_publisher() const { return *debug_pub_; }
  const rclcpp::SubscriptionBase & image_subscription() const { return *image_sub_; }

private:
  ClassifierConfig config_;
  rclcpp::Publisher<sensor_msgs::msg::Image>::SharedPtr debug_pub_;
  rclcpp::Subscription<sensor_msgs::msg::Image>::SharedPtr image_sub_;
  rclcpp::Clock log_clock_{RCL_SYSTEM_TIME};
  lhr_cpp::FixedParameters fixed_parameters_{*this};
};

}  // namespace lhr_camera_color_classifier
