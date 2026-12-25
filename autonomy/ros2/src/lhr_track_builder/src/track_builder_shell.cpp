#include "lhr_track_builder/track_builder_shell.hpp"

#include <cctype>
#include <chrono>
#include <cinttypes>
#include <cmath>
#include <cstdint>
#include <limits>
#include <rclcpp_components/register_node_macro.hpp>
#include <stdexcept>
#include <utility>
#include <visualization_msgs/msg/marker.hpp>

namespace lhr_track_builder
{
namespace
{

using nav_msgs::msg::Odometry;
using nav_msgs::msg::Path;
using visualization_msgs::msg::Marker;
using visualization_msgs::msg::MarkerArray;

TrackBuilderConfig declare_config(rclcpp::Node & node)
{
  const TrackBuilderConfig defaults;
  TrackBuilderConfig config;
  config.frame_id = node.declare_parameter("frame_id", defaults.frame_id);
  config.publish_hz = node.declare_parameter("publish_hz", defaults.publish_hz);
  config.max_points = node.declare_parameter("max_points", defaults.max_points);
  config.pairing_strategy = node.declare_parameter("pairing_strategy", defaults.pairing_strategy);
  config.cone_topic = node.declare_parameter("cone_topic", defaults.cone_topic);
  config.track_width = node.declare_parameter("track_width", defaults.track_width);
  config.track_width_tolerance =
    node.declare_parameter("track_width_tolerance", defaults.track_width_tolerance);
  config.planning_horizon_m =
    node.declare_parameter("planning_horizon_m", defaults.planning_horizon_m);
  config.max_path_gap_m = node.declare_parameter("max_path_gap_m", defaults.max_path_gap_m);
  config.max_path_turn_deg =
    node.declare_parameter("max_path_turn_deg", defaults.max_path_turn_deg);
  config.boundary_use_color =
    node.declare_parameter("boundary_use_color", defaults.boundary_use_color);
  config.chaining_alg = node.declare_parameter("chaining_alg", defaults.chaining_alg);
  config.min_step_m = node.declare_parameter("min_step_m", defaults.min_step_m);
  config.max_step_m = node.declare_parameter("max_step_m", defaults.max_step_m);
  config.max_turn_deg = node.declare_parameter("max_turn_deg", defaults.max_turn_deg);
  config.distance_weight = node.declare_parameter("distance_weight", defaults.distance_weight);
  config.heading_weight = node.declare_parameter("heading_weight", defaults.heading_weight);
  config.beam_width = node.declare_parameter("beam_width", defaults.beam_width);
  config.beam_depth = node.declare_parameter("beam_depth", defaults.beam_depth);
  return config;
}

geometry_msgs::msg::Point to_point(const Point & point)
{
  geometry_msgs::msg::Point result;
  result.x = point.x;
  result.y = point.y;
  return result;
}

}  // namespace

std::int64_t cone_observations(
  const MarkerArray & msg, std::vector<ConeObservation> & observations, bool trace_replay_lineage)
{
  observations.clear();
  std::int64_t map_stamp_ns = 0;
  for (const auto & marker : msg.markers) {
    if (marker.action != Marker::ADD) {
      continue;
    }
    ConeSide side = ConeSide::kUnknown;
    if (marker.ns == "left_cones") {
      side = ConeSide::kLeft;
    } else if (marker.ns == "right_cones") {
      side = ConeSide::kRight;
    } else if (marker.ns != "cones") {
      continue;
    }
    if (trace_replay_lineage) {
      // A cone that the core drops for a NaN still says which map this is.
      const auto & stamp = marker.header.stamp;
      const auto stamp_ns = stamp.sec >= 0 && stamp.nanosec < 1'000'000'000
                              ? static_cast<std::int64_t>(stamp.sec) * 1'000'000'000 + stamp.nanosec
                              : 0;
      if (observations.empty()) {
        map_stamp_ns = stamp_ns;
      } else if (map_stamp_ns != stamp_ns) {
        map_stamp_ns = 0;
      }
    }
    observations.push_back({side, marker.id, marker.pose.position.x, marker.pose.position.y});
  }
  return map_stamp_ns;
}

std::array<double, 3> odom_pose(const Odometry & msg)
{
  const auto & q = msg.pose.pose.orientation;
  double yaw = std::atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z));
  if (!std::isfinite(q.x) || !std::isfinite(q.y) || !std::isfinite(q.z) || !std::isfinite(q.w)) {
    // atan2 of an infinity can be finite.
    yaw = std::numeric_limits<double>::quiet_NaN();
  }
  return {msg.pose.pose.position.x, msg.pose.pose.position.y, yaw};
}

