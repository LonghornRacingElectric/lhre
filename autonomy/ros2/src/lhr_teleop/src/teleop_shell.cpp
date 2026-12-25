#include "lhr_teleop/teleop_shell.hpp"

#include <chrono>
#include <cstdint>
#include <rclcpp_components/register_node_macro.hpp>
#include <string>
#include <utility>

#include "lhr_vehicle/vehicle.hpp"

namespace lhr_teleop
{

using ackermann_msgs::msg::AckermannDriveStamped;
using std_msgs::msg::Bool;
using std_msgs::msg::String;

namespace
{

TeleopConfig declare_config(rclcpp::Node & node)
{
  // Defaults come from the core's struct, so the two can't drift.
  const TeleopConfig defaults;
  TeleopConfig config;
  config.max_speed = node.declare_parameter("max_speed", defaults.max_speed);
  config.max_accel = node.declare_parameter("max_accel", defaults.max_accel);
  config.max_steer = node.declare_parameter("max_steer", lhr_vehicle::load_vehicle().max_steer_rad);
  config.max_steer_rate = node.declare_parameter("max_steer_rate", defaults.max_steer_rate);
  config.command_timeout_s =
    node.declare_parameter("command_timeout_s", defaults.command_timeout_s);
  config.max_extra_delay_s =
    node.declare_parameter("max_extra_delay_s", defaults.max_extra_delay_s);
  config.control_hz = node.declare_parameter("control_hz", defaults.control_hz);
  return config;
}

// Not rclcpp::Time, which throws for a stamp below 0.
std::int64_t stamp_ns(const AckermannDriveStamped & msg)
{
  return std::int64_t{msg.header.stamp.sec} * 1'000'000'000 + msg.header.stamp.nanosec;
}

}  // namespace

TeleopShell::TeleopShell(const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock)
: rclcpp::Node("teleop_bridge", options),
  clock_(*this, std::move(steady_clock)),
  core_(declare_config(*this))
{
  subscriptions_.push_back(create_subscription<String>(
    "/lhr/mission/selected", 10,
    [this](const String::ConstSharedPtr & msg) { core_.mission_selected(msg->data); }));
  subscriptions_.push_back(create_subscription<String>(
    "/lhr/mission/status", 10, [this](const String::ConstSharedPtr & msg) {
      core_.mission_status(msg->data, clock_.now().elapsed_ns);
    }));
  // Only the newest command counts, so a queue would only make the older ones late.
  subscriptions_.push_back(create_subscription<AckermannDriveStamped>(
    "/lhr/teleop/command", 1,
    [this](const AckermannDriveStamped::ConstSharedPtr & msg) {
      core_.operator_command(
        msg->drive.speed, msg->drive.steering_angle, stamp_ns(*msg), clock_.now().elapsed_ns);
    },
    publisher_watch_.watch("/lhr/teleop/command")));
  cmd_pub_ = create_publisher<AckermannDriveStamped>("/lhr/vehicle/cmd", 10);
  ready_pub_ = create_publisher<Bool>("/lhr/teleop/ready", 10);
  state_pub_ = create_publisher<String>("/lhr/teleop/state", 10);
  const auto & config = core_.config();
  timer_ = clock_.create_timer(
    std::chrono::nanoseconds(static_cast<std::int64_t>(1e9 / config.control_hz)),
    [this]() { on_timer(); });
  RCLCPP_INFO(
    get_logger(), "Teleop bridge up (at most %g m/s and %g rad/s of steering, stops after %g s)",
    config.max_speed, config.max_steer_rate, config.command_timeout_s);
}

void TeleopShell::on_timer()
{
  const auto [stamp, elapsed_ns] = clock_.now();
  const TeleopTick tick = core_.tick(elapsed_ns);
  if (tick.command) {
    AckermannDriveStamped cmd;
    cmd.header.stamp = stamp;
    cmd.drive.speed = static_cast<float>(tick.command->speed);
    cmd.drive.steering_angle = static_cast<float>(tick.command->steering_angle);
    cmd_pub_->publish(cmd);
  }
  Bool ready;
  ready.data = tick.ready;
  ready_pub_->publish(ready);
  String state;
  state.data = std::string(state_name(tick.state));
  state_pub_->publish(state);
  if (tick.state != logged_state_) {
    RCLCPP_INFO(get_logger(), "Teleop: %s", state.data.c_str());
    logged_state_ = tick.state;
  }
}

}  // namespace lhr_teleop

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_teleop::TeleopShell)
