// Pure pursuit steering and curvature-based speed planning, with no ROS
// (ADR-020). SI units: metres, radians, seconds and m/s. Yaw, steering and
// curvature are positive counterclockwise (REP-103), so a positive value
// turns left.
#pragma once

#include <cstddef>
#include <cstdint>
#include <limits>
#include <optional>
#include <span>
#include <string_view>
#include <vector>

namespace lhr_control
{

struct Point
{
  double x;
  double y;
};

// The motion of the inspection mission (DO.1.3): a slow sine wave of the steering
// (amplitude and period), with the wheels at a slow constant speed. A person can start
// it by mistake with the car on the ground, so both are small. safety_node trips
// above the same speed.
inline constexpr double kInspectionMps = 1.0;
inline constexpr double kInspectionSteerRad = 0.2;
// Two waves in the 21.5 s that mission_manager gives, so the wheels end straight.
inline constexpr double kInspectionPeriodS = 10.75;

// The node's parameters, with its defaults.
struct PursuitConfig
{
  double lookahead_dist = 4.0;
  double lookahead_min = 2.0;
  double lookahead_curvature_gain = 9.0;
  // The shell fills these two from lhr_vehicle::load_vehicle().
  double max_steer = std::numeric_limits<double>::quiet_NaN();
  double wheelbase = std::numeric_limits<double>::quiet_NaN();
  double control_hz = 20.0;
  bool closed_path = true;
  double path_timeout_sec = 1.0;
  // Set when a mission manager runs, so the car waits for DRIVING.
  bool wait_for_mission = false;
  double a_lat_max = 6.0;
  double v_min = 2.0;
  double v_max = 12.0;
  double kappa_eps = 1e-3;
  std::int64_t curvature_window = 5;
  double max_accel = 2.0;
  double max_decel = 3.0;
};

struct Lookahead
{
  std::size_t index;
  double x;
  double y;
};

// The goal point and the path curvature there, for the debug topics.
struct PursuitTarget
{
  double x;
  double y;
  double curvature;
};

// One drive command. A stop has no target and holds the last steering angle.
struct PursuitCommand
{
  double speed = 0.0;
  double steering_angle = 0.0;
  std::optional<PursuitTarget> target;
};

[[nodiscard]] double yaw_from_quaternion(double x, double y, double z, double w) noexcept;

// math.hypot of CPython 3.12, which rounds differently from std::hypot in the
// last bit. The port (#377) used it to match the Python node to the bit.
[[nodiscard]] double python_hypot(double x, double y) noexcept;

// The index of the point closest to (x, y), or 0 for no path.
[[nodiscard]] std::size_t closest_index(std::span<const Point> path, double x, double y) noexcept;

// The signed circumcircle curvature through the points window apart around
// path[index]. An open path clamps them at its ends. Throws std::out_of_range
// for an index past the end of a closed path of 3 or more points.
[[nodiscard]] double estimate_curvature(
  std::span<const Point> path, std::size_t index, std::int64_t window, bool closed);

// The first place on the path after the closest point that is lookahead away.
// It can be between two path points, and index is then the second one. If the
// closest point is already farther away, that point. A closed path wraps. An
// open path skips places not ahead of the car and ends at its last forward
// point.
[[nodiscard]] std::optional<Lookahead> find_lookahead(
  std::span<const Point> path, double x, double y, double yaw, double lookahead, bool closed);

// The distance along an open path from the car at (x, y) to its end, never
// negative. closest is the index from closest_index(). The distance starts at
// the place on the path nearest to the car, on the step to that point or on
// the step from it. So a point behind the car makes the distance shorter, and
// a car beside the path does not change it. The first and the last step
// continue in a straight line past the ends of the path. Throws
// std::out_of_range for an index past the end of the path.
[[nodiscard]] double remaining_distance(
  std::span<const Point> path, std::size_t closest, double x, double y);

class PursuitCore
{
public:
  // Throws std::invalid_argument, with the parameter's name, for a NaN or an
  // infinity in any parameter. wheelbase, max_steer, control_hz, a_lat_max,
  // kappa_eps, max_accel and max_decel must be positive. The speeds must obey
  // 0 <= v_min <= v_max.
  explicit PursuitCore(const PursuitConfig & config);

