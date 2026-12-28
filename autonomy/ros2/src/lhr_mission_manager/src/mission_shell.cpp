#include "lhr_mission_manager/mission_shell.hpp"

#include <array>
#include <charconv>
#include <cmath>
#include <cstdlib>
#include <rclcpp_components/register_node_macro.hpp>
#include <stdexcept>
#include <string>
#include <utility>

namespace lhr_mission_manager
{

std::string python_float(double value)
{
  if (std::isnan(value)) {
    return "nan";
  }
  if (std::isinf(value)) {
    return value > 0.0 ? "inf" : "-inf";
  }
  // The shortest digits that read back as value, as Python's repr finds
  // them, then laid out by its rule: fixed point for exponents from -4 to
  // 15, scientific with a two-digit exponent outside.
  std::array<char, 32> buffer{};
  const auto result = std::to_chars(
    buffer.data(), buffer.data() + buffer.size(), std::abs(value), std::chars_format::scientific);
  const std::string scientific(buffer.data(), result.ptr);
  const auto e = scientific.find('e');
  const int exponent = std::stoi(scientific.substr(e + 1));
  std::string digits = scientific.substr(0, e);
  if (digits.size() > 1) {
    digits.erase(1, 1);  // the point after the first digit
  }
  const std::string sign = std::signbit(value) ? "-" : "";
  if (exponent < -4 || exponent >= 16) {
    const std::string mantissa =
      digits.size() > 1 ? digits.substr(0, 1) + "." + digits.substr(1) : digits;
    const int size = std::abs(exponent);
    return sign + mantissa + "e" + (exponent < 0 ? "-" : "+") + (size < 10 ? "0" : "") +
           std::to_string(size);
  }
  if (exponent < 0) {
    return sign + "0." + std::string(static_cast<std::size_t>(-exponent - 1), '0') + digits;
  }
  const auto whole = static_cast<std::size_t>(exponent) + 1;
  if (digits.size() <= whole) {
    return sign + digits + std::string(whole - digits.size(), '0') + ".0";
  }
  return sign + digits.substr(0, whole) + "." + digits.substr(whole);
}

MissionShell::MissionShell(
  const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock)
: rclcpp::Node("mission_manager", options), clock_(*this, std::move(steady_clock))
{
  // Defaults come from the core's struct, so the two can't drift.
  const MissionConfig defaults;
  MissionConfig config;
  config.mission = declare_parameter("mission", defaults.mission);
  config.auto_go = declare_parameter("auto_go", defaults.auto_go);
  config.ready_hold_sec = declare_parameter("ready_hold_sec", defaults.ready_hold_sec);
  const double status_hz = declare_parameter("status_hz", 10.0);
  // With safety_node running, READY waits for its heartbeat to have been
  // steady this long (MissionConfig says why), and a heartbeat that stops
  // ends READY and DRIVING.
  config.require_safety_heartbeat =
    declare_parameter("require_safety_heartbeat", defaults.require_safety_heartbeat);
  config.safety_settle_s = declare_parameter("safety_settle_s", defaults.safety_settle_s);
  config.require_shutdown_circuit =
    declare_parameter("require_shutdown_circuit", defaults.require_shutdown_circuit);
  // The core refuses a finish that the car could not stop after.
  config.autocross_finish_m = declare_parameter("autocross_finish_m", defaults.autocross_finish_m);
  config.keep_lapping = declare_parameter("keep_lapping", defaults.keep_lapping);
  // The timer truncates the period to whole nanoseconds. A period of 2^63 ns
  // or more (a rate below about 1.1e-10 Hz) has no int64 to truncate to, and
  // casting it would be undefined. At the other end a timer of a few
  // microseconds or less fires back to back, so anything above 1 kHz (100
  // times the default) is refused as a typo.
  const double period_ns = 1.0 / status_hz * 1e9;
  constexpr double kPeriodLimitNs = 0x1p63;
  constexpr double kMaxRateHz = 1000.0;
  if (
    !std::isfinite(status_hz) || status_hz <= 0.0 || status_hz > kMaxRateHz ||
    !(period_ns < kPeriodLimitNs)) {
    // The node cannot run without a tick.
    throw std::invalid_argument("status_hz must be finite and from about 1.1e-10 Hz to 1 kHz");
  }
  tick_period_ = std::chrono::nanoseconds(static_cast<std::int64_t>(period_ns));
  core_ = std::make_unique<MissionCore>(config);

  if (!config.mission.empty() && !core_->known_mission()) {
    std::string expected = "[";
    for (const auto mission : kMissions) {
      expected += (expected.size() > 1 ? ", '" : "'") + std::string(mission) + "'";
    }
    throw std::invalid_argument(
      "Unknown mission \"" + config.mission + "\", expected one of " + expected + "]");
  }

  if (config.keep_lapping) {
    RCLCPP_WARN(
      get_logger(), "keep_lapping is set: an autocross run does not end until you stop the car");
  }

  using std_msgs::msg::Bool;
  // Not latched: a node that starts again must not get an old selection.
  subscriptions_.push_back(create_subscription<std_msgs::msg::String>(
    "/lhr/mission/select", 10,
    [this](const std_msgs::msg::String::ConstSharedPtr & msg) { on_select(msg); },
    publisher_watch_.watch("/lhr/mission/select")));
  subscriptions_.push_back(create_subscription<Bool>(
    "/lhr/mission/go", 10, [this](const Bool::ConstSharedPtr & msg) { on_go(msg); },
    publisher_watch_.watch("/lhr/mission/go")));
  subscriptions_.push_back(create_subscription<Bool>(
    "/lhr/mission/emergency", 10, [this](const Bool::ConstSharedPtr & msg) { on_emergency(msg); }));
  subscriptions_.push_back(create_subscription<Bool>(
    "/lhr/mission/reset", 10, [this](const Bool::ConstSharedPtr & msg) { on_reset(msg); },
    publisher_watch_.watch("/lhr/mission/reset")));
  // A shared pointer, so a long centerline is never copied to count it.
  subscriptions_.push_back(create_subscription<nav_msgs::msg::Path>(
    "/lhr/track/centerline", 10,
    [this](const nav_msgs::msg::Path::ConstSharedPtr & path) { on_centerline(path); }));
  subscriptions_.push_back(create_subscription<Bool>(
    "/lhr/teleop/ready", 10,
    [this](const Bool::ConstSharedPtr & msg) { core_->on_teleop_ready(msg->data); }));
  subscriptions_.push_back(create_subscription<nav_msgs::msg::Odometry>(
    "/lhr/vehicle/odom", 10,
    [this](const nav_msgs::msg::Odometry::ConstSharedPtr & odom) { on_odom(odom); }));
  if (config.require_safety_heartbeat) {
    subscriptions_.push_back(create_subscription<std_msgs::msg::UInt32>(
      "/lhr/safety/heartbeat", 10,
      [this](const std_msgs::msg::UInt32::ConstSharedPtr & beat) { on_heartbeat(beat); },
      publisher_watch_.watch("/lhr/safety/heartbeat")));
  }
  if (config.require_shutdown_circuit) {
    // A second publisher could hide an open circuit.
    subscriptions_.push_back(create_subscription<Bool>(
      "/lhr/vehicle/shutdown_closed", 10,
      [this](const Bool::ConstSharedPtr & msg) { on_shutdown_closed(msg); },
      publisher_watch_.watch("/lhr/vehicle/shutdown_closed")));
    subscriptions_.push_back(create_subscription<Bool>(
      "/lhr/vehicle/brake_applied", 10,
      [this](const Bool::ConstSharedPtr & msg) { on_brake_applied(msg); },
      publisher_watch_.watch("/lhr/vehicle/brake_applied")));
  }
  // Latched: the planner publishes the layout once it has a fit. In each
  // mission, because skidpad can be the next one.
  subscriptions_.push_back(create_subscription<geometry_msgs::msg::PoseStamped>(
    "/lhr/skidpad/layout", rclcpp::QoS(1).reliable().transient_local(),
    [this](const geometry_msgs::msg::PoseStamped::ConstSharedPtr & layout) { on_layout(layout); }));

  if (!config.keep_lapping) {
    // The LiDAR's cone map, in the frame of the odometry. The colors do not
    // count here, so it is the same with and without a camera. In each mission,
    // because autocross can be the next one.
    using visualization_msgs::msg::MarkerArray;
    subscriptions_.push_back(create_subscription<MarkerArray>(
      "/lhr/sensor/cones_detected", rclcpp::QoS(1).reliable().transient_local(),
      [this](const MarkerArray::ConstSharedPtr & markers) { on_cones(markers); }));
  }

  status_pub_ = create_publisher<std_msgs::msg::String>("/lhr/mission/status", 10);
  selected_pub_ = create_publisher<std_msgs::msg::String>("/lhr/mission/selected", 10);
  complete_pub_ = create_publisher<Bool>("/lhr/mission/complete", 10);
  hold_brake_pub_ = create_publisher<Bool>("/lhr/mission/hold_brake", 10);
  state_num_pub_ = create_publisher<std_msgs::msg::Float32>("/lhr/debug/mission_state", 10);

  timer_ = clock_.create_timer(tick_period_, [this]() { tick(); });

  RCLCPP_INFO(
    get_logger(), "MissionManager ready  (mission=%s, auto_go=%s, ready_hold=%ss)",
    config.mission.c_str(), config.auto_go ? "True" : "False",
    python_float(config.ready_hold_sec).c_str());
}

std::vector<std::string> MissionShell::subscribed_topics() const
{
  std::vector<std::string> topics;
  topics.reserve(subscriptions_.size());
  for (const auto & subscription : subscriptions_) {
    topics.emplace_back(subscription->get_topic_name());
  }
  return topics;
}

std::int64_t MissionShell::now_ns() const { return clock_.now().elapsed_ns; }

void MissionShell::log(const std::vector<Note> & notes)
{
  for (const auto & note : notes) {
    if (note.level == Note::Level::ERROR) {
      RCLCPP_ERROR(get_logger(), "%s", note.text.c_str());
    } else {
      RCLCPP_INFO(get_logger(), "%s", note.text.c_str());
    }
  }
}

void MissionShell::on_select(const std_msgs::msg::String::ConstSharedPtr & msg)
{
  log(core_->on_select(msg->data, now_ns()));
}

void MissionShell::on_go(const std_msgs::msg::Bool::ConstSharedPtr & msg)
{
  core_->on_go(msg->data);
}

void MissionShell::on_emergency(const std_msgs::msg::Bool::ConstSharedPtr & msg)
{
  core_->on_emergency(msg->data);
}

void MissionShell::on_reset(const std_msgs::msg::Bool::ConstSharedPtr & msg)
{
  core_->on_reset(msg->data);
}

void MissionShell::on_centerline(const nav_msgs::msg::Path::ConstSharedPtr & path)
{
  core_->on_centerline(path->poses.size());
}

void MissionShell::on_cones(const visualization_msgs::msg::MarkerArray::ConstSharedPtr & markers)
{
  std::vector<StartCones::Point> cones;
  cones.reserve(markers->markers.size());
  for (const auto & marker : markers->markers) {
    if (
      marker.action == visualization_msgs::msg::Marker::ADD &&
      (marker.ns == "left_cones" || marker.ns == "right_cones" || marker.ns == "cones")) {
      cones.push_back({marker.pose.position.x, marker.pose.position.y});
    }
  }
  log(core_->on_cones(cones));
}

void MissionShell::on_odom(const nav_msgs::msg::Odometry::ConstSharedPtr & odom)
{
  const auto & p = odom->pose.pose.position;
  const auto & q = odom->pose.pose.orientation;
  const auto & v = odom->twist.twist.linear;
  log(core_->on_odom(p.x, p.y, q.x, q.y, q.z, q.w, v.x, v.y));
  if (!core_->odom_finite()) {
    RCLCPP_WARN_THROTTLE(
      get_logger(), steady_clock_, 5000, "Ignored a NaN or an infinity in the odometry.");
  }
}

void MissionShell::on_layout(const geometry_msgs::msg::PoseStamped::ConstSharedPtr & layout)
{
  const auto & p = layout->pose.position;
  const auto & q = layout->pose.orientation;
  core_->on_layout(p.x, p.y, q.x, q.y, q.z, q.w);
}

void MissionShell::on_heartbeat(const std_msgs::msg::UInt32::ConstSharedPtr & /*heartbeat*/)
{
  core_->on_heartbeat(now_ns());
}

void MissionShell::on_shutdown_closed(const std_msgs::msg::Bool::ConstSharedPtr & msg)
{
  core_->on_shutdown_closed(msg->data, now_ns());
}

void MissionShell::on_brake_applied(const std_msgs::msg::Bool::ConstSharedPtr & msg)
{
  core_->on_brake_applied(msg->data, now_ns());
}

Tick MissionShell::tick()
{
  Tick tick = core_->tick(now_ns());
  log(tick.notes);
  // On every tick, so that a vehicle interface that starts late also gets it.
  std_msgs::msg::Bool hold_brake;
  hold_brake.data = tick.hold_brake;
  hold_brake_pub_->publish(hold_brake);
  std_msgs::msg::String status;
  status.data = std::string(state_name(tick.state));
  status_pub_->publish(status);
  std_msgs::msg::String selected;
  selected.data = core_->mission();
  selected_pub_->publish(selected);
  std_msgs::msg::Bool complete;
  complete.data = tick.complete;
  complete_pub_->publish(complete);
  std_msgs::msg::Float32 state_num;
  state_num.data = static_cast<float>(tick.state_num);
  state_num_pub_->publish(state_num);
  return tick;
}

}  // namespace lhr_mission_manager

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_mission_manager::MissionShell)
