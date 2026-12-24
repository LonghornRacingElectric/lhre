#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <memory>
#include <nav_msgs/msg/odometry.hpp>
#include <numbers>
#include <rclcpp/rclcpp.hpp>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>
#include <visualization_msgs/msg/marker.hpp>

#include "lhr_skidpad_planner/skidpad_shell.hpp"
#include "lhr_vehicle/vehicle.hpp"

namespace lhr_skidpad_planner
{
namespace
{

class SkidpadShellTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() { rclcpp::init(0, nullptr); }
  static void TearDownTestSuite() { rclcpp::shutdown(); }
};

TEST_F(SkidpadShellTest, DeclaresThePythonParametersWithTheirOriginalTypesAndDefaults)
{
  SkidpadShell shell(rclcpp::NodeOptions{});
  EXPECT_STREQ(shell.get_name(), "skidpad_planner");
  const std::array<std::pair<const char *, double>, 14> expected{{
    {"fit_inlier_distance", 0.3},
    {"fit_rms_limit", 0.15},
    {"fit_min_arc_deg", 60.0},
    {"fit_max_offset_m", 1.5},
    {"fit_max_heading_deg", 10.0},
    {"fit_stable_m", 0.1},
    {"fit_range_m", 20.0},
    {"refit_max_step_m", 0.3},
    {"refit_max_step_deg", 2.0},
    {"refit_gain", 0.3},
    {"route_ahead_m", 10.0},
    {"exit_distance_m", 15.0},
    {"max_cte_m", 1.0},
    {"odom_timeout_s", 0.5},
  }};
  for (const auto & [name, value] : expected) {
    EXPECT_DOUBLE_EQ(shell.get_parameter(name).as_double(), value) << name;
  }
  EXPECT_EQ(shell.get_parameter("fit_min_cones_per_circle").as_int(), 6);
  EXPECT_EQ(shell.get_parameter("fit_stable_frames").as_int(), 5);
  EXPECT_EQ(shell.get_parameter("cone_topic").as_string(), "/lhr/sensor/cones_detected");
  EXPECT_TRUE(shell.get_parameter("color_topic").as_string().empty());
  EXPECT_FALSE(shell.get_parameter("trace_replay_lineage").as_bool());
  EXPECT_EQ(
    shell.subscribed_topics(),
    (std::vector<std::string>{"/lhr/vehicle/odom", "/lhr/sensor/cones_detected"}));
}

TEST_F(SkidpadShellTest, UsesTopicAndLimitOverrides)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"cone_topic", "/cones"},
     {"color_topic", "/colors"},
     {"fit_stable_frames", std::int64_t{3}},
     {"route_ahead_m", 7.0}});
  SkidpadShell shell(options);
  EXPECT_EQ(shell.get_parameter("fit_stable_frames").as_int(), 3);
  EXPECT_DOUBLE_EQ(shell.get_parameter("route_ahead_m").as_double(), 7.0);
  EXPECT_EQ(
    shell.subscribed_topics(),
    (std::vector<std::string>{"/lhr/vehicle/odom", "/cones", "/colors"}));
}

TEST_F(SkidpadShellTest, RejectsInvalidRefitGainOverride)
{
  rclcpp::NodeOptions options;
  options.append_parameter_override("refit_gain", 1.01);
  EXPECT_THROW(SkidpadShell invalid(options), std::invalid_argument);
}

TEST_F(SkidpadShellTest, OnlyValidMapOdometryStartsAcquisition)
{
  rclcpp::NodeOptions options;
  options.append_parameter_override("use_sim_time", true);
  SkidpadShell shell(options);
  auto odom = std::make_shared<nav_msgs::msg::Odometry>();
  odom->pose.pose.orientation.w = 1.0;
  odom->header.frame_id = "odom";
  shell.on_odometry(odom);
  const auto waiting = shell.tick();
  EXPECT_TRUE(waiting.path.empty());
  EXPECT_FALSE(waiting.emergency);
  EXPECT_NE(waiting.status_json.find("WAIT"), std::string::npos);

  odom->header.frame_id = "map";
  shell.on_odometry(odom);
  const auto acquiring = shell.tick();
  EXPECT_TRUE(acquiring.path.empty());
  EXPECT_FALSE(acquiring.emergency);
  EXPECT_NE(acquiring.status_json.find("ACQUIRE"), std::string::npos);
}

