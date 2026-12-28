#pragma once

#include <Eigen/Geometry>
#include <array>
#include <cstdint>
#include <deque>
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <vector>

#include "lhr_lidar_cone_detector/ground_plane.hpp"
#include "lhr_lidar_cone_detector/ground_relief.hpp"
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
  // A cone enters the map with its sighting in this many scans. 1 maps it at once.
  std::int64_t min_cone_sightings = 2;
  // A cone leaves the map after this many scans that show its place empty, with no sighting and
  // no return from the place between them. 0 turns this rule off.
  std::int64_t max_empty_scans = 10;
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

// One odometry message: the pose of base_link in map, and its speed and yaw rate.
struct OdometrySample
{
  std::int64_t stamp_ns;
  double x;
  double y;
  double yaw;
  double speed;
  double yaw_rate;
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

  // Forgets every cone, candidate and stacked scan.
  void clear();
  // Clears the map if the pose moved more than its own speed explains: the origin of the
  // odometry moved, so no cone keeps its place. Returns whether it cleared.
  bool observe_odometry(const OdometrySample & sample);
  // Clears the map on a mission reset, the step from another state to OFF. Returns whether it
  // cleared.
  bool observe_mission(std::string_view state);
  // Clears the map when another mission is selected, because the car then stands at the start of
  // its next run. Returns whether it cleared.
  bool observe_selection(std::string_view mission);

  // The confirmed cones. The next three have one entry for each of them.
  std::vector<lhr_perception_common::Cone> cone_map;
  // A cone keeps its id for its life, and no later cone gets it.
  std::vector<std::int32_t> cone_ids;
  std::vector<int> cone_sides;
  std::vector<double> side_votes;
  std::optional<std::int64_t> last_scan_ns;
  std::optional<ScanDetections> last_scan;
  // The newest scan's ground fit, and counts over every fitted scan. Plane model only.
  std::optional<GroundPlane> last_ground;
  // Where the newest scan's ground is farthest from that plane or, after a rejected fit, from
  // base_link z = 0. None with too few ground returns.
  std::optional<ReliefPeak> last_relief;
  std::int64_t ground_frames = 0;
  std::int64_t ground_fallbacks = 0;

private:
  // What speaks against a place since its last sighting.
  struct Evidence
  {
    // Scans that showed the place empty since the last sighting or return.
    std::int64_t empty_scans;
    // driven_ at the last sighting.
    double seen_at;
  };
  // A cone with too few sightings for the map.
  struct Candidate
  {
    lhr_perception_common::Cone cone;
    std::int64_t first_ns;
    Evidence evidence;
  };
  // A beam in map, seen from above, from the sensor to end metres away. Its height above the
  // ground plane starts at height and changes by climb for each metre.
  struct Beam
  {
    double x;
    double y;
    double direction_x;
    double direction_y;
    double height;
    double climb;
    double end;
  };

  int update_map(
    const std::vector<lhr_perception_common::Point2> & detections, std::int64_t stamp_ns);
  // Whether a return of the last scan comes from the place.
  bool has_return(const lhr_perception_common::Cone & place) const;
  // Whether a beam of the last scan passes through the place.
  bool shows_empty(const lhr_perception_common::Cone & place) const;
  // Counts one scan of a place. Returns whether its cone must go.
  bool is_gone(const lhr_perception_common::Cone & place, bool seen, Evidence & evidence) const;
  void drive_to(const lhr_perception_common::Point2 & car);
  // Whether the pose can have drifted away from the place since its last sighting.
  bool is_old(const Evidence & evidence) const;
  bool is_confirmed(const Candidate & candidate) const;
  void add_cone(const lhr_perception_common::Cone & cone);
  void erase_cone(std::size_t index);

  DetectorConfig config_;
  // height_filter_frame is sensor, not base_link. Set once, as process reads it per point.
  bool sensor_heights_;
  // Reused by each scan, so a scan allocates only when it is larger than all before it.
  std::vector<Point> base_;
  std::vector<double> base_times_ns_;
  std::vector<double> heights_;
  std::vector<Beam> beams_;
  // The ground of the last scan above its plane, or above base_link z = 0 after a rejected fit,
  // and the way from map to it. Flat with ground_model band.
  GroundRelief relief_;
  Eigen::Isometry3d map_to_base_ = Eigen::Isometry3d::Identity();
  // One entry for each cone of the map.
  std::vector<Evidence> evidence_;
  // The car in map, the distance it drove and the place up to which that distance counts.
  lhr_perception_common::Point2 car_{};
  double driven_ = 0.0;
  lhr_perception_common::Point2 driven_to_{};
  std::vector<Candidate> candidates_;
  std::int32_t next_id_ = 0;
  std::optional<OdometrySample> last_odometry_;
  std::string mission_state_;
  std::optional<std::string> selected_mission_;
  std::deque<std::pair<std::int64_t, std::vector<Point>>> history_;
  lhr_perception_common::StableSideLabels stable_sides_;
  std::optional<lhr_perception_common::Pose2D> last_side_pose_;
};
}  // namespace lhr_lidar_cone_detector
