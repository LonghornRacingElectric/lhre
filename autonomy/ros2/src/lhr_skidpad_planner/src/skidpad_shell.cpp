#include "lhr_skidpad_planner/skidpad_shell.hpp"

#include <algorithm>
#include <chrono>
#include <cinttypes>
#include <cmath>
#include <cstdint>
#include <geometry_msgs/msg/point.hpp>
#include <numbers>
#include <rclcpp_components/register_node_macro.hpp>
#include <utility>
#include <visualization_msgs/msg/marker.hpp>

#include "lhr_vehicle/vehicle.hpp"

namespace lhr_skidpad_planner
{

std::optional<Pose> decode_odometry(const nav_msgs::msg::Odometry & message)
{
  if (message.header.frame_id != "map") {
    return std::nullopt;
  }
  const auto & position = message.pose.pose.position;
  const auto & q = message.pose.pose.orientation;
  const double yaw = std::atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z));
  if (!std::isfinite(position.x) || !std::isfinite(position.y) || !std::isfinite(yaw)) {
    return std::nullopt;
  }
  return Pose{position.x, position.y, yaw};
}

DecodedCones decode_cones(const visualization_msgs::msg::MarkerArray & message, bool colors_only)
{
  DecodedCones cones;
  cones.points.reserve(message.markers.size());
  if (colors_only) {
    cones.colors.reserve(message.markers.size());
  }
  for (const auto & marker : message.markers) {
    const auto & position = marker.pose.position;
    if (
      marker.action != visualization_msgs::msg::Marker::ADD || marker.header.frame_id != "map" ||
      !std::isfinite(position.x) || !std::isfinite(position.y)) {
      continue;
    }
    if (colors_only) {
      if (marker.ns != "blue_cones" && marker.ns != "yellow_cones") {
        continue;
      }
      cones.colors.push_back(marker.ns == "blue_cones" ? 0 : 1);
    }
    cones.points.push_back(Point{position.x, position.y});
  }
  return cones;
}

visualization_msgs::msg::MarkerArray layout_markers(
  const Pose & layout, const std_msgs::msg::Header & header)
{
  visualization_msgs::msg::MarkerArray markers;
  markers.markers.reserve(2);
  for (std::int32_t id = 0; id < 2; ++id) {
    auto & marker = markers.markers.emplace_back();
    marker.header = header;
    marker.ns = "skidpad_layout";
    marker.id = id;
    marker.type = visualization_msgs::msg::Marker::LINE_STRIP;
    marker.action = visualization_msgs::msg::Marker::ADD;
    marker.pose.orientation.w = 1.0;
    marker.scale.x = 0.1;
    marker.color.g = 1.0F;
    marker.color.a = 1.0F;
    constexpr int kIntervals = 120;
    constexpr double kAngleStep = 2.0 * std::numbers::pi / kIntervals;
    const double center = id == 0 ? -kCenterSeparation / 2.0 : kCenterSeparation / 2.0;
    marker.points.reserve(kIntervals + 1);
    for (int i = 0; i <= kIntervals; ++i) {
      const double angle = kAngleStep * i;
      const Point point = from_layout(
        Point{center + kMidRadius * std::cos(angle), kMidRadius * std::sin(angle)}, layout);
      auto & output = marker.points.emplace_back();
      output.x = point.x;
      output.y = point.y;
      output.z = 0.05;
    }
  }
  return markers;
}

SkidpadShell::SkidpadShell(
  const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock)
