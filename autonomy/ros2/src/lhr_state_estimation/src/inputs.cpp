#include "lhr_state_estimation/inputs.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <iterator>

namespace lhr_state_estimation
{
namespace
{

// The Mid-360's driver gives its IMU the frame of the point cloud.
constexpr std::string_view kLidarFrame = "livox_frame";
// The simulators: inertial_sim, the FMU, and Gazebo's name for its own sensor.
constexpr std::array<std::string_view, 3> kCarFrames{
  "base_link", "imu", "fsae_vehicle/chassis/imu_sensor"};

}  // namespace

std::optional<ImuSample> imu_sample(
  std::string_view frame_id, const std::array<double, 3> & acceleration,
  const std::array<double, 3> & angular_velocity, const std::array<double, 3> & lidar_rpy_rad)
{
  ImuSample sample{.accel_x = acceleration[0], .yaw_rate = angular_velocity[2]};
  if (frame_id == kLidarFrame) {
    // Two rows of Rz(yaw) * Ry(pitch) * Rx(roll), which turns the sensor's axes
    // into the car's: the first for x and the last for z.
    const auto & [roll, pitch, yaw] = lidar_rpy_rad;
    const double sin_roll = std::sin(roll);
    const double cos_roll = std::cos(roll);
    const double sin_pitch = std::sin(pitch);
    const double cos_pitch = std::cos(pitch);
    const double sin_yaw = std::sin(yaw);
    const double cos_yaw = std::cos(yaw);
    sample.accel_x = cos_yaw * cos_pitch * acceleration[0] +
                     (cos_yaw * sin_pitch * sin_roll - sin_yaw * cos_roll) * acceleration[1] +
                     (cos_yaw * sin_pitch * cos_roll + sin_yaw * sin_roll) * acceleration[2];
    sample.yaw_rate = -sin_pitch * angular_velocity[0] +
                      cos_pitch * sin_roll * angular_velocity[1] +
                      cos_pitch * cos_roll * angular_velocity[2];
  } else if (std::ranges::find(kCarFrames, frame_id) == kCarFrames.end()) {
    return std::nullopt;
  }
  if (!std::isfinite(sample.accel_x) || !std::isfinite(sample.yaw_rate)) {
    return std::nullopt;
  }
  return sample;
}

std::optional<std::array<double, 2>> rear_wheel_rates(
  const std::vector<std::string> & names, const std::vector<double> & velocities,
  const std::vector<std::string> & rear_names)
{
  std::array<double, 2> rates{};
  if (rear_names.size() < rates.size()) {
    return std::nullopt;
  }
  for (std::size_t i = 0; i < rear_names.size(); ++i) {
    const auto joint = std::ranges::find(names, rear_names[i]);
    if (joint == names.end()) {
      return std::nullopt;
    }
    const auto index = static_cast<std::size_t>(std::distance(names.begin(), joint));
    if (index >= velocities.size()) {
      return std::nullopt;
    }
    // Check all configured names. Only the first two contribute to body speed.
    if (i < rates.size()) {
      if (!std::isfinite(velocities[index])) {
        return std::nullopt;
      }
      rates[i] = velocities[index];
    }
  }
  return rates;
}

}  // namespace lhr_state_estimation
