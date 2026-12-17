#pragma once

#include <Eigen/Core>
#include <array>
#include <cstdint>
#include <deque>
#include <map>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "lhr_perception_common/cone_color.hpp"

// The port of lhr_perception/camera_lidar_geometry.py.
namespace lhr_camera_lidar_fusion
{

// FUSION_DEFAULTS, then the color parameters of the Python node.
struct FusionConfig
{
  double process_hz = 10.0;
  double map_max_age_sec = 0.5;
  double camera_max_age_sec = 0.5;
  double sample_height_m = 0.1625;
  double max_color_range_m = 20.0;
  double pixel_margin = 6.0;
  std::int64_t vote_window = 5;
  std::int64_t min_color_votes = 3;
  double min_color_fraction = 0.7;
  double id_reset_distance_m = 0.5;
  std::int64_t min_region_area = lhr_perception_common::kDefaultMinRegionArea;
  lhr_perception_common::ColorThresholds thresholds =
    lhr_perception_common::default_color_thresholds();
};

// Throws std::invalid_argument with the messages of validate_settings, in its order.
void validate_settings(const FusionConfig & config);

// Converts the <color>_hsv integer arrays and validates them with min_area.
// A wrong length fails where validate_config would fail for it.
lhr_perception_common::ColorThresholds color_thresholds(
  const std::vector<std::pair<std::string, std::vector<std::int64_t>>> & bounds,
  std::int64_t min_area);

struct RegionOfInterest
{
  std::int64_t x_offset = 0;
  std::int64_t y_offset = 0;
  std::int64_t width = 0;
  std::int64_t height = 0;
  bool do_rectify = false;
};

// The CameraInfo fields that fusion reads. p, r and d keep their message lengths.
struct CameraCalibration
{
  std::int64_t width = 0;
  std::int64_t height = 0;
  std::vector<double> p;
  std::vector<double> r;
  std::vector<double> d;
  std::int64_t binning_x = 0;
  std::int64_t binning_y = 0;
  RegionOfInterest roi;
};

void validate_calibration(const CameraCalibration & info);

using ConeId = std::int32_t;
using Point3 = std::array<double, 3>;
// Map order is kept: the Python node iterates its cones in insertion order.
using ConePositions = std::vector<std::pair<ConeId, Point3>>;
using Pixels = std::vector<std::pair<ConeId, std::pair<double, double>>>;
using ConeColors = std::map<ConeId, std::string>;
using Generations = std::map<ConeId, std::int64_t>;

Pixels project_cones(
  const ConePositions & cones, const Eigen::Matrix4d & map_to_optical,
  const CameraCalibration & info, double sample_height_m, double max_range_m);

ConeColors associate_regions(
  const Pixels & pixels, const std::vector<lhr_perception_common::ColorRegion> & regions,
  double pixel_margin);

std::string resolve_cone_namespace(
  const std::optional<std::string> & camera_color, const std::string & lidar_namespace);

// Python's math.dist (CPython 3.12 vector_norm), so ID reuse resets at the same distance.
double python_dist(const Point3 & p, const Point3 & q);

// Python's exact int <= float comparison. A cast of value to double can round.
bool at_most(std::int64_t value, double limit);

class ColorEvidence
{
public:
  ColorEvidence(
    std::int64_t vote_window, std::int64_t min_votes, double min_fraction, double reset_distance);
  Generations update_map(const ConePositions & positions);
  void observe(const ConeColors & colors, std::int64_t stamp_ns, const Generations & generations);
  std::map<ConeId, std::optional<std::string>> labels() const;
  ConeColors visible_labels(std::int64_t now_ns, double max_age_ns) const;

private:
  struct Entry
  {
    Point3 reference;
    std::int64_t generation;
    std::deque<std::string> votes;
    std::optional<std::string> label;
  };

  std::int64_t window_;
  std::int64_t minimum_;
  double fraction_;
  double distance_;
  std::map<ConeId, Entry> entries_;
  std::int64_t generation_ = 0;
  std::int64_t last_stamp_ = 0;
  std::map<ConeId, std::pair<std::int64_t, std::string>> visible_;
};

}  // namespace lhr_camera_lidar_fusion
