// The shell: the node's parameters, the topics it reads and writes, message decoding, and
// callbacks through to the published path. No test waits on discovery.
#include <gtest/gtest.h>
#include <rcutils/time.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <limits>
#include <map>
#include <memory>
#include <numbers>
#include <optional>
#include <rosgraph_msgs/msg/clock.hpp>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_cpp/test_clock.hpp"
#include "lhr_cpp/test_parameters.hpp"
#include "lhr_track_builder/track_builder_shell.hpp"

// The log throttles read the steady clock through a function of librcutils. The definition in the
// test program replaces it, so a test can move the clock on and does not have to wait.
namespace
{
std::atomic<std::int64_t> skipped_ns{0};
void skip(std::chrono::nanoseconds time) { skipped_ns += time.count(); }
}  // namespace
rcutils_ret_t rcutils_steady_time_now(rcutils_time_point_value_t * now)
{
  *now = std::chrono::nanoseconds(std::chrono::steady_clock::now().time_since_epoch()).count();
  *now += skipped_ns;
  return RCUTILS_RET_OK;
}

namespace lhr_track_builder
{
namespace
{

using nav_msgs::msg::Odometry;
using nav_msgs::msg::Path;
using rosgraph_msgs::msg::Clock;
using visualization_msgs::msg::Marker;
using visualization_msgs::msg::MarkerArray;

class TrackBuilderShellTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite()
  {
    // Another run of this file on the same ROS domain uses the same topics. Without discovery, the
    // nodes of the two processes do not find each other. Intra-process messages do not need it.
    ASSERT_EQ(setenv("ROS_AUTOMATIC_DISCOVERY_RANGE", "OFF", 1), 0);
    rclcpp::init(0, nullptr);
  }
  static void TearDownTestSuite() { rclcpp::shutdown(); }
};

// Count this node's own endpoints on a topic. colcon tests packages in
// parallel on one ROS domain, so a graph-wide count can also see a node in
// another package's test, such as a planner that reads the same odometry.
std::size_t own_endpoints(
  const rclcpp::Node & node, const std::vector<rclcpp::TopicEndpointInfo> & endpoints)
{
  return static_cast<std::size_t>(std::count_if(
    endpoints.begin(), endpoints.end(), [&node](const rclcpp::TopicEndpointInfo & info) {
      return info.node_name() == node.get_name() && info.node_namespace() == node.get_namespace();
    }));
}

std::size_t own_subscriptions(const rclcpp::Node & node, const std::string & topic)
{
  return own_endpoints(node, node.get_subscriptions_info_by_topic(topic));
}

std::size_t own_publishers(const rclcpp::Node & node, const std::string & topic)
{
  return own_endpoints(node, node.get_publishers_info_by_topic(topic));
}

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

Marker cone(const std::string & ns, std::int32_t id, double x, double y)
{
  Marker marker;
  marker.ns = ns;
  marker.id = id;
  marker.action = Marker::ADD;
  marker.pose.position.x = x;
  marker.pose.position.y = y;
  return marker;
}

using ConeMap = std::map<std::int32_t, Point>;

ConeMap by_id(const std::vector<Cone> & cones)
{
  ConeMap result;
  for (const auto & [id, position] : cones) {
    result.emplace(id, position);
  }
  return result;
}

// Give the shell one cone map and return what it logged.
std::string log_of(TrackBuilderShell & shell, const std::vector<Marker> & markers)
{
  auto msg = std::make_shared<MarkerArray>();
  msg->markers = markers;
  testing::internal::CaptureStderr();
  shell.on_cones(msg);
  return testing::internal::GetCapturedStderr();
}

std::size_t occurrences(const std::string & text, const std::string & part)
{
  std::size_t found = 0;
  for (auto at = text.find(part); at != std::string::npos; at = text.find(part, at + 1)) {
    ++found;
  }
  return found;
}

// The state of a throttled log is static, so all the shells in this process share it. A test that
// expects a warning moves the clock on first.
TEST_F(TrackBuilderShellTest, UncoloredConesWarnOnceAndKeepEveryDetection)
{
  const std::vector<Marker> colored{
    cone("left_cones", 0, 0.0, 0.0), cone("right_cones", 0, 1.0, 0.0)};
  auto mixed = colored;
  mixed.push_back(cone("cones", 0, 2.0, 0.0));
  for (const std::string strategy : {"nearest", "boundary", "classified"}) {
    SCOPED_TRACE(strategy);
    rclcpp::NodeOptions options;
    options.parameter_overrides({{"pairing_strategy", strategy}});
    TrackBuilderShell shell(options);
    EXPECT_EQ(occurrences(log_of(shell, colored), "uncolored cones"), 0u);
    EXPECT_TRUE(shell.core().unknown_cones().empty());
    skip(std::chrono::seconds{6});
    const auto first = log_of(shell, mixed);
    EXPECT_EQ(occurrences(first, uncolored_warning(1, uncolored_handling(strategy))), 1u) << first;
    EXPECT_EQ(occurrences(first, "uncolored cones"), 1u) << first;
    // Inside and after the 5 s of the throttle.
    skip(std::chrono::seconds{4});
    EXPECT_EQ(occurrences(log_of(shell, mixed), "uncolored cones"), 0u);
    skip(std::chrono::seconds{2});
    EXPECT_EQ(occurrences(log_of(shell, mixed), "uncolored cones"), 1u);
    EXPECT_EQ(by_id(shell.core().left_cones()), (ConeMap{{0, {0.0, 0.0}}}));
    EXPECT_EQ(by_id(shell.core().right_cones()), (ConeMap{{0, {1.0, 0.0}}}));
    EXPECT_EQ(by_id(shell.core().unknown_cones()), (ConeMap{{0, {2.0, 0.0}}}));
  }
}

TEST_F(TrackBuilderShellTest, NonFiniteConesAreDroppedWithOneWarning)
{
  // A NaN cone made the triangulation throw on every tick (#555).
  TrackBuilderShell shell(rclcpp::NodeOptions{});
  const std::vector<Marker> cones{
    cone("left_cones", 0, 0.0, 1.75),
    cone("left_cones", 1, std::numeric_limits<double>::quiet_NaN(), 1.75),
    cone("right_cones", 0, 0.0, -1.75),
    cone("right_cones", 1, 3.0, std::numeric_limits<double>::infinity())};
  skip(std::chrono::seconds{6});
  EXPECT_EQ(occurrences(log_of(shell, cones), "Dropped 2 cones"), 1u);
  // Inside and after the 5 s of the throttle.
  skip(std::chrono::seconds{4});
  EXPECT_EQ(occurrences(log_of(shell, cones), "Dropped"), 0u);
  skip(std::chrono::seconds{2});
  EXPECT_EQ(occurrences(log_of(shell, cones), "Dropped 2 cones"), 1u);
  EXPECT_EQ(by_id(shell.core().left_cones()), (ConeMap{{0, {0.0, 1.75}}}));
  EXPECT_EQ(by_id(shell.core().right_cones()), (ConeMap{{0, {0.0, -1.75}}}));
  EXPECT_EQ(shell.core().dropped_cones(), 2u);
  EXPECT_NO_THROW(shell.publish_centerline());

  EXPECT_EQ(occurrences(log_of(shell, {cones[0], cones[2]}), "Dropped"), 0u);
  EXPECT_EQ(shell.core().dropped_cones(), 0u);
}

TEST_F(TrackBuilderShellTest, DeletionMarkersDoNotReplaceTheCones)
{
  for (const auto action : {Marker::DELETE, Marker::DELETEALL}) {
    rclcpp::NodeOptions options;
    options.parameter_overrides({{"pairing_strategy", "classified"}});
    TrackBuilderShell shell(options);
    std::vector<Marker> markers;
    for (const auto * name : {"left_cones", "right_cones", "cones"}) {
      markers.push_back(cone(name, 1, 2.0, 0.0));
      markers.push_back(cone(name, 1, 0.0, 0.0));
      markers.back().action = action;
    }
    log_of(shell, markers);
    const ConeMap kept{{1, {2.0, 0.0}}};
    EXPECT_EQ(by_id(shell.core().left_cones()), kept);
    EXPECT_EQ(by_id(shell.core().right_cones()), kept);
    EXPECT_EQ(by_id(shell.core().unknown_cones()), kept);
  }
}

// test_parity.py pins the same defaults in TrackBuilderConfig.
TEST_F(TrackBuilderShellTest, DeclaresItsParametersWithTheirTypesAndDefaults)
{
  TrackBuilderShell shell(rclcpp::NodeOptions{});
  EXPECT_STREQ(shell.get_name(), "track_builder");
  EXPECT_EQ(shell.get_parameter("frame_id").as_string(), "map");
  EXPECT_DOUBLE_EQ(shell.get_parameter("publish_hz").as_double(), 5.0);
  EXPECT_FALSE(shell.get_parameter("trace_replay_lineage").as_bool());
  EXPECT_EQ(shell.get_parameter("max_points").as_int(), 200);
  EXPECT_EQ(shell.get_parameter("pairing_strategy").as_string(), "boundary");
  EXPECT_EQ(shell.get_parameter("cone_topic").as_string(), "/lhr/sensor/cones_detected");
  EXPECT_DOUBLE_EQ(shell.get_parameter("track_width").as_double(), 3.5);
  EXPECT_DOUBLE_EQ(shell.get_parameter("track_width_tolerance").as_double(), 1.0);
  EXPECT_DOUBLE_EQ(shell.get_parameter("planning_horizon_m").as_double(), 30.0);
  EXPECT_DOUBLE_EQ(shell.get_parameter("max_path_gap_m").as_double(), 4.0);
  EXPECT_DOUBLE_EQ(shell.get_parameter("max_path_turn_deg").as_double(), 60.0);
  EXPECT_TRUE(shell.get_parameter("boundary_use_color").as_bool());
  EXPECT_EQ(shell.get_parameter("chaining_alg").as_string(), "constrained_greedy");
  EXPECT_DOUBLE_EQ(shell.get_parameter("min_step_m").as_double(), 0.3);
  EXPECT_DOUBLE_EQ(shell.get_parameter("max_step_m").as_double(), 4.0);
  EXPECT_DOUBLE_EQ(shell.get_parameter("max_turn_deg").as_double(), 70.0);
  EXPECT_DOUBLE_EQ(shell.get_parameter("distance_weight").as_double(), 1.0);
  EXPECT_DOUBLE_EQ(shell.get_parameter("heading_weight").as_double(), 1.0);
  EXPECT_EQ(shell.get_parameter("beam_width").as_int(), 3);
  EXPECT_EQ(shell.get_parameter("beam_depth").as_int(), 10);
  EXPECT_EQ(shell.get_parameter("mission").as_string(), "");
  EXPECT_EQ(own_parameters(shell), 21u);
}

TEST_F(TrackBuilderShellTest, AcceptsTypedOverridesAndSubscribesToTheConeTopic)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"frame_id", "odom"},
     {"publish_hz", 10.0},
     {"max_points", 7},
     {"pairing_strategy", "classified"},
     {"cone_topic", "/test/cones"},
     {"boundary_use_color", false},
     {"chaining_alg", "fixed_width_beam_search"},
     {"beam_width", 5},
     {"use_sim_time", true}});
  TrackBuilderShell shell(options);
  EXPECT_EQ(shell.get_parameter("frame_id").as_string(), "odom");
  EXPECT_EQ(shell.get_parameter("max_points").as_int(), 7);
  EXPECT_EQ(shell.get_parameter("pairing_strategy").as_string(), "classified");
  EXPECT_FALSE(shell.get_parameter("boundary_use_color").as_bool());
  EXPECT_EQ(shell.get_parameter("beam_width").as_int(), 5);
  EXPECT_EQ(own_subscriptions(shell, "/test/cones"), 1u);
  // A best effort subscription can lose a cone map.
  EXPECT_EQ(
    shell.get_subscriptions_info_by_topic("/test/cones").at(0).qos_profile().reliability(),
    rclcpp::ReliabilityPolicy::Reliable);
  EXPECT_EQ(own_subscriptions(shell, "/lhr/vehicle/odom"), 1u);
  EXPECT_EQ(own_publishers(shell, "/lhr/track/centerline"), 1u);
  EXPECT_EQ(own_publishers(shell, "/lhr/track/centerline_markers"), 1u);
}

