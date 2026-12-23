#include <gtest/gtest.h>

#include <cstdint>
#include <limits>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <stdexcept>
#include <string>
#include <vector>

#include "lhr_camera_lidar_fusion/fusion_shell.hpp"

namespace lhr_camera_lidar_fusion
{
namespace
{

using visualization_msgs::msg::Marker;
using visualization_msgs::msg::MarkerArray;

MarkerArray::SharedPtr snapshot(int seconds = 10, const std::string & ns = "left_cones")
{
  auto result = std::make_shared<MarkerArray>();
  Marker marker;
  marker.id = 7;
  marker.ns = ns;
  marker.header.frame_id = "map";
  marker.header.stamp.sec = seconds;
  marker.type = Marker::SPHERE;
  marker.pose.position.z = 5.0;
  marker.pose.orientation.w = 1.0;
  marker.scale.x = marker.scale.y = marker.scale.z = 0.35;
  marker.lifetime.sec = 3;
  marker.text = "kept";
  result->markers.push_back(marker);
  return result;
}

sensor_msgs::msg::CameraInfo info(int seconds = 10)
{
  sensor_msgs::msg::CameraInfo result;
  result.header.frame_id = "camera_optical";
  result.header.stamp.sec = seconds;
  result.width = 100;
  result.height = 80;
  result.p = {100., 0., 50., 0., 0., 100., 40., 0., 0., 0., 1., 0.};
  result.r = {1., 0., 0., 0., 1., 0., 0., 0., 1.};
  result.d = std::vector<double>(5, 0.);
  return result;
}

sensor_msgs::msg::Image::SharedPtr image(int seconds = 10)
{
  auto result = std::make_shared<sensor_msgs::msg::Image>();
  result->header.frame_id = "camera_optical";
  result->header.stamp.sec = seconds;
  result->width = 100;
  result->height = 80;
  result->step = 300;
  result->encoding = "rgb8";
  result->data.assign(80U * 300U, 0U);
  for (std::size_t row = 35; row < 51; ++row) {
    for (std::size_t column = 45; column < 56; ++column) {
      result->data[row * 300U + column * 3U + 2U] = 255U;
    }
  }
  return result;
}

geometry_msgs::msg::TransformStamped map_in_camera(int seconds, const std::string & child = "map")
{
  geometry_msgs::msg::TransformStamped transform;
  transform.header.frame_id = "camera_optical";
  transform.header.stamp.sec = seconds;
  transform.child_frame_id = child;
  transform.transform.rotation.w = 1.0;
  return transform;
}

void observe(FusionShell & shell, int seconds)
{
  shell.on_map(snapshot(seconds));
  shell.on_info(info(seconds));
  shell.on_image(image(seconds));
  ASSERT_TRUE(shell.tf_buffer().setTransform(map_in_camera(seconds), "test"));
  shell.process();
}

// Python's tests run on sim time. On the wall clock, pruning drops inputs stamped at 10 s.
rclcpp::NodeOptions sim_time()
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"use_sim_time", true}});
  return options;
}

class FusionShellTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() { rclcpp::init(0, nullptr); }
  static void TearDownTestSuite() { rclcpp::shutdown(); }
};

TEST_F(FusionShellTest, DeclaresAllPythonDefaultsAndTypes)
{
  FusionShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(shell.get_name(), std::string("camera_lidar_fusion"));
  const std::vector<rclcpp::Parameter> expected{
    {"process_hz", 10.0},
    {"map_max_age_sec", 0.5},
    {"camera_max_age_sec", 0.5},
    {"sample_height_m", 0.1625},
    {"max_color_range_m", 20.0},
    {"pixel_margin", 6.0},
    {"vote_window", 5},
    {"min_color_votes", 3},
    {"min_color_fraction", 0.7},
    {"id_reset_distance_m", 0.5},
    {"min_region_area", 25},
    {"blue_hsv", std::vector<std::int64_t>{100, 100, 50, 130, 255, 255}},
    {"yellow_hsv", std::vector<std::int64_t>{20, 100, 50, 35, 255, 255}},
    {"orange_hsv", std::vector<std::int64_t>{5, 100, 50, 19, 255, 255}}};
  for (const auto & parameter : expected) {
    EXPECT_EQ(shell.get_parameter(parameter.get_name()), parameter) << parameter.get_name();
  }
}

