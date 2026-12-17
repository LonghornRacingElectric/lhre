// Orion's physical parameters for C++ nodes, from the same autonomy.yml and
// vehicle.yml that the Python lhr_vehicle.load_vehicle() reads. Names and
// units match the Python dataclasses field for field;
// test/test_cross_language.py holds the two loaders to the same values and
// the same refusals.
#pragma once

#include <array>
#include <filesystem>
#include <string>

namespace lhr_vehicle
{

using Vec3 = std::array<double, 3>;

// Independent per-axis native Gazebo errors; SI units, one-sided densities.
struct Imu
{
  double update_rate_hz = 0.0;
  double noise_bandwidth_hz = 0.0;
  double gyro_noise_density_rad_s_sqrt_hz = 0.0;
  double accel_noise_density_m_s2_sqrt_hz = 0.0;
  double gyro_bias_stddev_rad_s = 0.0;
  double accel_bias_stddev_m_s2 = 0.0;

  double gyro_stddev_rad_s() const;
  double accel_stddev_m_s2() const;
};

// Regen service-brake cap and spring-brake EBS; decelerations in m/s^2.
struct Brakes
{
  double service_max_decel_mps2 = 0.0;
  double ebs_decel_mps2 = 0.0;
  double ebs_reaction_s = 0.0;
};

// One ideal rectified ZED 2i rig; mount pose is in base_link.
struct StereoCamera
{
  std::string model;
  double lens_focal_length_mm = 0.0;
  Vec3 position_m{};
  Vec3 rpy_rad{};
  double baseline_m = 0.0;
  int image_width = 0;
  int image_height = 0;
  double update_rate_hz = 0.0;
  // The file gives horizontal_fov_deg.
  double horizontal_fov_rad = 0.0;

  // Pixel focal length used by both rendering and calibration.
  double fx_px() const;
  // The same focal length, for the ideal square pixels.
  double fy_px() const;
  // Principal point at the image center.
  double cx_px() const;
  double cy_px() const;
};

// Vehicle parameters. Lengths in m, masses in kg, angles in rad.
struct Vehicle
{
  std::string name;
  double wheelbase_m = 0.0;
  double track_m = 0.0;
  double wheel_radius_m = 0.0;
  double wheel_width_m = 0.0;
  double body_length_m = 0.0;
  double body_width_m = 0.0;
  double body_height_m = 0.0;
  double body_center_x_m = 0.0;
  double body_center_z_m = 0.0;
  double chassis_z_m = 0.0;
  double chassis_mass_kg = 0.0;
  Vec3 chassis_inertia_kg_m2{};
  // Each wheel's unsprung parts from vehicle.yml, summed per axle.
  double front_wheel_mass_kg = 0.0;
  double rear_wheel_mass_kg = 0.0;
  double max_steer_rad = 0.0;
  double max_steer_rate_rad_s = 0.0;
  double max_speed_mps = 0.0;
  Vec3 lidar_position_m{};
  Vec3 lidar_rpy_rad{};
  double lidar_range_noise_std_m = 0.0;
  StereoCamera stereo_camera;
  Imu imu;
  Brakes brakes;

  // Chassis link origin, halfway along the wheelbase.
  double chassis_center_x_m() const;
  double half_track_m() const;
  // Foremost and rearmost points of the body box, in base_link x.
  double body_front_x_m() const;
  double body_rear_x_m() const;
};

// The installed autonomy.yml, found through the ament index. vehicle.yml is
// installed beside it. Throws std::runtime_error naming where it looked if
// there is none. Unlike the Python config_path() there is no source-tree
// fallback: a C++ node only runs from an install.
std::filesystem::path config_path();

// Parses config_path(), or path, and the vehicle.yml in the same folder. A
// malformed file throws std::invalid_argument with the Python loader's
// ValueError message; a file that can't be read throws std::runtime_error.
Vehicle load_vehicle();
Vehicle load_vehicle(const std::filesystem::path & path);

}  // namespace lhr_vehicle