TEST_F(TrackBuilderShellTest, RefusesInvalidSettings)
{
  for (const auto & override_ : std::vector<rclcpp::Parameter>{
         {"publish_hz", 0.0},
         {"publish_hz", std::numeric_limits<double>::infinity()},
         {"publish_hz", 1e-12},
         {"pairing_strategy", "closest"},
         {"chaining_alg", "spiral"},
         {"min_step_m", 5.0},
         {"track_width", std::numeric_limits<double>::quiet_NaN()},
         {"beam_depth", 0}}) {
    rclcpp::NodeOptions options;
    options.parameter_overrides({override_});
    EXPECT_THROW(TrackBuilderShell{options}, std::invalid_argument) << override_.get_name();
  }
}

TEST_F(TrackBuilderShellTest, BuildsTheCenterlineFromCallbacks)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"frame_id", "test_map"}, {"pairing_strategy", "classified"}});
  TrackBuilderShell shell(options);
  const auto empty = shell.publish_centerline();
  ASSERT_TRUE(empty);
  EXPECT_TRUE(empty->poses.empty());

  auto cones = std::make_shared<MarkerArray>();
  for (int i = 0; i < 3; ++i) {
    cones->markers.push_back(cone("left_cones", i, 2.0 * i, 1.75));
    cones->markers.push_back(cone("right_cones", i, 2.0 * i, -1.75));
  }
  shell.on_cones(cones);
  auto odom = std::make_shared<Odometry>();
  odom->pose.pose.position.x = 2.0;
  odom->pose.pose.orientation.w = 1.0;
  shell.on_odom(odom);
  const auto path = shell.publish_centerline();
  ASSERT_TRUE(path);
  EXPECT_EQ(path->header.frame_id, "test_map");
  ASSERT_EQ(path->poses.size(), 2u);
  EXPECT_DOUBLE_EQ(path->poses[0].pose.position.x, 2.0);
  EXPECT_DOUBLE_EQ(path->poses[1].pose.position.x, 4.0);
}

