// The shell: the node's parameters (names, types, defaults), the topics it subscribes to,
// message decoding, and handlers through to a tick's result. The last tests run the node on
// its topics, through intra-process messages. No test waits on discovery, and simulated time
// holds the node's clock.
#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <functional>
#include <limits>
#include <memory>
#include <nav_msgs/msg/odometry.hpp>
#include <numbers>
#include <rclcpp/rclcpp.hpp>
#include <rosgraph_msgs/msg/clock.hpp>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>
#include <visualization_msgs/msg/marker.hpp>

#include "lhr_cpp/test_clock.hpp"
#include "lhr_cpp/test_parameters.hpp"
#include "lhr_skidpad_planner/skidpad_shell.hpp"
#include "lhr_vehicle/vehicle.hpp"

namespace lhr_skidpad_planner
{
namespace
{

class SkidpadShellTest : public ::testing::Test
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

// Count the parameters that the node itself declares. Every rclcpp node has the other ones.
std::size_t own_parameters(const rclcpp::Node & node)
{
  const auto names = node.list_parameters({}, 0).names;
  return static_cast<std::size_t>(
    std::count_if(names.begin(), names.end(), [](const std::string & name) {
      return name != "use_sim_time" && name != "start_type_description_service" &&
             name.rfind("qos_overrides.", 0) != 0;
    }));
}

// test_defaults.py pins the same values for the launch file. Change both together.
TEST_F(SkidpadShellTest, DeclaresItsParametersWithTheirTypesAndDefaults)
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
  EXPECT_EQ(shell.get_parameter("mission").as_string(), "");
  EXPECT_EQ(own_parameters(shell), expected.size() + 6);
  EXPECT_EQ(
    shell.subscribed_topics(),
    (std::vector<std::string>{
      "/lhr/vehicle/odom", "/lhr/mission/status", "/lhr/sensor/cones_detected"}));
}

TEST_F(SkidpadShellTest, UsesTopicAndLimitOverrides)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"cone_topic", "/cones"},
     {"color_topic", "/colors"},
     {"mission", "skidpad"},
     {"fit_stable_frames", std::int64_t{3}},
     {"route_ahead_m", 7.0}});
  SkidpadShell shell(options);
  EXPECT_EQ(shell.get_parameter("fit_stable_frames").as_int(), 3);
  EXPECT_DOUBLE_EQ(shell.get_parameter("route_ahead_m").as_double(), 7.0);
  EXPECT_EQ(
    shell.subscribed_topics(),
    (std::vector<std::string>{
      "/lhr/vehicle/odom", "/lhr/mission/status", "/lhr/mission/selected", "/cones", "/colors"}));
}

TEST_F(SkidpadShellTest, RejectsInvalidLimitOverrides)
{
  const std::array<rclcpp::Parameter, 3> invalid{{
    {"refit_gain", 1.01},
    {"max_cte_m", 0.0},
    {"fit_min_cones_per_circle", std::int64_t{2}},
  }};
  for (const auto & limit : invalid) {
    rclcpp::NodeOptions options;
    options.parameter_overrides({limit});
    EXPECT_THROW(SkidpadShell shell(options), std::invalid_argument) << limit.get_name();
  }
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

// The cones of ring_map() in the camera's colors, or each in the other color.
MarkerArray::SharedPtr color_map(bool swapped)
{
  auto map = ring_map(0);
  const std::size_t per_ring = map->markers.size() / kRingColors.size();
  for (std::size_t i = 0; i < map->markers.size(); ++i) {
    const bool blue = (kRingColors.at(i / per_ring) == 0) != swapped;
    map->markers[i].ns = blue ? "blue_cones" : "yellow_cones";
  }
  return map;
}

// A pose in the map frame that points up the entry lane of ring_map().
nav_msgs::msg::Odometry::SharedPtr odometry(double x, double y)
{
  auto odom = std::make_shared<nav_msgs::msg::Odometry>();
  odom->header.frame_id = "map";
  odom->pose.pose.position.x = x;
  odom->pose.pose.position.y = y;
  odom->pose.pose.orientation.z = std::sqrt(0.5);
  odom->pose.pose.orientation.w = std::sqrt(0.5);
  return odom;
}

void set_time(SkidpadShell & shell, std::int64_t now_ns)
{
  EXPECT_EQ(rcl_set_ros_time_override(shell.get_clock()->get_clock_handle(), now_ns), RCL_RET_OK);
}

// A shell at 1 s of simulated time, with the car on the staging spot of ring_map().
// Two maps acquire the layout.
std::unique_ptr<SkidpadShell> staged_shell(bool trace = false)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"use_sim_time", true},
     {"fit_range_m", 40.0},
     {"fit_stable_frames", std::int64_t{2}},
     {"trace_replay_lineage", trace}});
  auto shell = std::make_unique<SkidpadShell>(options);
  EXPECT_EQ(rcl_enable_ros_time_override(shell->get_clock()->get_clock_handle()), RCL_RET_OK);
  set_time(*shell, 1'000'000'000);
  // Near the staging pose, 15 m behind the line. The fit allows 1.5 m of error.
  shell->on_odometry(odometry(5.0, -17.0));
  return shell;
}

// Whether a tick's status has this text.
bool says(const Tick & tick, const std::string & text)
{
  return tick.status_json.find(text) != std::string::npos;
}