TEST_F(FusionShellTest, PreservesTopicNamesQosAndTimer)
{
  FusionShell shell(rclcpp::NodeOptions{});
  for (const auto * publisher : {&shell.fused_publisher(), &shell.classified_publisher()}) {
    const auto qos = publisher->get_actual_qos();
    EXPECT_EQ(qos.depth(), 1U);
    EXPECT_EQ(qos.reliability(), rclcpp::ReliabilityPolicy::Reliable);
    EXPECT_EQ(qos.durability(), rclcpp::DurabilityPolicy::TransientLocal);
  }
  EXPECT_EQ(std::string(shell.fused_publisher().get_topic_name()), "/lhr/perception/cones_fused");
  EXPECT_EQ(
    std::string(shell.classified_publisher().get_topic_name()), "/lhr/perception/cones_classified");
  const auto & map = shell.map_subscription();
  EXPECT_EQ(std::string(map.get_topic_name()), "/lhr/sensor/cones_detected");
  EXPECT_EQ(map.get_actual_qos().depth(), 1U);
  EXPECT_EQ(map.get_actual_qos().reliability(), rclcpp::ReliabilityPolicy::Reliable);
  EXPECT_EQ(map.get_actual_qos().durability(), rclcpp::DurabilityPolicy::TransientLocal);
  EXPECT_EQ(
    std::string(shell.image_subscription().get_topic_name()), "/lhr/sensor/zed2i/left/image_rect");
  EXPECT_EQ(
    std::string(shell.info_subscription().get_topic_name()), "/lhr/sensor/zed2i/left/camera_info");
  for (const auto * camera : {&shell.image_subscription(), &shell.info_subscription()}) {
    const auto qos = camera->get_actual_qos();
    EXPECT_EQ(qos.depth(), 5U);
    EXPECT_EQ(qos.reliability(), rclcpp::ReliabilityPolicy::BestEffort);
    EXPECT_EQ(qos.durability(), rclcpp::DurabilityPolicy::Volatile);
  }
  std::int64_t period_ns = 0;
  ASSERT_EQ(rcl_timer_get_period(shell.timer().get_timer_handle().get(), &period_ns), RCL_RET_OK);
  EXPECT_EQ(period_ns, 100000000);
}

TEST_F(FusionShellTest, AppliesOverrides)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"process_hz", 3.0},
     {"vote_window", 4},
     {"pixel_margin", 0.0},
     {"min_region_area", 9},
     {"blue_hsv", std::vector<std::int64_t>{90, 80, 40, 140, 255, 255}}});
  FusionShell shell(options);
  const auto & config = shell.core().config();
  EXPECT_EQ(config.process_hz, 3.0);
  EXPECT_EQ(config.vote_window, 4);
  EXPECT_EQ(config.pixel_margin, 0.0);
  EXPECT_EQ(config.min_region_area, 9);
  EXPECT_EQ(config.thresholds[0].first, "blue");
  EXPECT_EQ(
    config.thresholds[0].second, (lhr_perception_common::HsvBounds{90, 80, 40, 140, 255, 255}));
  std::int64_t period_ns = 0;
  ASSERT_EQ(rcl_timer_get_period(shell.timer().get_timer_handle().get(), &period_ns), RCL_RET_OK);
  EXPECT_EQ(period_ns, 333333333);
}

TEST_F(FusionShellTest, RejectsInvalidParametersWithPythonMessages)
{
  const std::vector<std::pair<rclcpp::Parameter, std::string>> cases{
    {{"vote_window", 0}, "vote_window: invalid fusion setting"},
    {{"map_max_age_sec", 2.1}, "map_max_age_sec must not exceed 2.0"},
    {{"process_hz", std::numeric_limits<double>::quiet_NaN()},
     "process_hz: invalid fusion setting"},
    {{"min_color_fraction", 0.5}, "min_color_fraction must be greater than 0.5 and at most 1.0"},
    {{"min_region_area", 0}, "min_region_area must be a positive integer"},
    {{"yellow_hsv", std::vector<std::int64_t>{20, 100, 50, 35, 255}},
     "yellow: expected six HSV bounds"},
    {{"orange_hsv", std::vector<std::int64_t>{30, 100, 50, 19, 255, 255}},
     "orange: invalid HSV range"},
    {{"process_hz", std::numeric_limits<double>::denorm_min()},
     "process_hz must produce a finite timer period below 2^63 ns"},
  };
  for (const auto & [parameter, expected] : cases) {
    SCOPED_TRACE(parameter.get_name());
    rclcpp::NodeOptions options;
    options.parameter_overrides({parameter});
    try {
      const FusionShell shell(options);
      ADD_FAILURE() << "accepted " << parameter.get_name();
    } catch (const std::invalid_argument & error) {
      EXPECT_EQ(std::string(error.what()), expected);
    }
  }
}

TEST_F(FusionShellTest, RejectsWrongParameterTypes)
{
  for (const rclcpp::Parameter & parameter :
       {rclcpp::Parameter("process_hz", 10), rclcpp::Parameter("vote_window", 5.0),
        rclcpp::Parameter("blue_hsv", std::vector<double>{1., 2., 3., 4., 5., 6.})}) {
    SCOPED_TRACE(parameter.get_name());
    rclcpp::NodeOptions options;
    options.parameter_overrides({parameter});
    EXPECT_THROW(FusionShell{options}, rclcpp::exceptions::InvalidParameterTypeException);
  }
}