TEST_F(TrackBuilderShellTest, SendsAPathOnlyWhileItsMissionIsSelected)
{
  const auto select = [](const char * mission) {
    auto selected = std::make_shared<std_msgs::msg::String>();
    selected->data = mission;
    return selected;
  };
  auto cones = std::make_shared<MarkerArray>();
  for (int i = 0; i < 3; ++i) {
    cones->markers.push_back(cone("left_cones", i, 2.0 * i, 1.75));
    cones->markers.push_back(cone("right_cones", i, 2.0 * i, -1.75));
  }
  auto odom = std::make_shared<Odometry>();
  odom->pose.pose.orientation.w = 1.0;

  {
    // Without the parameter, it does not wait for a mission. This node ends before the next one
    // starts, because rcl leaks a log publisher when two nodes have the same name.
    TrackBuilderShell always(rclcpp::NodeOptions{});
    always.on_cones(cones);
    always.on_odom(odom);
    EXPECT_TRUE(always.publish_centerline());
  }

  rclcpp::NodeOptions options;
  options.parameter_overrides({{"mission", "autocross"}});
  TrackBuilderShell shell(options);
  EXPECT_EQ(own_subscriptions(shell, "/lhr/mission/selected"), 1u);
  shell.on_cones(cones);
  shell.on_odom(odom);
  EXPECT_FALSE(shell.publish_centerline());
  for (const auto * other : {"", "skidpad", "acceleration", "Autocross"}) {
    shell.on_selected(select(other));
    EXPECT_FALSE(shell.publish_centerline()) << other;
  }
  // A source that sends its latched cones once sent them before the selection.
  shell.on_selected(select("autocross"));
  const auto path = shell.publish_centerline();
  ASSERT_TRUE(path);
  EXPECT_FALSE(path->poses.empty());
  shell.on_selected(select(""));
  EXPECT_FALSE(shell.publish_centerline());
}

