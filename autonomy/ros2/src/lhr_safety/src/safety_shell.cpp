#include "lhr_safety/safety_shell.hpp"

#include <algorithm>
#include <bit>
#include <builtin_interfaces/msg/time.hpp>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <lhr_state_estimation/inputs.hpp>
#include <lhr_vehicle/vehicle.hpp>
#include <rclcpp_components/register_node_macro.hpp>
#include <sensor_msgs/msg/point_field.hpp>
#include <stdexcept>
#include <string>
#include <utility>

namespace lhr_safety
{

namespace
{

// A stamp in seconds. rclcpp::Time throws for a negative one.
double seconds(const builtin_interfaces::msg::Time & stamp)
{
  return static_cast<double>(stamp.sec) + static_cast<double>(stamp.nanosec) * 1e-9;
}

double seconds(const rclcpp::Time & stamp)
{
  return static_cast<double>(stamp.nanoseconds()) * 1e-9;
}

}  // namespace

bool lidar_sees(const sensor_msgs::msg::PointCloud2 & cloud)
{
  std::array<std::size_t, 3> offsets{};
  const std::array<std::string, 3> names{"x", "y", "z"};
  for (std::size_t axis = 0; axis < names.size(); ++axis) {
    const auto field = std::find_if(
      cloud.fields.begin(), cloud.fields.end(),
      [&](const auto & candidate) { return candidate.name == names[axis]; });
    if (
      field == cloud.fields.end() || field->datatype != sensor_msgs::msg::PointField::FLOAT32 ||
      std::size_t{field->offset} + sizeof(float) > cloud.point_step) {
      return false;
    }
    offsets[axis] = field->offset;
  }
  if (
    std::size_t{cloud.width} * cloud.point_step > cloud.row_step ||
    std::size_t{cloud.row_step} * cloud.height != cloud.data.size() ||
    cloud.is_bigendian != (std::endian::native == std::endian::big)) {
    return false;
  }
  int returns = 0;
  for (std::size_t row = 0; row < cloud.height; ++row) {
    for (std::size_t column = 0; column < cloud.width; ++column) {
      const std::size_t point = row * cloud.row_step + column * cloud.point_step;
      double range_sq = 0.0;
      for (const std::size_t offset : offsets) {
        float value = 0.0F;
        std::memcpy(&value, cloud.data.data() + point + offset, sizeof(value));
        range_sq += static_cast<double>(value) * static_cast<double>(value);
      }
      if (kLidarNearM * kLidarNearM <= range_sq && range_sq <= kLidarFarM * kLidarFarM) {
        ++returns;
      }
      if (returns >= kMinLidarReturns) {
        return true;  // a good cloud needs no full count
      }
    }
  }
  return false;
}

diagnostic_msgs::msg::DiagnosticStatus status_message(const Tick & tick)
{
  const StatusFields fields = status_fields(tick);
  diagnostic_msgs::msg::DiagnosticStatus status;
  status.name = "lhr_safety";
  status.hardware_id = "safety_node";
  status.level = fields.level == "OK" ? diagnostic_msgs::msg::DiagnosticStatus::OK
                                      : diagnostic_msgs::msg::DiagnosticStatus::ERROR;
  status.message = fields.message;
  for (const auto & [key, value] : fields.values) {
    diagnostic_msgs::msg::KeyValue pair;
    pair.key = key;
    pair.value = value;
    status.values.push_back(pair);
  }
  return status;
}

SafetyShell::SafetyShell(const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock)
: rclcpp::Node("safety_node", options), clock_(*this, std::move(steady_clock))
{
  const lhr_vehicle::Vehicle vehicle = lhr_vehicle::load_vehicle();
  // Threshold defaults come from the core's struct, so the two can't drift.
  const SafetyConfig defaults;
  const double rate_hz = declare_parameter("rate_hz", 20.0);
  // The steering encoder's angle; in sim joint_cmd_adapter converts
  // Gazebo's steering joints to it.
  const auto steering_topic =
    declare_parameter("steering_measured_topic", std::string("/lhr/vehicle/steering_measured"));
  const auto lidar_topic = declare_parameter("lidar_topic", std::string("/lhr/lidar/points"));
  // The EKF's inputs (lhr_state_estimation's ekf_node defaults).
  const auto imu_topic = declare_parameter("imu_topic", std::string("/lhr/imu/data"));
  const auto wheel_topic =
    declare_parameter("wheel_topic", std::string("/lhr/sensor/wheel_speeds"));
  rear_wheel_names_ = declare_parameter("rear_wheel_names", std::vector<std::string>{"rl", "rr"});
  lidar_rpy_rad_ = vehicle.lidar_rpy_rad;
  // Members in declaration order, which is also the order these run in.
  config_ = SafetyConfig{
    .wheelbase_m = vehicle.wheelbase_m,
    .max_speed_mps = vehicle.max_speed_mps,
    .monitor_lidar = declare_parameter("monitor_lidar", defaults.monitor_lidar),
    .monitor_imu = declare_parameter("monitor_imu", defaults.monitor_imu),
    .monitor_wheels = declare_parameter("monitor_wheels", defaults.monitor_wheels),
    .lidar_timeout_s = declare_parameter("lidar_timeout_s", defaults.lidar_timeout_s),
    .monitor_perception = declare_parameter("monitor_perception", defaults.monitor_perception),
    .perception_timeout_s =
      declare_parameter("perception_timeout_s", defaults.perception_timeout_s),
    .odom_timeout_s = declare_parameter("odom_timeout_s", defaults.odom_timeout_s),
    .imu_timeout_s = declare_parameter("imu_timeout_s", defaults.imu_timeout_s),
    .wheel_timeout_s = declare_parameter("wheel_timeout_s", defaults.wheel_timeout_s),
    .mission_timeout_s = declare_parameter("mission_timeout_s", defaults.mission_timeout_s),
    .cmd_timeout_s = declare_parameter("cmd_timeout_s", defaults.cmd_timeout_s),
    .path_timeout_s = declare_parameter("path_timeout_s", defaults.path_timeout_s),
    .max_position_std_m = declare_parameter("max_position_std_m", defaults.max_position_std_m),
    .max_speed_factor = declare_parameter("max_speed_factor", defaults.max_speed_factor),
    .geofence_radius_m = declare_parameter("geofence_radius_m", defaults.geofence_radius_m),
    .max_steer_rate_rad_s = vehicle.max_steer_rate_rad_s,
    .max_steer_rad = vehicle.max_steer_rad,
    .steer_lag_s = declare_parameter("steer_lag_s", defaults.steer_lag_s),
    .steer_angle_tol_rad = declare_parameter("steer_angle_tol_rad", defaults.steer_angle_tol_rad),
    .steer_angle_window_s =
      declare_parameter("steer_angle_window_s", defaults.steer_angle_window_s),
    .steer_angle_timeout_s =
      declare_parameter("steer_angle_timeout_s", defaults.steer_angle_timeout_s),
    // Not a Gazebo launch argument on purpose: Gazebo always publishes the
    // measured angle, so requiring it is never optional there.
    .require_steer_measurement =
      declare_parameter("require_steer_measurement", defaults.require_steer_measurement),
    .steer_min_speed_mps = declare_parameter("steer_min_speed_mps", defaults.steer_min_speed_mps),
    .steer_yaw_rate_tol = declare_parameter("steer_yaw_rate_tol", defaults.steer_yaw_rate_tol),
    .steer_rel_tol = declare_parameter("steer_rel_tol", defaults.steer_rel_tol),
    .steer_window_s = declare_parameter("steer_window_s", defaults.steer_window_s),
    .teleop_max_speed_mps =
      declare_parameter("teleop_max_speed_mps", defaults.teleop_max_speed_mps),
  };
  // A tick slower than 100 ms can't trip a check within the 0.2 s the fault
  // matrix allows past its timeout, or keep heartbeat gaps under the 0.25 s
  // that mission_manager and the watchdog accept. A timer of microseconds or
  // less fires back to back, and a spinning node keeps its heartbeat going
  // instead of falling silent. So the rate stays from 10 Hz to 1 kHz (half
  // to 50 times the default), and a typo fails here, which also keeps the
  // nanosecond period below cast to int64 far inside its range. NaN fails
  // every comparison, so it needs the finite check of its own.
  constexpr double kMinRateHz = 10.0;
  constexpr double kMaxRateHz = 1000.0;
  if (!std::isfinite(rate_hz) || rate_hz < kMinRateHz || rate_hz > kMaxRateHz) {
    throw std::invalid_argument("rate_hz must be from 10 Hz to 1 kHz");
  }
  // pure_pursuit, and teleop_bridge on a car that has it. They never command at
  // the same time, but DDS counts both.
  const auto command_publishers = declare_parameter("command_publishers", std::int64_t{1});
  if (command_publishers < 1) {
    throw std::invalid_argument("command_publishers must be at least 1");
  }
  const double period_ns = 1.0 / rate_hz * 1e9;
  core_ = std::make_unique<SafetyCore>(config_, now_s());

  emergency_pub_ = create_publisher<std_msgs::msg::Bool>("/lhr/mission/emergency", 10);
  heartbeat_pub_ = create_publisher<std_msgs::msg::UInt32>("/lhr/safety/heartbeat", 10);
  status_pub_ = create_publisher<diagnostic_msgs::msg::DiagnosticStatus>("/lhr/safety/status", 10);

  if (config_.monitor_lidar) {
    // A const shared pointer means no copy, and none at all from a driver in
    // the same container.
    subscriptions_.push_back(create_subscription<sensor_msgs::msg::PointCloud2>(
      lidar_topic, rclcpp::SensorDataQoS(),
      [this](const sensor_msgs::msg::PointCloud2::ConstSharedPtr & cloud) { on_lidar(cloud); }));
  }
  if (config_.monitor_perception) {
    // From the planner, not from the source of the map: the link between them can stop
    // while the source goes on (#353). The QoS is the one of lhr_cpp/cone_map_stamp.hpp.
    subscriptions_.push_back(create_subscription<std_msgs::msg::Header>(
      "/lhr/track/centerline/cone_map", rclcpp::QoS(1).reliable().transient_local(),
      [this](const std_msgs::msg::Header & map) { on_cone_map(map); }));
  }
  if (config_.monitor_imu) {
    subscriptions_.push_back(create_subscription<sensor_msgs::msg::Imu>(
      imu_topic, 10, [this](const sensor_msgs::msg::Imu & imu) { on_imu(imu); }));
  }
  if (config_.monitor_wheels) {
    subscriptions_.push_back(create_subscription<sensor_msgs::msg::JointState>(
      wheel_topic, 10,
      [this](const sensor_msgs::msg::JointState::ConstSharedPtr & wheels) { on_wheels(wheels); }));
  }
  subscriptions_.push_back(create_subscription<nav_msgs::msg::Odometry>(
    "/lhr/vehicle/odom", 10, [this](const nav_msgs::msg::Odometry & odom) { on_odom(odom); }));
  subscriptions_.push_back(create_subscription<ackermann_msgs::msg::AckermannDriveStamped>(
    "/lhr/vehicle/cmd", 10,
    [this](const ackermann_msgs::msg::AckermannDriveStamped & cmd) { on_command(cmd); },
    publisher_watch_.watch("/lhr/vehicle/cmd", static_cast<std::size_t>(command_publishers))));
  subscriptions_.push_back(create_subscription<nav_msgs::msg::Path>(
    "/lhr/track/centerline", 10,
    [this](const nav_msgs::msg::Path::ConstSharedPtr & path) { on_path(path); }));
  subscriptions_.push_back(create_subscription<sensor_msgs::msg::JointState>(
    steering_topic, 10,
    [this](const sensor_msgs::msg::JointState & steering) { on_steering(steering); }));
  subscriptions_.push_back(create_subscription<std_msgs::msg::String>(
    "/lhr/mission/status", 10, [this](const std_msgs::msg::String & status) { on_status(status); },
    publisher_watch_.watch("/lhr/mission/status")));
  subscriptions_.push_back(create_subscription<std_msgs::msg::String>(
    "/lhr/mission/selected", 10, [this](const std_msgs::msg::String & mission) {
      core_->monitor().on_selected(mission.data == "teleop");
    }));
  subscriptions_.push_back(create_subscription<std_msgs::msg::Bool>(
    "/lhr/mission/reset", 10, [this](const std_msgs::msg::Bool & reset) { on_reset(reset); }));

  const auto period = std::chrono::nanoseconds(static_cast<std::int64_t>(period_ns));
  timer_ = clock_.create_timer(period, [this]() { tick(); });

  const auto on = [](bool check) { return check ? "on" : "off"; };
  RCLCPP_INFO(
    get_logger(),
    "Safety monitor up (lidar check %s, cone map %s, IMU %s, wheel speeds %s, geofence %.0f m)",
    on(config_.monitor_lidar), on(config_.monitor_perception), on(config_.monitor_imu),
    on(config_.monitor_wheels), config_.geofence_radius_m);
}

std::vector<std::string> SafetyShell::subscribed_topics() const
{
  std::vector<std::string> topics;
  topics.reserve(subscriptions_.size());
  for (const auto & subscription : subscriptions_) {
    topics.emplace_back(subscription->get_topic_name());
  }
  return topics;
}

double SafetyShell::now_s() const { return clock_.now().elapsed_s(); }

void SafetyShell::on_lidar(const sensor_msgs::msg::PointCloud2::ConstSharedPtr & cloud)
{
  const auto now = clock_.now();
  const double delay = seconds(now.stamp) - seconds(cloud->header.stamp);
  core_->monitor().on_lidar(now.elapsed_s(), delay, lidar_sees(*cloud));
}

void SafetyShell::on_cone_map(const std_msgs::msg::Header & map)
{
  core_->monitor().on_cone_map(now_s(), seconds(map.stamp));
}

void SafetyShell::on_imu(const sensor_msgs::msg::Imu & imu)
{
  // A message that the EKF drops is no input to it, so it does not count as
  // fresh here either. The same holds for the wheels.
  const auto & accel = imu.linear_acceleration;
  const auto & gyro = imu.angular_velocity;
  const auto sample = lhr_state_estimation::imu_sample(
    imu.header.frame_id, {accel.x, accel.y, accel.z}, {gyro.x, gyro.y, gyro.z}, lidar_rpy_rad_);
  if (sample) {
    core_->monitor().on_imu(now_s(), sample->yaw_rate);
  }
}

void SafetyShell::on_wheels(const sensor_msgs::msg::JointState::ConstSharedPtr & wheels)
{
  if (lhr_state_estimation::rear_wheel_rates(wheels->name, wheels->velocity, rear_wheel_names_)) {
    core_->monitor().on_wheels(now_s());
  }
}

void SafetyShell::on_command(const ackermann_msgs::msg::AckermannDriveStamped & cmd)
{
  core_->monitor().on_command(
    now_s(), static_cast<double>(cmd.drive.steering_angle), static_cast<double>(cmd.drive.speed));
}

void SafetyShell::on_path(const nav_msgs::msg::Path::ConstSharedPtr & /*path*/)
{
  // Only arrival matters. The planner also sends an empty path, and the
  // controller stops for that one.
  core_->monitor().on_path(now_s());
}

void SafetyShell::on_steering(const sensor_msgs::msg::JointState & steering)
{
  if (!steering.position.empty()) {
    core_->monitor().on_steering(now_s(), steering.position.front());
  }
}

void SafetyShell::on_odom(const nav_msgs::msg::Odometry & odom)
{
  const auto & pose = odom.pose;
  const auto & twist = odom.twist.twist;
  core_->monitor().on_odom(
    now_s(), pose.pose.position.x, pose.pose.position.y, twist.linear.x, twist.linear.y,
    twist.angular.z, pose.covariance[0], pose.covariance[7]);
}

void SafetyShell::on_status(const std_msgs::msg::String & status)
{
  core_->on_mission_status(now_s(), status.data);
}

void SafetyShell::on_reset(const std_msgs::msg::Bool & reset)
{
  const Fault cleared = core_->on_reset(reset.data);
  if (cleared != Fault::NONE) {
    RCLCPP_INFO(get_logger(), "Reset clears latched %s", std::string(fault_name(cleared)).c_str());
  }
}

Tick SafetyShell::tick()
{
  const auto now = clock_.now();
  Tick tick = core_->tick(now.elapsed_s(), seconds(now.stamp));
  if (tick.decision.newly_tripped) {
    RCLCPP_ERROR(
      get_logger(), "Safety trip: %s in %s", std::string(fault_name(tick.live)).c_str(),
      tick.mission_state.c_str());
  }
  if (tick.decision.emergency) {
    std_msgs::msg::Bool emergency;
    emergency.data = true;
    emergency_pub_->publish(emergency);
  }
  if (tick.decision.heartbeat) {
    std_msgs::msg::UInt32 heartbeat;
    heartbeat.data = static_cast<std::uint32_t>(*tick.decision.heartbeat);
    heartbeat_pub_->publish(heartbeat);
  }
  status_pub_->publish(status_message(tick));
  return tick;
}

}  // namespace lhr_safety

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_safety::SafetyShell)