std::string uncolored_handling(const std::string & pairing_strategy)
{
  if (pairing_strategy == "boundary" || pairing_strategy == "boundary_graph") {
    return "Boundary pairing uses geometry for these cones.";
  }
  // The strategy starts the sentence.
  std::string name = pairing_strategy;
  for (std::size_t i = 0; i < name.size(); ++i) {
    const auto c = static_cast<unsigned char>(name[i]);
    name[i] = static_cast<char>(i == 0 ? std::toupper(c) : std::tolower(c));
  }
  return name +
         " pairing ignores these cones; select pairing_strategy:=boundary to use "
         "geometry-based pairing.";
}

std::string uncolored_warning(std::size_t count, const std::string & handling)
{
  return "Received " + std::to_string(count) + " uncolored cones (namespace \"cones\"). " +
         handling;
}

Path make_path(
  std::span<const Point> points, const builtin_interfaces::msg::Time & stamp,
  const std::string & frame_id)
{
  Path path;
  path.header.stamp = stamp;
  path.header.frame_id = frame_id;
  path.poses.reserve(points.size());
  for (const auto & point : points) {
    auto & pose = path.poses.emplace_back();
    pose.header = path.header;
    pose.pose.position = to_point(point);
    pose.pose.orientation.w = 1.0;
  }
  return path;
}

MarkerArray make_markers(
  std::span<const Point> points, const builtin_interfaces::msg::Time & stamp,
  const std::string & frame_id)
{
  MarkerArray markers;
  markers.markers.reserve(points.size() + 1);
  for (std::size_t i = 0; i < points.size(); ++i) {
    auto & sphere = markers.markers.emplace_back();
    sphere.header.stamp = stamp;
    sphere.header.frame_id = frame_id;
    sphere.ns = "centerline_points";
    sphere.id = static_cast<std::int32_t>(i);
    sphere.type = Marker::SPHERE;
    sphere.action = Marker::ADD;
    sphere.pose.position = to_point(points[i]);
    sphere.pose.orientation.w = 1.0;
    sphere.scale.x = 0.2;
    sphere.scale.y = 0.2;
    sphere.scale.z = 0.2;
    sphere.color.g = 1.0F;
    sphere.color.a = 1.0F;
  }
  auto & line = markers.markers.emplace_back();
  line.header.stamp = stamp;
  line.header.frame_id = frame_id;
  line.ns = "centerline_line";
  line.id = 0;
  line.type = Marker::LINE_STRIP;
  line.action = Marker::ADD;
  line.scale.x = 0.08;
  line.color.g = 1.0F;
  line.color.a = 0.8F;
  line.pose.orientation.w = 1.0;
  line.points.reserve(points.size());
  for (const auto & point : points) {
    line.points.push_back(to_point(point));
  }
  return markers;
}

TrackBuilderShell::TrackBuilderShell(
  const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock)
