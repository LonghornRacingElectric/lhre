#include <gtest/gtest.h>

#include <cstdint>
#include <functional>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_camera_color_classifier/classifier_shell.hpp"

namespace lhr_camera_color_classifier
{
namespace
{

// The frame of test_image_callback_preserves_header_and_drops_bad_frames.
sensor_msgs::msg::Image::SharedPtr frame()
{
  auto msg = std::make_shared<sensor_msgs::msg::Image>();
  msg->header.frame_id = "zed2i_left_camera_optical_frame";
  msg->header.stamp.sec = 123;
  msg->header.stamp.nanosec = 456;
  msg->width = 20;
  msg->height = 20;
  msg->step = 60;
  msg->encoding = "bgr8";
  for (int index = 0; index < 400; ++index) {
    msg->data.insert(msg->data.end(), {255, 0, 0});
  }
  return msg;
}

class ClassifierShellTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() { rclcpp::init(0, nullptr); }
  static void TearDownTestSuite() { rclcpp::shutdown(); }
};

TEST_F(ClassifierShellTest, DeclaresAllPythonDefaultsAndTypes)
{
  const ClassifierShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(shell.get_name(), std::string("camera_color_classifier"));
  const std::vector<rclcpp::Parameter> expected{
    {"min_region_area", 25},
    {"blue_hsv", std::vector<std::int64_t>{100, 100, 50, 130, 255, 255}},
    {"yellow_hsv", std::vector<std::int64_t>{20, 100, 50, 35, 255, 255}},
    {"orange_hsv", std::vector<std::int64_t>{5, 100, 50, 19, 255, 255}}};
  for (const auto & parameter : expected) {
    EXPECT_EQ(shell.get_parameter(parameter.get_name()), parameter) << parameter.get_name();
  }
  EXPECT_EQ(shell.config().thresholds, lhr_perception_common::default_color_thresholds());
}

TEST_F(ClassifierShellTest, PreservesTopicNamesAndSensorQos)
{
  const ClassifierShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(
    std::string(shell.debug_publisher().get_topic_name()),
    "/lhr/perception/cone_colors/debug_image");
  EXPECT_EQ(
    std::string(shell.image_subscription().get_topic_name()), "/lhr/sensor/zed2i/left/image_rect");
  for (const auto & qos :
       {shell.debug_publisher().get_actual_qos(), shell.image_subscription().get_actual_qos()}) {
    EXPECT_EQ(qos.depth(), 5U);
    EXPECT_EQ(qos.reliability(), rclcpp::ReliabilityPolicy::BestEffort);
    EXPECT_EQ(qos.durability(), rclcpp::DurabilityPolicy::Volatile);
  }
}

TEST_F(ClassifierShellTest, AppliesOverrides)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"min_region_area", 9}, {"orange_hsv", std::vector<std::int64_t>{2, 90, 40, 19, 255, 255}}});
  const ClassifierShell shell(options);
  EXPECT_EQ(shell.config().min_region_area, 9);
  ASSERT_EQ(shell.config().thresholds.size(), 3U);
  EXPECT_EQ(shell.config().thresholds[2].first, "orange");
  EXPECT_EQ(
    shell.config().thresholds[2].second,
    (lhr_perception_common::HsvBounds{2, 90, 40, 19, 255, 255}));
}

TEST_F(ClassifierShellTest, RejectsInvalidParametersWithPythonMessages)
{
  const std::vector<std::pair<rclcpp::Parameter, std::string>> cases{
    {{"min_region_area", 0}, "min_region_area must be a positive integer"},
    {{"blue_hsv", std::vector<std::int64_t>{0, 0, 0, 180, 255, 255}}, "blue: invalid HSV range"},
    {{"yellow_hsv", std::vector<std::int64_t>{20, 100, 50, 35, 255}},
     "yellow: expected six HSV bounds"},
    {{"orange_hsv", std::vector<std::int64_t>{30, 100, 50, 19, 255, 255}},
     "orange: invalid HSV range"},
  };
  for (const auto & [parameter, expected] : cases) {
    SCOPED_TRACE(parameter.get_name());
    rclcpp::NodeOptions options;
    options.parameter_overrides({parameter});
    try {
      const ClassifierShell shell(options);
      ADD_FAILURE() << "accepted " << parameter.get_name();
    } catch (const std::invalid_argument & error) {
      EXPECT_EQ(std::string(error.what()), expected);
    }
  }
}