TEST(SkidpadShellDecoding, ChecksMapCoordinatesAndConvertsQuaternionToYaw)
{
  nav_msgs::msg::Odometry message;
  message.header.frame_id = "map";
  message.pose.pose.position.x = 4.0;
  message.pose.pose.position.y = -3.0;
  auto & orientation = message.pose.pose.orientation;
  orientation.x = 0.1;
  orientation.y = 0.2;
  orientation.z = 0.3;
  orientation.w = std::sqrt(0.86);
  const auto pose = decode_odometry(message);
  ASSERT_TRUE(pose.has_value());
  EXPECT_DOUBLE_EQ(pose->x, 4.0);
  EXPECT_DOUBLE_EQ(pose->y, -3.0);
  EXPECT_NEAR(pose->yaw, std::atan2(0.6 * std::sqrt(0.86) + 0.04, 0.74), 1e-12);

  message.pose.pose.position.y = std::numeric_limits<double>::infinity();
  EXPECT_FALSE(decode_odometry(message));
  message.pose.pose.position.y = -3.0;
  orientation.z = std::numeric_limits<double>::quiet_NaN();
  EXPECT_FALSE(decode_odometry(message));
}

using visualization_msgs::msg::Marker;
using visualization_msgs::msg::MarkerArray;

Marker cone_marker(const std::string & name, double x)
{
  Marker marker;
  marker.ns = name;
  marker.pose.position.x = x;
  marker.pose.position.y = -x;
  marker.header.frame_id = "map";
  marker.action = Marker::ADD;
  return marker;
}

TEST(SkidpadShellDecoding, FiltersMarkersAndPreservesTheirOrder)
{
  Marker deleted = cone_marker("yellow_cones", 5.0);
  deleted.action = Marker::DELETE;
  Marker other_frame = cone_marker("blue_cones", 6.0);
  other_frame.header.frame_id = "base_link";
  MarkerArray message;
  message.markers = {
    cone_marker("yellow_cones", 1.0),
    cone_marker("orange_cones", 2.0),
    cone_marker("blue_cones", 3.0),
    deleted,
    other_frame,
    cone_marker("yellow_cones", std::numeric_limits<double>::quiet_NaN())};

  const auto uncolored = decode_cones(message, false);
  ASSERT_EQ(uncolored.points.size(), 3U);
  EXPECT_DOUBLE_EQ(uncolored.points[0].x, 1.0);
  EXPECT_DOUBLE_EQ(uncolored.points[1].x, 2.0);
  EXPECT_DOUBLE_EQ(uncolored.points[2].x, 3.0);
  EXPECT_TRUE(uncolored.colors.empty());

  const auto colored = decode_cones(message, true);
  ASSERT_EQ(colored.points.size(), 2U);
  EXPECT_DOUBLE_EQ(colored.points[0].y, -1.0);
  EXPECT_DOUBLE_EQ(colored.points[1].y, -3.0);
  EXPECT_EQ(colored.colors, (std::vector<int>{1, 0}));
  EXPECT_TRUE(decode_cones(MarkerArray{}, true).points.empty());
}

MarkerArray::SharedPtr ring_map(std::uint32_t stamp_ns, double dx = 0.0)
{
  auto map = std::make_shared<MarkerArray>();
  for (const double center : {-kMidRadius, kMidRadius}) {
    for (const double radius : {kInnerConeRadius, kOuterConeRadius}) {
      for (int i = 0; i < 16; ++i) {
        const double angle = std::numbers::pi * i / 8.0;
        Marker marker = cone_marker("cones", 5.0 + dx + center + radius * std::cos(angle));
        marker.pose.position.y = radius * std::sin(angle);
        marker.header.stamp.nanosec = stamp_ns;
        map->markers.push_back(marker);
      }
    }
  }
  return map;
}