: rclcpp::Node("skidpad_planner", options),
  clock_(*this, std::move(steady_clock)),
  trace_replay_lineage_(declare_parameter("trace_replay_lineage", false)),
  mission_(declare_parameter("mission", std::string{})),
  active_(mission_.empty())
{
  const PlannerConfig defaults;
  PlannerConfig config;
  config.fit_inlier_distance =
    declare_parameter("fit_inlier_distance", defaults.fit_inlier_distance);
  config.fit_rms_limit = declare_parameter("fit_rms_limit", defaults.fit_rms_limit);
  config.fit_min_cones_per_circle =
    declare_parameter("fit_min_cones_per_circle", defaults.fit_min_cones_per_circle);
  config.fit_min_arc_deg = declare_parameter("fit_min_arc_deg", defaults.fit_min_arc_deg);
  config.fit_max_offset_m = declare_parameter("fit_max_offset_m", defaults.fit_max_offset_m);
  config.fit_max_heading_deg =
    declare_parameter("fit_max_heading_deg", defaults.fit_max_heading_deg);
  config.fit_stable_frames = declare_parameter("fit_stable_frames", defaults.fit_stable_frames);
  config.fit_stable_m = declare_parameter("fit_stable_m", defaults.fit_stable_m);
  config.fit_range_m = declare_parameter("fit_range_m", defaults.fit_range_m);
  config.refit_max_step_m = declare_parameter("refit_max_step_m", defaults.refit_max_step_m);
  config.refit_max_step_deg = declare_parameter("refit_max_step_deg", defaults.refit_max_step_deg);
  config.refit_gain = declare_parameter("refit_gain", defaults.refit_gain);
  config.route_ahead_m = declare_parameter("route_ahead_m", defaults.route_ahead_m);
  config.exit_distance_m = declare_parameter("exit_distance_m", defaults.exit_distance_m);
  config.max_cte_m = declare_parameter("max_cte_m", defaults.max_cte_m);
  config.odom_timeout_s = declare_parameter("odom_timeout_s", defaults.odom_timeout_s);
  // lhr_skidpad_planner/defaults.py gives the launch file the same two topic defaults.
  const auto cone_topic =
    declare_parameter("cone_topic", std::string("/lhr/sensor/cones_detected"));
  // Empty means no camera color check. Fusion's measured colors are on cones_fused.
  const auto color_topic = declare_parameter("color_topic", std::string{});
  const auto vehicle = lhr_vehicle::load_vehicle();
  // The foremost point of the car, as the skidpad world stages it: the body or a front wheel.
  config.nose_m = std::max(vehicle.body_front_x_m(), vehicle.wheelbase_m + vehicle.wheel_radius_m);
  config_ = config;
  core_ = std::make_unique<SkidpadCore>(config_);

  using nav_msgs::msg::Odometry;
  using visualization_msgs::msg::MarkerArray;
  const auto latched = rclcpp::QoS(1).reliable().transient_local();
  subscriptions_.push_back(create_subscription<Odometry>(
    "/lhr/vehicle/odom", 10,
    [this](const Odometry::ConstSharedPtr & message) { on_odometry(message); }));
  subscriptions_.push_back(create_subscription<std_msgs::msg::String>(
    "/lhr/mission/status", 10,
    [this](const std_msgs::msg::String::ConstSharedPtr & status) { on_mission(status); }));
  if (!mission_.empty()) {
    subscriptions_.push_back(create_subscription<std_msgs::msg::String>(
      "/lhr/mission/selected", 10,
      [this](const std_msgs::msg::String::ConstSharedPtr & selected) { on_selected(selected); }));
  }
  subscriptions_.push_back(create_subscription<MarkerArray>(
    cone_topic, latched,
    [this](const MarkerArray::ConstSharedPtr & message) { on_cones(message); }));
  if (!color_topic.empty()) {
    subscriptions_.push_back(create_subscription<MarkerArray>(
      color_topic, latched,
      [this](const MarkerArray::ConstSharedPtr & message) { on_colors(message); }));
  }
  path_pub_ = create_publisher<nav_msgs::msg::Path>("/lhr/track/centerline", 10);
  layout_pub_ = create_publisher<geometry_msgs::msg::PoseStamped>("/lhr/skidpad/layout", latched);
  markers_pub_ = create_publisher<MarkerArray>("/lhr/skidpad/layout_markers", latched);
  status_pub_ = create_publisher<std_msgs::msg::String>("/lhr/skidpad/status", 10);
  emergency_pub_ = create_publisher<std_msgs::msg::Bool>("/lhr/mission/emergency", 10);

  using namespace std::chrono_literals;
  tick_timer_ = clock_.create_timer(50ms, [this]() { tick(); });
  report_timer_ = clock_.create_timer(5s, [this]() { report(); });
}

std::vector<std::string> SkidpadShell::subscribed_topics() const
{
  std::vector<std::string> topics;
  topics.reserve(subscriptions_.size());
  for (const auto & subscription : subscriptions_) {
    topics.emplace_back(subscription->get_topic_name());
  }
  return topics;
}

