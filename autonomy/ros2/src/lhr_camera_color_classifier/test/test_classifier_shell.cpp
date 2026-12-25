#include <gtest/gtest.h>

#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <functional>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_camera_color_classifier/classifier_shell.hpp"
#include "lhr_cpp/test_parameters.hpp"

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

// Width, height and step all differ, and the padding is blue too, so a shell that mixes them up
// changes the output. A blue block of 10 x 8 pixels is the only region. Without it, all is white.
sensor_msgs::msg::Image::SharedPtr padded_frame(bool with_block = true)
{
  auto msg = std::make_shared<sensor_msgs::msg::Image>();
  msg->header.frame_id = "zed2i_left_camera_optical_frame";
  msg->header.stamp.sec = 123;
  msg->header.stamp.nanosec = 456;
  msg->width = 40;
  msg->height = 24;
  msg->step = 129;  // 40 pixels and 3 pixels of padding
  msg->encoding = "bgr8";
  msg->is_bigendian = 1U;
  for (int row = 0; row < 24; ++row) {
    for (int column = 0; column < 43; ++column) {
      const bool block = with_block && row >= 12 && row < 20 && column >= 6 && column < 16;
      const std::uint8_t other = block || column >= 40 ? 0 : 255;
      msg->data.insert(msg->data.end(), {255, other, other});
    }
  }
  return msg;
}

// The core's view of padded_frame(), without the shell's image_view().
lhr_perception_common::ImageView padded_view(const sensor_msgs::msg::Image & msg)
{
  return {msg.data, 40, 24, 129, "bgr8"};
}

constexpr char kImageTopic[] = "/classifier_shell_test/image_rect";
constexpr char kDebugTopic[] = "/classifier_shell_test/debug_image";
constexpr char kClockTopic[] = "/classifier_shell_test/clock";

// The real node and a peer on its topics. Both use intra-process messages, so send() delivers
// everything without a wait for DDS discovery. The node is on sim time, as in Gazebo, and gets no
// clock message. Its clock stays at 0, so a use of that clock shows.
class ClassifierShellIo
{
public:
  explicit ClassifierShellIo(const std::vector<rclcpp::Parameter> & parameters = {})
  : shell_(std::make_shared<ClassifierShell>(options(parameters))),
    peer_(std::make_shared<rclcpp::Node>(
      "classifier_shell_test_peer",
      rclcpp::NodeOptions{}.use_global_arguments(false).use_intra_process_comms(true)))
  {
    image_pub_ =
      peer_->create_publisher<sensor_msgs::msg::Image>(kImageTopic, rclcpp::SensorDataQoS());
    debug_sub_ = peer_->create_subscription<sensor_msgs::msg::Image>(
      kDebugTopic, rclcpp::SensorDataQoS(),
      [this](const sensor_msgs::msg::Image::ConstSharedPtr & msg) { received.push_back(*msg); });
    executor_.add_node(shell_);
    executor_.add_node(peer_);
  }

  void send(const sensor_msgs::msg::Image & msg)
  {
    image_pub_->publish(msg);
    executor_.spin_all(std::chrono::nanoseconds{0});
  }

  std::vector<sensor_msgs::msg::Image> received;

private:
  static rclcpp::NodeOptions options(const std::vector<rclcpp::Parameter> & parameters)
  {
    rclcpp::NodeOptions result;
    result.use_global_arguments(false).use_intra_process_comms(true).use_clock_thread(false);
    result.arguments(
      {"--ros-args", "-r", std::string("/lhr/sensor/zed2i/left/image_rect:=") + kImageTopic, "-r",
       std::string("/lhr/perception/cone_colors/debug_image:=") + kDebugTopic, "-r",
       std::string("/clock:=") + kClockTopic});
    result.parameter_overrides(parameters);
    result.append_parameter_override("use_sim_time", true);
    return result;
  }

  std::shared_ptr<ClassifierShell> shell_;
  rclcpp::Node::SharedPtr peer_;
  rclcpp::Publisher<sensor_msgs::msg::Image>::SharedPtr image_pub_;
  rclcpp::Subscription<sensor_msgs::msg::Image>::SharedPtr debug_sub_;
  rclcpp::executors::SingleThreadedExecutor executor_;
};

std::size_t count(const std::string & text, const std::string & word)
{
  std::size_t found = 0;
  for (auto at = text.find(word); at != std::string::npos; at = text.find(word, at + 1)) {
    ++found;
  }
  return found;
}

class ClassifierShellTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite()
  {
    // Another run of this file on the same ROS domain uses the same topics. Without discovery, the
    // two processes do not find each other. Intra-process messages do not need it.
    ASSERT_EQ(setenv("ROS_AUTOMATIC_DISCOVERY_RANGE", "OFF", 1), 0);
    rclcpp::init(0, nullptr);
  }
  static void TearDownTestSuite() { rclcpp::shutdown(); }
};

TEST_F(ClassifierShellTest, DeclaresAllDefaultsAndTypes)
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