TEST_F(TrackBuilderShellTest, NoParameterChangesWhileTheNodeRuns)
{
  TrackBuilderShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(lhr_cpp::changeable_parameters(shell), std::vector<std::string>{});
}

TEST_F(TrackBuilderShellTest, AStepOfTheSystemClockDoesNotMoveTheTimer)
{
  const auto steady = lhr_cpp::make_test_clock(0);
  TrackBuilderShell shell(rclcpp::NodeOptions{}, steady);
  EXPECT_TRUE(lhr_cpp::first_timer_follows(shell, *steady, 200'000'000));
}

TEST_F(TrackBuilderShellTest, DropsANanConeInsteadOfThrowingFromTheTimer)
{
  // #555: the timer threw on every tick, which stops a whole component container.
  TrackBuilderShell shell(rclcpp::NodeOptions{});
  auto odom = std::make_shared<Odometry>();
  odom->pose.pose.orientation.w = 1.0;
  shell.on_odom(odom);
  auto cones = std::make_shared<MarkerArray>();
  for (int i = 0; i < 6; ++i) {
    cones->markers.push_back(cone("left_cones", i, 3.0 * i, 1.75));
    cones->markers.push_back(cone("right_cones", i, 3.0 * i, -1.75));
  }
  shell.on_cones(cones);
  const auto want = shell.publish_centerline();
  ASSERT_TRUE(want);
  ASSERT_GT(want->poses.size(), 3u);

  cones->markers.insert(
    cones->markers.begin() + 3, cone("cones", 9, std::numeric_limits<double>::quiet_NaN(), 0.0));
  cones->markers.push_back(cone("left_cones", 7, 6.0, std::numeric_limits<double>::infinity()));
  shell.on_cones(cones);
  std::optional<nav_msgs::msg::Path> got;
  ASSERT_NO_THROW(got = shell.publish_centerline());
  ASSERT_TRUE(got);
  ASSERT_EQ(got->poses.size(), want->poses.size());
  for (std::size_t i = 0; i < got->poses.size(); ++i) {
    EXPECT_EQ(got->poses[i].pose.position, want->poses[i].pose.position) << i;
  }
}

TEST_F(TrackBuilderShellTest, TracesTheMapUsedByEachPublishedPath)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"pairing_strategy", "classified"}, {"trace_replay_lineage", true}});
  TrackBuilderShell shell(options);
  auto cones = std::make_shared<MarkerArray>();
  Marker clear;
  clear.action = Marker::DELETEALL;
  cones->markers.push_back(clear);
  for (int i = 0; i < 3; ++i) {
    cones->markers.push_back(cone("left_cones", i, 2.0 * i, 1.75));
    cones->markers.push_back(cone("right_cones", i, 2.0 * i, -1.75));
  }
  for (std::size_t i = 1; i < cones->markers.size(); ++i) {
    cones->markers[i].header.stamp.nanosec = 7;
  }
  auto odom = std::make_shared<Odometry>();
  odom->pose.pose.position.x = 2.0;
  odom->pose.pose.orientation.w = 1.0;
  shell.on_odom(odom);
  shell.on_cones(cones);
  testing::internal::CaptureStderr();
  const auto path = shell.publish_centerline();
  const auto log = testing::internal::GetCapturedStderr();
  ASSERT_TRUE(path);
  ASSERT_FALSE(path->poses.empty());
  EXPECT_NE(
    log.find(
      "LHR_HEADROOM_PATH map_ns=7 path_ns=" +
      std::to_string(rclcpp::Time(path->header.stamp).nanoseconds())),
    std::string::npos);

  cones->markers.back().header.stamp.nanosec = 8;
  shell.on_cones(cones);
  testing::internal::CaptureStderr();
  const auto mixed = shell.publish_centerline();
  const auto mixed_log = testing::internal::GetCapturedStderr();
  ASSERT_TRUE(mixed);
  EXPECT_FALSE(mixed->poses.empty());
  EXPECT_NE(mixed_log.find("LHR_HEADROOM_PATH map_ns=0 path_ns="), std::string::npos);

  shell.on_cones(std::make_shared<MarkerArray>());
  testing::internal::CaptureStderr();
  const auto empty = shell.publish_centerline();
  const auto empty_log = testing::internal::GetCapturedStderr();
  ASSERT_TRUE(empty);
  EXPECT_TRUE(empty->poses.empty());
  EXPECT_NE(empty_log.find("LHR_HEADROOM_PATH map_ns=0 path_ns="), std::string::npos);
}

TEST_F(TrackBuilderShellTest, TracesTheMapWhenTheCoreDropsOneOfItsCones)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"pairing_strategy", "classified"}, {"trace_replay_lineage", true}});
  TrackBuilderShell shell(options);
  auto cones = std::make_shared<MarkerArray>();
  cones->markers.push_back(cone("left_cones", 9, std::numeric_limits<double>::quiet_NaN(), 1.75));
  for (int i = 0; i < 3; ++i) {
    cones->markers.push_back(cone("left_cones", i, 2.0 * i, 1.75));
    cones->markers.push_back(cone("right_cones", i, 2.0 * i, -1.75));
  }
  for (auto & marker : cones->markers) {
    marker.header.stamp.nanosec = 7;
  }
  auto odom = std::make_shared<Odometry>();
  odom->pose.pose.position.x = 2.0;
  odom->pose.pose.orientation.w = 1.0;
  shell.on_odom(odom);
  shell.on_cones(cones);
  testing::internal::CaptureStderr();
  shell.publish_centerline();
  const auto log = testing::internal::GetCapturedStderr();
  // The finite cones still make a path, so its command has a source scan.
  EXPECT_NE(log.find("LHR_HEADROOM_PATH map_ns=7 path_ns="), std::string::npos) << log;
}