void SkidpadShell::on_odometry(const nav_msgs::msg::Odometry::ConstSharedPtr & message)
{
  if (const auto pose = decode_odometry(*message)) {
    core_->odom(*pose, clock_.now().elapsed_s());
  }
}

void SkidpadShell::on_mission(const std_msgs::msg::String::ConstSharedPtr & status)
{
  core_->mission(status->data);
}

void SkidpadShell::on_selected(const std_msgs::msg::String::ConstSharedPtr & selected)
{
  const bool active = selected->data == mission_;
  if (active && !active_) {
    // The crew can move the car between two selections with no wheel that turns. So a fit or a
    // fault from before this one says nothing.
    core_ = std::make_unique<SkidpadCore>(config_);
  }
  active_ = active;
  cone_map_stamp_.set_active(active);
}

void SkidpadShell::on_cones(const visualization_msgs::msg::MarkerArray::ConstSharedPtr & message)
{
  // Also for a map that gives no new layout. The planner then drives on the last one.
  cone_map_stamp_.publish(*message);
  if (!active_) {
    return;
  }
  const auto cones = decode_cones(*message, false);
  if (const auto layout = core_->cones(cones.points)) {
    if (trace_replay_lineage_ && !message->markers.empty()) {
      const auto & stamp = message->markers.front().header.stamp;
      layout_map_stamp_ns_ = static_cast<int64_t>(stamp.sec) * 1'000'000'000 + stamp.nanosec;
    }
    publish_layout(*layout);
  }
}

void SkidpadShell::on_colors(const visualization_msgs::msg::MarkerArray::ConstSharedPtr & message)
{
  const auto cones = decode_cones(*message, true);
  core_->colors(cones.points, cones.colors);
}

Tick SkidpadShell::tick()
{
  if (!active_) {
    return {};
  }
  const auto now = clock_.now();
  auto result = core_->tick(now.elapsed_s());
  if (result.new_fault) {
    RCLCPP_ERROR(get_logger(), "Skidpad planner fault: %s", core_->fault().c_str());
  }
  if (result.emergency) {
    // Like a safety trip: on every tick while the fault is latched.
    std_msgs::msg::Bool emergency;
    emergency.data = true;
    emergency_pub_->publish(emergency);
  }
  nav_msgs::msg::Path path;
  path.header.frame_id = "map";
  path.header.stamp = now.stamp;
  path.poses.reserve(result.path.size());
  for (const auto & point : result.path) {
    auto & pose = path.poses.emplace_back();
    pose.header = path.header;
    pose.pose.position.x = point.x;
    pose.pose.position.y = point.y;
    pose.pose.orientation.w = 1.0;
  }
  path_pub_->publish(path);
  if (trace_replay_lineage_ && !path.poses.empty()) {
    RCLCPP_INFO(
      get_logger(), "LHR_HEADROOM_PATH map_ns=%" PRId64 " path_ns=%" PRId64, layout_map_stamp_ns_,
      now.stamp.nanoseconds());
  }
  std_msgs::msg::String status;
  status.data = result.status_json;
  status_pub_->publish(status);
  if (result.phase_changed) {
    RCLCPP_INFO(get_logger(), "%s", status.data.c_str());
  }
  return result;
}

void SkidpadShell::report()
{
  if (!active_) {
    return;
  }
  if (const auto waiting = core_->report()) {
    RCLCPP_INFO(get_logger(), "Skidpad layout not acquired yet: %s", waiting->c_str());
  }
}

void SkidpadShell::publish_layout(const Pose & layout)
{
  geometry_msgs::msg::PoseStamped message;
  message.header.frame_id = "map";
  message.header.stamp = get_clock()->now();
  message.pose.position.x = layout.x;
  message.pose.position.y = layout.y;
  message.pose.orientation.z = std::sin(layout.yaw / 2.0);
  message.pose.orientation.w = std::cos(layout.yaw / 2.0);
  layout_pub_->publish(message);
  markers_pub_->publish(layout_markers(layout, message.header));
}

}  // namespace lhr_skidpad_planner

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_skidpad_planner::SkidpadShell)
