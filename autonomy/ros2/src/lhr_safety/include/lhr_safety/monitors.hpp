// The safety node's fault checks. No ROS, so every check is unit tested
// directly; the shell feeds times and message fields in and acts on the
// answer. Times are seconds on whatever clock the caller uses, as long as it
// is one clock.
#pragma once

#include <array>
#include <cstdint>
#include <deque>
#include <limits>
#include <optional>
#include <string_view>

namespace lhr_safety
{

// Why the stack is not safe to drive; NONE is healthy. The values are the
// status code the heartbeat will carry on CAN, so they are append-only:
// never renumber or reuse one.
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
  CLOCK_STEP = 12,
  PATH_STALE = 13,
  LIDAR_BLIND = 14,
  SPEED_CAP = 15,
};

// Every fault's name, indexed by its code.
inline constexpr std::array<std::string_view, 16> kFaultNames = {
  "NONE",       "ODOM_STALE",  "EKF_DIVERGED", "LIDAR_STALE", "GEOFENCE",      "STEER_TRACKING",
  "CMD_STALE",  "CMD_INVALID", "IMU_STALE",    "WHEEL_STALE", "MISSION_STALE", "PERCEPTION_STALE",
  "CLOCK_STEP", "PATH_STALE",  "LIDAR_BLIND",  "SPEED_CAP"};

// The fault's name as the status message gives it, such as "ODOM_STALE".
constexpr std::string_view fault_name(Fault fault)
{
  return kFaultNames.at(static_cast<std::size_t>(fault));
}

// The speed cap in inspection, where pure_pursuit turns the wheels of a car on
// supports. The same trip as in teleop, for a car that a person starts on the ground.
inline constexpr double kInspectionMaxSpeedMps = 1.0;

// The system clock may move this much (s) against the steady clock between two
// checks. A correction that slews moves it far less: 4 ms at chrony's fastest
// rate and the default 20 Hz. The car drives 0.25 m in this time at 5 m/s, so a
// smaller step moves nothing that the stack places by its stamp any farther.
inline constexpr double kClockStepS = 0.05;
// CLOCK_STEP stays up this long after the step. That is longer than the
// 0.25 s gap that mission_manager accepts in the heartbeat, so a step in OFF
// also starts the settle time before READY again.
inline constexpr double kClockStepHoldS = 1.0;

// A cloud shows the course only with this many returns from kLidarNearM to
// kLidarFarM (m), the range that the detector uses. A covered window gives no
// return there, and a cloud of one packet has at most 96. The Mid-360 frame
// with the fewest had 5868 (README, "A LiDAR that sees nothing").
inline constexpr int kMinLidarReturns = 1000;
inline constexpr double kLidarNearM = 0.8;
inline constexpr double kLidarFarM = 20.0;
// A cloud whose stamp is this far (s) from the clock is not fresh, in either
// direction. That is how long the detector waits for the pose of a cloud.
inline constexpr double kMaxCloudDelayS = 0.5;