TEST_F(ClassifierShellTest, NoParameterChangesWhileTheNodeRuns)
{
  ClassifierShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(lhr_cpp::changeable_parameters(shell), std::vector<std::string>{});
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

TEST_F(ClassifierShellTest, RejectsInvalidParametersWithTheirMessages)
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
  const auto msg = padded_frame();
  const auto view = image_view(*msg);
  EXPECT_EQ(view.data.data(), msg->data.data());
  EXPECT_EQ(view.data.size(), msg->data.size());
  EXPECT_EQ(view.encoding.data(), msg->encoding.data());
  EXPECT_EQ(view.width, 40);
  EXPECT_EQ(view.height, 24);
  EXPECT_EQ(view.step, 129);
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

TEST_F(ClassifierShellTest, PublishesTheCoresImageForEachFrame)
{
  const auto msg = padded_frame();
  const auto view = padded_view(*msg);
  const auto expected = debug_image(view, ClassifierConfig{});
  ASSERT_NE(expected, lhr_perception_common::decode_image(view)) << "no region to draw";
  ClassifierShellIo io;
  io.send(*msg);
  ASSERT_EQ(io.received.size(), 1U);
  EXPECT_EQ(io.received[0].header, msg->header);
  EXPECT_EQ(io.received[0].width, 40U);
  EXPECT_EQ(io.received[0].height, 24U);
  EXPECT_EQ(io.received[0].step, 120U);
  EXPECT_EQ(io.received[0].encoding, "rgb8");
  EXPECT_EQ(io.received[0].is_bigendian, 0U);
  EXPECT_EQ(io.received[0].data, expected);
  // The next frame has its own header, and nothing of the frame before it stays.
  const auto white = padded_frame(false);
  white->header.frame_id = "next_frame";
  white->header.stamp.sec = 124;
  io.send(*white);
  ASSERT_EQ(io.received.size(), 2U);
  EXPECT_EQ(io.received[1].header, white->header);
  EXPECT_EQ(io.received[1].data, std::vector<std::uint8_t>(40U * 24U * 3U, 255U));
}

TEST_F(ClassifierShellTest, ParametersChangeThePublishedImage)
{
  const auto msg = padded_frame();
  const auto unmarked = lhr_perception_common::decode_image(padded_view(*msg));
  // The block has 80 pixels of hue 120, so each of these settings removes the only region.
  for (const auto & parameter :
       {rclcpp::Parameter("min_region_area", 81),
        rclcpp::Parameter("blue_hsv", std::vector<std::int64_t>{100, 100, 50, 119, 255, 255})}) {
    SCOPED_TRACE(parameter.get_name());
    ClassifierShellIo io({parameter});
    io.send(*msg);
    ASSERT_EQ(io.received.size(), 1U);
    EXPECT_EQ(io.received[0].data, unmarked);
  }
}

// The only test that sends a bad frame to the node. The throttle belongs to the log statement, so
// a second such test in this process would see no warning.
TEST_F(ClassifierShellTest, DropsMalformedFramesWithOneWarningAndKeepsRunning)
{
  ClassifierShellIo io;
  io.send(*frame());
  ASSERT_EQ(io.received.size(), 1U);
  std::vector<std::string> errors;
  ::testing::internal::CaptureStderr();
  for (const auto & change : std::vector<std::function<void(sensor_msgs::msg::Image &)>>{
         [](auto & msg) { msg.encoding = "mono8"; }, [](auto & msg) { msg.data.pop_back(); },
         [](auto & msg) { msg.width = 0; }, [](auto & msg) { msg.step = 59; }}) {
    auto msg = frame();
    change(*msg);
    try {
      debug_message(*msg, ClassifierConfig{});
    } catch (const std::invalid_argument & error) {
      errors.emplace_back(error.what());
    }
    EXPECT_NO_THROW(io.send(*msg));
  }
  const auto log = ::testing::internal::GetCapturedStderr();
  ASSERT_EQ(errors.size(), 4U) << "a malformed frame was accepted";
  EXPECT_EQ(io.received.size(), 1U) << "a malformed frame gave an image";
  EXPECT_EQ(count(log, errors[0]), 1U) << log;
  // The next three come within the 5 s of the throttle.
  for (std::size_t i = 1; i < errors.size(); ++i) {
    EXPECT_EQ(count(log, errors[i]), 0U) << log;
  }
  // The next good frame has another size and content, so nothing of the frames before it can stay.
  const auto next = padded_frame();
  io.send(*next);
  ASSERT_EQ(io.received.size(), 2U);
  EXPECT_EQ(io.received[1].header, next->header);
  EXPECT_EQ(io.received[1].width, 40U);
  EXPECT_EQ(io.received[1].height, 24U);
  EXPECT_EQ(io.received[1].step, 120U);
  EXPECT_EQ(io.received[1].data, debug_image(padded_view(*next), ClassifierConfig{}));
}

}  // namespace
}  // namespace lhr_camera_color_classifier
