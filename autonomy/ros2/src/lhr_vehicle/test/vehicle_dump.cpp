// Prints what the C++ loader reads as JSON, for test_cross_language.py to
// compare with the Python loader. Not installed.
//
//   vehicle_dump                load_vehicle()
//   vehicle_dump <path>         load_vehicle(path)
//   vehicle_dump --config-path  config_path()
//
// A refusal prints {"error": {"type": ..., "message": ...}} and exits 1.
#include <array>
#include <charconv>
#include <cstddef>
#include <exception>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>

#include "lhr_vehicle/vehicle.hpp"

namespace
{

std::string json_string(std::string_view text)
{
  std::string out = "\"";
  for (const char c : text) {
    const auto byte = static_cast<unsigned char>(c);
    if (c == '"' || c == '\\') {
      out += '\\';
      out += c;
    } else if (byte < 0x20) {
      constexpr std::string_view kHex = "0123456789abcdef";
      out += "\\u00";
      out += kHex[static_cast<std::size_t>(byte / 16)];
      out += kHex[static_cast<std::size_t>(byte % 16)];
    } else {
      out += c;
    }
  }
  return out + "\"";
}

// Shortest digits that read back as the same double, as Python's json does.
std::string number(double value)
{
  std::array<char, 64> buffer{};
  const auto result = std::to_chars(buffer.data(), buffer.data() + buffer.size(), value);
  return {buffer.data(), result.ptr};
}

std::string vec3(const lhr_vehicle::Vec3 & v)
{
  return "[" + number(v[0]) + ", " + number(v[1]) + ", " + number(v[2]) + "]";
}

std::string field(std::string_view name, const std::string & value)
{
  return json_string(name) + ": " + value;
}

// The keys and nesting of dataclasses.asdict(), then the derived values.
std::string dump(const lhr_vehicle::Vehicle & v)
{
  const lhr_vehicle::StereoCamera & c = v.stereo_camera;
  const lhr_vehicle::Imu & i = v.imu;
  const lhr_vehicle::Brakes & b = v.brakes;
  const std::string camera = "{" + field("model", json_string(c.model)) + ", " +
                             field("lens_focal_length_mm", number(c.lens_focal_length_mm)) + ", " +
                             field("position_m", vec3(c.position_m)) + ", " +
                             field("rpy_rad", vec3(c.rpy_rad)) + ", " +
                             field("baseline_m", number(c.baseline_m)) + ", " +
                             field("image_width", std::to_string(c.image_width)) + ", " +
                             field("image_height", std::to_string(c.image_height)) + ", " +
                             field("update_rate_hz", number(c.update_rate_hz)) + ", " +
                             field("horizontal_fov_rad", number(c.horizontal_fov_rad)) + "}";
  const std::string imu =
    "{" + field("update_rate_hz", number(i.update_rate_hz)) + ", " +
    field("noise_bandwidth_hz", number(i.noise_bandwidth_hz)) + ", " +
    field("gyro_noise_density_rad_s_sqrt_hz", number(i.gyro_noise_density_rad_s_sqrt_hz)) + ", " +
    field("accel_noise_density_m_s2_sqrt_hz", number(i.accel_noise_density_m_s2_sqrt_hz)) + ", " +
    field("gyro_bias_stddev_rad_s", number(i.gyro_bias_stddev_rad_s)) + ", " +
    field("accel_bias_stddev_m_s2", number(i.accel_bias_stddev_m_s2)) + "}";
  const std::string brakes = "{" +
                             field("service_max_decel_mps2", number(b.service_max_decel_mps2)) +
                             ", " + field("ebs_decel_mps2", number(b.ebs_decel_mps2)) + ", " +
                             field("ebs_reaction_s", number(b.ebs_reaction_s)) + "}";
  const std::string vehicle = "{" + field("name", json_string(v.name)) + ", " +
                              field("wheelbase_m", number(v.wheelbase_m)) + ", " +
                              field("track_m", number(v.track_m)) + ", " +
                              field("wheel_radius_m", number(v.wheel_radius_m)) + ", " +
                              field("wheel_width_m", number(v.wheel_width_m)) + ", " +
                              field("body_length_m", number(v.body_length_m)) + ", " +
                              field("body_width_m", number(v.body_width_m)) + ", " +
                              field("body_height_m", number(v.body_height_m)) + ", " +
                              field("body_center_x_m", number(v.body_center_x_m)) + ", " +
                              field("body_center_z_m", number(v.body_center_z_m)) + ", " +
                              field("chassis_z_m", number(v.chassis_z_m)) + ", " +
                              field("chassis_mass_kg", number(v.chassis_mass_kg)) + ", " +
                              field("chassis_inertia_kg_m2", vec3(v.chassis_inertia_kg_m2)) + ", " +
                              field("chassis_cg_m", vec3(v.chassis_cg_m)) + ", " +
                              field("front_wheel_mass_kg", number(v.front_wheel_mass_kg)) + ", " +
                              field("rear_wheel_mass_kg", number(v.rear_wheel_mass_kg)) + ", " +
                              field("max_steer_rad", number(v.max_steer_rad)) + ", " +
                              field("max_steer_rate_rad_s", number(v.max_steer_rate_rad_s)) + ", " +
                              field("max_speed_mps", number(v.max_speed_mps)) + ", " +
                              field("lidar_position_m", vec3(v.lidar_position_m)) + ", " +
                              field("lidar_rpy_rad", vec3(v.lidar_rpy_rad)) + ", " +
                              field("lidar_range_noise_std_m", number(v.lidar_range_noise_std_m)) +
                              ", " + field("stereo_camera", camera) + ", " + field("imu", imu) +
                              ", " + field("brakes", brakes) + "}";
  const std::string derived =
    "{" + field("chassis_center_x_m", number(v.chassis_center_x_m())) + ", " +
    field("half_track_m", number(v.half_track_m())) + ", " +
    field("body_front_x_m", number(v.body_front_x_m())) + ", " +
    field("body_rear_x_m", number(v.body_rear_x_m())) + ", " +
    field(
      "stereo_camera",
      "{" + field("fx_px", number(c.fx_px())) + ", " + field("fy_px", number(c.fy_px())) + ", " +
        field("cx_px", number(c.cx_px())) + ", " + field("cy_px", number(c.cy_px())) + "}") +
    ", " +
    field(
      "imu", "{" + field("gyro_stddev_rad_s", number(i.gyro_stddev_rad_s())) + ", " +
               field("accel_stddev_m_s2", number(i.accel_stddev_m_s2())) + "}") +
    "}";
  return "{" + field("vehicle", vehicle) + ", " + field("derived", derived) + "}";
}

std::string error(std::string_view type, const std::exception & e)
{
  return "{" +
         field(
           "error", "{" + field("type", json_string(type)) + ", " +
                      field("message", json_string(e.what())) + "}") +
         "}";
}

}  // namespace

int main(int argc, char ** argv)
{
  const std::string arg = argc > 1 ? argv[1] : "";
  try {
    // Whole before printing, so a throw leaves nothing half written.
    std::string out;
    if (arg == "--config-path") {
      out = "{" + field("config_path", json_string(lhr_vehicle::config_path().string())) + "}";
    } else if (arg.empty()) {
      out = dump(lhr_vehicle::load_vehicle());
    } else {
      out = dump(lhr_vehicle::load_vehicle(arg));
    }
    std::cout << out << "\n";
  } catch (const std::invalid_argument & e) {
    std::cout << error("invalid_argument", e) << "\n";
    return 1;
  } catch (const std::runtime_error & e) {
    std::cout << error("runtime_error", e) << "\n";
    return 1;
  } catch (const std::exception & e) {
    std::cout << error("exception", e) << "\n";
    return 1;
  }
  return 0;
}
