#include <gtest/gtest.h>
#include <rcutils/time.h>
#include <unistd.h>

#include <Eigen/Geometry>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <limits>
#include <map>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <rosgraph_msgs/msg/clock.hpp>
#include <stdexcept>
#include <string>
#include <tf2_msgs/msg/tf_message.hpp>
#include <vector>

#include "lhr_camera_lidar_fusion/fusion_shell.hpp"
#include "lhr_cpp/test_clock.hpp"
#include "lhr_cpp/test_parameters.hpp"

// The log throttles read the system clock through a function of librcutils. The definition in the
// test program replaces it, so a test can move the clock on and does not have to wait.
namespace
{
std::atomic<std::int64_t> skipped_ns{0};
void skip(std::chrono::nanoseconds time) { skipped_ns += time.count(); }
}  // namespace
rcutils_ret_t rcutils_system_time_now(rcutils_time_point_value_t * now)
{
  *now = std::chrono::nanoseconds(std::chrono::system_clock::now().time_since_epoch()).count();
  *now += skipped_ns;
  return RCUTILS_RET_OK;
}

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

// On the wall clock, pruning drops inputs stamped at 10 s.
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

std::size_t count(const std::string & text, const std::string & word)
{
  std::size_t found = 0;
  for (auto at = text.find(word); at != std::string::npos; at = text.find(word, at + 1)) {
    ++found;
  }
  return found;
}

// A throttle belongs to its log statement, so a test that logs before this one would hide these
// warnings. This test moves the clock on first.
TEST_F(FusionShellTest, DroppedConesAndOtherWarningsHaveTheirOwnThrottles)
{
  FusionShell shell(sim_time());
  auto dropped = snapshot(10);
  dropped->markers.push_back(dropped->markers[0]);
  dropped->markers[1].id = 8;
  dropped->markers[1].pose.position.x = std::numeric_limits<double>::quiet_NaN();
  auto malformed = snapshot(11);
  malformed->markers[0].header.frame_id = "base_link";
  auto no_frame = image(11);
  no_frame->header.frame_id.clear();
  skip(std::chrono::seconds{6});
  ::testing::internal::CaptureStderr();
  shell.on_map(malformed);
  shell.on_map(dropped);
  // These come within the 5 s of both throttles.
  skip(std::chrono::seconds{4});
  shell.on_image(no_frame);
  shell.on_map(malformed);
  shell.on_map(dropped);
  const auto log = ::testing::internal::GetCapturedStderr();
  EXPECT_EQ(count(log, "Rejecting malformed LiDAR map snapshot"), 1U) << log;
  EXPECT_EQ(count(log, "Dropped 1 cones with a NaN or an infinite position."), 1U) << log;
  EXPECT_EQ(count(log, "Fusion requires positive image stamps"), 0U) << log;
  skip(std::chrono::seconds{2});
  ::testing::internal::CaptureStderr();
  shell.on_map(malformed);
  shell.on_map(dropped);
  const auto later = ::testing::internal::GetCapturedStderr();
  EXPECT_EQ(count(later, "Rejecting malformed LiDAR map snapshot"), 1U) << later;
  EXPECT_EQ(count(later, "Dropped 1 cones with a NaN or an infinite position."), 1U) << later;
}

TEST_F(FusionShellTest, DeclaresAllDefaultsAndTypes)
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

TEST_F(FusionShellTest, RejectsInvalidParametersWithTheirMessages)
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

