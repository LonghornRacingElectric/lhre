#include "lhr_camera_color_classifier/classifier_shell.hpp"

#include <cstdint>
#include <rclcpp_components/register_node_macro.hpp>
#include <span>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace lhr_camera_color_classifier
{
namespace
{

ClassifierConfig declare_config(rclcpp::Node & node)
{
  ClassifierConfig config;
  config.min_region_area = node.declare_parameter("min_region_area", config.min_region_area);
  std::vector<std::pair<std::string, std::vector<std::int64_t>>> bounds;
  for (const auto & [color, defaults] : config.thresholds) {
    bounds.emplace_back(
      color, node.declare_parameter(
               color + "_hsv", std::vector<std::int64_t>(defaults.begin(), defaults.end())));
  }
  config.thresholds = lhr_perception_common::color_thresholds(bounds, config.min_region_area);
  return config;
}

}  // namespace

lhr_perception_common::ImageView image_view(const sensor_msgs::msg::Image & msg)
{
  return {std::span<const std::uint8_t>(msg.data), msg.width, msg.height, msg.step, msg.encoding};
}

std::unique_ptr<sensor_msgs::msg::Image> debug_message(
  const sensor_msgs::msg::Image & msg, const ClassifierConfig & config)
{
  auto rgb = debug_image(image_view(msg), config);
  auto output = std::make_unique<sensor_msgs::msg::Image>();
  output->header = msg.header;
  output->height = msg.height;
  output->width = msg.width;
  output->encoding = "rgb8";
  output->is_bigendian = 0U;
  output->step = msg.width * 3U;
  output->data = std::move(rgb);
  return output;
}

ClassifierShell::ClassifierShell(const rclcpp::NodeOptions & options)
: rclcpp::Node("camera_color_classifier", options), config_(declare_config(*this))
{
  debug_pub_ = create_publisher<sensor_msgs::msg::Image>(
    "/lhr/perception/cone_colors/debug_image", rclcpp::SensorDataQoS());
  // ConstSharedPtr, so a container with the ZED wrapper hands over its image without a copy.
  image_sub_ = create_subscription<sensor_msgs::msg::Image>(
    "/lhr/sensor/zed2i/left/image_rect", rclcpp::SensorDataQoS(),
    [this](const sensor_msgs::msg::Image::ConstSharedPtr & msg) { on_image(msg); });
}

void ClassifierShell::on_image(const sensor_msgs::msg::Image::ConstSharedPtr & msg)
{
  std::unique_ptr<sensor_msgs::msg::Image> output;
  try {
    output = debug_message(*msg, config_);
  } catch (const std::invalid_argument & error) {
    // The throttle is on the system clock, so sim time does not change it.
    RCLCPP_WARN_THROTTLE(get_logger(), log_clock_, 5000, "%s", error.what());
    return;
  }
  debug_pub_->publish(std::move(output));
}

}  // namespace lhr_camera_color_classifier

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_camera_color_classifier::ClassifierShell)