TEST_F(TrackBuilderShellTest, PublishesNothingForNonFiniteOdometry)
{
  TrackBuilderShell shell(rclcpp::NodeOptions{});
  auto cones = std::make_shared<MarkerArray>();
  for (int i = 0; i < 6; ++i) {
    cones->markers.push_back(cone("left_cones", i, 3.0 * i, 1.75));
    cones->markers.push_back(cone("right_cones", i, 3.0 * i, -1.75));
  }
  shell.on_cones(cones);
  Odometry good;
  good.pose.pose.orientation.w = 1.0;
  shell.on_odom(std::make_shared<Odometry>(good));
  const auto want = shell.publish_centerline();
  ASSERT_TRUE(want);

  auto nan_x = good;
  nan_x.pose.pose.position.x = std::numeric_limits<double>::quiet_NaN();
  auto inf_y = good;
  inf_y.pose.pose.position.y = -std::numeric_limits<double>::infinity();
  auto nan_quaternion = good;
  nan_quaternion.pose.pose.orientation.w = std::numeric_limits<double>::quiet_NaN();
  // atan2 gives a finite yaw for this one.
  auto inf_quaternion = good;
  inf_quaternion.pose.pose.orientation.z = std::numeric_limits<double>::infinity();
  // The samples come 2 s apart, so only the last one is past the 5 s of the throttle.
  const std::vector<std::pair<Odometry, std::size_t>> samples{
    {nan_x, 1}, {inf_y, 0}, {nan_quaternion, 0}, {inf_quaternion, 1}};
  skip(std::chrono::seconds{6});
  for (const auto & [bad, warnings] : samples) {
    testing::internal::CaptureStderr();
    shell.on_odom(std::make_shared<Odometry>(bad));
    EXPECT_FALSE(shell.publish_centerline());
    const auto log = testing::internal::GetCapturedStderr();
    EXPECT_EQ(occurrences(log, "the odometry has a NaN"), warnings) << log;
    shell.on_odom(std::make_shared<Odometry>(good));
    const auto got = shell.publish_centerline();
    ASSERT_TRUE(got);
    EXPECT_EQ(got->poses.size(), want->poses.size());
    skip(std::chrono::seconds{2});
  }
}

// Each parameter that the core reads must change the path as the same change to the core's own
// config does. The cones are an uneven left turn on which all of these changes show. Cone 5 has the
// wrong color, because the path no longer needs colors on this turn (#669).
TEST_F(TrackBuilderShellTest, GivesEachParameterToTheCore)
{
  using Config = TrackBuilderConfig;
  auto cones = std::make_shared<MarkerArray>();
  cones->markers = {cone("left_cones", 0, 0.2, 1.6),  cone("right_cones", 1, 0.2, -1.5),
                    cone("cones", 2, 2.0, 1.5),       cone("right_cones", 3, 2.7, -1.7),
                    cone("left_cones", 4, 4.4, 1.9),  cone("left_cones", 5, 5.2, -0.8),
                    cone("left_cones", 6, 6.2, 2.9),  cone("right_cones", 7, 8.8, -0.7),
                    cone("left_cones", 8, 7.4, 3.9),  cone("right_cones", 9, 9.8, 1.9),
                    cone("left_cones", 10, 9.2, 5.7), cone("right_cones", 11, 12.1, 4.1),
                    cone("left_cones", 12, 9.8, 7.6), cone("right_cones", 13, 13.2, 6.0),
                    cone("cones", 14, 10.7, 9.3),     cone("cones", 15, 14.2, 9.0)};
  auto odom = std::make_shared<Odometry>();
  odom->pose.pose.position.x = 0.3;
  odom->pose.pose.position.y = -0.2;
  odom->pose.pose.orientation.z = std::sin(0.05);
  odom->pose.pose.orientation.w = std::cos(0.05);
  const auto core_path = [&](const Config & config) {
    TrackBuilderCore core(config);
    std::vector<ConeObservation> observations;
    cone_observations(*cones, observations);
    core.cones(observations);
    const auto [x, y, yaw] = odom_pose(*odom);
    core.odom(x, y, yaw);
    return core.tick();
  };
  const auto check =
    [&](const Config & base, const std::string & name, auto Config::*field, auto value) {
      SCOPED_TRACE(name);
      auto changed = base;
      changed.*field = value;
      const auto want = core_path(changed);
      ASSERT_FALSE(want.empty());
      ASSERT_NE(want, core_path(base));
      rclcpp::NodeOptions options;
      options.append_parameter_override("pairing_strategy", base.pairing_strategy);
      options.append_parameter_override("chaining_alg", base.chaining_alg);
      options.append_parameter_override(name, value);
      TrackBuilderShell shell(options);
      shell.on_cones(cones);
      shell.on_odom(odom);
      const auto path = shell.publish_centerline();
      ASSERT_TRUE(path);
      std::vector<Point> got;
      for (const auto & pose : path->poses) {
        got.push_back({pose.pose.position.x, pose.pose.position.y});
      }
      EXPECT_EQ(got, want);
    };
  const Config greedy;
  check(greedy, "max_points", &Config::max_points, 3);
  check(greedy, "track_width", &Config::track_width, 5.0);
  check(greedy, "track_width_tolerance", &Config::track_width_tolerance, 0.4);
  check(greedy, "boundary_use_color", &Config::boundary_use_color, false);
  check(greedy, "min_step_m", &Config::min_step_m, 1.5);
  check(greedy, "max_step_m", &Config::max_step_m, 1.3);
  check(greedy, "max_turn_deg", &Config::max_turn_deg, 20.0);
  check(greedy, "distance_weight", &Config::distance_weight, 6.0);
  check(greedy, "heading_weight", &Config::heading_weight, 6.0);
  Config beam;
  beam.chaining_alg = "fixed_width_beam_search";
  check(beam, "beam_width", &Config::beam_width, 1);
  check(beam, "beam_depth", &Config::beam_depth, 2);
  Config graph;
  graph.pairing_strategy = "boundary_graph";
  check(graph, "planning_horizon_m", &Config::planning_horizon_m, 5.0);
  check(graph, "max_path_gap_m", &Config::max_path_gap_m, 1.5);
  check(graph, "max_path_turn_deg", &Config::max_path_turn_deg, 40.0);
}

