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

// Projects mapped cones into the image and collects conservative color evidence from the camera.
namespace lhr_camera_lidar_fusion
{

// The node parameters and their defaults. The binding gives all but the color parameters to
// Python as FUSION_DEFAULTS, and the Gazebo launch file reads them there.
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

// Throws std::invalid_argument for the first bad setting, so the node stops before it
// subscribes.
void validate_settings(const FusionConfig & config);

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

// Accepts only an ideal, full-image, rectified left pinhole CameraInfo. Throws
// std::invalid_argument for all others, because fusion never guesses the optics.
void validate_calibration(const CameraCalibration & info);

using ConeId = std::int32_t;
using Point3 = std::array<double, 3>;
// Cones keep the order of the map message, and so do the output markers.
using ConePositions = std::vector<std::pair<ConeId, Point3>>;
using ConeColors = std::map<ConeId, std::string>;
using Generations = std::map<ConeId, std::int64_t>;

// The diagonal of the square base of a large cone (0.285 m), the widest line on any cone.
inline constexpr double kMaxConeWidthM = 0.403;

// One point on the axis of a cone in the image, and the largest width that the cone can have
// there, in pixels.
struct ConePixel
{
  double u;
  double v;
  double max_width;
  bool operator==(const ConePixel &) const = default;
};
using Pixels = std::vector<std::pair<ConeId, ConePixel>>;

// The pixel of each visible cone, sampled sample_height_m above its map position.
Pixels project_cones(
  const ConePositions & cones, const Eigen::Matrix4d & map_to_optical,
  const CameraCalibration & info, double sample_height_m, double max_range_m);

// Gives a cone the color of its regions. A stripe divides a small cone into two regions and a large
// cone into three, so a cone can have more than one. It gets no color if its regions have two
// colors, if one of them holds another cone, or if together they are too wide for a cone.
ConeColors associate_regions(
  const Pixels & pixels, const std::vector<lhr_perception_common::ColorRegion> & regions,
  double pixel_margin);

// Blue and yellow from the camera set the side. Orange or no color keeps the side that the LiDAR
// geometry gives, because orange does not say left or right.
std::string resolve_cone_namespace(
  const std::optional<std::string> & camera_color, const std::string & lidar_namespace);

// The Euclidean distance with the algorithm of Python's math.dist (CPython 3.12). A square root
// of the summed squares can differ in the last bit, and it can overflow.
double python_dist(const Point3 & p, const Point3 & q);

// An exact value <= limit. A cast of value to double can round above 2^53 ns.
bool at_most(std::int64_t value, double limit);

// The color votes of each cone ID. A window bounds the votes. An ID that leaves the map, or that
// moves more than the reset distance, starts again without votes, because it can be another cone.
class ColorEvidence
{
public:
  ColorEvidence(
    std::int64_t vote_window, std::int64_t min_votes, double min_fraction, double reset_distance);
  // Returns the generation of each ID in this snapshot. A vote must bring the same generation.
  Generations update_map(const ConePositions & positions);
  // Votes once for each newer image stamp, and only for IDs of the current generation.
  void observe(const ConeColors & colors, std::int64_t stamp_ns, const Generations & generations);
  // The confirmed colors. An ID without enough votes, or with a conflict, has no color.
  std::map<ConeId, std::optional<std::string>> labels() const;
  // The confirmed colors that the last image also shows, if that image is fresh.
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