// Thresholds. The defaults are starting points for #117 to tune. wheelbase_m
// (vehicle.yml) and max_speed_mps (autonomy.yml) come from lhr_vehicle.
struct SafetyConfig
{
  double wheelbase_m = std::numeric_limits<double>::quiet_NaN();
  double max_speed_mps = std::numeric_limits<double>::quiet_NaN();
  bool monitor_lidar = true;
  // The EKF predicts on its own timer, so its odometry stays fresh and finite
  // after the IMU or the wheel speeds die, and only these see it (#126). Off
  // for a stack that does not read them.
  bool monitor_imu = true;
  bool monitor_wheels = true;
  // Three missed frames at 10 Hz. One late frame is normal jitter.
  double lidar_timeout_s = 0.3;
  // The cone map that the planner has must keep advancing while the LiDAR feeds
  // the detector. Sim v2's odom_nan_v8_r2 drove
  // 5 s on a frozen map, then stopped where its stale path ended. Off for a
  // stack whose planner does not read the LiDAR map.
  bool monitor_perception = true;
  // How long clouds may keep arriving while the cone map stands still.
  // Counted against the newest cloud, so a LiDAR gap, LIDAR_STALE's to judge,
  // never adds to it. Healthy Sim v2 runs lag at most 0.2 s.
  double perception_timeout_s = 1.0;
  // The EKF and the Gazebo bridge both publish odom at 50 Hz or more.
  double odom_timeout_s = 0.25;
  // The IMU runs at 100 Hz and the wheel speeds at 50 Hz in Gazebo.
  double imu_timeout_s = 0.25;
  double wheel_timeout_s = 0.25;
  // mission_manager publishes its state at 10 Hz. Silence while the last
  // state was armed means the supervisor died with the car moving (#127).
  double mission_timeout_s = 0.5;
  // pure_pursuit publishes at 20 Hz once it has a mission status, so silence
  // means the controller died; the actuators would hold the last command.
  double cmd_timeout_s = 0.25;
  // track_builder publishes its path at 5 Hz and skidpad_planner at 20 Hz,
  // also an empty one, so silence means the planner died. Two missed paths at
  // 5 Hz are 0.6 s. pure_pursuit stops for a path that is 1.0 s old.
  double path_timeout_s = 0.6;
  // A divergence bound, not an accuracy bound: the MVP's 0.5 m accuracy check
  // is scored against truth, which this node never reads. 0 turns it off, the
  // default: without GNSS the EKF's position variance starts at 1 m^2 and only
  // grows, so any bound trips at startup. Set it once GNSS keeps the
  // covariance bounded.
  double max_position_std_m = 0.0;
  // Speed above this multiple of the car's top speed is a broken estimate.
  double max_speed_factor = 1.5;
  // Holds any course the rules checker accepts: no point on a closed loop is
  // farther from another than half the lap, and laps are at most 500 m.
  // Acceleration reaches 152 m with its braking zone. Sim gate runs then share
  // one fence; the car gets the surveyed venue boundary (#229).
  double geofence_radius_m = 300.0;
  // STEER_TRACKING compares the measured steering angle (the steering encoder;
  // Gazebo's steering joints in sim) with the command, once the actuator has
  // had time to get there at max_steer_rate_rad_s (#208). The shell fills the
  // rate and the lock in from autonomy.yml. The actuator clamps a command past
  // the lock, so the reference does too: a saturated actuator is not a stuck
  // one.
  double max_steer_rate_rad_s = std::numeric_limits<double>::infinity();
  double max_steer_rad = std::numeric_limits<double>::infinity();
  // How late the steering motor may follow the command. Its delay on the car is
  // not known, so each angle that the reference had in this time is right. A
  // stuck actuator trips this much later. 0 allows no delay.
  double steer_lag_s = 0.1;
  // About 2 degrees, held for ten 50 Hz samples: a stuck actuator.
  double steer_angle_tol_rad = 0.035;
  double steer_angle_window_s = 0.2;
  // A measured angle that stops arriving, or never arrives, means the steering
  // can no longer be checked, so it trips too.
  double steer_angle_timeout_s = 0.25;
  // The car and Gazebo always publish the measured angle, so a missing one is
  // a fault from startup like any other stale stream; a wrong topic or a dead
  // encoder must not quietly hand the check to the weaker yaw-rate rule. Only
  // a plant with no steering measurement turns this off.
  bool require_steer_measurement = true;
  // The fallback when require_steer_measurement is off and no measured angle
  // has arrived: compare the yaw rate with what the command should produce. It
  // reads the gyro itself when monitor_imu is on, since the EKF's yaw rate
  // freezes at the last gyro value and a frozen estimate could hide a stuck
  // actuator (#126); without an IMU, the odometry's. Yaw rate is
  // noise-dominated near standstill, so this only runs above
  // steer_min_speed_mps.
  double steer_min_speed_mps = 2.0;
  double steer_yaw_rate_tol = 0.15;
  double steer_rel_tol = 0.5;
  // Long enough to ride through the steering actuator's rate limit.
  double steer_window_s = 1.0;
  // The speed cap in teleop: 5 km/h, as in teleop_bridge. A command above it
  // trips, and so does a car above max_speed_factor times it (#439).
  double teleop_max_speed_mps = 1.4;
};

// Tracks the latest inputs and reports the highest-priority fault.
class SafetyMonitor
{
public:
  // Throws std::invalid_argument for a limit that would turn its check off,
  // such as NaN.
  SafetyMonitor(const SafetyConfig & config, double now);