constexpr char kPrefix[] = "/track_builder_shell_test";

std::string topic(const char * name) { return std::string(kPrefix) + name; }

// The real node and a peer on its topics, on sim time. Both use intra-process messages, so spin()
// delivers everything without a wait for DDS discovery. The peer has the QoS of the car's nodes:
// the cone map is latched, and the odometry and the controller's path are not.
class TrackBuilderShellIo
{
public:
  // The cone map is out before the node starts, as when only the track builder restarts.
  explicit TrackBuilderShellIo(
    const MarkerArray & latched_cones, const std::string & its_mission = "")
  : peer_(std::make_shared<rclcpp::Node>(
      "track_builder_shell_test_peer",
      rclcpp::NodeOptions{}.use_global_arguments(false).use_intra_process_comms(true)))
  {
    cones_ = peer_->create_publisher<MarkerArray>(
      topic("/lhr/sensor/cones_detected"), rclcpp::QoS(1).reliable().transient_local());
    odom_ = peer_->create_publisher<Odometry>(topic("/lhr/vehicle/odom"), 10);
    clock_ = peer_->create_publisher<Clock>(topic("/clock"), rclcpp::ClockQoS());
    selected_ = peer_->create_publisher<std_msgs::msg::String>(topic("/lhr/mission/selected"), 10);
    path_sub_ = peer_->create_subscription<Path>(
      topic("/lhr/track/centerline"), 10, [this](const Path & msg) { paths.push_back(msg); });
    marker_sub_ = peer_->create_subscription<MarkerArray>(
      topic("/lhr/track/centerline_markers"), 10,
      [this](const MarkerArray & msg) { markers.push_back(msg); });
    map_sub_ = peer_->create_subscription<std_msgs::msg::Header>(
      topic("/lhr/track/centerline/cone_map"), rclcpp::QoS(1).reliable().transient_local(),
      [this](const std_msgs::msg::Header & msg) { maps.push_back(msg.stamp.sec); });
    executor_.add_node(peer_);
    send(latched_cones);
    shell_ = std::make_shared<TrackBuilderShell>(options(its_mission));
    executor_.add_node(shell_);
    spin();
  }

  void send(const MarkerArray & msg)
  {
    cones_->publish(msg);
    spin();
  }
  void send(const Odometry & msg)
  {
    odom_->publish(msg);
    spin();
  }
  void tick(const rclcpp::Time & now)
  {
    clock_->publish(Clock().set__clock(now));
    spin();
  }
  void select(const char * name)
  {
    selected_->publish(std_msgs::msg::String().set__data(name));
    spin();
  }

  std::vector<Path> paths;
  std::vector<MarkerArray> markers;
  // The stamps (s) of the cone maps that the node says it has.
  std::vector<std::int32_t> maps;

private:
  static rclcpp::NodeOptions options(const std::string & its_mission)
  {
    rclcpp::NodeOptions result;
    result.use_global_arguments(false).use_intra_process_comms(true).use_clock_thread(false);
    std::vector<std::string> args{"--ros-args"};
    for (const char * name :
         {"/clock", "/lhr/sensor/cones_detected", "/lhr/vehicle/odom", "/lhr/track/centerline",
          "/lhr/track/centerline_markers", "/lhr/track/centerline/cone_map",
          "/lhr/mission/selected"}) {
      args.insert(args.end(), {"-r", std::string(name) + ":=" + topic(name)});
    }
    result.arguments(args);
    result.parameter_overrides(
      {{"use_sim_time", true},
       {"publish_hz", 4.0},
       {"frame_id", "test_map"},
       {"mission", its_mission}});
    return result;
  }

  void spin() { executor_.spin_all(std::chrono::nanoseconds{0}); }

  rclcpp::Node::SharedPtr peer_;
  std::shared_ptr<TrackBuilderShell> shell_;
  rclcpp::Publisher<MarkerArray>::SharedPtr cones_;
  rclcpp::Publisher<Odometry>::SharedPtr odom_;
  rclcpp::Publisher<Clock>::SharedPtr clock_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr selected_;
  rclcpp::Subscription<Path>::SharedPtr path_sub_;
  rclcpp::Subscription<MarkerArray>::SharedPtr marker_sub_;
  rclcpp::Subscription<std_msgs::msg::Header>::SharedPtr map_sub_;
  rclcpp::executors::SingleThreadedExecutor executor_;
};

