#pragma once

#include <array>
#include <cstdint>
#include <span>
#include <string>

// The per-scan ground fit of lhr_perception's ground_plane.py, step for step.
// Distances are in metres in base_link, whose origin is at nominal ground level.
namespace lhr_lidar_cone_detector
{
struct GroundFitConfig
{
  std::int64_t max_points = 5000;
  double min_range = 1.0;
  double max_range = 15.0;
  double window = 0.3;
  double inlier_threshold = 0.08;
  std::int64_t trim_passes = 2;
  std::int64_t min_inliers = 200;
  double min_spread = 1.0;
  double max_tilt_deg = 5.0;
  double max_offset = 0.15;

  // Throws std::invalid_argument with the Python node's messages.
  void validate() const;
};

enum class GroundFitReason : std::uint8_t
{
  ok,
  too_few_points,
  too_few_inliers,
  degenerate,
  tilt,
  offset
};

// The names that the Python node logs and publishes.
const char * reason_name(GroundFitReason reason);

// The car's own footprint in base_link, whose returns are never candidates.
struct CarBox
{
  double x_min;
  double x_max;
  double half_width;
};

// One scan's ground: z = slope_x * x + slope_y * y + height. A rejected plane keeps
// its coefficients for the log, except after too_few_points, where they are NaN.
struct GroundPlane
{
  double slope_x;
  double slope_y;
  double height;
  std::int64_t candidates;
  std::int64_t inliers;
  GroundFitReason reason;

  bool valid() const { return reason == GroundFitReason::ok; }
  // Positive roll lifts the left side. Positive pitch puts the nose down.
  double roll() const;
  double pitch() const;
  double tilt() const;
  // The signed distance from the base_link origin up to the plane.
  double offset() const;
  // 1 / |normal|, which turns a vertical distance to the plane into a normal one.
  double scale() const;
  double height_above(const std::array<double, 3> & point) const;
  // With scale() computed once, for a caller that measures many points.
  double height_above(const std::array<double, 3> & point, double scale) const;
  bool operator==(const GroundPlane &) const = default;
};

GroundPlane fit_ground_plane(
  std::span<const std::array<double, 3>> points, double sensor_x, double sensor_y,
  const GroundFitConfig & config, const CarBox & car_box);

// The JSON record the node publishes for each fitted scan, with null for a
// value that is not finite, in the Python node's key order.
std::string ground_record_json(
  const GroundPlane & plane, std::int64_t stamp_ns, std::int64_t frames, std::int64_t fallbacks);
}  // namespace lhr_lidar_cone_detector
