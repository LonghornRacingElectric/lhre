#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <span>
#include <string>

// Fits the ground plane in one scan, so heights follow body roll and pitch.
//
// The detector cuts heights in base_link. It moves each scan there through the fixed
// sensor mount, so the scan rolls and pitches with the body, but TF is planar: base_link
// does not roll or pitch over the ground. When the body tilts, the ground on one side
// rises into a fixed height band and clusters into false cones. At 1 degree of roll,
// ground beyond about 8.6 m to the side passes a 0.15 m cut. A plane fitted to each scan
// follows body roll and pitch, a road grade and a small mount error (#463).
//
// Distances are in metres in base_link, whose origin is at nominal ground level.
namespace lhr_lidar_cone_detector
{
struct GroundFitConfig
{
  // Take every k-th point, so that at most this many remain. This bounds the cost.
  std::int64_t max_points = 5000;
  // Candidates are this far from the sensor horizontally, and at most window from z = 0.
  double min_range = 1.0;
  double max_range = 15.0;
  double window = 0.3;
  // Keep the candidates this close to the plane and fit again, trim_passes times. The
  // trims remove cone and clutter returns that the window let in.
  double inlier_threshold = 0.08;
  std::int64_t trim_passes = 2;
  // Fewer inliers or less spread than this, or more tilt or offset, rejects the fit.
  std::int64_t min_inliers = 200;
  double min_spread = 1.0;
  double max_tilt_deg = 5.0;
  double max_offset = 0.15;

  // Throws std::invalid_argument if a value is not possible.
  void validate() const;
};

// Why a fit was used or rejected. With any reason but ok, the relief starts from base_link z = 0.
// degenerate: the inliers lie on a line, or spread less than min_spread across it, and
// cannot fix the tilt.
enum class GroundFitReason : std::uint8_t
{
  ok,
  too_few_points,
  too_few_inliers,
  degenerate,
  tilt,
  offset
};

// The names in the log and in the published record.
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

// Fits z = slope_x * x + slope_y * y + height by least squares, with the steps and limits
// of config. The candidate ring is about the sensor. The fit uses no random sampling, so
// the same scan always gives the same plane.
GroundPlane fit_ground_plane(
  std::span<const std::array<double, 3>> points, double sensor_x, double sensor_y,
  const GroundFitConfig & config, const CarBox & car_box);

// Where one scan's ground is farthest from its plane, and its height above the plane there.
struct ReliefPeak
{
  double height;
  double x;
  double y;
  bool operator==(const ReliefPeak &) const = default;
};

// The JSON record the node publishes for each fitted scan, with null for a
// value that is not finite or not known.
std::string ground_record_json(
  const GroundPlane & plane, const std::optional<ReliefPeak> & relief, std::int64_t stamp_ns,
  std::int64_t frames, std::int64_t fallbacks);
}  // namespace lhr_lidar_cone_detector