TEST_F(TrackBuilderShellTest, PublishesTheCenterlineFromTopicsOnTheTimer)
{
  // A straight track along +y at x = 10 m, with a gate each 2 m from y = 0 m to y = 10 m. The
  // gates and the diagonals between them give a centerline point on each meter.
  MarkerArray track;
  for (int i = 0; i < 6; ++i) {
    track.markers.push_back(cone("left_cones", i, 8.25, 2.0 * i));
    track.markers.push_back(cone("right_cones", i, 11.75, 2.0 * i));
  }
  const auto car_at = [](double y) {
    Odometry msg;
    msg.pose.pose.position.x = 10.0;
    msg.pose.pose.position.y = y;
    // 90 degrees of yaw.
    msg.pose.pose.orientation.z = std::numbers::sqrt2 / 2.0;
    msg.pose.pose.orientation.w = std::numbers::sqrt2 / 2.0;
    return msg;
  };
  const auto from_meter = [](int first) {
    std::vector<Point> points;
    for (int y = first; y <= 10; ++y) {
      points.push_back({10.0, static_cast<double>(y)});
    }
    return points;
  };
  const auto at_ms = [](std::int64_t ms) { return rclcpp::Time(ms * 1'000'000); };

  TrackBuilderShellIo io(track);
  io.send(car_at(4.2));
  // Only the timer publishes, on sim time. At 4 Hz it is due at each multiple of 250 ms.
  EXPECT_TRUE(io.paths.empty());
  io.tick(at_ms(10'050));
  ASSERT_EQ(io.paths.size(), 1U);
  EXPECT_EQ(io.paths[0], make_path(from_meter(4), at_ms(10'050), "test_map"));
  ASSERT_EQ(io.markers.size(), 1U);
  EXPECT_EQ(io.markers[0], make_markers(from_meter(4), at_ms(10'050), "test_map"));

  io.send(car_at(7.1));
  io.tick(at_ms(10'240));
  EXPECT_EQ(io.paths.size(), 1U);
  io.tick(at_ms(10'260));
  ASSERT_EQ(io.paths.size(), 2U);
  EXPECT_EQ(io.paths[1], make_path(from_meter(7), at_ms(10'260), "test_map"));
  ASSERT_EQ(io.markers.size(), 2U);
  EXPECT_EQ(io.markers[1], make_markers(from_meter(7), at_ms(10'260), "test_map"));

  // An empty map must give an empty path. The controller stops the car for an empty path, but it
  // follows an old path until its timeout.
  io.send(MarkerArray{});
  io.tick(at_ms(10'510));
  ASSERT_EQ(io.paths.size(), 3U);
  EXPECT_EQ(io.paths[2], make_path({}, at_ms(10'510), "test_map"));
  EXPECT_EQ(io.markers.size(), 2U);
}

MarkerArray map_at(std::int32_t sec)
{
  MarkerArray map;
  for (int i = 0; i < 3; ++i) {
    map.markers.push_back(cone("left_cones", i, 2.0 * i, 1.75));
    map.markers.push_back(cone("right_cones", i, 2.0 * i, -1.75));
  }
  for (auto & marker : map.markers) {
    marker.header.stamp.sec = sec;
  }
  return map;
}

TEST_F(TrackBuilderShellTest, SaysWhichConeMapItHas)
{
  // #353: safety_node reads this, because it cannot see that the planner gets no new map.
  // The map from before the start counts too.
  TrackBuilderShellIo io(map_at(5));
  EXPECT_EQ(io.maps, (std::vector<std::int32_t>{5}));
  Odometry car;
  car.pose.pose.orientation.w = 1.0;
  io.send(car);
  // More paths from the same map are no new map.
  for (int i = 0; i < 4; ++i) {
    io.tick(rclcpp::Time(10, 0) + rclcpp::Duration::from_seconds(0.25 * i));
  }
  EXPECT_EQ(io.paths.size(), 4U);
  EXPECT_EQ(io.maps.size(), 1U);
  io.send(map_at(6));
  EXPECT_EQ(io.maps, (std::vector<std::int32_t>{5, 6}));
  // A map without cones has the stamp 0, so it is not a map that stopped.
  io.send(MarkerArray{});
  EXPECT_EQ(io.maps, (std::vector<std::int32_t>{5, 6, 0}));
}

TEST_F(TrackBuilderShellTest, SaysWhichConeMapItHasOnlyWhileItsMissionIsSelected)
{
  // safety_node watches the map of the planner that sends the path, and of no other one.
  TrackBuilderShellIo io(map_at(5), "autocross");
  for (const char * other : {"", "skidpad"}) {
    io.select(other);
    io.send(map_at(6));
  }
  EXPECT_TRUE(io.maps.empty());
  // A detector that died before the selection sends no new map, and that must show.
  io.select("autocross");
  io.select("autocross");
  EXPECT_EQ(io.maps, (std::vector<std::int32_t>{6}));
  io.send(map_at(7));
  io.select("");
  io.send(map_at(8));
  EXPECT_EQ(io.maps, (std::vector<std::int32_t>{6, 7, 0}));
}

TEST(ConeDecoding, KeepsAddedConesInTheirNamespaces)
{
  MarkerArray msg;
  msg.markers.push_back(cone("left_cones", 1, 1.0, 2.0));
  msg.markers.push_back(cone("right_cones", 2, 3.0, 4.0));
  msg.markers.push_back(cone("cones", 3, 5.0, 6.0));
  msg.markers.push_back(cone("blue_cones", 4, 7.0, 8.0));
  auto deleted = cone("left_cones", 1, 9.0, 9.0);
  deleted.action = Marker::DELETE;
  msg.markers.push_back(deleted);
  auto cleared = cone("cones", 3, 9.0, 9.0);
  cleared.action = Marker::DELETEALL;
  msg.markers.push_back(cleared);
  std::vector<ConeObservation> observations{{ConeSide::kLeft, 99, 0.0, 0.0}};
  cone_observations(msg, observations);
  ASSERT_EQ(observations.size(), 3u);
  EXPECT_EQ(observations[0].side, ConeSide::kLeft);
  EXPECT_EQ(observations[0].id, 1);
  EXPECT_EQ(observations[0].x, 1.0);
  EXPECT_EQ(observations[0].y, 2.0);
  EXPECT_EQ(observations[1].side, ConeSide::kRight);
  EXPECT_EQ(observations[2].side, ConeSide::kUnknown);
  EXPECT_EQ(observations[2].id, 3);
}

TEST(OdomDecoding, ReadsYawFromATiltedQuaternion)
{
  Odometry msg;
  msg.pose.pose.position.x = 3.0;
  msg.pose.pose.position.y = -2.0;
  const double scale = 1.0 / std::sqrt(30.0);
  msg.pose.pose.orientation.x = scale;
  msg.pose.pose.orientation.y = 2.0 * scale;
  msg.pose.pose.orientation.z = 3.0 * scale;
  msg.pose.pose.orientation.w = 4.0 * scale;
  const auto [x, y, yaw] = odom_pose(msg);
  EXPECT_EQ(x, 3.0);
  EXPECT_EQ(y, -2.0);
  EXPECT_NEAR(yaw, std::atan2(2.0 * 14.0 / 30.0, 1.0 - 2.0 * 13.0 / 30.0), 1e-15);
}

TEST(Warnings, NameTheStrategyAndWhatItDoes)
{
  EXPECT_EQ(
    uncolored_warning(1, uncolored_handling("boundary")),
    "Received 1 uncolored cones (namespace \"cones\"). Boundary pairing uses geometry for these "
    "cones.");
  EXPECT_EQ(
    uncolored_warning(3, uncolored_handling("boundary_graph")),
    "Received 3 uncolored cones (namespace \"cones\"). Boundary pairing uses geometry for these "
    "cones.");
  EXPECT_EQ(
    uncolored_warning(2, uncolored_handling("cLaSSified")),
    "Received 2 uncolored cones (namespace \"cones\"). Classified pairing ignores these cones; "
    "select pairing_strategy:=boundary to use geometry-based pairing.");
}

TEST(Encoding, PathAndMarkersHoldThePoints)
{
  builtin_interfaces::msg::Time stamp;
  stamp.sec = 4;
  stamp.nanosec = 5;
  const std::vector<Point> points{{1.0, 2.0}, {3.0, 4.0}};
  const auto path = make_path(points, stamp, "map");
  EXPECT_EQ(path.header.stamp, stamp);
  EXPECT_EQ(path.header.frame_id, "map");
  ASSERT_EQ(path.poses.size(), 2u);
  for (std::size_t i = 0; i < points.size(); ++i) {
    EXPECT_EQ(path.poses[i].header, path.header);
    EXPECT_EQ(path.poses[i].pose.position.x, points[i].x);
    EXPECT_EQ(path.poses[i].pose.position.y, points[i].y);
    EXPECT_EQ(path.poses[i].pose.position.z, 0.0);
    EXPECT_EQ(path.poses[i].pose.orientation.w, 1.0);
  }

  const auto markers = make_markers(points, stamp, "map");
  ASSERT_EQ(markers.markers.size(), 3u);
  for (std::size_t i = 0; i < points.size(); ++i) {
    const auto & sphere = markers.markers[i];
    EXPECT_EQ(sphere.header, path.header);
    EXPECT_EQ(sphere.ns, "centerline_points");
    EXPECT_EQ(sphere.id, static_cast<std::int32_t>(i));
    EXPECT_EQ(sphere.type, Marker::SPHERE);
    EXPECT_EQ(sphere.action, Marker::ADD);
    EXPECT_EQ(sphere.pose.position.x, points[i].x);
    EXPECT_EQ(sphere.pose.orientation.w, 1.0);
    EXPECT_EQ(sphere.scale.x, 0.2);
    EXPECT_EQ(sphere.scale.z, 0.2);
    EXPECT_EQ(sphere.color.r, 0.0F);
    EXPECT_EQ(sphere.color.g, 1.0F);
    EXPECT_EQ(sphere.color.a, 1.0F);
  }
  const auto & line = markers.markers.back();
  EXPECT_EQ(line.ns, "centerline_line");
  EXPECT_EQ(line.id, 0);
  EXPECT_EQ(line.type, Marker::LINE_STRIP);
  EXPECT_EQ(line.scale.x, 0.08);
  EXPECT_EQ(line.color.g, 1.0F);
  EXPECT_EQ(line.color.a, 0.8F);
  EXPECT_EQ(line.pose.orientation.w, 1.0);
  ASSERT_EQ(line.points.size(), 2u);
  EXPECT_EQ(line.points[1].y, 4.0);
  EXPECT_EQ(make_markers({}, stamp, "map").markers.size(), 1u);
}

}  // namespace
}  // namespace lhr_track_builder
