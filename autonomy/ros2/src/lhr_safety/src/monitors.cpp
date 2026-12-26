#include "lhr_safety/monitors.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <string>
#include <utility>

namespace lhr_safety
{

namespace
{

// Every comparison with NaN is false, so a check with a limit of NaN never
// trips. Refuse such a limit, and one that makes no sense, before the car can
// arm.
SafetyConfig checked(const SafetyConfig & config)
{
  const auto require = [](std::string_view name, bool ok, std::string_view rule) {
    if (!ok) {
      throw std::invalid_argument(std::string(name) + " must be " + std::string(rule));
    }
  };
  const auto positive = [&require](std::string_view name, double value) {
    require(name, std::isfinite(value) && value > 0.0, "finite and more than 0");
  };
  const auto not_negative = [&require](std::string_view name, double value) {
    require(name, std::isfinite(value) && value >= 0.0, "finite and 0 or more");
  };
  positive("wheelbase_m", config.wheelbase_m);
  positive("max_speed_mps", config.max_speed_mps);
  positive("lidar_timeout_s", config.lidar_timeout_s);
  positive("perception_timeout_s", config.perception_timeout_s);
  positive("odom_timeout_s", config.odom_timeout_s);
  positive("imu_timeout_s", config.imu_timeout_s);
  positive("wheel_timeout_s", config.wheel_timeout_s);
  positive("mission_timeout_s", config.mission_timeout_s);
  positive("cmd_timeout_s", config.cmd_timeout_s);
  positive("path_timeout_s", config.path_timeout_s);
  not_negative("max_position_std_m", config.max_position_std_m);
  positive("max_speed_factor", config.max_speed_factor);
  positive("geofence_radius_m", config.geofence_radius_m);
  // Infinity is an actuator without a limit.
  require("max_steer_rate_rad_s", config.max_steer_rate_rad_s > 0.0, "more than 0");
  require("max_steer_rad", config.max_steer_rad > 0.0, "more than 0");
  not_negative("steer_lag_s", config.steer_lag_s);
  not_negative("steer_angle_tol_rad", config.steer_angle_tol_rad);
  not_negative("steer_angle_window_s", config.steer_angle_window_s);
  positive("steer_angle_timeout_s", config.steer_angle_timeout_s);
  not_negative("steer_min_speed_mps", config.steer_min_speed_mps);
  not_negative("steer_yaw_rate_tol", config.steer_yaw_rate_tol);
  not_negative("steer_rel_tol", config.steer_rel_tol);
  not_negative("steer_window_s", config.steer_window_s);
  positive("teleop_max_speed_mps", config.teleop_max_speed_mps);
  return config;
}

}  // namespace

SafetyMonitor::SafetyMonitor(const SafetyConfig & config, double now)
: config_(checked(config)), start_(now)
{
}

void SafetyMonitor::on_clock(double now, double stamp)
{
  const double offset = stamp - now;
  // Against the last check, not the first, so that a slow correction never
  // adds up to a step.
  if (clock_offset_ && std::abs(offset - *clock_offset_) > kClockStepS) {
    clock_step_at_ = now;
  }
  clock_offset_ = offset;
  // After a freeze, the messages that waited can run before this check. Then
  // every age is new again, and only the time between two checks shows it.
  late_ = last_check_ && age(last_check_, now) > config_.odom_timeout_s;
  last_check_ = now;
}

void SafetyMonitor::on_lidar(double now, double delay, bool sees)
{
  if (!(std::abs(delay) <= kMaxCloudDelayS)) {
    return;
  }
  last_lidar_ = now;
  if (sees) {
    last_seen_ = now;
  }
}

void SafetyMonitor::on_imu(double now, double yaw_rate)
{
  last_imu_ = now;
  if (!config_.monitor_imu || !forward_) {
    return;
  }
  if (std::isfinite(yaw_rate)) {
    check_steering(now, *forward_, yaw_rate);
  } else {
    // A gap in the gyro is not a mismatch that lasted through it.
    mismatch_since_.reset();
  }
}

void SafetyMonitor::on_wheels(double now) { last_wheels_ = now; }

void SafetyMonitor::on_mission(double now, bool armed, bool driving)
{
  last_mission_ = now;
  mission_armed_ = armed;
  driving_ = driving;
  if (!armed) {
    // The fence only exists while armed (#395). A car towed or pushed
    // away after an e-stop must be able to arm again where it stands, and
    // the next arming centres a new fence there before any check reads it.
    // A trip it caused stays latched.
    origin_.reset();
    outside_ = false;
    outside_seen_ = false;
  } else if (!origin_) {
    origin_ = pose_;
  }
}

void SafetyMonitor::on_cone_map(double now, std::optional<double> stamp)
{
  // !(stamp > 0) also refuses NaN.
  cone_map_seen_ = stamp && *stamp > 0.0;
  if (!cone_map_seen_ || stamp == cone_map_stamp_) {
    return;
  }
  cone_map_stamp_ = stamp;
  last_cone_map_ = now;
}

void SafetyMonitor::on_selected(std::string_view mission)
{
  if (mission_armed_) {
    return;
  }
  speed_cap_.reset();
  if (mission == "teleop") {
    speed_cap_ = config_.teleop_max_speed_mps;
  } else if (mission == "inspection") {
    speed_cap_ = kInspectionMaxSpeedMps;
  }
}

void SafetyMonitor::on_command(double now, double steering_angle, double speed)
{
  last_cmd_ = now;
  // The message has a 32-bit speed, and the nearest one to the cap can be above it.
  too_fast_seen_ =
    too_fast_seen_ || (speed_cap_ && speed > static_cast<double>(static_cast<float>(*speed_cap_)));
  // A NaN steering angle clamps to full lock in the actuator adapter. No limit
  // of a speed works on a NaN speed, because each comparison with it is false.
  cmd_invalid_ = !std::isfinite(steering_angle) || !std::isfinite(speed);
  cmd_invalid_seen_ = cmd_invalid_seen_ || cmd_invalid_;
  if (cmd_invalid_) {
    steer_cmd_.reset();
  } else {
    steer_cmd_ = steering_angle;
  }
}

void SafetyMonitor::on_path(double now) { last_path_ = now; }

void SafetyMonitor::on_odom(
  double now, double x, double y, double vx, double vy, double yaw_rate, double var_x, double var_y)
{
  last_odom_ = now;
  for (const double value : {x, y, vx, vy, yaw_rate, var_x, var_y}) {
    if (!std::isfinite(value)) {
      diverged_ = true;
      diverged_seen_ = true;
      return;
    }
  }
  const double speed = std::hypot(vx, vy);
  const double std_m = std::sqrt(std::max({var_x, var_y, 0.0}));
  const bool too_uncertain = 0.0 < config_.max_position_std_m && config_.max_position_std_m < std_m;
  diverged_ = too_uncertain || speed > config_.max_speed_factor * config_.max_speed_mps;
  diverged_seen_ = diverged_seen_ || diverged_;
  // A car that rolls downhill or does not follow its command.
  too_fast_seen_ = too_fast_seen_ || (speed_cap_ && speed > config_.max_speed_factor * *speed_cap_);

  // The fence is centred where the car arms, the way a surveyed fence is
  // anchored to the start box, not wherever the stack booted.
  pose_ = Pose{x, y};
  if (mission_armed_ && !origin_) {
    origin_ = pose_;  // armed before the first pose
  }
  if (origin_) {
    const double dist = std::hypot(x - origin_->x, y - origin_->y);
    outside_ = dist > config_.geofence_radius_m;
    outside_seen_ = outside_seen_ || outside_;
  }

  forward_ = vx;
  if (!config_.monitor_imu) {
    check_steering(now, vx, yaw_rate);
  }
}

void SafetyMonitor::on_steering(double now, double angle)
{
  const std::optional<double> previous = last_steer_measured_;
  last_steer_measured_ = now;
  bool ok = false;
  if (!std::isfinite(angle)) {
    ok = false;
  } else if (!steer_cmd_) {
    // Nothing to follow: the reference sits where the wheels are.
    steer_refs_.assign(1, {now, angle});
    ok = true;
  } else {
    if (steer_refs_.empty() || !previous || now < *previous) {
      steer_refs_.assign(1, {now, angle});
    } else {
      // No time passed, no movement, even at an unlimited rate.
      const double dt = now - *previous;
      const double step = dt > 0.0 ? config_.max_steer_rate_rad_s * dt : 0.0;
      const double target =
        std::max(-config_.max_steer_rad, std::min(config_.max_steer_rad, *steer_cmd_));
      const double last = steer_refs_.back().angle;
      steer_refs_.push_back({now, last + std::max(-step, std::min(step, target - last))});
      while (steer_refs_.size() > 1 && now - steer_refs_[1].time >= config_.steer_lag_s) {
        steer_refs_.pop_front();
      }
    }
    const auto [low, high] = std::minmax_element(
      steer_refs_.begin(), steer_refs_.end(),
      [](const SteerReference & a, const SteerReference & b) { return a.angle < b.angle; });
    ok = angle >= low->angle - config_.steer_angle_tol_rad &&
         angle <= high->angle + config_.steer_angle_tol_rad;
  }
  if (ok) {
    angle_mismatch_since_.reset();
    angle_fault_ = false;
    return;
  }
  if (!angle_mismatch_since_ || *angle_mismatch_since_ > now) {
    angle_mismatch_since_ = now;
  }
  angle_fault_ = now - *angle_mismatch_since_ >= config_.steer_angle_window_s;
}

void SafetyMonitor::check_steering(double now, double forward, double yaw_rate)
{
  if (config_.require_steer_measurement || last_steer_measured_) {
    return;  // the measured-angle rule owns STEER_TRACKING
  }
  // Signed forward speed: reversing flips the sign of the yaw rate a given
  // steering angle produces.
  if (!steer_cmd_ || std::abs(forward) < config_.steer_min_speed_mps) {
    mismatch_since_.reset();
    steer_fault_ = false;
    return;
  }
  const double expected = forward * std::tan(*steer_cmd_) / config_.wheelbase_m;
  const double tol =
    std::max(config_.steer_yaw_rate_tol, config_.steer_rel_tol * std::abs(expected));
  if (std::abs(yaw_rate - expected) <= tol) {
    mismatch_since_.reset();
    steer_fault_ = false;
    return;
  }
  if (!mismatch_since_ || *mismatch_since_ > now) {
    mismatch_since_ = now;
  }
  steer_fault_ = now - *mismatch_since_ >= config_.steer_window_s;
}

double SafetyMonitor::age(std::optional<double> last, double now) const
{
  // Never having heard a topic counts from startup, so a sensor that never
  // comes up is stale rather than silently ignored.
  const double age = now - last.value_or(start_);
  // A clock that jumped backwards (a sim reset) leaves every stored time in
  // the future. Treat that as stale, not as perfectly fresh.
  return age < 0 ? std::numeric_limits<double>::infinity() : age;
}

double SafetyMonitor::perception_lag(double now) const
{
  const double map_age = age(last_cone_map_, now);
  if (!config_.monitor_lidar || !last_lidar_) {
    return map_age;
  }
  // check() reports a stale LiDAR first, so the cloud's age is finite.
  return map_age - age(last_lidar_, now);
}

Fault SafetyMonitor::check(double now)
{
  const bool diverged = diverged_ || diverged_seen_;
  const bool outside = outside_ || outside_seen_;
  const bool cmd_invalid = cmd_invalid_ || cmd_invalid_seen_;
  diverged_seen_ = false;
  outside_seen_ = false;
  cmd_invalid_seen_ = false;
  const bool too_fast = std::exchange(too_fast_seen_, false);

  // No age here changes with the system clock. But a step separates the
  // stamps from before it and after it, and the computers on the car from each
  // other, so it can cause every fault below.
  if (clock_step_at_ && now - *clock_step_at_ < kClockStepHoldS) {
    return Fault::CLOCK_STEP;
  }
  if (late_ || age(last_odom_, now) > config_.odom_timeout_s) {
    return Fault::ODOM_STALE;
  }
  if (diverged) {
    return Fault::EKF_DIVERGED;
  }
  // A dead sensor explains the estimate drifting, so it ranks next.
  if (config_.monitor_imu && age(last_imu_, now) > config_.imu_timeout_s) {
    return Fault::IMU_STALE;
  }
  if (config_.monitor_wheels && age(last_wheels_, now) > config_.wheel_timeout_s) {
    return Fault::WHEEL_STALE;
  }
  // Only while armed: before the first status the manager is still starting,
  // and after FINISHED or EMERGENCY the car is already stopped.
  if (mission_armed_ && age(last_mission_, now) > config_.mission_timeout_s) {
    return Fault::MISSION_STALE;
  }
  if (age(last_cmd_, now) > config_.cmd_timeout_s) {
    return Fault::CMD_STALE;
  }
  if (cmd_invalid) {
    return Fault::CMD_INVALID;
  }
  if (too_fast) {
    return Fault::SPEED_CAP;
  }
  // The missions with a speed cap do not drive by the LiDAR.
  const bool drives_by_lidar = !speed_cap_;
  if (config_.monitor_lidar && drives_by_lidar && age(last_lidar_, now) > config_.lidar_timeout_s) {
    return Fault::LIDAR_STALE;
  }
  // The detector sends its old map again for a cloud without returns, so
  // PERCEPTION_STALE does not see this.
  if (config_.monitor_lidar && drives_by_lidar && age(last_seen_, now) > config_.lidar_timeout_s) {
    return Fault::LIDAR_BLIND;
  }
  // Before the map, because a dead planner sends no path and no stamp of its map.
  if (drives_by_lidar && age(last_path_, now) > config_.path_timeout_s) {
    return Fault::PATH_STALE;
  }
  // DRIVING always needs a map. Before it, a course with no cones in view is no
  // fault, and with no path the car does not get to READY. But a map that came and
  // then stopped is a fault in each state: the planner still sends its old path (#684).
  if (
    config_.monitor_perception && drives_by_lidar && (driving_ || cone_map_seen_) &&
    perception_lag(now) > config_.perception_timeout_s) {
    return Fault::PERCEPTION_STALE;
  }
  if (outside) {
    return Fault::GEOFENCE;
  }
  if (config_.require_steer_measurement || last_steer_measured_) {
    if (angle_fault_ || age(last_steer_measured_, now) > config_.steer_angle_timeout_s) {
      return Fault::STEER_TRACKING;
    }
  } else if (steer_fault_) {
    return Fault::STEER_TRACKING;
  }
  return Fault::NONE;
}

}  // namespace lhr_safety
