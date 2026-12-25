#include "lhr_control/pursuit_shell.hpp"

#include <chrono>
#include <cinttypes>
#include <cmath>
#include <cstdint>
#include <rclcpp_components/register_node_macro.hpp>
#include <stdexcept>
#include <utility>

#include "lhr_vehicle/vehicle.hpp"

namespace lhr_control
{

using ackermann_msgs::msg::AckermannDriveStamped;
using nav_msgs::msg::Odometry;
using nav_msgs::msg::Path;
using std_msgs::msg::Bool;
using std_msgs::msg::Float32;
using std_msgs::msg::String;
using visualization_msgs::msg::Marker;

namespace
{

PursuitConfig declare_config(rclcpp::Node & node)
{
  const auto vehicle = lhr_vehicle::load_vehicle();
  const PursuitConfig defaults;
  PursuitConfig config;
  config.lookahead_dist = node.declare_parameter("lookahead_dist", defaults.lookahead_dist);
  config.lookahead_min = node.declare_parameter("lookahead_min", defaults.lookahead_min);
  config.lookahead_curvature_gain =
    node.declare_parameter("lookahead_curvature_gain", defaults.lookahead_curvature_gain);
  config.max_steer = node.declare_parameter("max_steer", vehicle.max_steer_rad);
  config.wheelbase = node.declare_parameter("wheelbase", vehicle.wheelbase_m);
  config.control_hz = node.declare_parameter("control_hz", defaults.control_hz);
  config.closed_path = node.declare_parameter("closed_path", defaults.closed_path);
  config.path_timeout_sec = node.declare_parameter("path_timeout_sec", defaults.path_timeout_sec);
  config.wait_for_mission = node.declare_parameter("wait_for_mission", defaults.wait_for_mission);
  config.a_lat_max = node.declare_parameter("a_lat_max", defaults.a_lat_max);
  config.v_min = node.declare_parameter("v_min", defaults.v_min);
  config.v_max = node.declare_parameter("v_max", defaults.v_max);
  config.kappa_eps = node.declare_parameter("kappa_eps", defaults.kappa_eps);
  config.curvature_window = node.declare_parameter("curvature_window", defaults.curvature_window);
  config.max_accel = node.declare_parameter("max_accel", defaults.max_accel);
  config.max_decel = node.declare_parameter("max_decel", defaults.max_decel);
  // Legacy parameter, ignored, kept so old launch files still start.
  node.declare_parameter("target_speed", 5.0);
  return config;
}

std::chrono::nanoseconds timer_period(double hz)
{
  const double period_ns = 1.0 / hz * 1e9;
  constexpr double kPeriodLimitNs = 0x1p63;
  if (period_ns < 1.0 || period_ns >= kPeriodLimitNs) {
    throw std::invalid_argument("Set control_hz to a rate with a representable period.");
  }
  return std::chrono::nanoseconds(static_cast<std::int64_t>(period_ns));
}

}  // namespace

void path_points(const Path & msg, std::vector<Point> & points)
{
  points.clear();
  points.reserve(msg.poses.size());
  for (const auto & pose : msg.poses) {
    points.push_back({pose.pose.position.x, pose.pose.position.y});
  }
}

AckermannDriveStamped make_command(const PursuitCommand & command, const rclcpp::Time & stamp)
{
  AckermannDriveStamped cmd;
  cmd.header.stamp = stamp;
  cmd.drive.speed = static_cast<float>(command.speed);
  cmd.drive.steering_angle = static_cast<float>(command.steering_angle);
  return cmd;
}

Marker make_lookahead_marker(const PursuitTarget & target, const rclcpp::Time & stamp)
{
  Marker m;
  m.header.stamp = stamp;
  m.header.frame_id = "map";
  m.ns = "lookahead";
  m.id = 0;
  m.type = Marker::SPHERE;
  m.action = Marker::ADD;
  m.pose.position.x = target.x;
  m.pose.position.y = target.y;
  m.pose.position.z = 0.3;
  m.pose.orientation.w = 1.0;
  m.scale.x = 0.4;
  m.scale.y = 0.4;
  m.scale.z = 0.4;
  m.color.r = 1.0F;
  m.color.g = 0.0F;
  m.color.b = 1.0F;
  m.color.a = 1.0F;
  return m;
}

PursuitShell::PursuitShell(
  const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock)
: rclcpp::Node("pure_pursuit", options),
  clock_(*this, std::move(steady_clock)),
  core_(declare_config(*this)),
  trace_replay_lineage_(declare_parameter("trace_replay_lineage", false))
{
  const auto & config = core_.config();
  const auto period = timer_period(config.control_hz);
  path_sub_ = create_subscription<Path>(
    "/lhr/track/centerline", 10, [this](const Path::ConstSharedPtr & msg) { on_path(msg); });
  odom_sub_ = create_subscription<Odometry>(
    "/lhr/vehicle/odom", 10, [this](const Odometry::ConstSharedPtr & msg) {
      const auto & p = msg->pose.pose.position;
      const auto & q = msg->pose.pose.orientation;
      core_.odom(p.x, p.y, q.x, q.y, q.z, q.w, msg->twist.twist.linear.x);
    });
  status_sub_ = create_subscription<String>(
    "/lhr/mission/status", 10, [this](const String::ConstSharedPtr & msg) {
      core_.mission_status(msg->data, clock_.now().elapsed_ns);
    });
  selected_sub_ = create_subscription<String>(
    "/lhr/mission/selected", 10,
    [this](const String::ConstSharedPtr & msg) { core_.mission_selected(msg->data); });
  complete_sub_ = create_subscription<Bool>(
    "/lhr/mission/complete", 10,
    [this](const Bool::ConstSharedPtr & msg) { core_.mission_complete(msg->data); });
  cmd_pub_ = create_publisher<AckermannDriveStamped>("/lhr/vehicle/cmd", 10);
  lookahead_pub_ = create_publisher<Marker>("/lhr/control/lookahead", 10);
  curvature_pub_ = create_publisher<Float32>("/lhr/debug/curvature", 10);
  v_cmd_pub_ = create_publisher<Float32>("/lhr/debug/v_cmd", 10);
  timer_ = clock_.create_timer(period, [this]() { on_timer(); });
  RCLCPP_INFO(
    get_logger(), "PurePursuit ready  (ld=[%g..%g], v=[%g..%g], a_lat_max=%g)",
    config.lookahead_min, config.lookahead_dist, config.v_min, config.v_max, config.a_lat_max);
}

void PursuitShell::on_path(const Path::ConstSharedPtr & msg)
{
  path_points(*msg, points_);
  if (trace_replay_lineage_) {
    const auto & stamp = msg->header.stamp;
    constexpr std::int64_t kNsPerSecond = 1'000'000'000;
    const bool valid = stamp.sec >= 0 && stamp.nanosec < kNsPerSecond;
    path_header_ns_ = valid ? stamp.sec * kNsPerSecond + stamp.nanosec : 0;
  }
  core_.swap_centerline(points_, clock_.now().elapsed_ns);
}

void PursuitShell::on_timer()
{
  const auto [stamp, elapsed_ns] = clock_.now();
  const auto command = core_.tick(elapsed_ns);
  if (!command) {
    const auto input = core_.non_finite_input();
    if (!input.empty()) {
      RCLCPP_WARN_THROTTLE(
        get_logger(), steady_clock_, 5000,
        "Sent no drive command: the %.*s input has a NaN or an infinity.",
        static_cast<int>(input.size()), input.data());
    }
    return;
  }
  cmd_pub_->publish(make_command(*command, stamp));
  if (trace_replay_lineage_) {
    RCLCPP_INFO(
      get_logger(), "LHR_HEADROOM_CMD path_ns=%" PRId64 " cmd_ns=%" PRId64,
      command->target ? path_header_ns_ : 0, stamp.nanoseconds());
  }
  if (!command->target) {
    return;
  }
  lookahead_pub_->publish(make_lookahead_marker(*command->target, stamp));
  Float32 curvature;
  curvature.data = static_cast<float>(command->target->curvature);
  curvature_pub_->publish(curvature);
  Float32 v_cmd;
  v_cmd.data = static_cast<float>(command->speed);
  v_cmd_pub_->publish(v_cmd);
}

}  // namespace lhr_control

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_control::PursuitShell)