TEST_F(SkidpadShellTest, ThePathStartsAtTheStagedCarOnceTheFitIsSteady)
{
  const auto shell = staged_shell();
  shell->on_cones(ring_map(10));
  EXPECT_TRUE(shell->tick().path.empty());  // the mission manager stays OFF
  shell->on_cones(ring_map(20));
  const auto tick = shell->tick();
  ASSERT_GT(tick.path.size(), 40U);
  EXPECT_LT(std::hypot(tick.path.front().x - 5.0, tick.path.front().y + 17.0), 0.6);
  EXPECT_FALSE(tick.emergency);
  EXPECT_TRUE(says(tick, "ENTRY")) << tick.status_json;
}

TEST_F(SkidpadShellTest, ContradictingCameraColorsStopAcquisition)
{
  const auto shell = staged_shell();
  shell->on_colors(color_map(true));
  for (int i = 0; i < 4; ++i) {
    shell->on_cones(ring_map(10));
    const auto tick = shell->tick();
    EXPECT_TRUE(tick.path.empty());
    EXPECT_TRUE(says(tick, "ACQUIRE")) << tick.status_json;
    EXPECT_TRUE(says(tick, "camera colors disagree")) << tick.status_json;
  }
  shell->on_colors(color_map(false));
  shell->on_cones(ring_map(20));
  shell->on_cones(ring_map(30));
  const auto tick = shell->tick();
  EXPECT_FALSE(tick.path.empty());
  EXPECT_TRUE(says(tick, "\"colors_disagree\": 0")) << tick.status_json;
}

TEST_F(SkidpadShellTest, AFaultGivesAnEmergencyOnEveryTick)
{
  const auto shell = staged_shell();
  shell->on_cones(ring_map(10));
  shell->on_cones(ring_map(20));
  ASSERT_FALSE(shell->tick().path.empty());
  // The third pose is back on the route: the fault stays latched.
  for (const auto & odom : {odometry(7.0, -16.5), odometry(7.0, -16.5), odometry(5.0, -16.0)}) {
    shell->on_odometry(odom);
    const auto tick = shell->tick();
    EXPECT_TRUE(tick.emergency);
    EXPECT_TRUE(tick.path.empty());
    EXPECT_TRUE(says(tick, "off the route")) << tick.status_json;
  }
}

