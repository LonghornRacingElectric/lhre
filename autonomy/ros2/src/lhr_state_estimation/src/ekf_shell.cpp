#include "lhr_state_estimation/ekf_shell.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <geometry_msgs/msg/transform_stamped.hpp>
#include <iterator>
#include <rclcpp_components/register_node_macro.hpp>
#include <stdexcept>
#include <utility>

#include "lhr_vehicle/vehicle.hpp"

namespace lhr_state_estimation
{

using nav_msgs::msg::Odometry;
using sensor_msgs::msg::Imu;
using sensor_msgs::msg::JointState;

std::optional<std::array<double, 2>> rear_wheel_rates(
  const JointState & msg, const std::vector<std::string> & rear_names)
{
  std::array<double, 2> rates{};
  if (rear_names.size() < rates.size()) {
    return std::nullopt;
  }
  for (std::size_t i = 0; i < rear_names.size(); ++i) {
    const auto joint = std::ranges::find(msg.name, rear_names[i]);
    if (joint == msg.name.end()) {
      return std::nullopt;
    }
    const auto index = static_cast<std::size_t>(std::distance(msg.name.begin(), joint));
    if (index >= msg.velocity.size()) {
      return std::nullopt;
    }
    // Check all configured names. Only the first two contribute to body speed.
    if (i < rates.size()) {
      rates[i] = msg.velocity[index];
    }
  }
  return rates;
}

Odometry make_odometry(
  const EkfEstimate & estimate, const rclcpp::Time & stamp, const std::string & frame_id,
  const std::string & child_frame_id)
{
  Odometry odom;
  odom.header.stamp = stamp;
  odom.header.frame_id = frame_id;
  odom.child_frame_id = child_frame_id;
  odom.pose.pose.position.x = estimate.x;
  odom.pose.pose.position.y = estimate.y;
  odom.pose.pose.orientation.z = std::sin(estimate.yaw / 2.0);
  odom.pose.pose.orientation.w = std::cos(estimate.yaw / 2.0);
  odom.twist.twist.linear.x = estimate.v;
  odom.twist.twist.angular.z = estimate.yaw_rate;
  const auto & [x, y, yaw, v, yaw_rate] = estimate.variance;
  odom.pose.covariance[0] = x;
  odom.pose.covariance[7] = y;
  odom.pose.covariance[35] = yaw;
  odom.twist.covariance[0] = v;
  odom.twist.covariance[35] = yaw_rate;
  return odom;
}

EkfShell::EkfShell(const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock)
: rclcpp::Node("ekf_node", options), clock_(*this, std::move(steady_clock))
{
  const auto vehicle = lhr_vehicle::load_vehicle();
  const auto imu_topic = declare_parameter("imu_topic", "/lhr/imu/data");
  const auto wheel_topic = declare_parameter("wheel_topic", "/lhr/sensor/wheel_speeds");
  const auto odom_topic = declare_parameter("odom_topic", "/lhr/vehicle/odom");
  // Take the start pose from the first message on this topic, for a source
  // whose start pose the launch file does not know. Gazebo is one: the world
  // file sets where the car spawns. The topic stands in for the survey or GNSS
  // fix that will seed the filter on the car.
  const auto init_topic = declare_parameter("init_pose_topic", "");
  const auto publish_hz = declare_parameter("publish_hz", 50.0);
  frame_id_ = declare_parameter("frame_id", "map");
  child_frame_id_ = declare_parameter("child_frame_id", "base_link");
  publish_tf_ = declare_parameter("publish_tf", true);
  rear_names_ = declare_parameter("rear_wheel_names", std::vector<std::string>{"rl", "rr"});

  const EkfConfig defaults;
  EkfConfig config;
  config.sigma_accel = declare_parameter("sigma_accel", defaults.sigma_accel);
  config.sigma_yaw_accel = declare_parameter("sigma_yaw_accel", defaults.sigma_yaw_accel);
  config.speed_variance = declare_parameter("speed_variance", defaults.speed_variance);
  config.yaw_rate_variance = declare_parameter("yaw_rate_variance", defaults.yaw_rate_variance);
  config.wheel_radius = declare_parameter("wheel_radius", vehicle.wheel_radius_m);
  // The car will get its start pose from a survey or GNSS. In simulation it
  // comes from the same launch arguments that place the vehicle.
  config.init_x = declare_parameter("init_x", defaults.init_x);
  config.init_y = declare_parameter("init_y", defaults.init_y);
  config.init_yaw = declare_parameter("init_yaw", defaults.init_yaw);
  config.await_initial_pose = !init_topic.empty();
  config.max_interval_s = kMaxIntervalS;
  core_ = std::make_unique<EkfCore>(config, clock_.now().elapsed_ns);

  const double period_ns = 1.0 / publish_hz * 1e9;
  // At a lower rate, a tick that is one period late would go over the limit.
  constexpr double kMinPublishHz = 2.0 / kMaxIntervalS;
  if (!std::isfinite(publish_hz) || publish_hz < kMinPublishHz) {
    throw std::invalid_argument("Set publish_hz to a finite rate of 4 Hz or more.");
  }
  const auto period = std::chrono::nanoseconds(static_cast<std::int64_t>(period_ns));

  if (config.await_initial_pose) {
    init_sub_ = create_subscription<Odometry>(
      init_topic, 10, [this](const Odometry::ConstSharedPtr & msg) { on_init_pose(msg); });
  }
  imu_sub_ = create_subscription<Imu>(imu_topic, 50, [this](const Imu::ConstSharedPtr & msg) {
    core_->imu(msg->linear_acceleration.x, msg->angular_velocity.z);
  });
  wheel_sub_ = create_subscription<JointState>(
    wheel_topic, 50, [this](const JointState::ConstSharedPtr & msg) { on_wheels(msg); });
  odom_pub_ = create_publisher<Odometry>(odom_topic, 10);
  tf_broadcaster_ = std::make_unique<tf2_ros::TransformBroadcaster>(*this);
  timer_ = clock_.create_timer(period, [this]() { publish_estimate(); });

  RCLCPP_INFO(
    get_logger(), "EKF ready at %g Hz with a wheel radius of %.4f m.", publish_hz,
    config.wheel_radius);
}

void EkfShell::on_init_pose(const Odometry::ConstSharedPtr & msg)
{
  const auto & pose = msg->pose.pose;
  const auto & q = pose.orientation;
  const double yaw = std::atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z));
  if (core_->seed_pose(pose.position.x, pose.position.y, yaw)) {
    init_sub_.reset();
    RCLCPP_INFO(
      get_logger(), "Initial pose is (%.2f m, %.2f m, %.3f rad).", pose.position.x, pose.position.y,
      yaw);
  }
}