TEST_F(FusionShellTest, EachCalibrationFieldReachesTheCore)
{
  // The core refuses a camera that is not ideal, so a field that the shell loses hides one. No two
  // values are equal, so a field in the wrong place shows.
  auto msg = info(10);
  msg.width = 640;
  msg.height = 360;
  for (std::size_t i = 0; i < msg.p.size(); ++i) {
    msg.p[i] = 1. + static_cast<double>(i);
  }
  for (std::size_t i = 0; i < msg.r.size(); ++i) {
    msg.r[i] = 21. + static_cast<double>(i);
  }
  msg.d = {.1, .2, .3, .4, .5};
  msg.binning_x = 2;
  msg.binning_y = 4;
  msg.roi.x_offset = 5;
  msg.roi.y_offset = 6;
  msg.roi.width = 7;
  msg.roi.height = 8;
  const auto calibration = camera_info(msg).calibration;
  EXPECT_EQ(calibration.width, 640);
  EXPECT_EQ(calibration.height, 360);
  EXPECT_EQ(
    calibration.p, (std::vector<double>{1., 2., 3., 4., 5., 6., 7., 8., 9., 10., 11., 12.}));
  EXPECT_EQ(calibration.r, (std::vector<double>{21., 22., 23., 24., 25., 26., 27., 28., 29.}));
  EXPECT_EQ(calibration.d, (std::vector<double>{.1, .2, .3, .4, .5}));
  EXPECT_EQ(calibration.binning_x, 2);
  EXPECT_EQ(calibration.binning_y, 4);
  EXPECT_EQ(calibration.roi.x_offset, 5);
  EXPECT_EQ(calibration.roi.y_offset, 6);
  EXPECT_EQ(calibration.roi.width, 7);
  EXPECT_EQ(calibration.roi.height, 8);
  EXPECT_FALSE(calibration.roi.do_rectify);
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

void set_time(FusionShell & shell, std::int64_t now_ns)
{
  auto * clock = shell.get_clock()->get_clock_handle();
  ASSERT_EQ(rcl_enable_ros_time_override(clock), RCL_RET_OK);
  ASSERT_EQ(rcl_set_ros_time_override(clock, now_ns), RCL_RET_OK);
}

TEST_F(FusionShellTest, ReusedStampsWaitForTheNewPoseAfterAReset)
{
  // A replay starts again: the map goes back in time, or the clock goes back by less than 1 s.
  for (const bool clock_goes_back : {false, true}) {
    SCOPED_TRACE(clock_goes_back);
    FusionShell shell(sim_time());
    set_time(shell, 0);
    ASSERT_TRUE(shell.tf_buffer().setTransform(map_in_camera(0, "rigid_mount"), "test", true));
    ASSERT_TRUE(shell.tf_buffer().setTransform(map_in_camera(10), "test"));
    observe(shell, 11);
    ASSERT_EQ(shell.core().processed_stamp(), 11'000'000'000);
    set_time(shell, 11'000'000'000);
    shell.process();
    if (clock_goes_back) {
      set_time(shell, 10'900'000'000);
      shell.process();
      EXPECT_TRUE(shell.core().current_map().empty());
    }
    shell.on_map(snapshot(10));
    shell.on_info(info(10));
    shell.on_image(image(10));
    shell.process();
    // The pose at 10 s is from the old run, so it must not color the new map.
    EXPECT_EQ(shell.core().processed_stamp(), 0);
    EXPECT_TRUE(
      shell.tf_buffer().canTransform("camera_optical", "rigid_mount", tf2::TimePointZero));
    ASSERT_TRUE(shell.tf_buffer().setTransform(map_in_camera(10), "test"));
    shell.process();
    EXPECT_EQ(shell.core().processed_stamp(), 10'000'000'000);
  }
}

TEST_F(FusionShellTest, TheNodeClockEndsTheCameraSide)
{
  FusionShell shell(sim_time());
  for (const int seconds : {10, 11, 12}) {
    observe(shell, seconds);
  }
  set_time(shell, 12'000'000'000);
  shell.on_map(snapshot(12, "right_cones"));
  EXPECT_EQ(shell.core().classified_keys, (std::set<MarkerKey>{{"left_cones", 7}}));
  // Older than the 0.5 s of camera_max_age_sec, without a new map.
  set_time(shell, 12'600'000'000);
  shell.process();
  EXPECT_EQ(shell.core().classified_keys, (std::set<MarkerKey>{{"right_cones", 7}}));
  EXPECT_EQ(shell.core().published_keys, (std::set<MarkerKey>{{"blue_cones", 7}}));
}

TEST_F(FusionShellTest, AStepBackOfTheSystemClockWithdrawsTheMapUntilANewOne)
{
  for (const std::int64_t step : {-5'000'000'000LL, -150'000'000LL}) {
    SCOPED_TRACE(step);
    FusionShell shell(rclcpp::NodeOptions{}, lhr_cpp::make_test_clock(0));
    // The node started on the clock of this computer, so 10 s is a step back too.
    set_time(shell, 10'000'000'000);
    shell.process();
    observe(shell, 10);
    ASSERT_FALSE(shell.core().current_map().empty());
    set_time(shell, 10'000'000'000 + step);
    shell.process();
    EXPECT_TRUE(shell.core().current_map().empty());
    shell.on_map(snapshot(9));
    EXPECT_FALSE(shell.core().current_map().empty());
  }
}

// One camera message with this stamp, then a good second. The good image must still color the map.
enum class Camera
{
  image,
  info
};
void expect_no_effect(FusionShell & shell, Camera kind, int future, int next)
{
  if (kind == Camera::image) {
    shell.on_image(image(future));
  } else {
    shell.on_info(info(future));
  }
  set_time(shell, next * 1'000'000'000LL);
  observe(shell, next);
  EXPECT_EQ(shell.core().processed_stamp(), next * 1'000'000'000LL);
}

TEST_F(FusionShellTest, ACameraStampInTheFutureDropsNoLaterImage)
{
  for (const auto kind : {Camera::image, Camera::info}) {
    SCOPED_TRACE(static_cast<int>(kind));
    FusionShell shell(sim_time());
    set_time(shell, 10'000'000'000);
    observe(shell, 10);
    skip(std::chrono::seconds{6});
    ::testing::internal::CaptureStderr();
    expect_no_effect(shell, kind, 15, 11);
    expect_no_effect(shell, kind, 15, 12);
    const auto log = ::testing::internal::GetCapturedStderr();
    // The second one is in the 5 s of the throttle.
    EXPECT_EQ(count(log, "stamp 5.000 s ahead of the clock"), 1U) << log;
    EXPECT_EQ(count(log, "ahead of the clock"), 1U) << log;
  }
}

TEST_F(FusionShellTest, ACameraClockMayLeadByTheLimit)
{
  FusionShell shell(sim_time());
  const auto send = [&shell] {
    shell.on_image(image(10));
    shell.on_info(info(10));
  };
  set_time(shell, 10'000'000'000 - kMaxCameraLeadNs - 1);
  send();
  EXPECT_TRUE(shell.core().images().empty());
  EXPECT_TRUE(shell.core().infos().empty());
  set_time(shell, 10'000'000'000 - kMaxCameraLeadNs);
  send();
  EXPECT_EQ(shell.core().images().size(), 1U);
  EXPECT_EQ(shell.core().infos().size(), 1U);
}

TEST_F(FusionShellTest, ALateImageOfTheOldRunDoesNotHideTheNewRun)
{
  for (const auto kind : {Camera::image, Camera::info}) {
    SCOPED_TRACE(static_cast<int>(kind));
    FusionShell shell(sim_time());
    set_time(shell, 30'000'000'000);
    observe(shell, 30);
    // The simulator starts again, and the reset is before the last message of the old run.
    set_time(shell, 10'000'000'000);
    shell.process();
    ASSERT_TRUE(shell.core().current_map().empty());
    expect_no_effect(shell, kind, 30, 11);
  }
}

TEST_F(FusionShellTest, AMapWithAStampInTheFutureIsStillAMap)
{
  FusionShell shell(sim_time());
  set_time(shell, 10'000'000'000);
  observe(shell, 10);
  // The planner needs the cones, with or without their colors.
  shell.on_map(snapshot(15));
  EXPECT_EQ(shell.core().last_map_stamp(), 15'000'000'000);
  EXPECT_EQ(shell.core().published_keys.size(), 1U);
  // The next good map is older, so the core starts again from it.
  set_time(shell, 11'000'000'000);
  observe(shell, 11);
  EXPECT_EQ(shell.core().last_map_stamp(), 11'000'000'000);
  EXPECT_EQ(shell.core().processed_stamp(), 11'000'000'000);
}

TEST_F(FusionShellTest, NoParameterChangesWhileTheNodeRuns)
{
  FusionShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(lhr_cpp::changeable_parameters(shell), std::vector<std::string>{});
}

TEST_F(FusionShellTest, AStepOfTheSystemClockDoesNotMoveTheTimer)
{
  const auto steady = lhr_cpp::make_test_clock(0);
  FusionShell shell(rclcpp::NodeOptions{}, steady);
  EXPECT_TRUE(lhr_cpp::first_timer_follows(shell, *steady, 100'000'000));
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
  // One ID with two sides is malformed too, also at one place.
  malformed->markers[1] = malformed->markers[0];
  malformed->markers[1].ns = "right_cones";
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

// Each process has its own topics. Two test runs on one machine then cannot hear each other.
std::string topic(const char * name)
{
  return "/fusion_shell_test_" + std::to_string(getpid()) + name;
}

// The real node and a peer on its topics, on sim time. Both use intra-process messages, so spin()
// delivers everything without a wait for DDS discovery.
class FusionShellIo
{
public:
  explicit FusionShellIo(const std::vector<rclcpp::Parameter> & parameters = {})
  : shell_(std::make_shared<FusionShell>(options(parameters))),
    peer_(std::make_shared<rclcpp::Node>(
      "fusion_shell_test_peer",
      rclcpp::NodeOptions{}.use_global_arguments(false).use_intra_process_comms(true)))
  {
    const auto map_qos = rclcpp::QoS(1).reliable().transient_local();
    map_ = peer_->create_publisher<MarkerArray>(topic("/lhr/sensor/cones_detected"), map_qos);
    image_ = peer_->create_publisher<sensor_msgs::msg::Image>(
      topic("/lhr/sensor/zed2i/left/image_rect"), rclcpp::SensorDataQoS());
    info_ = peer_->create_publisher<sensor_msgs::msg::CameraInfo>(
      topic("/lhr/sensor/zed2i/left/camera_info"), rclcpp::SensorDataQoS());
    tf_ = peer_->create_publisher<tf2_msgs::msg::TFMessage>(topic("/tf"), 100);
    clock_ =
      peer_->create_publisher<rosgraph_msgs::msg::Clock>(topic("/clock"), rclcpp::ClockQoS());
    const auto all = rclcpp::QoS(100).reliable().transient_local();
    fused_sub_ = peer_->create_subscription<MarkerArray>(
      topic("/lhr/perception/cones_fused"), all,
      [this](const MarkerArray & msg) { fused.push_back(msg); });
    classified_sub_ = peer_->create_subscription<MarkerArray>(
      topic("/lhr/perception/cones_classified"), all,
      [this](const MarkerArray & msg) { classified.push_back(msg); });
    executor_.add_node(shell_);
    executor_.add_node(peer_);
  }

  // Subscribes to an output only now, as a viewer that starts late does, and returns all that it
  // gets. The queue holds one message, as in the subscribers on the car.
  std::vector<MarkerArray> late_viewer(const std::string & name)
  {
    std::vector<MarkerArray> received;
    auto viewer = std::make_shared<rclcpp::Node>(
      "fusion_shell_test_viewer",
      rclcpp::NodeOptions{}.use_global_arguments(false).use_intra_process_comms(true));
    const auto subscription = viewer->create_subscription<MarkerArray>(
      name, rclcpp::QoS(1).reliable().transient_local(),
      [&received](const MarkerArray & msg) { received.push_back(msg); });
    executor_.add_node(viewer);
    executor_.spin_all(std::chrono::nanoseconds{0});
    executor_.remove_node(viewer);
    return received;
  }

  void send(const MarkerArray & msg) { publish(*map_, msg); }
  void send(const sensor_msgs::msg::Image & msg) { publish(*image_, msg); }
  void send(const sensor_msgs::msg::CameraInfo & msg) { publish(*info_, msg); }
  void send(const tf2_msgs::msg::TFMessage & msg) { publish(*tf_, msg); }
  void tick(std::int64_t now_ns)
  {
    publish(*clock_, rosgraph_msgs::msg::Clock().set__clock(rclcpp::Time(now_ns)));
  }

  std::vector<MarkerArray> fused;
  std::vector<MarkerArray> classified;

private:
  static rclcpp::NodeOptions options(const std::vector<rclcpp::Parameter> & parameters)
  {
    rclcpp::NodeOptions result = sim_time();
    auto & overrides = result.parameter_overrides();
    overrides.insert(overrides.end(), parameters.begin(), parameters.end());
    result.use_global_arguments(false).use_intra_process_comms(true).use_clock_thread(false);
    std::vector<std::string> args{"--ros-args"};
    for (const char * name :
         {"/clock", "/tf", "/lhr/sensor/cones_detected", "/lhr/sensor/zed2i/left/image_rect",
          "/lhr/sensor/zed2i/left/camera_info", "/lhr/perception/cones_fused",
          "/lhr/perception/cones_classified"}) {
      args.insert(args.end(), {"-r", std::string(name) + ":=" + topic(name)});
    }
    result.arguments(args);
    return result;
  }

  template <typename MessageT>
  void publish(rclcpp::Publisher<MessageT> & publisher, const MessageT & msg)
  {
    publisher.publish(msg);
    executor_.spin_all(std::chrono::nanoseconds{0});
  }

  std::shared_ptr<FusionShell> shell_;
  rclcpp::Node::SharedPtr peer_;
  rclcpp::Publisher<MarkerArray>::SharedPtr map_;
  rclcpp::Publisher<sensor_msgs::msg::Image>::SharedPtr image_;
  rclcpp::Publisher<sensor_msgs::msg::CameraInfo>::SharedPtr info_;
  rclcpp::Publisher<tf2_msgs::msg::TFMessage>::SharedPtr tf_;
  rclcpp::Publisher<rosgraph_msgs::msg::Clock>::SharedPtr clock_;
  rclcpp::Subscription<MarkerArray>::SharedPtr fused_sub_;
  rclcpp::Subscription<MarkerArray>::SharedPtr classified_sub_;
  rclcpp::executors::SingleThreadedExecutor executor_;
};

// What the core publishes for the same calls that the messages and the timer must make.
class ExpectedMaps
{
public:
  void map(const MarkerArray & msg, std::int64_t now_ns)
  {
    source_ = msg;
    const auto equal = [&msg](std::size_t a, std::size_t b) {
      return msg.markers[a] == msg.markers[b];
    };
    add(core_.on_map(map_markers(msg), equal, now_ns), now_ns);
  }
  void image(const sensor_msgs::msg::Image::ConstSharedPtr & msg)
  {
    core_.on_image(camera_image(msg));
  }
  void info(const sensor_msgs::msg::CameraInfo & msg) { core_.on_info(camera_info(msg)); }
  void process(std::int64_t now_ns, const TransformLookup & lookup)
  {
    add(core_.process(now_ns, lookup), now_ns);
  }

  std::vector<MarkerArray> fused;
  std::vector<MarkerArray> classified;

private:
  void add(const Outputs & outputs, std::int64_t now_ns)
  {
    EXPECT_TRUE(outputs.warnings.empty());
    for (const auto & publication : outputs.publications) {
      (publication.classified ? classified : fused)
        .push_back(to_message(publication.snapshot, &source_, now_ns));
    }
  }

  FusionCore core_{FusionConfig{}, 0};
  MarkerArray source_;
};

geometry_msgs::msg::TransformStamped transform_message(
  const std::string & parent, const std::string & child, std::int64_t stamp_ns,
  const Eigen::Isometry3d & pose)
{
  geometry_msgs::msg::TransformStamped result;
  result.header.frame_id = parent;
  result.header.stamp = rclcpp::Time(stamp_ns);
  result.child_frame_id = child;
  const Eigen::Quaterniond q(pose.rotation());
  result.transform.rotation.x = q.x();
  result.transform.rotation.y = q.y();
  result.transform.rotation.z = q.z();
  result.transform.rotation.w = q.w();
  result.transform.translation.x = pose.translation().x();
  result.transform.translation.y = pose.translation().y();
  result.transform.translation.z = pose.translation().z();
  return result;
}

std::map<int, std::string> namespaces(const MarkerArray & msg)
{
  std::map<int, std::string> result;
  for (const auto & marker : msg.markers) {
    if (marker.action == Marker::ADD) {
      result[marker.id] = marker.ns;
    }
  }
  return result;
}

TEST_F(FusionShellTest, PublishesTheCoresMapsFromTopicsTfAndTheTimer)
{
  // The optical frame: x right, y down, z forward, on a mount in front of a car that turns.
  Eigen::Matrix3d axes;
  axes << 0., 0., 1., -1., 0., 0., 0., -1., 0.;
  const Eigen::Isometry3d mount = Eigen::Translation3d(0.3, 0.06, 1.0) * Eigen::Quaterniond(axes);
  const auto car = [](int frame) -> Eigen::Isometry3d {
    return Eigen::Translation3d(2.0 + 0.1 * frame, -1.0, 0.0) *
           Eigen::AngleAxisd(0.4 + 0.02 * frame, Eigen::Vector3d::UnitZ());
  };
  struct Cone
  {
    int id;
    std::string ns;
    Eigen::Vector3d from_car;  // at frame 0
    std::vector<std::uint8_t> rgb;
  };
  // The LiDAR sides are the reverse of the colors, so the two output topics differ.
  const std::vector<Cone> cones{
    {1, "right_cones", {5., 1., 0.}, {0, 0, 255}},
    {2, "left_cones", {5., -1., 0.}, {255, 255, 0}},
    {3, "cones", {8., 0., 0.}, {}}};

  FusionShellIo io;
  ExpectedMaps expected;
  const TransformLookup no_image = [](const std::string &, std::int64_t) -> Eigen::Matrix4d {
    throw std::logic_error("no image to look up");
  };
  // Not a multiple of the 100 ms period, so the timer fires once for each tick.
  std::int64_t now_ns = 10'050'000'000;
  io.tick(now_ns);
  expected.process(now_ns, no_image);
  for (int frame = 0; frame < 3; ++frame) {
    SCOPED_TRACE(frame);
    const std::int64_t stamp_ns = now_ns;
    const Eigen::Matrix4d optical_from_map = (car(frame) * mount).inverse().matrix();
    auto image_msg = std::make_shared<sensor_msgs::msg::Image>();
    image_msg->header.frame_id = "camera_optical";
    image_msg->header.stamp = rclcpp::Time(stamp_ns);
    image_msg->width = 160;
    image_msg->height = 120;
    image_msg->step = 490;
    image_msg->encoding = "rgb8";
    image_msg->data.assign(120U * 490U, 0U);
    auto info_msg = info();
    info_msg.header = image_msg->header;
    info_msg.width = 160;
    info_msg.height = 120;
    info_msg.p = {100., 0., 80., 0., 0., 100., 60., 0., 0., 0., 1., 0.};
    MarkerArray map_msg;
    for (const auto & cone : cones) {
      const Eigen::Vector3d position = car(0) * cone.from_car;
      auto & marker = map_msg.markers.emplace_back(snapshot()->markers[0]);
      marker.id = cone.id;
      marker.ns = cone.ns;
      marker.header.stamp = rclcpp::Time(stamp_ns);
      marker.pose.position.x = position.x();
      marker.pose.position.y = position.y();
      marker.pose.position.z = position.z();
      if (cone.rgb.empty()) {
        continue;
      }
      // A colored square of 9 x 9 pixels where the camera sees the cone's sample point.
      const Eigen::Vector4d seen =
        optical_from_map * Eigen::Vector4d(position.x(), position.y(), position.z() + 0.1625, 1.);
      const auto column = static_cast<std::size_t>(100. * seen.x() / seen.z() + 80.);
      const auto row = static_cast<std::size_t>(100. * seen.y() / seen.z() + 60.);
      for (std::size_t y = row - 4; y <= row + 4; ++y) {
        for (std::size_t x = column - 4; x <= column + 4; ++x) {
          std::copy(cone.rgb.begin(), cone.rgb.end(), &image_msg->data.at(y * 490U + x * 3U));
        }
      }
    }
    tf2_msgs::msg::TFMessage tf;
    tf.transforms = {
      transform_message("map", "base_link", stamp_ns, car(frame)),
      transform_message("base_link", "camera_optical", stamp_ns, mount)};
    io.send(tf);
    io.send(map_msg);
    expected.map(map_msg, now_ns);
    io.send(info_msg);
    expected.info(info_msg);
    io.send(*image_msg);
    expected.image(image_msg);
    // Only the timer looks at the image.
    EXPECT_EQ(io.fused.size(), expected.fused.size());
    now_ns += 100'000'000;
    io.tick(now_ns);
    expected.process(now_ns, [&](const std::string & frame_id, std::int64_t at_ns) {
      EXPECT_EQ(frame_id, "camera_optical");
      EXPECT_EQ(at_ns, stamp_ns);
      return optical_from_map;
    });
    ASSERT_EQ(io.fused.size(), expected.fused.size());
    ASSERT_EQ(io.classified.size(), expected.classified.size());
  }
  EXPECT_EQ(io.fused, expected.fused);
  EXPECT_EQ(io.classified, expected.classified);
  // Three images confirm the colors, so the comparison above has labels in it.
  EXPECT_EQ(
    namespaces(io.fused.back()),
    (std::map<int, std::string>{{1, "blue_cones"}, {2, "yellow_cones"}, {3, "unknown_cones"}}));
  EXPECT_EQ(
    namespaces(io.classified.back()),
    (std::map<int, std::string>{{1, "left_cones"}, {2, "right_cones"}, {3, "cones"}}));
}

TEST_F(FusionShellTest, ALateViewerGetsTheWholeMapFromOneMessage)
{
  FusionShellIo io;
  io.tick(10'050'000'000);
  auto map = snapshot(10);
  auto gone = map->markers[0];
  gone.id = 8;
  map->markers.push_back(gone);
  io.send(*map);
  // Cone 8 goes. Its DELETE is in one message, and later messages do not repeat it.
  for (const int seconds : {11, 12}) {
    io.send(*snapshot(seconds, "right_cones"));
  }
  const std::map<std::string, std::string> outputs{
    {"/lhr/perception/cones_fused", "unknown_cones"},
    {"/lhr/perception/cones_classified", "right_cones"}};
  for (const auto & [name, ns] : outputs) {
    SCOPED_TRACE(name);
    const auto received = io.late_viewer(topic(name.c_str()));
    ASSERT_EQ(received.size(), 1U);
    ASSERT_EQ(received[0].markers.size(), 2U);
    // The DELETEALL removes the cones of every message that a viewer missed.
    EXPECT_EQ(received[0].markers[0].action, Marker::DELETEALL);
    EXPECT_EQ(received[0].markers[1].action, Marker::ADD);
    EXPECT_EQ(received[0].markers[1].header.stamp.sec, 12);
    EXPECT_EQ(namespaces(received[0]), (std::map<int, std::string>{{7, ns}}));
  }
}

// A camera 1 m above the map's origin that looks along x, and turns left by yaw. At yaw 0 it sees
// a point at (column, row) = (160 - 200 y / x, 60 + 100 (1 - z) / x).
constexpr std::uint32_t kWidth = 320;
constexpr std::uint32_t kHeight = 120;

tf2_msgs::msg::TFMessage camera_pose(std::int64_t stamp_ns, double yaw = 0.)
{
  Eigen::Matrix3d axes;
  axes << 0., 0., 1., -1., 0., 0., 0., -1., 0.;
  const Eigen::Isometry3d pose = Eigen::Translation3d(0., 0., 1.) *
                                 Eigen::AngleAxisd(yaw, Eigen::Vector3d::UnitZ()) *
                                 Eigen::Quaterniond(axes);
  tf2_msgs::msg::TFMessage result;
  result.transforms = {transform_message("map", "camera_optical", stamp_ns, pose)};
  return result;
}

sensor_msgs::msg::CameraInfo camera_info_at(std::int64_t stamp_ns)
{
  auto result = info();
  result.header.stamp = rclcpp::Time(stamp_ns);
  result.width = kWidth;
  result.height = kHeight;
  result.p = {200., 0., 160., 0., 0., 100., 60., 0., 0., 0., 1., 0.};
  result.roi.width = kWidth;
  result.roi.height = kHeight;
  return result;
}

sensor_msgs::msg::Image black_image(std::int64_t stamp_ns)
{
  sensor_msgs::msg::Image result;
  result.header.frame_id = "camera_optical";
  result.header.stamp = rclcpp::Time(stamp_ns);
  result.width = kWidth;
  result.height = kHeight;
  result.step = kWidth * 3U;
  result.encoding = "rgb8";
  result.data.assign(static_cast<std::size_t>(kHeight) * result.step, 0U);
  return result;
}

struct Patch
{
  std::size_t left;
  std::size_t top;
  std::size_t width;
  std::size_t height;
};

void paint(sensor_msgs::msg::Image & image, const Patch & patch, char color)
{
  const std::map<char, std::vector<std::uint8_t>> colors{
    {'b', {0, 0, 255}}, {'y', {255, 255, 0}}, {'c', {0, 255, 255}}};
  const auto & rgb = colors.at(color);
  for (std::size_t row = patch.top; row < patch.top + patch.height; ++row) {
    for (std::size_t column = patch.left; column < patch.left + patch.width; ++column) {
      std::copy(rgb.begin(), rgb.end(), &image.data.at(row * image.step + column * 3U));
    }
  }
}

Marker cone_at(int id, const std::string & ns, std::int64_t stamp_ns, double x, double y)
{
  Marker result = snapshot(0, ns)->markers[0];
  result.id = id;
  result.header.stamp = rclcpp::Time(stamp_ns);
  result.pose.position.x = x;
  result.pose.position.y = y;
  result.pose.position.z = 0.;
  return result;
}

// Five images, 0.1 s apart, show eleven cones. Then the node gets no image for 0.6 s. Each case
// changes one setting. Then only the cones that depend on this setting must change.
TEST_F(FusionShellTest, EachSettingChangesOnlyTheDecisionThatDependsOnIt)
{
  struct Cone
  {
    double x;
    std::size_t column;
    Patch patch;
    std::string shown;  // The color in each image: blue, yellow, cyan or none.
  };
  // The sample point of a cone at 5 m is in row 76.75. A patch over rows 55 to 85 shows the cone
  // also at the other sample height of this test, which is in row 64.
  const auto tall = [](std::size_t left) { return Patch{left, 55, 9, 31}; };
  // The cone at 15 m can be 7.4 pixels wide with the smaller margin of this test.
  const std::map<int, Cone> cones{
    {1, {5., 20, {15, 74, 11, 6}, "bbbbb"}},    // sample_height_m: a low patch
    {2, {15., 48, {45, 55, 7, 31}, "bbbbb"}},   // max_color_range_m: a cone at 17 m
    {3, {5., 76, tall(80), "bbbbb"}},           // pixel_margin: 4 pixels beside its patch
    {4, {5., 104, tall(100), "bbyyy"}},         // vote_window
    {5, {5., 132, tall(128), "---bb"}},         // min_color_votes
    {6, {5., 188, tall(184), "bbbyb"}},         // min_color_fraction
    {7, {5., 160, tall(156), "bbb--"}},         // id_reset_distance_m: moves in the third map
    {8, {5., 216, {214, 65, 5, 10}, "bbbbb"}},  // min_region_area: 50 pixels
    {9, {5., 244, tall(240), "ccccc"}},         // blue_hsv: hue 90
    {10, {5., 272, tall(268), "--bbb"}},        // map_max_age_sec: two images after the last map
    {11, {5., 300, tall(296), "yyyyy"}}};       // camera_max_age_sec, with all others
  using Sides = std::map<int, std::string>;
  Sides usual_fused;
  Sides usual_classified;
  for (const auto & [id, cone] : cones) {
    usual_fused[id] = "blue_cones";
    usual_classified[id] = "cones";
  }
  usual_fused[4] = usual_fused[5] = usual_fused[9] = "unknown_cones";
  usual_fused[11] = "yellow_cones";
  struct Case
  {
    std::vector<rclcpp::Parameter> parameters;
    Sides fused;
    Sides classified;
  };
  const std::vector<Case> cases{
    {{}, {}, {}},
    {{{"sample_height_m", 0.8}}, {{1, "unknown_cones"}}, {}},
    {{{"max_color_range_m", 10.0}}, {{2, "unknown_cones"}}, {}},
    {{{"pixel_margin", 2.0}}, {{3, "unknown_cones"}}, {}},
    {{{"vote_window", 4}}, {{4, "yellow_cones"}}, {}},
    {{{"min_color_votes", 2}}, {{5, "blue_cones"}}, {}},
    {{{"min_color_fraction", 0.9}}, {{6, "unknown_cones"}}, {}},
    {{{"id_reset_distance_m", 0.3}}, {{7, "unknown_cones"}}, {}},
    {{{"min_region_area", 60}}, {{8, "unknown_cones"}}, {}},
    {{{"blue_hsv", std::vector<std::int64_t>{85, 100, 50, 130, 255, 255}}},
     {{9, "blue_cones"}},
     {}},
    {{{"map_max_age_sec", 0.05}}, {{10, "unknown_cones"}}, {}},
    // The sides of the cones with a confirmed color in the last image.
    {{{"camera_max_age_sec", 0.8}},
     {},
     {{1, "left_cones"},
      {2, "left_cones"},
      {3, "left_cones"},
      {6, "left_cones"},
      {8, "left_cones"},
      {10, "left_cones"},
      {11, "right_cones"}}}};
  for (const auto & test : cases) {
    SCOPED_TRACE(test.parameters.empty() ? "defaults" : test.parameters[0].get_name());
    FusionShellIo io(test.parameters);
    std::int64_t now_ns = 10'050'000'000;
    io.tick(now_ns);
    for (std::size_t frame = 0; frame < 5; ++frame) {
      io.send(camera_pose(now_ns));
      MarkerArray map_msg;
      auto image_msg = black_image(now_ns);
      for (const auto & [id, cone] : cones) {
        const double y = (160. - static_cast<double>(cone.column)) * cone.x / 200.;
        const double moved = id == 7 && frame == 2 ? 0.4 : 0.;
        map_msg.markers.push_back(cone_at(id, "cones", now_ns, cone.x + moved, y));
        if (cone.shown[frame] != '-') {
          paint(image_msg, cone.patch, cone.shown[frame]);
        }
      }
      if (frame < 3) {
        io.send(map_msg);
      }
      io.send(camera_info_at(now_ns));
      io.send(image_msg);
      now_ns += 100'000'000;
      io.tick(now_ns);
    }
    // The last image is then 0.6 s old.
    io.tick(now_ns + 500'000'000);
    auto fused = test.fused;
    fused.insert(usual_fused.begin(), usual_fused.end());
    auto classified = test.classified;
    classified.insert(usual_classified.begin(), usual_classified.end());
    ASSERT_FALSE(io.fused.empty());
    ASSERT_FALSE(io.classified.empty());
    EXPECT_EQ(namespaces(io.fused.back()), fused);
    EXPECT_EQ(namespaces(io.classified.back()), classified);
  }
}

// The camera turns, and the map moves cone 1 and gives the ID of cone 2 to another cone. An image
// from the second frame arrives 1.8 s late. It fits only the map, the calibration and the pose of
// its own time.
TEST_F(FusionShellTest, LateImageMeetsTheMapCalibrationAndPoseOfItsOwnTime)
{
  FusionShellIo io({{"min_color_votes", 1}});
  constexpr std::int64_t kStart = 10'050'000'000;
  constexpr std::int64_t kImage = kStart + 100'000'000;
  for (std::int64_t stamp = kStart; stamp <= kImage + 1'800'000'000; stamp += 100'000'000) {
    io.tick(stamp);
    io.send(camera_pose(stamp, stamp == kImage ? 0. : 0.1));
    MarkerArray map_msg;
    // Less than id_reset_distance_m, but 18 pixels.
    map_msg.markers.push_back(cone_at(1, "right_cones", stamp, 5., stamp == kImage ? 0. : 0.45));
    map_msg.markers.push_back(cone_at(2, "left_cones", stamp, 5., stamp <= kImage ? -1.4 : -2.8));
    io.send(map_msg);
    // The camera runs at 30 Hz.
    for (const std::int64_t offset : {0, 33'333'333, 66'666'667}) {
      io.send(camera_info_at(stamp + offset));
    }
  }
  ASSERT_FALSE(io.fused.empty());
  ASSERT_FALSE(io.classified.empty());
  EXPECT_EQ(
    namespaces(io.fused.back()),
    (std::map<int, std::string>{{1, "unknown_cones"}, {2, "unknown_cones"}}));
  auto image_msg = black_image(kImage);
  paint(image_msg, {156, 72, 9, 9}, 'b');
  paint(image_msg, {212, 72, 9, 9}, 'y');
  io.send(image_msg);
  io.tick(kImage + 1'900'000'000);
  // The yellow cone lost its ID, so its color must not go to the cone that has the ID now.
  EXPECT_EQ(
    namespaces(io.fused.back()),
    (std::map<int, std::string>{{1, "blue_cones"}, {2, "unknown_cones"}}));
  // The image is too old to change a side for the planner.
  EXPECT_EQ(
    namespaces(io.classified.back()),
    (std::map<int, std::string>{{1, "right_cones"}, {2, "left_cones"}}));
}

// The simulation or the recording starts again, and the new map arrives before the clock goes back.
TEST_F(FusionShellTest, AMapWithAnOlderStampReplacesTheOldMap)
{
  FusionShellIo io;
  constexpr std::int64_t kOld = 10'050'000'000;
  constexpr std::int64_t kNew = 5'000'000'000;
  io.tick(kOld);
  MarkerArray before;
  before.markers = {
    cone_at(1, "left_cones", kOld, 5., 1.), cone_at(2, "right_cones", kOld, 5., -1.)};
  io.send(before);
  MarkerArray after;
  after.markers = {cone_at(1, "right_cones", kNew, 8., 2.)};
  io.send(after);
  for (const auto * maps : {&io.fused, &io.classified}) {
    ASSERT_FALSE(maps->empty());
    ASSERT_EQ(namespaces(maps->back()).size(), 1U);
    const auto & cone = maps->back().markers.back();
    EXPECT_EQ(cone.id, 1);
    EXPECT_EQ(cone.header, after.markers[0].header);
    EXPECT_EQ(cone.pose, after.markers[0].pose);
  }
  EXPECT_EQ(namespaces(io.classified.back()).at(1), "right_cones");
}

TEST(ToMessage, CopiesSourceMarkersAndStampsDeletionsWithTheirStamp)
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

TEST(ToMessage, ColorsEveryNamespaceAsFloat32)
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