: rclcpp::Node("track_builder", options),
  clock_(*this, std::move(steady_clock)),
  config_(declare_config(*this)),
  core_(config_),
  uncolored_handling_(uncolored_handling(config_.pairing_strategy)),
  trace_replay_lineage_(declare_parameter("trace_replay_lineage", false)),
  mission_(declare_parameter("mission", std::string{})),
  active_(mission_.empty())
{
  const double period_ns = 1.0 / config_.publish_hz * 1e9;
  constexpr double kPeriodLimitNs = 0x1p63;
  if (
    !std::isfinite(config_.publish_hz) || config_.publish_hz <= 0.0 ||
    !(period_ns < kPeriodLimitNs)) {
    throw std::invalid_argument("Set publish_hz to a finite rate with a representable period.");
  }

  // Match the cone publisher, which latches.
  const auto cone_qos = rclcpp::QoS(1).reliable().transient_local();
  // Republished at publish_hz, so latching is unnecessary.
  const auto output_qos = rclcpp::QoS(1).reliable().durability_volatile();
  cone_sub_ = create_subscription<MarkerArray>(
    config_.cone_topic, cone_qos,
    [this](const MarkerArray::ConstSharedPtr & msg) { on_cones(msg); });
  odom_sub_ = create_subscription<Odometry>(
    "/lhr/vehicle/odom", 10, [this](const Odometry::ConstSharedPtr & msg) { on_odom(msg); });
  if (!mission_.empty()) {
    selected_sub_ = create_subscription<std_msgs::msg::String>(
      "/lhr/mission/selected", 10,
      [this](const std_msgs::msg::String::ConstSharedPtr & msg) { on_selected(msg); });
  }
  path_pub_ = create_publisher<Path>("/lhr/track/centerline", output_qos);
  marker_pub_ = create_publisher<MarkerArray>("/lhr/track/centerline_markers", output_qos);
  timer_ = clock_.create_timer(
    std::chrono::nanoseconds(static_cast<std::int64_t>(period_ns)),
    [this]() { publish_centerline(); });
  RCLCPP_INFO(
    get_logger(), "TrackBuilder ready  (strategy=%s, hz=%g, max_points=%ld)",
    config_.pairing_strategy.c_str(), config_.publish_hz, static_cast<long>(config_.max_points));
}

void TrackBuilderShell::on_cones(const MarkerArray::ConstSharedPtr & msg)
{
  const auto map_stamp_ns = cone_observations(*msg, observations_, trace_replay_lineage_);
  core_.cones(observations_);
  map_stamp_ns_ = map_stamp_ns;
  cone_map_stamp_.publish(*msg);
  const std::size_t dropped = core_.dropped_cones();
  if (dropped > 0) {
    RCLCPP_WARN_THROTTLE(
      get_logger(), steady_clock_, 5000, "Dropped %zu cones with a NaN or an infinite position.",
      dropped);
  }
  const std::size_t unknown = core_.unknown_cones().size();
  if (unknown > 0) {
    RCLCPP_WARN_THROTTLE(
      get_logger(), steady_clock_, 5000, "%s",
      uncolored_warning(unknown, uncolored_handling_).c_str());
  }
}

void TrackBuilderShell::on_odom(const Odometry::ConstSharedPtr & msg)
{
  const auto [x, y, yaw] = odom_pose(*msg);
  core_.odom(x, y, yaw);
}

void TrackBuilderShell::on_selected(const std_msgs::msg::String::ConstSharedPtr & msg)
{
  active_ = msg->data == mission_;
  cone_map_stamp_.set_active(active_);
}

std::optional<Path> TrackBuilderShell::publish_centerline()
{
  if (!active_) {
    return std::nullopt;
  }
  const auto points = core_.tick();
  if (!core_.odom_finite()) {
    RCLCPP_WARN_THROTTLE(
      get_logger(), steady_clock_, 5000,
      "Published no centerline: the odometry has a NaN or an infinity.");
    return std::nullopt;
  }
  const auto published_at = get_clock()->now();
  const builtin_interfaces::msg::Time stamp = published_at;
  auto path = make_path(points, stamp, config_.frame_id);
  path_pub_->publish(path);
  if (trace_replay_lineage_) {
    RCLCPP_INFO(
      get_logger(), "LHR_HEADROOM_PATH map_ns=%" PRId64 " path_ns=%" PRId64,
      points.empty() ? 0 : map_stamp_ns_, published_at.nanoseconds());
  }
  if (!points.empty()) {
    marker_pub_->publish(make_markers(points, stamp, config_.frame_id));
  }
  return path;
}

}  // namespace lhr_track_builder

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_track_builder::TrackBuilderShell)
