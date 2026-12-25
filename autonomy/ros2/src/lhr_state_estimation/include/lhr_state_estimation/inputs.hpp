// What the EKF takes from a sensor message, without ROS. safety_node reads the
// same messages with the same functions, so a message that the EKF drops never
// counts as fresh there.
#pragma once

#include <array>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace lhr_state_estimation
{

// The forward acceleration (m/s^2) and the yaw rate (rad/s) in the car's axes.
struct ImuSample
{
  double accel_x;
  double yaw_rate;
};

// The sample of an IMU message. frame_id tells which axes the message has: the
// IMU inside the Mid-360 turns with the LiDAR's mount (roll, pitch and yaw in
// rad), and a simulated IMU has the car's axes already. Returns nothing for a
// frame that is not known, and for a result that is not finite.
std::optional<ImuSample> imu_sample(
  std::string_view frame_id, const std::array<double, 3> & acceleration,
  const std::array<double, 3> & angular_velocity, const std::array<double, 3> & lidar_rpy_rad);

// The rates (rad/s) of the first two names in rear_names. Returns nothing if
// the message lacks a configured name or its velocity, or if a rate is not
// finite.
std::optional<std::array<double, 2>> rear_wheel_rates(
  const std::vector<std::string> & names, const std::vector<double> & velocities,
  const std::vector<std::string> & rear_names);

}  // namespace lhr_state_estimation