  // stamp_ns is when the path arrived. An open path expires from then.
  void centerline(std::span<const Point> points, std::int64_t stamp_ns);
  // Swaps buffers, so the caller gets the old path's to reuse.
  void swap_centerline(std::vector<Point> & points, std::int64_t stamp_ns) noexcept;
  // speed is the measured forward speed. Without it, the command does not
  // depend on how the car follows it.
  void odom(
    double x, double y, double qx, double qy, double qz, double qw,
    std::optional<double> speed = std::nullopt) noexcept;
  // The mission manager's state name. The car then moves only on "DRIVING",
  // after a hold of 3 s. An empty name means that there is no manager, and then
  // there is no hold. stamp_ns is when the name arrived. The car stops when it is
  // older than 0.6 s, and for 0.3 s after more than 0.6 s with no tick. Without
  // stamp_ns, the name does not expire.
  void mission_status(
    std::string_view status, std::optional<std::int64_t> stamp_ns = std::nullopt) noexcept;
  // The selected mission. In "teleop" a person drives, and tick() gives no
  // command. In "inspection" the car stands on supports, and tick() gives a slow
  // fixed motion that reads no path and no pose.
  void mission_selected(std::string_view mission) noexcept;
  // True once the mission is past its finish.
  void mission_complete(bool complete) noexcept;
  // The command for one control period, or nullopt to publish nothing. A
  // NaN or an infinity in the pose, the measured speed, the path or
  // previous_speed gives nullopt (#554), except for the stops that do not read
  // them.
  [[nodiscard]] std::optional<PursuitCommand> tick(std::int64_t stamp_ns);

  [[nodiscard]] const PursuitConfig & config() const noexcept { return config_; }
  // The adaptive lookahead distance of the last tick, in metres.
  [[nodiscard]] double lookahead() const noexcept { return lookahead_; }
  // The last commanded speed, which the rate limits start from.
  [[nodiscard]] double previous_speed() const noexcept { return previous_speed_; }
  void set_previous_speed(double speed) noexcept { previous_speed_ = speed; }
  // The input that stopped the last tick, "odom", "centerline" or
  // "previous_speed", or empty if there was none.
  [[nodiscard]] std::string_view non_finite_input() const noexcept { return non_finite_input_; }

private:
  PursuitCommand stop() noexcept;
  // A stop because there is no path or no mission state now. It keeps resume_speed_.
  PursuitCommand stop_in_gap() noexcept;
  // The motion of the inspection mission.
  PursuitCommand inspect(std::int64_t driving_ns) noexcept;
  // True in DRIVING until the car has stood still for the first 3 s.
  bool start_hold(std::int64_t stamp_ns) noexcept;
  // The adaptive lookahead distance with the car near path_[closest].
  [[nodiscard]] double lookahead_at(std::size_t closest) const;
  // The steering angle for an arc of this curvature, inside max_steer.
  [[nodiscard]] double steering_angle(double curvature) const noexcept;
  // Two speed limits for the place where the car is now. plan is for the
  // command, so it brakes early for a car that follows its command late. car is
  // for the car: above this speed, max_decel is not enough.
  struct SpeedLimit
  {
    double plan;
    double car;
  };
  // The highest speed at which the car can drive on with no more than
  // a_lat_max. This function drives a kinematic car from the pose of the real
  // one along the path, with the steering of tick(). At each step, the car
  // must be able to brake from now with max_decel to sqrt(a_lat_max /
  // |curvature|). The first step is the steering command of this tick, so the
  // car does not accelerate before it steers out of a corner.
  [[nodiscard]] SpeedLimit corner_speed(std::size_t closest) const;
  // The highest speed from which the car can stop at the end of an open path.
  [[nodiscard]] SpeedLimit end_speed(std::size_t closest) const;
  // The speed command of this tick, from the limits, the measured speed and the
  // last command.
  [[nodiscard]] double next_speed(std::size_t closest) const;
  void set_command(double speed) noexcept;
  // The steering angle, made smaller if the lateral acceleration would be far
  // above a_lat_max. A very short path can ask for full lock at speed.
  [[nodiscard]] double lateral_limit(double steer) const noexcept;
  [[nodiscard]] std::string_view first_non_finite_input() const noexcept;

  PursuitConfig config_;
  double dt_;
  std::vector<Point> path_;
  bool path_finite_ = true;
  std::int64_t path_stamp_ns_ = 0;
  double x_ = 0.0;
  double y_ = 0.0;
  double yaw_ = 0.0;
  std::optional<double> speed_;
  bool pose_finite_ = true;
  bool have_odom_ = false;
  double lookahead_;
  double previous_speed_ = 0.0;
  // The speed that the car can still have from the commands so far, if it slows
  // with max_decel. After a stop the command is 0, but the car still rolls.
  double rolling_speed_ = 0.0;
  // In a gap in the path or in the mission states, this is the last command before
  // the gap, less what max_decel takes away in the gap. If there is no gap, or if
  // the mission stops the car, it is 0.
  double resume_speed_ = 0.0;
  double last_steering_ = 0.0;
  // No status at all means no mission manager: run freely.
  bool have_status_ = false;
  bool driving_ = false;
  bool off_ = false;
  // When the last state arrived. Empty if it does not expire.
  std::optional<std::int64_t> status_stamp_ns_;
  std::optional<std::int64_t> last_tick_ns_;
  // The first tick after a pause of the process, until the stop after it is over.
  std::optional<std::int64_t> resumed_ns_;
  // The first tick in DRIVING. The hold counts from it.
  std::optional<std::int64_t> driving_since_ns_;
  bool hold_over_ = false;
  bool complete_ = false;
  bool teleop_ = false;
  bool inspection_ = false;
  std::string_view non_finite_input_;
};

}  // namespace lhr_control