TEST_F(ClassifierShellTest, RejectsWrongParameterTypes)
{
  for (const rclcpp::Parameter & parameter :
       {rclcpp::Parameter("min_region_area", 25.0),
        rclcpp::Parameter("blue_hsv", std::vector<double>{1., 2., 3., 4., 5., 6.})}) {
    SCOPED_TRACE(parameter.get_name());
    rclcpp::NodeOptions options;
    options.parameter_overrides({parameter});
    EXPECT_THROW(ClassifierShell{options}, rclcpp::exceptions::InvalidParameterTypeException);
  }
}

TEST(ImageView, ViewsTheMessageBytesWithoutACopy)
{
  const auto msg = frame();
  const auto view = image_view(*msg);
  EXPECT_EQ(view.data.data(), msg->data.data());
  EXPECT_EQ(view.data.size(), msg->data.size());
  EXPECT_EQ(view.encoding.data(), msg->encoding.data());
  EXPECT_EQ(view.width, 20);
  EXPECT_EQ(view.height, 20);
  EXPECT_EQ(view.step, 60);
}

TEST(DebugMessage, KeepsTheHeaderAndPublishesPackedRgb)
{
  const auto msg = frame();
  const auto output = debug_message(*msg, ClassifierConfig{});
  EXPECT_EQ(output->header, msg->header);
  EXPECT_EQ(output->width, 20U);
  EXPECT_EQ(output->height, 20U);
  EXPECT_EQ(output->step, 60U);
  EXPECT_EQ(output->encoding, "rgb8");
  EXPECT_EQ(output->is_bigendian, 0U);
  ASSERT_EQ(output->data.size(), 1200U);
  EXPECT_EQ(
    std::vector<std::uint8_t>(output->data.begin() + 990, output->data.begin() + 993),
    (std::vector<std::uint8_t>{0, 0, 255}));
}

TEST(DebugMessage, PaddedRowsGivePackedOutput)
{
  const auto msg = frame();
  auto padded = std::make_shared<sensor_msgs::msg::Image>(*msg);
  padded->step = 63;
  padded->data.clear();
  for (int row = 0; row < 20; ++row) {
    padded->data.insert(
      padded->data.end(), msg->data.begin() + row * 60, msg->data.begin() + (row + 1) * 60);
    padded->data.insert(padded->data.end(), {7, 7, 7});
  }
  const auto output = debug_message(*padded, ClassifierConfig{});
  EXPECT_EQ(output->step, 60U);
  EXPECT_EQ(output->data, debug_message(*msg, ClassifierConfig{})->data);
}

TEST_F(ClassifierShellTest, DropsMalformedFramesWithoutThrowing)
{
  ClassifierShell shell(rclcpp::NodeOptions{});
  for (const auto & change : std::vector<std::function<void(sensor_msgs::msg::Image &)>>{
         [](auto & msg) { msg.encoding = "mono8"; }, [](auto & msg) { msg.data.pop_back(); },
         [](auto & msg) { msg.width = 0; }, [](auto & msg) { msg.step = 59; }}) {
    auto msg = frame();
    change(*msg);
    EXPECT_THROW(debug_message(*msg, shell.config()), std::invalid_argument);
    EXPECT_NO_THROW(shell.on_image(msg));
  }
  EXPECT_NO_THROW(shell.on_image(frame()));
}

}  // namespace
}  // namespace lhr_camera_color_classifier