TEST_F(FusionShellTest, DecodesMarkersAndCameraInfo)
{
  auto msg = snapshot(10);
  msg->markers[0].header.stamp.nanosec = 5;
  msg->markers[0].action = Marker::DELETE;
  msg->markers[0].pose.position.x = 1.5;
  const auto markers = map_markers(*msg);
  ASSERT_EQ(markers.size(), 1U);
  EXPECT_EQ(markers[0].id, 7);
  EXPECT_EQ(markers[0].ns, "left_cones");
  EXPECT_EQ(markers[0].action, kMarkerDelete);
  EXPECT_EQ(markers[0].stamp_ns, 10'000'000'005);
  EXPECT_EQ(markers[0].frame_id, "map");
  EXPECT_EQ(markers[0].position, (Point3{1.5, 0., 5.}));
  auto camera = info(10);
  camera.header.stamp.sec = -1;
  camera.binning_y = 2;
  camera.roi.x_offset = 3;
  camera.roi.do_rectify = true;
  const auto decoded = camera_info(camera);
  EXPECT_EQ(decoded.stamp_ns, -1'000'000'000);
  EXPECT_EQ(decoded.frame_id, "camera_optical");
  EXPECT_EQ(decoded.calibration.width, 100);
  EXPECT_EQ(decoded.calibration.p.size(), 12U);
  EXPECT_EQ(decoded.calibration.p[6], 40.);
  EXPECT_EQ(decoded.calibration.r.size(), 9U);
  EXPECT_EQ(decoded.calibration.d.size(), 5U);
  EXPECT_EQ(decoded.calibration.binning_y, 2);
  EXPECT_EQ(decoded.calibration.roi.x_offset, 3);
  EXPECT_TRUE(decoded.calibration.roi.do_rectify);
}

TEST_F(FusionShellTest, QueuesImagesWithoutCopying)
{
  const auto msg = image(10);
  {
    const auto converted = camera_image(msg);
    EXPECT_EQ(converted.view.data.data(), msg->data.data());
    EXPECT_EQ(converted.view.data.size(), msg->data.size());
    EXPECT_EQ(converted.view.encoding.data(), msg->encoding.data());
    EXPECT_EQ(converted.owner.get(), msg.get());
  }
  FusionShell shell(sim_time());
  const auto * bytes = msg->data.data();
  shell.on_image(msg);
  ASSERT_EQ(shell.core().images().size(), 1U);
  EXPECT_EQ(shell.core().images().back().view.data.data(), bytes);
  EXPECT_EQ(shell.core().images().back().view.width, 100);
  EXPECT_EQ(shell.core().images().back().view.step, 300);
  // The queue keeps the message alive.
  EXPECT_EQ(msg.use_count(), 2);
}

TEST_F(FusionShellTest, ColorsTheMapFromTfAtTheImageStamp)
{
  FusionShell shell(sim_time());
  for (const int seconds : {10, 11, 12}) {
    observe(shell, seconds);
  }
  EXPECT_EQ(shell.core().processed_stamp(), 12'000'000'000);
  EXPECT_EQ(shell.core().evidence().labels().at(7), "blue");
  EXPECT_EQ(shell.core().published_keys, (std::set<MarkerKey>{{"blue_cones", 7}}));
  EXPECT_TRUE(shell.core().images().empty());
  // No transform at 13 s: the image waits.
  shell.on_map(snapshot(13));
  shell.on_info(info(13));
  shell.on_image(image(13));
  shell.process();
  EXPECT_EQ(shell.core().processed_stamp(), 12'000'000'000);
  EXPECT_EQ(shell.core().images().size(), 1U);
}

TEST_F(FusionShellTest, ResetClearsDynamicTfAndKeepsStaticMount)
{
  FusionShell shell(sim_time());
  ASSERT_TRUE(shell.tf_buffer().setTransform(map_in_camera(0, "rigid_mount"), "test", true));
  observe(shell, 10);
  ASSERT_TRUE(shell.tf_buffer().canTransform(
    "camera_optical", "map", tf2::TimePoint(std::chrono::seconds(10))));
  auto reset = std::make_shared<MarkerArray>();
  reset->markers.emplace_back().action = Marker::DELETEALL;
  shell.on_map(reset);
  EXPECT_TRUE(shell.core().current_map().empty());
  EXPECT_FALSE(shell.tf_buffer().canTransform(
    "camera_optical", "map", tf2::TimePoint(std::chrono::seconds(10))));
  EXPECT_TRUE(shell.tf_buffer().canTransform("camera_optical", "rigid_mount", tf2::TimePointZero));
}

TEST_F(FusionShellTest, RejectedMapKeepsThePreviousSource)
{
  FusionShell shell(sim_time());
  shell.on_map(snapshot(10));
  auto malformed = snapshot(11);
  malformed->markers.push_back(malformed->markers[0]);
  malformed->markers[1].pose.position.x = 2.0;
  shell.on_map(malformed);
  EXPECT_EQ(shell.core().last_map_stamp(), 10'000'000'000);
  ASSERT_EQ(shell.core().current_map().size(), 1U);
  // Equal duplicates are one cone.
  auto duplicate = snapshot(11);
  duplicate->markers.push_back(duplicate->markers[0]);
  shell.on_map(duplicate);
  EXPECT_EQ(shell.core().last_map_stamp(), 11'000'000'000);
  EXPECT_EQ(shell.core().current_map().size(), 1U);
}

TEST_F(FusionShellTest, NonFiniteConesAreDroppedAndNoFiniteConeKeepsThePreviousSource)
{
  FusionShell shell(sim_time());
  auto mixed = snapshot(10);
  mixed->markers.push_back(mixed->markers[0]);
  mixed->markers[0].id = 6;
  mixed->markers[0].pose.position.y = std::numeric_limits<double>::quiet_NaN();
  shell.on_map(mixed);
  ASSERT_EQ(shell.core().current_map().size(), 1U);
  EXPECT_EQ(shell.core().current_map()[0].id, 7);
  EXPECT_EQ(shell.core().current_map()[0].source_index, 1U);
  // One marker, at index 0. Index 1 above would be past its end if the shell kept it.
  auto lost = snapshot(11);
  lost->markers[0].pose.position.x = std::numeric_limits<double>::infinity();
  shell.on_map(lost);
  EXPECT_EQ(shell.core().last_map_stamp(), 10'000'000'000);
  ASSERT_EQ(shell.core().current_map().size(), 1U);
  EXPECT_NO_THROW(shell.process());
}

TEST(ToMessage, CopiesSourceMarkersAndStampsDeletionsLikePython)
{
  const auto source = snapshot(10, "right_cones");
  Snapshot snapshot_out;
  snapshot_out.deletions = {{"blue_cones", 7}, {"unknown_cones", 3}};
  snapshot_out.adds = {{7, "yellow_cones", 0}};
  const auto message = to_message(snapshot_out, source.get(), 99'000'000'000);
  ASSERT_EQ(message.markers.size(), 4U);
  EXPECT_EQ(message.markers[0].action, Marker::DELETEALL);
  EXPECT_EQ(message.markers[0].header.frame_id, "map");
  EXPECT_EQ(message.markers[0].header.stamp.sec, 10);
  for (const std::size_t i : {1U, 2U}) {
    EXPECT_EQ(message.markers[i].action, Marker::DELETE);
    EXPECT_EQ(message.markers[i].header.stamp.sec, 10);
    EXPECT_EQ(message.markers[i].header.frame_id, "map");
  }
  EXPECT_EQ(message.markers[2].ns, "unknown_cones");
  EXPECT_EQ(message.markers[2].id, 3);
  auto expected = source->markers[0];
  expected.ns = "yellow_cones";
  expected.color.r = 1.0F;
  expected.color.g = 1.0F;
  expected.color.b = 0.0F;
  expected.color.a = 1.0F;
  expected.lifetime = builtin_interfaces::msg::Duration();
  EXPECT_EQ(message.markers[3], expected);
}

TEST(ToMessage, EmptyMapUsesNowForDeletionsAndZeroForAnEmptySnapshot)
{
  Snapshot deletions_only;
  deletions_only.deletions = {{"left_cones", 7}};
  const auto message = to_message(deletions_only, nullptr, 12'500'000'000);
  ASSERT_EQ(message.markers.size(), 2U);
  EXPECT_EQ(message.markers[0].header.stamp.sec, 12);
  EXPECT_EQ(message.markers[0].header.stamp.nanosec, 500'000'000U);
  EXPECT_EQ(message.markers[1].header.stamp.sec, 12);
  const auto empty = to_message(Snapshot{}, nullptr, 12'500'000'000);
  ASSERT_EQ(empty.markers.size(), 1U);
  EXPECT_EQ(empty.markers[0].header.stamp.sec, 0);
  EXPECT_EQ(empty.markers[0].header.stamp.nanosec, 0U);
}

TEST(ToMessage, ColorsEveryNamespaceAsFloat32OfPythonValues)
{
  const auto source = snapshot();
  Snapshot adds;
  adds.adds = {{7, "left_cones", 0}};
  const auto message = to_message(adds, source.get(), 0);
  EXPECT_EQ(message.markers[1].color.g, static_cast<float>(0.3));
  EXPECT_EQ(message.markers[1].color.b, 1.0F);
}

}  // namespace
}  // namespace lhr_camera_lidar_fusion