// The car waits on the pad while four maps arrive. Returns the log of each tick.
std::vector<std::string> replay_maps(bool trace, std::vector<Tick> & ticks)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"use_sim_time", true},
     {"fit_range_m", 40.0},
     {"fit_stable_frames", std::int64_t{2}},
     {"trace_replay_lineage", trace}});
  SkidpadShell shell(options);
  auto * clock = shell.get_clock()->get_clock_handle();
  EXPECT_EQ(rcl_enable_ros_time_override(clock), RCL_RET_OK);
  EXPECT_EQ(rcl_set_ros_time_override(clock, 1'000'000'000), RCL_RET_OK);
  auto odom = std::make_shared<nav_msgs::msg::Odometry>();
  odom->header.frame_id = "map";
  odom->pose.pose.position.x = 5.0;
  // Near the staging pose, 15 m behind the line. The fit allows 1.5 m of error.
  odom->pose.pose.position.y = -17.0;
  odom->pose.pose.orientation.z = std::sqrt(0.5);
  odom->pose.pose.orientation.w = std::sqrt(0.5);
  shell.on_odometry(odom);
  std::vector<std::string> logs;
  // The first two maps acquire the layout. The refit rejects the 1 m step and takes the 0.1 m one.
  for (const auto & map : {ring_map(10), ring_map(20), ring_map(30, 1.0), ring_map(40, 0.1)}) {
    shell.on_cones(map);
    ::testing::internal::CaptureStderr();
    ticks.push_back(shell.tick());
    logs.push_back(::testing::internal::GetCapturedStderr());
  }
  return logs;
}

TEST_F(SkidpadShellTest, TracesTheMapBehindTheLayoutAndChangesNoOutput)
{
  std::vector<Tick> ticks;
  const auto logs = replay_maps(true, ticks);
  ASSERT_EQ(logs.size(), 4U);
  // No path yet, so there is nothing to trace.
  EXPECT_TRUE(ticks[0].path.empty());
  EXPECT_EQ(logs[0].find("LHR_HEADROOM"), std::string::npos) << logs[0];
  const std::array<const char *, 4> maps{nullptr, "20", "20", "40"};
  for (std::size_t i = 1; i < logs.size(); ++i) {
    EXPECT_FALSE(ticks[i].path.empty());
    EXPECT_NE(
      logs[i].find(std::string("LHR_HEADROOM_PATH map_ns=") + maps[i] + " path_ns=1000000000"),
      std::string::npos)
      << logs[i];
  }

  std::vector<Tick> untraced;
  for (const auto & log : replay_maps(false, untraced)) {
    EXPECT_EQ(log.find("LHR_HEADROOM"), std::string::npos) << log;
  }
  ASSERT_EQ(untraced.size(), ticks.size());
  for (std::size_t i = 0; i < ticks.size(); ++i) {
    EXPECT_EQ(untraced[i].status_json, ticks[i].status_json);
    ASSERT_EQ(untraced[i].path.size(), ticks[i].path.size());
    for (std::size_t j = 0; j < ticks[i].path.size(); ++j) {
      EXPECT_EQ(untraced[i].path[j].x, ticks[i].path[j].x);
      EXPECT_EQ(untraced[i].path[j].y, ticks[i].path[j].y);
    }
  }
}

// The car's foremost point is 15 m plus error_m behind the timing line. The fit
// allows 0.1 m, so it accepts the layout only if the shell uses the right nose.
bool acquires_with_staging_error(double error_m)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"use_sim_time", true},
     {"fit_range_m", 40.0},
     {"fit_stable_frames", std::int64_t{2}},
     {"fit_max_offset_m", 0.1}});
  SkidpadShell shell(options);
  const auto vehicle = lhr_vehicle::load_vehicle();
  const double nose =
    std::max(vehicle.body_front_x_m(), vehicle.wheelbase_m + vehicle.wheel_radius_m);
  auto odom = std::make_shared<nav_msgs::msg::Odometry>();
  odom->header.frame_id = "map";
  odom->pose.pose.position.x = 5.0;
  odom->pose.pose.position.y = -(15.0 + nose + error_m);
  odom->pose.pose.orientation.z = std::sqrt(0.5);
  odom->pose.pose.orientation.w = std::sqrt(0.5);
  shell.on_odometry(odom);
  shell.on_cones(ring_map(10));
  shell.on_cones(ring_map(20));
  return !shell.tick().path.empty();
}

TEST_F(SkidpadShellTest, MeasuresTheStagingDistanceFromTheForemostPointOfTheCar)
{
  EXPECT_TRUE(acquires_with_staging_error(0.0));
  EXPECT_FALSE(acquires_with_staging_error(0.2));
  EXPECT_FALSE(acquires_with_staging_error(-0.2));
}

TEST(SkidpadShellEncoding, SamplesBothLayoutCirclesInMapCoordinates)
{
  std_msgs::msg::Header header;
  header.frame_id = "map";
  header.stamp.sec = 2;
  const auto result = layout_markers(Pose{10.0, 20.0, std::numbers::pi / 2.0}, header);
  ASSERT_EQ(result.markers.size(), 2U);
  for (const auto & marker : result.markers) {
    EXPECT_EQ(marker.header, header);
    EXPECT_EQ(marker.ns, "skidpad_layout");
    EXPECT_EQ(marker.type, Marker::LINE_STRIP);
    EXPECT_EQ(marker.action, Marker::ADD);
    EXPECT_DOUBLE_EQ(marker.scale.x, 0.1);
    EXPECT_FLOAT_EQ(marker.color.g, 1.0F);
    EXPECT_FLOAT_EQ(marker.color.a, 1.0F);
    ASSERT_EQ(marker.points.size(), 121U);
    EXPECT_DOUBLE_EQ(marker.points.front().z, 0.05);
    EXPECT_NEAR(marker.points.front().x, marker.points.back().x, 1e-12);
    EXPECT_NEAR(marker.points.front().y, marker.points.back().y, 1e-12);
  }
  EXPECT_EQ(result.markers[0].id, 0);
  EXPECT_EQ(result.markers[1].id, 1);
  EXPECT_NEAR(result.markers[0].points.front().x, 10.0, 1e-12);
  EXPECT_NEAR(result.markers[0].points.front().y, 20.0, 1e-12);
  EXPECT_NEAR(result.markers[1].points.front().x, 10.0, 1e-12);
  EXPECT_NEAR(result.markers[1].points.front().y, 38.25, 1e-12);
}

}  // namespace
}  // namespace lhr_skidpad_planner