  // One read of two clocks, before each check. stamp is on the clock that
  // stamps the messages, which can step on the car. now is on the caller's.
  void on_clock(double now, double stamp);
  // One cloud. delay is its age by its stamp (s). sees means at least
  // kMinLidarReturns returns in range.
  void on_lidar(double now, double delay = 0.0, bool sees = true);
  // One IMU sample: the yaw rate (rad/s) in the car's axes.
  void on_imu(double now, double yaw_rate);
  void on_wheels(double now);
  // One mission status; armed means READY or DRIVING. The first one that is
  // armed centres the geofence on the latest pose, or on the next pose if there
  // is none. One that is not armed drops the fence.
  void on_mission(double now, bool armed, bool driving = false);
  // The stamp of the newest cone map that the planner has, nullopt or 0 for a
  // map without cones, as the detector sends after a reset. The stamp is when
  // the detector built the map, which fusion keeps when it relays it, so only a
  // new map advances it: fusion's timer republishing the same map does not.
  void on_cone_map(double now, std::optional<double> stamp);
  // speed counts only in a mission with a speed cap. There, one that is not finite
  // is too fast.
  void on_command(double now, double steering_angle, double speed = 0.0);
  // The selected mission. It counts only while the car is not armed, so a message in
  // a run cannot switch checks off. In "teleop" a person drives, and in "inspection"
  // the car stands on supports. Nothing reads the LiDAR, the cone map or the path
  // then, and the car has a speed cap.
  void on_selected(std::string_view mission);
  // One path of the planner, also an empty one.
  void on_path(double now);
  // One odometry sample, twist in the body frame (REP-105).
  void on_odom(
    double now, double x, double y, double vx, double vy, double yaw_rate, double var_x,
    double var_y);
  // One measured steering angle (rad, bicycle-equivalent).
  void on_steering(double now, double angle);

  // The highest-priority fault right now, or NONE. Clears the one-sample
  // excursions it reports.
  Fault check(double now);

  const SafetyConfig & config() const { return config_; }
  // When the cone map last advanced, for the tests.
  std::optional<double> last_cone_map() const { return last_cone_map_; }

private:
  struct Pose
  {
    double x;
    double y;
  };

  // Compare the measured yaw rate with what the command should produce.
  void check_steering(double now, double forward, double yaw_rate);
  double age(std::optional<double> last, double now) const;
  // How long the cone map has stood still while the LiDAR kept arriving.
  double perception_lag(double now) const;

  SafetyConfig config_;
  double start_;
  // stamp - now at the last check, and when it last changed too much.
  std::optional<double> clock_offset_;
  std::optional<double> clock_step_at_;
  // The last check, and whether the one before it was older than odom_timeout_s.
  std::optional<double> last_check_;
  bool late_ = false;
  // The last fresh cloud, and the last one that also shows the course.
  std::optional<double> last_lidar_;
  std::optional<double> last_seen_;
  std::optional<double> last_odom_;
  std::optional<double> last_cmd_;
  std::optional<double> last_path_;
  std::optional<double> last_imu_;
  std::optional<double> last_wheels_;
  std::optional<double> last_mission_;
  bool mission_armed_ = false;
  bool driving_ = false;
  // Whether the planner's last cone map had cones, when a map last advanced, and
  // its newest stamp.
  bool cone_map_seen_ = false;
  std::optional<double> last_cone_map_;
  std::optional<double> cone_map_stamp_;
  // Forward speed from the odometry, for the yaw-rate rule on the gyro.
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
  std::optional<double> speed_cap_;  // only in the missions that do not use the LiDAR
  bool too_fast_seen_ = false;
  std::optional<double> steer_cmd_;
  std::optional<double> mismatch_since_;
  bool steer_fault_ = false;
  // Measured-angle rule: when the measurement last arrived, and the angles
  // that an actuator with no delay had. The last one is for now, and the first
  // one is the newest that is steer_lag_s old or older.
  struct SteerReference
  {
    double time;
    double angle;
  };
  std::optional<double> last_steer_measured_;
  std::deque<SteerReference> steer_refs_;
  std::optional<double> angle_mismatch_since_;
  bool angle_fault_ = false;
};

}  // namespace lhr_safety
