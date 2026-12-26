#include "lhr_lidar_cone_detector/ground_plane.hpp"

#include <algorithm>
#include <charconv>
#include <cmath>
#include <limits>
#include <numbers>
#include <stdexcept>
#include <vector>

namespace lhr_lidar_cone_detector
{
namespace
{
constexpr double kNan = std::numeric_limits<double>::quiet_NaN();

struct Fit
{
  double a;
  double b;
  double c;
  double spread;
};

// Fit z = a x + b y + c over the kept points. The sums are about the means,
// which keeps them well conditioned. spread is the standard deviation along
// the narrowest horizontal direction: near zero, the points lie on a line and
// cannot fix the tilt across it.
Fit least_squares(
  const std::vector<double> & x, const std::vector<double> & y, const std::vector<double> & z,
  const std::vector<char> & keep, std::int64_t count)
{
  const auto n = static_cast<double>(count);
  double mean_x = 0.0;
  double mean_y = 0.0;
  double mean_z = 0.0;
  for (std::size_t i = 0; i < z.size(); ++i) {
    if (keep[i] != 0) {
      mean_x += x[i];
      mean_y += y[i];
      mean_z += z[i];
    }
  }
  mean_x /= n;
  mean_y /= n;
  mean_z /= n;
  double sxx = 0.0;
  double sxy = 0.0;
  double syy = 0.0;
  double sxz = 0.0;
  double syz = 0.0;
  for (std::size_t i = 0; i < z.size(); ++i) {
    if (keep[i] == 0) {
      continue;
    }
    const double dx = x[i] - mean_x;
    const double dy = y[i] - mean_y;
    const double dz = z[i] - mean_z;
    sxx += dx * dx;
    sxy += dx * dy;
    syy += dy * dy;
    sxz += dx * dz;
    syz += dy * dz;
  }
  const double half_gap = std::hypot(0.5 * (sxx - syy), sxy);
  const double spread = std::sqrt(std::max(0.5 * (sxx + syy) - half_gap, 0.0) / n);
  const double det = sxx * syy - sxy * sxy;
  if (!(det > 0.0)) {
    return {kNan, kNan, kNan, 0.0};
  }
  const double a = (syy * sxz - sxy * syz) / det;
  const double b = (sxx * syz - sxy * sxz) / det;
  return {a, b, mean_z - a * mean_x - b * mean_y, spread};
}

std::int64_t count_kept(const std::vector<char> & keep)
{
  return static_cast<std::int64_t>(std::count(keep.begin(), keep.end(), 1));
}

// Shortest round-trip digits, always read back as a float, and null when not finite.
void append_number(std::string & out, double value)
{
  if (!std::isfinite(value)) {
    out += "null";
    return;
  }
  std::array<char, 32> buffer{};
  const auto result = std::to_chars(buffer.data(), buffer.data() + buffer.size(), value);
  const std::string text(buffer.data(), result.ptr);
  out += text;
  if (text.find_first_of(".e") == std::string::npos) {
    out += ".0";
  }
}
}  // namespace

void GroundFitConfig::validate() const
{
  for (const double value :
       {min_range, max_range, window, inlier_threshold, min_spread, max_tilt_deg, max_offset}) {
    if (!std::isfinite(value)) {
      throw std::invalid_argument("Ground fit parameters must be finite");
    }
  }
  // Every value is finite here, so these comparisons are total.
  if (min_range < 0.0 || min_range >= max_range) {
    throw std::invalid_argument("Require 0 <= ground_fit_min_range < ground_fit_max_range");
  }
  if (window <= 0.0 || inlier_threshold <= 0.0 || max_offset <= 0.0) {
    throw std::invalid_argument(
      "ground_fit_window, ground_fit_inlier_threshold and ground_fit_max_offset must be positive");
  }
  if (min_spread < 0.0) {
    throw std::invalid_argument("ground_fit_min_spread must not be negative");
  }
  if (max_tilt_deg <= 0.0 || max_tilt_deg >= 90.0) {
    throw std::invalid_argument("ground_fit_max_tilt_deg must be between 0 and 90 degrees");
  }
  if (trim_passes < 0) {
    throw std::invalid_argument("ground_fit_trim_passes must not be negative");
  }
  // Three points define a plane. Fewer cannot reject anything.
  if (min_inliers < 3 || min_inliers > max_points) {
    throw std::invalid_argument("Require 3 <= ground_fit_min_inliers <= ground_fit_max_points");
  }
}

const char * reason_name(GroundFitReason reason)
{
  switch (reason) {
    case GroundFitReason::ok:
      return "ok";
    case GroundFitReason::too_few_points:
      return "too_few_points";
    case GroundFitReason::too_few_inliers:
      return "too_few_inliers";
    case GroundFitReason::degenerate:
      return "degenerate";
    case GroundFitReason::tilt:
      return "tilt";
    case GroundFitReason::offset:
      return "offset";
  }
  return "unknown";
}

double GroundPlane::roll() const { return std::atan(-slope_y); }

double GroundPlane::pitch() const { return std::atan(slope_x / std::hypot(1.0, slope_y)); }

double GroundPlane::tilt() const { return std::atan(std::hypot(slope_x, slope_y)); }

double GroundPlane::offset() const
{
  return height / std::sqrt(1.0 + slope_x * slope_x + slope_y * slope_y);
}

double GroundPlane::scale() const
{
  return 1.0 / std::sqrt(1.0 + slope_x * slope_x + slope_y * slope_y);
}

double GroundPlane::height_above(const std::array<double, 3> & point) const
{
  return height_above(point, scale());
}

double GroundPlane::height_above(const std::array<double, 3> & point, double scale) const
{
  return (point[2] - slope_x * point[0] - slope_y * point[1] - height) * scale;
}

GroundPlane fit_ground_plane(
  std::span<const std::array<double, 3>> points, double sensor_x, double sensor_y,
  const GroundFitConfig & config, const CarBox & car_box)
{
  const auto max_points = static_cast<std::size_t>(config.max_points);
  const std::size_t step = std::max<std::size_t>((points.size() + max_points - 1) / max_points, 1);
  const double min_sq = config.min_range * config.min_range;
  const double max_sq = config.max_range * config.max_range;
  std::vector<double> cx;
  std::vector<double> cy;
  std::vector<double> cz;
  for (std::size_t i = 0; i < points.size(); i += step) {
    const auto & [x, y, z] = points[i];
    const double dx = x - sensor_x;
    const double dy = y - sensor_y;
    const double range_sq = dx * dx + dy * dy;
    const bool on_car = x > car_box.x_min && x < car_box.x_max && std::abs(y) < car_box.half_width;
    if (range_sq >= min_sq && range_sq <= max_sq && std::abs(z) <= config.window && !on_car) {
      cx.push_back(x);
      cy.push_back(y);
      cz.push_back(z);
    }
  }
  const auto candidates = static_cast<std::int64_t>(cz.size());
  if (candidates < config.min_inliers) {
    return {kNan, kNan, kNan, candidates, 0, GroundFitReason::too_few_points};
  }
  std::vector<char> keep(cz.size(), 1);
  double a = kNan;
  double b = kNan;
  double c = kNan;
  for (std::int64_t pass = 0; pass <= config.trim_passes; ++pass) {
    const std::int64_t count = count_kept(keep);
    if (count < config.min_inliers) {
      return {a, b, c, candidates, count, GroundFitReason::too_few_inliers};
    }
    const Fit fit = least_squares(cx, cy, cz, keep, count);
    a = fit.a;
    b = fit.b;
    c = fit.c;
    if (fit.spread < config.min_spread || !std::isfinite(a)) {
      return {a, b, c, candidates, count, GroundFitReason::degenerate};
    }
    for (std::size_t i = 0; i < cz.size(); ++i) {
      keep[i] = std::abs(cz[i] - (a * cx[i] + b * cy[i] + c)) <= config.inlier_threshold ? 1 : 0;
    }
  }
  GroundPlane plane{a, b, c, candidates, count_kept(keep), GroundFitReason::ok};
  if (plane.inliers < config.min_inliers) {
    plane.reason = GroundFitReason::too_few_inliers;
  } else if (plane.tilt() > config.max_tilt_deg * (std::numbers::pi / 180.0)) {
    plane.reason = GroundFitReason::tilt;
  } else if (std::abs(plane.offset()) > config.max_offset) {
    plane.reason = GroundFitReason::offset;
  }
  return plane;
}

std::string ground_record_json(
  const GroundPlane & plane, const std::optional<ReliefPeak> & relief, std::int64_t stamp_ns,
  std::int64_t frames, std::int64_t fallbacks)
{
  const ReliefPeak peak = relief.value_or(ReliefPeak{kNan, kNan, kNan});
  std::string out = R"({"stamp_ns": )" + std::to_string(stamp_ns) + R"(, "reason": ")" +
                    reason_name(plane.reason) + R"(", "roll_rad": )";
  append_number(out, plane.roll());
  out += R"(, "pitch_rad": )";
  append_number(out, plane.pitch());
  out += R"(, "offset_m": )";
  append_number(out, plane.offset());
  out += R"(, "relief_m": )";
  append_number(out, peak.height);
  out += R"(, "relief_x_m": )";
  append_number(out, peak.x);
  out += R"(, "relief_y_m": )";
  append_number(out, peak.y);
  out += R"(, "candidates": )" + std::to_string(plane.candidates) + R"(, "inliers": )" +
         std::to_string(plane.inliers) + R"(, "frames": )" + std::to_string(frames) +
         R"(, "fallbacks": )" + std::to_string(fallbacks) + "}";
  return out;
}
}  // namespace lhr_lidar_cone_detector
