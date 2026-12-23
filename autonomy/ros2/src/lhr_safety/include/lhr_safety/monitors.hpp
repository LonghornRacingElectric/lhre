// The safety node's fault checks: a line-for-line port of monitors.py (#380).
// No ROS, so every check is unit tested directly; the shell feeds times and
// message fields in and acts on the answer. Times are seconds on whatever
// clock the caller uses, as long as it is one clock.
#pragma once

#include <array>
#include <cstdint>
#include <limits>
#include <optional>
#include <string_view>

namespace lhr_safety
{

// Why the stack is not safe to drive; NONE is healthy. The values are the
// status code the heartbeat will carry on CAN, so they are append-only:
// never renumber or reuse one. The names match monitors.py's Fault.
enum class Fault : std::uint8_t
{
  NONE = 0,
  ODOM_STALE = 1,
  EKF_DIVERGED = 2,
  LIDAR_STALE = 3,
  GEOFENCE = 4,
  STEER_TRACKING = 5,
  CMD_STALE = 6,
  CMD_INVALID = 7,
  IMU_STALE = 8,
  WHEEL_STALE = 9,
  MISSION_STALE = 10,
  PERCEPTION_STALE = 11,
};

// Every fault's name, indexed by its code.
inline constexpr std::array<std::string_view, 12> kFaultNames = {
  "NONE",      "ODOM_STALE",  "EKF_DIVERGED", "LIDAR_STALE", "GEOFENCE",      "STEER_TRACKING",
  "CMD_STALE", "CMD_INVALID", "IMU_STALE",    "WHEEL_STALE", "MISSION_STALE", "PERCEPTION_STALE"};

// The fault's name as monitors.py spells it, such as "ODOM_STALE".
constexpr std::string_view fault_name(Fault fault)
{
  return kFaultNames.at(static_cast<std::size_t>(fault));
}

// Thresholds. The defaults and why each is what it is are monitors.py's
// SafetyConfig; keep the two the same (test_cpp_core.py runs its tests on
// both). wheelbase_m (vehicle.yml) and max_speed_mps (autonomy.yml) come from lhr_vehicle.
struct SafetyConfig
{
  double wheelbase_m = std::numeric_limits<double>::quiet_NaN();
  double max_speed_mps = std::numeric_limits<double>::quiet_NaN();
  bool monitor_lidar = true;
  bool monitor_imu = true;
  bool monitor_wheels = true;
  double lidar_timeout_s = 0.3;
  bool monitor_perception = true;
  double perception_timeout_s = 1.0;
  double odom_timeout_s = 0.25;
  double imu_timeout_s = 0.25;
  double wheel_timeout_s = 0.25;
  double mission_timeout_s = 0.5;
  double cmd_timeout_s = 0.25;
  double max_position_std_m = 0.0;
  double max_speed_factor = 1.5;
  double geofence_radius_m = 300.0;
  double max_steer_rate_rad_s = std::numeric_limits<double>::infinity();
  double max_steer_rad = std::numeric_limits<double>::infinity();
  double steer_angle_tol_rad = 0.035;
  double steer_angle_window_s = 0.2;
  double steer_angle_timeout_s = 0.25;
  bool require_steer_measurement = true;
  double steer_min_speed_mps = 2.0;
  double steer_yaw_rate_tol = 0.15;
  double steer_rel_tol = 0.5;
  double steer_window_s = 1.0;
};

// Tracks the latest inputs and reports the highest-priority fault.
class SafetyMonitor
{
public:
  SafetyMonitor(const SafetyConfig & config, double now);

  void on_lidar(double now);
  // One IMU sample: the gyro's yaw rate (rad/s).
  void on_imu(double now, double yaw_rate);
  void on_wheels(double now);
  // One mission status; armed means READY or DRIVING. A status that is not
  // armed drops the geofence until the next arming.
  void on_mission(double now, bool armed, bool driving = false);
  // One planner cone map: its newest marker stamp, nullopt without cones.
  // Only a new stamp advances it, so a republished map does not.
  void on_cone_map(double now, std::optional<double> stamp);
  void on_command(double now, double steering_angle);
  // Centre the test area on the latest pose; call when arming.
  void anchor_geofence();
  // One odometry sample, twist in the body frame (REP-105).
  void on_odom(
    double now, double x, double y, double vx, double vy, double yaw_rate, double var_x,
    double var_y);
  // One measured steering angle (rad, bicycle-equivalent).
  void on_steering(double now, double angle);

  // The highest-priority fault right now, or NONE. Clears the one-sample
  // excursions it reports, as monitors.py's check() does.
  Fault check(double now);

  const SafetyConfig & config() const { return config_; }
  // When the cone map last advanced; test_monitors.py reads it.
  std::optional<double> last_cone_map() const { return last_cone_map_; }

private:
  struct Pose
  {
    double x;
    double y;
  };

  void check_steering(double now, double forward, double yaw_rate);
  double age(std::optional<double> last, double now) const;
  double perception_lag(double now) const;

  SafetyConfig config_;
  double start_;
  std::optional<double> last_lidar_;
  std::optional<double> last_odom_;
  std::optional<double> last_cmd_;
  std::optional<double> last_imu_;
  std::optional<double> last_wheels_;
  std::optional<double> last_mission_;
  bool mission_armed_ = false;
  bool driving_ = false;
  std::optional<double> last_cone_map_;
  std::optional<double> cone_map_stamp_;
  std::optional<double> forward_;
  std::optional<Pose> pose_;
  std::optional<Pose> origin_;
  // Odom arrives faster than check() runs, so a one-sample excursion is
  // remembered until the next check rather than overwritten by the sample
  // after it.
  bool diverged_ = false;
  bool diverged_seen_ = false;
  bool outside_ = false;
  bool outside_seen_ = false;
  bool cmd_invalid_ = false;
  bool cmd_invalid_seen_ = false;
  std::optional<double> steer_cmd_;
  std::optional<double> mismatch_since_;
  bool steer_fault_ = false;
  std::optional<double> last_steer_measured_;
  std::optional<double> steer_ref_;
  std::optional<double> angle_mismatch_since_;
  bool angle_fault_ = false;
};

}  // namespace lhr_safety