TEST_F(SkidpadShellTest, StaleOdometryWithholdsThePathWithoutAFault)
{
  const auto shell = staged_shell();
  shell->on_cones(ring_map(10));
  shell->on_cones(ring_map(20));
  // odom_timeout_s is 0.5 s, and the pose came at 1 s.
  set_time(*shell, 1'400'000'000);
  EXPECT_FALSE(shell->tick().path.empty());
  set_time(*shell, 1'600'000'000);
  const auto stale = shell->tick();
  EXPECT_TRUE(stale.path.empty());
  EXPECT_FALSE(stale.emergency);
  EXPECT_TRUE(says(stale, "ENTRY")) << stale.status_json;
}

TEST_F(SkidpadShellTest, AStepOfTheSystemClockDoesNotAgeTheOdometry)
{
  constexpr std::int64_t kSystem = 100'000'000'000;
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"fit_range_m", 40.0}, {"fit_stable_frames", std::int64_t{2}}});
  for (const std::int64_t step : lhr_cpp::kClockSteps) {
    SCOPED_TRACE(step);
    const auto steady = lhr_cpp::make_test_clock(1'000'000'000);
    SkidpadShell shell(options, steady);
    lhr_cpp::set_test_clock(*shell.get_clock(), kSystem);
    shell.on_odometry(odometry(5.0, -17.0));
    shell.on_cones(ring_map(10));
    shell.on_cones(ring_map(20));
    lhr_cpp::set_test_clock(*shell.get_clock(), kSystem + step);
    lhr_cpp::set_test_clock(*steady, 1'400'000'000);
    EXPECT_FALSE(shell.tick().path.empty());
    lhr_cpp::set_test_clock(*steady, 1'600'000'000);
    const auto stale = shell.tick();
    EXPECT_TRUE(stale.path.empty());
    EXPECT_FALSE(stale.emergency);
  }
}

TEST_F(SkidpadShellTest, NoParameterChangesWhileTheNodeRuns)
{
  SkidpadShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(lhr_cpp::changeable_parameters(shell), std::vector<std::string>{});
}

TEST_F(SkidpadShellTest, AStepOfTheSystemClockDoesNotMoveTheTimer)
{
  const auto steady = lhr_cpp::make_test_clock(0);
  SkidpadShell shell(rclcpp::NodeOptions{}, steady);
  EXPECT_TRUE(lhr_cpp::first_timer_follows(shell, *steady, 50'000'000));
}

// The car waits on the pad while four maps arrive. Returns the log of each tick.
std::vector<std::string> replay_maps(bool trace, std::vector<Tick> & ticks)
{
  const auto shell = staged_shell(trace);
  std::vector<std::string> logs;
  // The first two maps acquire the layout. The refit rejects the 1 m step and takes the 0.1 m one.
  for (const auto & map : {ring_map(10), ring_map(20), ring_map(30, 1.0), ring_map(40, 0.1)}) {
    shell->on_cones(map);
    ::testing::internal::CaptureStderr();
    ticks.push_back(shell->tick());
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

constexpr double kNorth = std::numbers::pi / 2.0;
constexpr double kDegree = std::numbers::pi / 180.0;

nav_msgs::msg::Odometry odometry(const Pose & pose)
{
  nav_msgs::msg::Odometry message;
  message.header.frame_id = "map";
  message.pose.pose.position.x = pose.x;
  message.pose.pose.position.y = pose.y;
  message.pose.pose.orientation.z = std::sin(pose.yaw / 2.0);
  message.pose.pose.orientation.w = std::cos(pose.yaw / 2.0);
  return message;
}

// SkidpadShell with the functions of SkidpadCore, so that one scenario runs on both.
class ShellCalls
{
public:
  explicit ShellCalls(const std::vector<rclcpp::Parameter> & overrides)
  : shell_(rclcpp::NodeOptions{}.parameter_overrides(overrides))
  {
    EXPECT_EQ(rcl_enable_ros_time_override(clock()), RCL_RET_OK);
  }

  void odom(const Pose & pose, double now)
  {
    set_time(now);
    shell_.on_odometry(std::make_shared<nav_msgs::msg::Odometry>(odometry(pose)));
  }

  void cones(const std::vector<Point> & points)
  {
    auto map = std::make_shared<MarkerArray>();
    for (const Point point : points) {
      map->markers.push_back(cone_marker("cones", point.x));
      map->markers.back().pose.position.y = point.y;
    }
    shell_.on_cones(map);
  }

  Tick tick(double now)
  {
    set_time(now);
    return shell_.tick();
  }

private:
  rcl_clock_t * clock() { return shell_.get_clock()->get_clock_handle(); }
  void set_time(double now)
  {
    EXPECT_EQ(rcl_set_ros_time_override(clock(), std::llround(now * 1e9)), RCL_RET_OK);
  }

  SkidpadShell shell_;
};

// Each limit of the planner changes a tick of this run.
template <typename Planner>
std::vector<Tick> acquire_and_refit(Planner planner)
{
  // Cones up to 0.1 m off the rings of a layout at (dx, 0) with the heading yaw.
  const auto cones = [](double dx, double yaw) {
    std::vector<Point> points;
    for (const double center : {-kMidRadius, kMidRadius}) {
      for (const double radius : {kInnerConeRadius, kOuterConeRadius}) {
        for (int i = 0; i < 16; ++i) {
          const double angle = yaw + std::numbers::pi * (i + 0.5) / 8.0;
          const double error = 0.1 * std::sin(static_cast<double>(points.size()));
          points.push_back(
            {dx + center * std::cos(yaw) + (radius + error) * std::cos(angle),
             center * std::sin(yaw) + (radius + error) * std::sin(angle)});
        }
      }
    }
    return points;
  };
  std::vector<Tick> ticks;
  // Staged with an error of 0.4 m and 2 degrees.
  planner.odom(Pose{0.4, -17.3, kNorth - 2.0 * kDegree}, 1.0);
  for (int i = 0; i < 6; ++i) {
    planner.cones(cones(0.02 * i, 0.0));
    ticks.push_back(planner.tick(1.0));
  }
  planner.cones(cones(0.2, 0.5 * kDegree));
  ticks.push_back(planner.tick(1.0));
  ticks.push_back(planner.tick(1.2));
  return ticks;
}

// The largest path difference between two runs in m. Infinity is another number of points or
// another emergency flag.
double difference(const std::vector<Tick> & a, const std::vector<Tick> & b)
{
  double largest = 0.0;
  for (std::size_t i = 0; i < a.size(); ++i) {
    if (a[i].emergency != b[i].emergency || a[i].path.size() != b[i].path.size()) {
      return std::numeric_limits<double>::infinity();
    }
    for (std::size_t j = 0; j < a[i].path.size(); ++j) {
      largest = std::max(
        largest, std::hypot(a[i].path[j].x - b[i].path[j].x, a[i].path[j].y - b[i].path[j].y));
    }
  }
  return largest;
}

TEST_F(SkidpadShellTest, EachLimitReachesItsFieldOfTheCore)
{
  struct Limit
  {
    rclcpp::Parameter parameter;
    std::function<void(PlannerConfig &)> apply;
  };
  const std::vector<Limit> limits{
    {{"fit_inlier_distance", 0.05}, [](auto & c) { c.fit_inlier_distance = 0.05; }},
    {{"fit_rms_limit", 0.01}, [](auto & c) { c.fit_rms_limit = 0.01; }},
    {{"fit_min_cones_per_circle", 40}, [](auto & c) { c.fit_min_cones_per_circle = 40; }},
    {{"fit_min_arc_deg", 300.0}, [](auto & c) { c.fit_min_arc_deg = 300.0; }},
    {{"fit_max_offset_m", 0.1}, [](auto & c) { c.fit_max_offset_m = 0.1; }},
    {{"fit_max_heading_deg", 1.0}, [](auto & c) { c.fit_max_heading_deg = 1.0; }},
    {{"fit_stable_frames", 2}, [](auto & c) { c.fit_stable_frames = 2; }},
    {{"fit_stable_m", 0.001}, [](auto & c) { c.fit_stable_m = 0.001; }},
    {{"fit_range_m", 10.0}, [](auto & c) { c.fit_range_m = 10.0; }},
    {{"refit_max_step_m", 0.05}, [](auto & c) { c.refit_max_step_m = 0.05; }},
    {{"refit_max_step_deg", 0.1}, [](auto & c) { c.refit_max_step_deg = 0.1; }},
    {{"refit_gain", 1.0}, [](auto & c) { c.refit_gain = 1.0; }},
    {{"route_ahead_m", 5.0}, [](auto & c) { c.route_ahead_m = 5.0; }},
    {{"exit_distance_m", 5.0}, [](auto & c) { c.exit_distance_m = 5.0; }},
    {{"max_cte_m", 0.1}, [](auto & c) { c.max_cte_m = 0.1; }},
    {{"odom_timeout_s", 0.1}, [](auto & c) { c.odom_timeout_s = 0.1; }}};
  PlannerConfig base;
  // The path is the complete route, so that it shows the exit.
  base.route_ahead_m = 1000.0;
  // The fit does not need the exact nose position. The shell reads it from the vehicle files.
  base.nose_m = 2.4;
  const auto unchanged = acquire_and_refit(SkidpadCore(base));
  ASSERT_FALSE(unchanged.back().path.empty());
  for (const auto & [parameter, apply] : limits) {
    SCOPED_TRACE(parameter.get_name());
    PlannerConfig config = base;
    apply(config);
    const auto expected = acquire_and_refit(SkidpadCore(config));
    EXPECT_GT(difference(expected, unchanged), 1e-3);
    // The last value of a repeated override counts.
    const auto actual = acquire_and_refit<ShellCalls>(
      ShellCalls({{"use_sim_time", true}, {"route_ahead_m", 1000.0}, parameter}));
    EXPECT_LT(difference(actual, expected), 1e-4);
  }
}

constexpr char kPrefix[] = "/skidpad_shell_test";

std::string topic(const char * name) { return std::string(kPrefix) + name; }

// Rule D.10.1: the circles are 15.25 m and 21.25 m across. Their centers are 18.25 m apart. A cone
// is 0.228 m wide and touches its circle from outside the track. The topic tests use these numbers
// and not the constants of the node.
constexpr double kDrivenRadius = 18.25 / 2.0;
constexpr double kInnerCones = (15.25 - 0.228) / 2.0;
constexpr double kOuterCones = (21.25 + 0.228) / 2.0;

// The place of the figure eight in the map in the topic tests.
const Pose kLayout{12.0, -40.0, 0.6};

// The drift is the error of the map in x. It moves the car and the cones together.
Pose to_map(const Pose & pose, double drift = 0.0)
{
  const double c = std::cos(kLayout.yaw);
  const double s = std::sin(kLayout.yaw);
  return {
    kLayout.x + drift + c * pose.x - s * pose.y, kLayout.y + s * pose.x + c * pose.y,
    kLayout.yaw + pose.yaw};
}

// The cones of both circles. The blue cones are on the left of the car's route.
MarkerArray figure_eight(bool swap_colors = false, double drift = 0.0)
{
  MarkerArray map;
  for (const double side : {-1.0, 1.0}) {
    for (const bool inner : {true, false}) {
      const double radius = inner ? kInnerCones : kOuterCones;
      const bool blue = inner == (side < 0.0);
      for (int i = 0; i < 16; ++i) {
        const double angle = std::numbers::pi * (i + 0.5) / 8.0;
        const Pose cone = to_map(
          {side * kDrivenRadius + radius * std::cos(angle), radius * std::sin(angle), 0.0}, drift);
        map.markers.push_back(cone_marker(blue == swap_colors ? "yellow_cones" : "blue_cones", 0));
        map.markers.back().pose.position.x = cone.x;
        map.markers.back().pose.position.y = cone.y;
      }
    }
  }
  return map;
}

constexpr double kEntry = 17.0;
constexpr double kLap = 2.0 * std::numbers::pi * kDrivenRadius;
constexpr double kExit = 12.0;
constexpr double kRouteEnd = kEntry + 4.0 * kLap + kExit;

// The route in the layout frame, s m after the start: the entry, two clockwise laps of the right
// circle, two counterclockwise laps of the left circle, and the exit (D.10.1).
Pose route_at(double s)
{
  const double past_line = s - kEntry;
  if (past_line < 0.0) {
    return {0.0, past_line, kNorth};
  }
  if (past_line >= 4.0 * kLap) {
    return {0.0, past_line - 4.0 * kLap, kNorth};
  }
  const double angle = std::fmod(past_line, kLap) / kDrivenRadius;
  const double side = past_line < 2.0 * kLap ? 1.0 : -1.0;
  return {
    side * kDrivenRadius * (1.0 - std::cos(angle)), kDrivenRadius * std::sin(angle),
    kNorth - side * angle};
}

// The real node and a peer on its topics, on sim time. Both use intra-process messages, so
// spin_all() delivers everything without a wait for DDS discovery.
class SkidpadShellIo
{
public:
  static constexpr double kAhead = 8.0;

  // The camera colors are on their latched topic before the node starts.
  explicit SkidpadShellIo(const MarkerArray & camera_colors, const std::string & its_mission = "")
  : peer_(std::make_shared<rclcpp::Node>(
      "skidpad_shell_test_peer",
      rclcpp::NodeOptions{}.use_global_arguments(false).use_intra_process_comms(true)))
  {
    using geometry_msgs::msg::PoseStamped;
    using rosgraph_msgs::msg::Clock;
    const auto latched = rclcpp::QoS(1).reliable().transient_local();
    odom = peer_->create_publisher<nav_msgs::msg::Odometry>(topic("/lhr/vehicle/odom"), 10);
    cones = peer_->create_publisher<MarkerArray>(topic("/lhr/sensor/cones_detected"), latched);
    colors = peer_->create_publisher<MarkerArray>(topic("/lhr/perception/cones_fused"), latched);
    mission = peer_->create_publisher<std_msgs::msg::String>(topic("/lhr/mission/status"), 10);
    selected = peer_->create_publisher<std_msgs::msg::String>(topic("/lhr/mission/selected"), 10);
    clock_ = peer_->create_publisher<Clock>(topic("/clock"), rclcpp::ClockQoS());
    path_sub_ = peer_->create_subscription<nav_msgs::msg::Path>(
      topic("/lhr/track/centerline"), 10,
      [this](const nav_msgs::msg::Path & msg) { paths_.push_back(msg); });
    status_sub_ = peer_->create_subscription<std_msgs::msg::String>(
      topic("/lhr/skidpad/status"), 10,
      [this](const std_msgs::msg::String & msg) { status_.push_back(msg.data); });
    emergency_sub_ = peer_->create_subscription<std_msgs::msg::Bool>(
      topic("/lhr/mission/emergency"), 10,
      [this](const std_msgs::msg::Bool & msg) { emergencies.push_back(msg.data); });
    layout_sub_ = peer_->create_subscription<PoseStamped>(
      topic("/lhr/skidpad/layout"), latched,
      [this](const PoseStamped & msg) { layouts.push_back(msg); });
    markers_sub_ = peer_->create_subscription<MarkerArray>(
      topic("/lhr/skidpad/layout_markers"), latched,
      [this](const MarkerArray & msg) { layout_markers.push_back(msg); });
    map_sub_ = peer_->create_subscription<std_msgs::msg::Header>(
      topic("/lhr/track/centerline/cone_map"), latched,
      [this](const std_msgs::msg::Header & msg) { maps.push_back(msg.stamp.sec); });
    colors->publish(camera_colors);
    shell_ = std::make_shared<SkidpadShell>(options(its_mission));
    executor_.add_node(shell_);
    executor_.add_node(peer_);
  }

  template <typename MessageT>
  void send(rclcpp::Publisher<MessageT> & publisher, const MessageT & msg)
  {
    publisher.publish(msg);
    executor_.spin_all(std::chrono::nanoseconds{0});
  }

  // Moves the clock to the next tick of the 50 ms timer. The node must publish one path and one
  // status. Returns the path.
  nav_msgs::msg::Path tick()
  {
    now += rclcpp::Duration(std::chrono::milliseconds(50));
    paths_.clear();
    status_.clear();
    send(*clock_, rosgraph_msgs::msg::Clock().set__clock(now));
    EXPECT_EQ(paths_.size(), 1U);
    EXPECT_EQ(status_.size(), 1U);
    if (paths_.size() != 1 || status_.size() != 1) {
      return nav_msgs::msg::Path{};
    }
    EXPECT_EQ(paths_[0].header.frame_id, "map");
    EXPECT_EQ(rclcpp::Time(paths_[0].header.stamp, RCL_ROS_TIME), now);
    for (const auto & pose : paths_[0].poses) {
      EXPECT_EQ(pose.header, paths_[0].header);
      EXPECT_EQ(pose.pose.orientation, geometry_msgs::msg::Quaternion{});
    }
    const std::string key = "\"phase\": \"";
    const auto start = status_[0].find(key) + key.size();
    const std::string phase = status_[0].substr(start, status_[0].find('"', start) - start);
    if (phases.empty() || phases.back() != phase) {
      phases.push_back(phase);
    }
    return paths_[0];
  }

  // Moves the clock like tick(), for a node that must publish nothing.
  void expect_quiet_tick()
  {
    now += rclcpp::Duration(std::chrono::milliseconds(50));
    paths_.clear();
    status_.clear();
    const auto layouts_before = layouts.size();
    const auto emergencies_before = emergencies.size();
    send(*clock_, rosgraph_msgs::msg::Clock().set__clock(now));
    EXPECT_TRUE(paths_.empty());
    EXPECT_TRUE(status_.empty());
    EXPECT_EQ(layouts.size(), layouts_before);
    EXPECT_EQ(emergencies.size(), emergencies_before);
  }

  void select(const char * name) { send(*selected, std_msgs::msg::String().set__data(name)); }

  static rclcpp::NodeOptions options(const std::string & its_mission = "")
  {
    rclcpp::NodeOptions result;
    result.parameter_overrides(
      {{"use_sim_time", true},
       {"mission", its_mission},
       {"color_topic", "/lhr/perception/cones_fused"},
       {"fit_stable_frames", 3},
       {"route_ahead_m", kAhead},
       {"exit_distance_m", kExit},
       {"odom_timeout_s", 0.52}});
    result.use_global_arguments(false).use_intra_process_comms(true).use_clock_thread(false);
    const char * cone_map = "/lhr/track/centerline/cone_map";
    std::vector<std::string> args{
      "--ros-args", "-r", std::string(cone_map) + ":=" + topic(cone_map)};
    for (const char * name :
         {"/clock", "/lhr/vehicle/odom", "/lhr/sensor/cones_detected",
          "/lhr/perception/cones_fused", "/lhr/track/centerline", "/lhr/skidpad/status",
          "/lhr/skidpad/layout", "/lhr/skidpad/layout_markers", "/lhr/mission/emergency",
          "/lhr/mission/status", "/lhr/mission/selected"}) {
      args.insert(args.end(), {"-r", std::string(name) + ":=" + topic(name)});
    }
    result.arguments(args);
    return result;
  }

  rclcpp::Publisher<nav_msgs::msg::Odometry>::SharedPtr odom;
  rclcpp::Publisher<MarkerArray>::SharedPtr cones;
  rclcpp::Publisher<MarkerArray>::SharedPtr colors;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr mission;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr selected;
  std::vector<geometry_msgs::msg::PoseStamped> layouts;
  std::vector<MarkerArray> layout_markers;
  std::vector<bool> emergencies;
  // The stamps (s) of the cone maps that the node says it has.
  std::vector<std::int32_t> maps;
  // Each phase once, in the order of the status messages.
  std::vector<std::string> phases;
  // Not a multiple of the 50 ms period, so the timer fires once for each tick.
  rclcpp::Time now{10, 25'000'000, RCL_ROS_TIME};

private:
  rclcpp::Node::SharedPtr peer_;
  std::shared_ptr<SkidpadShell> shell_;
  rclcpp::Publisher<rosgraph_msgs::msg::Clock>::SharedPtr clock_;
  rclcpp::SubscriptionBase::SharedPtr path_sub_;
  rclcpp::SubscriptionBase::SharedPtr status_sub_;
  rclcpp::SubscriptionBase::SharedPtr emergency_sub_;
  rclcpp::SubscriptionBase::SharedPtr layout_sub_;
  rclcpp::SubscriptionBase::SharedPtr markers_sub_;
  rclcpp::SubscriptionBase::SharedPtr map_sub_;
  std::vector<nav_msgs::msg::Path> paths_;
  std::vector<std::string> status_;
  rclcpp::executors::SingleThreadedExecutor executor_;
};

// The path must be the part of the route from just behind the car, at s m, to kAhead m on.
void expect_route_ahead(
  const nav_msgs::msg::Path & path, double s, double drift = 0.0, double tolerance = 0.01)
{
  SCOPED_TRACE(s);
  ASSERT_FALSE(path.poses.empty());
  const Pose car = to_map(route_at(s), drift);
  double last_x = car.x;
  double last_y = car.y;
  double at = s;
  double error = 0.0;
  for (std::size_t i = 0; i < path.poses.size(); ++i) {
    const auto & point = path.poses[i].pose.position;
    const double step = std::hypot(point.x - last_x, point.y - last_y);
    if (i == 0) {
      EXPECT_NEAR(step, 0.4, 0.11 + tolerance);
    } else {
      EXPECT_LT(step, 0.25);
    }
    at += i == 0 ? -step : step;
    const Pose expected = to_map(route_at(at), drift);
    error = std::max(error, std::hypot(point.x - expected.x, point.y - expected.y));
    last_x = point.x;
    last_y = point.y;
  }
  EXPECT_LT(error, tolerance);
  EXPECT_NEAR(at, std::min(s + SkidpadShellIo::kAhead, kRouteEnd), 0.25);
}

TEST_F(SkidpadShellTest, IsQuietWhileAnotherMissionIsSelected)
{
  SkidpadShellIo io(figure_eight(), "skidpad");
  MarkerArray map = figure_eight();
  for (auto & marker : map.markers) {
    marker.header.stamp.sec = 7;
  }
  io.expect_quiet_tick();  // Nobody said yet which mission is selected.
  io.send(*io.odom, odometry(to_map(route_at(0.0))));
  // Another course can look like a figure eight for a moment. Nobody may hear of it.
  for (const char * other : {"", "autocross", "acceleration"}) {
    io.select(other);
    for (int i = 0; i < 5; ++i) {
      io.send(*io.cones, map);
      io.expect_quiet_tick();
    }
  }
  EXPECT_TRUE(io.layouts.empty());
  // safety_node watches the map of the planner that sends the path, and of no other one.
  EXPECT_TRUE(io.maps.empty());

  // The fit starts at the selection. The map from before it says whether the detector still runs.
  io.select("skidpad");
  EXPECT_EQ(io.maps, (std::vector<std::int32_t>{7}));
  io.send(*io.odom, odometry(to_map(route_at(0.0))));
  for (int i = 0; i < 3; ++i) {
    io.select("skidpad");  // mission_manager repeats it on each tick, and the fit goes on.
    EXPECT_TRUE(io.layouts.empty());
    EXPECT_TRUE(io.tick().poses.empty());
    io.send(*io.cones, map);
  }
  EXPECT_EQ(io.layouts.size(), 1U);
  io.select("skidpad");
  EXPECT_FALSE(io.tick().poses.empty());

  io.select("autocross");
  io.expect_quiet_tick();
  EXPECT_EQ(io.maps, (std::vector<std::int32_t>{7, 7, 7, 7, 0}));
  // The crew took the car away and back. An old fit says nothing about its new place.
  io.select("skidpad");
  io.send(*io.odom, odometry(to_map(route_at(0.0))));
  EXPECT_TRUE(io.tick().poses.empty());
  for (int i = 0; i < 3; ++i) {
    io.send(*io.cones, map);
  }
  EXPECT_EQ(io.layouts.size(), 2U);
  EXPECT_FALSE(io.tick().poses.empty());
}

TEST_F(SkidpadShellTest, AFaultOfTheLastRunSendsNoEmergencyToAnotherMission)
{
  SkidpadShellIo io(figure_eight(), "skidpad");
  io.select("skidpad");
  io.tick();  // Before the first tick there is no clock, and the odometry would be old.
  io.send(*io.odom, odometry(to_map(route_at(0.0))));
  for (int i = 0; i < 3; ++i) {
    io.send(*io.cones, figure_eight());
  }
  io.send(*io.mission, std_msgs::msg::String().set__data("DRIVING"));
  EXPECT_FALSE(io.tick().poses.empty());
  Pose beside = route_at(0.0);
  beside.x += 5.0;
  io.send(*io.odom, odometry(to_map(beside)));
  io.tick();
  ASSERT_FALSE(io.emergencies.empty());
  io.select("");
  io.expect_quiet_tick();
  io.select("autocross");
  io.expect_quiet_tick();
}

TEST_F(SkidpadShellTest, DrivesTheFigureEightFromTopicsOnTheSimClock)
{
  SkidpadShellIo io(figure_eight());
  EXPECT_TRUE(io.tick().poses.empty());
  io.send(*io.odom, odometry(to_map(route_at(0.0))));
  for (int i = 0; i < 3; ++i) {
    EXPECT_TRUE(io.tick().poses.empty());
    EXPECT_TRUE(io.layouts.empty());
    io.send(*io.cones, figure_eight());
  }

  ASSERT_EQ(io.layouts.size(), 1U);
  const auto & layout = io.layouts[0];
  EXPECT_EQ(layout.header.frame_id, "map");
  EXPECT_EQ(rclcpp::Time(layout.header.stamp, RCL_ROS_TIME), io.now);
  EXPECT_NEAR(layout.pose.position.x, kLayout.x, 1e-6);
  EXPECT_NEAR(layout.pose.position.y, kLayout.y, 1e-6);
  EXPECT_NEAR(layout.pose.orientation.z, std::sin(kLayout.yaw / 2.0), 1e-6);
  EXPECT_NEAR(layout.pose.orientation.w, std::cos(kLayout.yaw / 2.0), 1e-6);
  ASSERT_EQ(io.layout_markers.size(), 1U);
  ASSERT_EQ(io.layout_markers[0].markers.size(), 2U);
  for (const std::size_t side : {0U, 1U}) {
    const auto & marker = io.layout_markers[0].markers[side];
    EXPECT_EQ(marker.header, layout.header);
    const Pose center = to_map({side == 0 ? -kDrivenRadius : kDrivenRadius, 0.0, 0.0});
    for (const auto & point : marker.points) {
      EXPECT_NEAR(std::hypot(point.x - center.x, point.y - center.y), kDrivenRadius, 1e-6);
    }
  }

  // 0.5 m in each 50 ms. The test sends no more cones, so the planner keeps the first layout.
  // RefitsTheLayoutWhileTheCarDrivesInAMapThatDrifts covers the refits.
  for (int i = 0; 0.5 * i < kRouteEnd + 0.5; ++i) {
    const double s = std::min(0.5 * i, kRouteEnd);
    io.send(*io.odom, odometry(to_map(route_at(s))));
    expect_route_ahead(io.tick(), s);
  }
  EXPECT_EQ(
    io.phases,
    (std::vector<std::string>{
      "WAIT", "ACQUIRE", "ENTRY", "RIGHT_1", "RIGHT_2", "LEFT_1", "LEFT_2", "EXIT", "DONE"}));
  EXPECT_TRUE(io.emergencies.empty());
}

TEST_F(SkidpadShellTest, RefitsTheLayoutWhileTheCarDrivesInAMapThatDrifts)
{
  SkidpadShellIo io(figure_eight());
  EXPECT_TRUE(io.tick().poses.empty());
  io.send(*io.odom, odometry(to_map(route_at(0.0))));
  for (int i = 0; i < 3; ++i) {
    io.send(*io.cones, figure_eight());
  }
  ASSERT_EQ(io.layouts.size(), 1U);
  // The map drifts by 1% of the distance, which is 2.6 m at the end of the run. Without refits, the
  // car is then farther from the route than max_cte_m (1 m). In a part of each lap, the cones of the
  // other circle are out of range and no refit is possible. The path is up to 0.15 m behind there.
  double drift = 0.0;
  for (int i = 0; 0.5 * i < kRouteEnd + 0.5; ++i) {
    const double s = std::min(0.5 * i, kRouteEnd);
    drift = 0.01 * s;
    io.send(*io.odom, odometry(to_map(route_at(s), drift)));
    io.send(*io.cones, figure_eight(false, drift));
    expect_route_ahead(io.tick(), s, drift, 0.25);
  }
  EXPECT_EQ(
    io.phases, (std::vector<std::string>{
                 "WAIT", "ENTRY", "RIGHT_1", "RIGHT_2", "LEFT_1", "LEFT_2", "EXIT", "DONE"}));
  EXPECT_TRUE(io.emergencies.empty());
  // The mission manager counts the laps on the published layout.
  EXPECT_NEAR(io.layouts.back().pose.position.x, kLayout.x + drift, 0.02);
  EXPECT_NEAR(io.layouts.back().pose.position.y, kLayout.y, 0.02);
}

TEST_F(SkidpadShellTest, SaysWhichConeMapItHas)
{
  // #353: safety_node reads this, because it cannot see that the planner gets no new map.
  const auto map_at = [](std::int32_t sec, double drift) {
    auto map = figure_eight(false, drift);
    for (auto & marker : map.markers) {
      marker.header.stamp.sec = sec;
    }
    return map;
  };
  SkidpadShellIo io(figure_eight());
  EXPECT_TRUE(io.tick().poses.empty());
  EXPECT_TRUE(io.maps.empty());
  io.send(*io.odom, odometry(to_map(route_at(0.0))));
  for (const std::int32_t sec : {1, 2, 3}) {
    io.send(*io.cones, map_at(sec, 0.0));
  }
  ASSERT_EQ(io.layouts.size(), 1U);
  // The planner refuses a step of 2 m in the map and keeps its layout. It still has the new map.
  io.send(*io.cones, map_at(4, 2.0));
  EXPECT_EQ(io.layouts.size(), 1U);
  EXPECT_EQ(io.maps, (std::vector<std::int32_t>{1, 2, 3, 4}));
  // More paths from the same map are no new map. A map without cones has the stamp 0.
  for (int i = 0; i < 5; ++i) {
    EXPECT_FALSE(io.tick().poses.empty());
  }
  io.send(*io.cones, MarkerArray{});
  EXPECT_EQ(io.maps, (std::vector<std::int32_t>{1, 2, 3, 4, 0}));
}

TEST_F(SkidpadShellTest, WrongColorsOldOdometryAndAFaultEmptyThePath)
{
  SkidpadShellIo io(figure_eight(true));
  const auto car = odometry(to_map(route_at(0.0)));
  io.send(*io.odom, car);
  for (int i = 0; i < 6; ++i) {
    io.send(*io.cones, figure_eight());
    EXPECT_TRUE(io.tick().poses.empty());
  }
  EXPECT_TRUE(io.layouts.empty());
  io.send(*io.colors, figure_eight());
  for (int i = 0; i < 3; ++i) {
    io.send(*io.cones, figure_eight());
  }
  EXPECT_EQ(io.layouts.size(), 1U);

  // The path stops 0.52 s after the last odometry, and starts again with the next one.
  io.send(*io.odom, car);
  for (int i = 1; i <= 12; ++i) {
    EXPECT_EQ(io.tick().poses.empty(), i > 10) << i;
  }
  io.send(*io.odom, car);
  EXPECT_FALSE(io.tick().poses.empty());
  EXPECT_TRUE(io.emergencies.empty());

  // The car is 2 m off the route and then comes back. The fault stays.
  for (const double x : {2.0, 2.0, 0.0}) {
    io.send(*io.odom, odometry(to_map({x, -16.5, kNorth})));
    EXPECT_TRUE(io.tick().poses.empty());
  }
  EXPECT_EQ(io.emergencies, (std::vector<bool>{true, true, true}));
}

TEST_F(SkidpadShellTest, TheStepOfTheMissionToOffStartsAgain)
{
  SkidpadShellIo io(figure_eight());
  const auto send_state = [&io](const char * state) {
    io.send(*io.mission, std_msgs::msg::String().set__data(state));
  };
  const auto stage = [&io] {
    io.tick();  // Before the first tick there is no clock, and the odometry would be old.
    io.send(*io.odom, odometry(to_map(route_at(0.0))));
    for (int i = 0; i < 3; ++i) {
      EXPECT_TRUE(io.tick().poses.empty()) << i;
      io.send(*io.cones, figure_eight());
    }
    EXPECT_FALSE(io.tick().poses.empty());
  };
  send_state("OFF");
  stage();
  send_state("DRIVING");
  io.send(*io.odom, odometry(to_map({2.0, -16.5, kNorth})));
  EXPECT_TRUE(io.tick().poses.empty());
  send_state("EMERGENCY");
  EXPECT_TRUE(io.tick().poses.empty());
  EXPECT_EQ(io.emergencies, (std::vector<bool>{true, true}));
  send_state("OFF");
  stage();
  EXPECT_EQ(io.emergencies.size(), 2U);
}

// A best-effort or volatile subscription can miss the last map of a node that started first.
TEST_F(SkidpadShellTest, SubscribesToTheLatchedMaps)
{
  const SkidpadShell shell(SkidpadShellIo::options());
  for (const char * name : {"/lhr/sensor/cones_detected", "/lhr/perception/cones_fused"}) {
    const auto endpoints = shell.get_subscriptions_info_by_topic(topic(name));
    ASSERT_EQ(endpoints.size(), 1U) << name;
    const auto & qos = endpoints[0].qos_profile();
    EXPECT_EQ(qos.reliability(), rclcpp::ReliabilityPolicy::Reliable) << name;
    EXPECT_EQ(qos.durability(), rclcpp::DurabilityPolicy::TransientLocal) << name;
  }
}

}  // namespace
}  // namespace lhr_skidpad_planner
