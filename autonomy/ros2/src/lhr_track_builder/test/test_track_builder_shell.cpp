// The shell: the node's parameters, the topics it reads and writes, message decoding, and
// callbacks through to the published path. Nothing spins an executor or waits on discovery.
#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <map>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

#include "lhr_track_builder/track_builder_shell.hpp"

namespace lhr_track_builder
{
namespace
{

using nav_msgs::msg::Odometry;
using visualization_msgs::msg::Marker;
using visualization_msgs::msg::MarkerArray;

class TrackBuilderShellTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() { rclcpp::init(0, nullptr); }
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

// The state of a throttled log is static, so all the shells in this process share it. The
// next two tests expect the first warning of their kind. Keep them before the other tests
// that send uncolored or non-finite cones.
TEST_F(TrackBuilderShellTest, UncoloredConesWarnOnceAndKeepEveryDetection)
{
  const std::vector<Marker> colored{
    cone("left_cones", 0, 0.0, 0.0), cone("right_cones", 0, 1.0, 0.0)};
  auto mixed = colored;
  mixed.push_back(cone("cones", 0, 2.0, 0.0));
  bool first = true;
  for (const std::string strategy : {"nearest", "boundary", "classified"}) {
    SCOPED_TRACE(strategy);
    rclcpp::NodeOptions options;
    options.parameter_overrides({{"pairing_strategy", strategy}});
    TrackBuilderShell shell(options);
    EXPECT_EQ(occurrences(log_of(shell, colored), "uncolored cones"), 0u);
    EXPECT_TRUE(shell.core().unknown_cones().empty());
    // The second map comes inside the 5 s of the throttle.
    const auto logs = log_of(shell, mixed) + log_of(shell, mixed);
    if (first) {
      EXPECT_EQ(occurrences(logs, uncolored_warning(1, uncolored_handling(strategy))), 1u) << logs;
      EXPECT_EQ(occurrences(logs, "uncolored cones"), 1u) << logs;
      first = false;
    }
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
  const auto logs = log_of(shell, cones) + log_of(shell, cones);
  EXPECT_EQ(occurrences(logs, "Dropped 2 cones"), 1u) << logs;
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
  EXPECT_EQ(own_parameters(shell), 20u);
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
  EXPECT_EQ(own_subscriptions(shell, "/lhr/vehicle/odom"), 1u);
  EXPECT_EQ(own_publishers(shell, "/lhr/track/centerline"), 1u);
  EXPECT_EQ(own_publishers(shell, "/lhr/track/centerline_markers"), 1u);
}

TEST_F(TrackBuilderShellTest, RefusesInvalidSettings)
{
  for (const auto & override_ : std::vector<rclcpp::Parameter>{
         {"publish_hz", 0.0},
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
  testing::internal::CaptureStderr();
  for (const auto & bad : {nan_x, inf_y, nan_quaternion, inf_quaternion}) {
    shell.on_odom(std::make_shared<Odometry>(bad));
    EXPECT_FALSE(shell.publish_centerline());
    shell.on_odom(std::make_shared<Odometry>(good));
    const auto got = shell.publish_centerline();
    // An EXPECT, because an ASSERT here would leave the capture open.
    EXPECT_TRUE(got && got->poses.size() == want->poses.size());
  }
  // One warning in the 5 s of the throttle.
  const auto log = testing::internal::GetCapturedStderr();
  EXPECT_EQ(occurrences(log, "the odometry has a NaN"), 1u) << log;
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