void EkfShell::on_wheels(const JointState::ConstSharedPtr & msg)
{
  const auto rates = rear_wheel_rates(*msg, rear_names_);
  if (rates) {
    const auto & [left, right] = *rates;
    core_->wheels(left, right);
  } else if (!warned_wheels_) {
    RCLCPP_WARN(get_logger(), "The wheel message is missing a configured wheel name or velocity.");
    warned_wheels_ = true;
  }
}

void EkfShell::publish_estimate()
{
  const auto now = clock_.now();
  const auto estimate = core_->tick(now.elapsed_ns);
  if (!estimate) {
    return;
  }
  if (core_->interval_refused()) {
    RCLCPP_WARN(
      get_logger(), "The clock went back or skipped more than %g s: kept the last estimate.",
      kMaxIntervalS);
  }
  const auto odom = make_odometry(*estimate, now.stamp, frame_id_, child_frame_id_);
  odom_pub_->publish(odom);
  if (publish_tf_) {
    geometry_msgs::msg::TransformStamped transform;
    transform.header = odom.header;
    transform.child_frame_id = odom.child_frame_id;
    transform.transform.translation.x = odom.pose.pose.position.x;
    transform.transform.translation.y = odom.pose.pose.position.y;
    transform.transform.rotation = odom.pose.pose.orientation;
    tf_broadcaster_->sendTransform(transform);
  }
}

}  // namespace lhr_state_estimation

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_state_estimation::EkfShell)
