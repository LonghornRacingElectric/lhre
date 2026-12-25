#include "lhr_camera_lidar_fusion/geometry.hpp"

#include <algorithm>
#include <cfloat>
#include <cmath>
#include <cstddef>
#include <stdexcept>

namespace lhr_camera_lidar_fusion
{
namespace
{

bool valid_float(double value, bool zero_allowed)
{
  return std::isfinite(value) && value >= 0.0 && (zero_allowed || value > 0.0);
}

// An absolute limit. The expected values are 0, 1 or a copy of the message value.
bool close(double a, double b) { return std::fabs(a - b) <= 1e-9; }

bool all_finite(const std::vector<double> & values)
{
  return std::all_of(values.begin(), values.end(), [](double v) { return std::isfinite(v); });
}

struct DoubleLength
{
  double hi;
  double lo;
};

DoubleLength dl_mul(double x, double y)
{
  const double z = x * y;
  return {z, std::fma(x, y, -z)};
}

DoubleLength dl_fast_sum(double a, double b)
{
  const double x = a + b;
  const double z = x - a;
  return {x, b - z};
}

// The steps of vector_norm in CPython 3.12 (Modules/mathmodule.c). It scales the vector, keeps
// the rounding errors of the sum and corrects the square root once.
double vector_norm(std::array<double, 3> vec, double max, bool found_nan)
{
  if (std::isinf(max)) {
    return max;
  }
  if (found_nan) {
    return std::nan("");
  }
  if (max == 0.0) {
    return max;
  }
  int max_e = 0;
  std::frexp(max, &max_e);
  if (max_e < -1023) {
    for (auto & value : vec) {
      value /= DBL_MIN;
    }
    return DBL_MIN * vector_norm(vec, max / DBL_MIN, found_nan);
  }
  const double scale = std::ldexp(1.0, -max_e);
  double csum = 1.0;
  double frac1 = 0.0;
  double frac2 = 0.0;
  for (const double value : vec) {
    const double x = value * scale;
    const auto pr = dl_mul(x, x);
    const auto sm = dl_fast_sum(csum, pr.hi);
    csum = sm.hi;
    frac1 += pr.lo;
    frac2 += sm.lo;
  }
  double h = std::sqrt(csum - 1.0 + (frac1 + frac2));
  const auto pr = dl_mul(-h, h);
  const auto sm = dl_fast_sum(csum, pr.hi);
  csum = sm.hi;
  frac1 += pr.lo;
  frac2 += sm.lo;
  const double x = csum - 1.0 + (frac1 + frac2);
  h += x / (2.0 * h);
  return h / scale;
}

}  // namespace

void validate_settings(const FusionConfig & config)
{
  const std::array<std::pair<const char *, double>, 6> floats_before{{
    {"process_hz", config.process_hz},
    {"map_max_age_sec", config.map_max_age_sec},
    {"camera_max_age_sec", config.camera_max_age_sec},
    {"sample_height_m", config.sample_height_m},
    {"max_color_range_m", config.max_color_range_m},
    {"pixel_margin", config.pixel_margin},
  }};
  const auto invalid = [](const std::string & name) {
    return std::invalid_argument(name + ": invalid fusion setting");
  };
  for (const auto & [name, value] : floats_before) {
    const std::string key(name);
    if (!valid_float(value, key == "sample_height_m" || key == "pixel_margin")) {
      throw invalid(key);
    }
  }
  if (config.vote_window <= 0) {
    throw invalid("vote_window");
  }
  if (config.min_color_votes <= 0) {
    throw invalid("min_color_votes");
  }
  if (!valid_float(config.min_color_fraction, false)) {
    throw invalid("min_color_fraction");
  }
  if (!valid_float(config.id_reset_distance_m, false)) {
    throw invalid("id_reset_distance_m");
  }
  if (config.map_max_age_sec > 2.0) {
    throw std::invalid_argument("map_max_age_sec must not exceed 2.0");
  }
  if (config.min_color_votes > config.vote_window) {
    throw std::invalid_argument("min_color_votes must not exceed vote_window");
  }
  if (config.min_color_fraction <= 0.5 || config.min_color_fraction > 1.0) {
    throw std::invalid_argument("min_color_fraction must be greater than 0.5 and at most 1.0");
  }
}

void validate_calibration(const CameraCalibration & info)
{
  const auto & p = info.p;
  const auto & r = info.r;
  bool identity = r.size() == 9U;
  for (std::size_t i = 0; identity && i < 9U; ++i) {
    identity = close(r[i], i % 4U == 0U ? 1.0 : 0.0);
  }
  if (
    info.width < 1 || info.height < 1 || p.size() != 12U || r.size() != 9U || !all_finite(p) ||
    !all_finite(r) || !all_finite(info.d) ||
    std::any_of(info.d.begin(), info.d.end(), [](double v) { return v != 0.0; }) || !identity ||
    (info.binning_x != 0 && info.binning_x != 1) || (info.binning_y != 0 && info.binning_y != 1)) {
    throw std::invalid_argument("Require finite, undistorted, unbinned rectified CameraInfo");
  }
  const std::array<double, 12> expected{p[0], 0., p[2], 0., 0., p[5], p[6], 0., 0., 0., 1., 0.};
  bool pinhole = p[0] > 0 && p[5] > 0;
  for (std::size_t i = 0; pinhole && i < expected.size(); ++i) {
    pinhole = close(p[i], expected[i]);
  }
  if (!pinhole) {
    throw std::invalid_argument("Require a left-camera pinhole projection matrix");
  }
  const auto & roi = info.roi;
  const bool full =
    (roi.width == 0 && roi.height == 0) || (roi.width == info.width && roi.height == info.height);
  if (roi.x_offset != 0 || roi.y_offset != 0 || roi.do_rectify || !full) {
    throw std::invalid_argument("Require full-image CameraInfo ROI");
  }
}

Pixels project_cones(
  const ConePositions & cones, const Eigen::Matrix4d & map_to_optical,
  const CameraCalibration & info, double sample_height_m, double max_range_m)
{
  validate_calibration(info);
  if (!map_to_optical.allFinite()) {
    throw std::invalid_argument("Require a finite map-to-optical transform");
  }
  const auto & m = map_to_optical;
  Pixels pixels;
  for (const auto & [cone_id, position] : cones) {
    if (!std::all_of(position.begin(), position.end(), [](double v) { return std::isfinite(v); })) {
      continue;
    }
    const double lifted = position[2] + sample_height_m;
    std::array<double, 3> sample{};
    for (Eigen::Index row = 0; row < 3; ++row) {
      sample[static_cast<std::size_t>(row)] =
        m(row, 0) * position[0] + m(row, 1) * position[1] + m(row, 2) * lifted + m(row, 3) * 1.0;
    }
    const auto [x, y, z] = sample;
    if (z <= 0. || std::sqrt(x * x + y * y + z * z) > max_range_m) {
      continue;
    }
    const double u = info.p[0] * x / z + info.p[2];
    const double v = info.p[5] * y / z + info.p[6];
    if (
      0. <= u && u < static_cast<double>(info.width) && 0. <= v &&
      v < static_cast<double>(info.height)) {
      // A pinhole image stretches a cone toward its left and right edges by hypot(x, z) / z.
      const double max_width = info.p[0] * kMaxConeWidthM * std::hypot(x, z) / (z * z);
      pixels.emplace_back(cone_id, ConePixel{u, v, max_width});
    }
  }
  return pixels;
}

ConeColors associate_regions(
  const Pixels & pixels, const std::vector<lhr_perception_common::ColorRegion> & regions,
  double pixel_margin)
{
  std::vector<std::vector<std::size_t>> candidates;
  candidates.reserve(pixels.size());
  std::vector<std::size_t> counts(regions.size(), 0U);
  for (const auto & [cone_id, pixel] : pixels) {
    const double u = pixel.u;
    const double v = pixel.v;
    auto & matches = candidates.emplace_back();
    for (std::size_t index = 0; index < regions.size(); ++index) {
      const auto & region = regions[index];
      if (
        static_cast<double>(region.x) - pixel_margin <= u &&
        u < static_cast<double>(region.x + region.width) + pixel_margin &&
        static_cast<double>(region.y) - pixel_margin <= v &&
        v < static_cast<double>(region.y + region.height) + pixel_margin) {
        matches.push_back(index);
        ++counts[index];
      }
    }
  }
  ConeColors colors;
  for (std::size_t i = 0; i < pixels.size(); ++i) {
    const auto & matches = candidates[i];
    if (matches.empty()) {
      continue;
    }
    const auto & first = regions[matches[0]];
    int left = first.x;
    int right = first.x + first.width;
    bool one_cone = true;
    for (const auto index : matches) {
      const auto & region = regions[index];
      one_cone = one_cone && region.color == first.color && counts[index] == 1U;
      left = std::min(left, region.x);
      right = std::max(right, region.x + region.width);
    }
    // A shadow or a wall can have the color of a cone, but it is usually wider.
    const auto & [cone_id, pixel] = pixels[i];
    if (one_cone && static_cast<double>(right - left) <= pixel.max_width + pixel_margin) {
      colors[cone_id] = first.color;
    }
  }
  return colors;
}

std::string resolve_cone_namespace(
  const std::optional<std::string> & camera_color, const std::string & lidar_namespace)
{
  if (camera_color == "blue") {
    return "left_cones";
  }
  if (camera_color == "yellow") {
    return "right_cones";
  }
  return lidar_namespace;
}

double python_dist(const Point3 & p, const Point3 & q)
{
  std::array<double, 3> diffs{};
  double max = 0.0;
  bool found_nan = false;
  for (std::size_t i = 0; i < diffs.size(); ++i) {
    const double x = std::fabs(p[i] - q[i]);
    diffs[i] = x;
    found_nan = found_nan || std::isnan(x);
    if (x > max) {
      max = x;
    }
  }
  return vector_norm(diffs, max, found_nan);
}

bool at_most(std::int64_t value, double limit)
{
  if (std::isnan(limit)) {
    return false;
  }
  if (limit >= 0x1p63) {
    return true;
  }
  if (limit < -0x1p63) {
    return false;
  }
  return value <= static_cast<std::int64_t>(std::floor(limit));
}

ColorEvidence::ColorEvidence(
  std::int64_t vote_window, std::int64_t min_votes, double min_fraction, double reset_distance)
: window_(vote_window), minimum_(min_votes), fraction_(min_fraction), distance_(reset_distance)
{
}

Generations ColorEvidence::update_map(const ConePositions & positions)
{
  std::map<ConeId, Entry> kept;
  for (const auto & [cone_id, position] : positions) {
    const auto found = entries_.find(cone_id);
    if (found != entries_.end()) {
      kept.insert(entries_.extract(found));
    }
  }
  entries_ = std::move(kept);
  for (const auto & [cone_id, position] : positions) {
    const auto found = entries_.find(cone_id);
    if (found == entries_.end() || python_dist(position, found->second.reference) > distance_) {
      ++generation_;
      entries_.insert_or_assign(cone_id, Entry{position, generation_, {}, std::nullopt});
    }
  }
  Generations generations;
  for (const auto & [cone_id, entry] : entries_) {
    generations.emplace(cone_id, entry.generation);
  }
  return generations;
}

void ColorEvidence::observe(
  const ConeColors & colors, std::int64_t stamp_ns, const Generations & generations)
{
  if (stamp_ns <= last_stamp_) {
    return;
  }
  last_stamp_ = stamp_ns;
  visible_.clear();
  for (const auto & [cone_id, color] : colors) {
    const auto found = entries_.find(cone_id);
    const auto generation = generations.find(cone_id);
    if (
      found == entries_.end() || generation == generations.end() ||
      generation->second != found->second.generation) {
      continue;
    }
    auto & entry = found->second;
    visible_.insert_or_assign(cone_id, std::pair{entry.generation, color});
    entry.votes.push_back(color);
    while (static_cast<std::int64_t>(entry.votes.size()) > window_) {
      entry.votes.pop_front();
    }
    // The first color, in vote order, with the highest count.
    std::vector<std::pair<std::string, std::int64_t>> counts;
    for (const auto & vote : entry.votes) {
      const auto same = std::find_if(
        counts.begin(), counts.end(), [&](const auto & count) { return count.first == vote; });
      if (same == counts.end()) {
        counts.emplace_back(vote, 1);
      } else {
        ++same->second;
      }
    }
    const auto winner = std::max_element(
      counts.begin(), counts.end(),
      [](const auto & a, const auto & b) { return a.second < b.second; });
    const auto total = static_cast<double>(entry.votes.size());
    const bool confirmed =
      winner->second >= minimum_ && static_cast<double>(winner->second) / total >= fraction_;
    entry.label = confirmed ? std::optional<std::string>(winner->first) : std::nullopt;
  }
}

std::map<ConeId, std::optional<std::string>> ColorEvidence::labels() const
{
  std::map<ConeId, std::optional<std::string>> result;
  for (const auto & [cone_id, entry] : entries_) {
    result.emplace(cone_id, entry.label);
  }
  return result;
}

ConeColors ColorEvidence::visible_labels(std::int64_t now_ns, double max_age_ns) const
{
  ConeColors result;
  if (last_stamp_ <= 0) {
    return result;
  }
  const std::int64_t age = now_ns - last_stamp_;
  if (age < 0 || !at_most(age, max_age_ns)) {
    return result;
  }
  for (const auto & [cone_id, seen] : visible_) {
    const auto found = entries_.find(cone_id);
    if (
      found != entries_.end() && found->second.generation == seen.first &&
      found->second.label == seen.second) {
      result.emplace(cone_id, seen.second);
    }
  }
  return result;
}

}  // namespace lhr_camera_lidar_fusion
