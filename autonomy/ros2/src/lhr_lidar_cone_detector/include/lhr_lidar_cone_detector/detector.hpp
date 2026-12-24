#pragma once

#include <Eigen/Geometry>
#include <array>
#include <cstdint>
#include <deque>
#include <optional>
#include <span>
#include <string>
#include <vector>

#include "lhr_lidar_cone_detector/ground_plane.hpp"
#include "lhr_perception_common/perception.hpp"

namespace lhr_lidar_cone_detector
{
struct DetectorConfig
{
  std::string sensor_transform_source = "tf";
  std::string height_filter_frame = "base_link";
  double max_range = 20.0;
  double min_range = 0.9;
  double ground_z_min = 0.05;
  double ground_z_max = 0.55;
  // "plane" cuts the band above a plane fitted to each scan, "band" above base_link's origin.
  std::string ground_model = "plane";
  GroundFitConfig ground_fit;
  double stack_window_sec = 0.5;
  std::int64_t stack_max_frames = 10;
  double transform_wait_sec = 0.5;
  double cluster_radius = 0.35;
  std::int64_t min_cluster_points = 3;
  double max_cluster_extent = 0.5;
  std::int64_t max_cluster_points = 500;
  double dedup_radius = 0.6;
  double publish_hz = 10.0;
  bool classify_sides = true;
  double side_vote_max_range = 7.0;
  double side_vote_max_forward = 3.0;
  double side_vote_max_lateral = 5.0;
  double side_vote_deadband = 0.5;
  double side_update_distance = 1.0;
  std::int64_t side_confirmations = 2;
  double boundary_link_distance = 3.0;
  double boundary_gap_distance = 3.3;
  double boundary_gap_angle_deg = 40.0;
  // The shell supplies car_box() of lhr_vehicle's dimensions.
  double car_x_min = 0.0;
  double car_x_max = 0.0;
  double car_half_width = 0.0;
};

// The car's own box that the detector drops. The front is the body box's nose from the
// CAD (autonomy.yml). The box does not depend on the sensor mount. The arguments are
// lhr_vehicle's.
CarBox car_box(
  double wheel_radius_m, double body_front_x_m, double half_track_m, double wheel_width_m);

// Each point's time, and the base_link to map poses at the first and last point time.
// The times are ns on the clock of the poses, one for each xyz triple.
struct Deskew
{
  std::span<const double> times_ns;
  std::int64_t first_ns;
  Eigen::Isometry3d first;
  std::int64_t last_ns;
  Eigen::Isometry3d last;
};

// One processed scan's cone detections in map, before map association.
struct ScanDetections
{
  std::int64_t stamp_ns;
  std::vector<lhr_perception_common::Point2> positions;
};

class DetectorCore
{
public:
  using Point = std::array<double, 3>;
  explicit DetectorCore(const DetectorConfig & config);
  const DetectorConfig & config() const { return config_; }
  // With deskew, each point goes to map with the pose at its own time, not base_to_map.
  int process(
    std::span<const float> xyz, std::int64_t stamp_ns, const Eigen::Isometry3d & sensor_to_base,
    const Eigen::Isometry3d & base_to_map, const std::optional<Deskew> & deskew = std::nullopt);
  std::vector<Point> stack_scan(std::int64_t stamp_ns, std::vector<Point> points);
  std::vector<std::vector<Point>> cluster(const std::vector<Point> & points) const;
  bool is_cone(const std::vector<Point> & points) const;
  void update_side_classification(const lhr_perception_common::Pose2D & pose);
  std::size_t history_size() const { return history_.size(); }

  std::vector<lhr_perception_common::Cone> cone_map;
  std::vector<int> cone_sides;
  std::vector<double> side_votes;
  std::optional<std::int64_t> last_scan_ns;
  std::optional<ScanDetections> last_scan;
  // The newest scan's ground fit, and counts over every fitted scan. Plane model only.
  std::optional<GroundPlane> last_ground;
  std::int64_t ground_frames = 0;
  std::int64_t ground_fallbacks = 0;

private:
  DetectorConfig config_;
  // height_filter_frame is sensor, not base_link. Set once, as process reads it per point.
  bool sensor_heights_;
  // Reused by each scan, so a scan allocates only when it is larger than all before it.
  std::vector<Point> base_;
  std::vector<double> base_times_ns_;
  std::deque<std::pair<std::int64_t, std::vector<Point>>> history_;
  lhr_perception_common::StableSideLabels stable_sides_;
  std::optional<lhr_perception_common::Pose2D> last_side_pose_;
};
}  // namespace lhr_lidar_cone_detector
