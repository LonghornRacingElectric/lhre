#include "lhr_lidar_cone_detector/detector.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <map>
#include <numbers>
#include <numeric>
#include <ranges>
#include <stdexcept>
#include <utility>

namespace lhr_lidar_cone_detector
{
namespace
{
using Point = DetectorCore::Point;

// What a scan can prove about a place. A beam that passes this near the middle of the place, at
// these heights above the ground, would hit a small cone (0.228 m wide and 0.325 m high) that
// stood there. So a return from behind the place shows that no cone is there. No return shows
// nothing: the beam can end in the sky or on a dark surface.
constexpr double kBeamHalfWidth = 0.05;
constexpr double kBeamLow = 0.05;
constexpr double kBeamHigh = 0.20;
// A return this near the middle of a place comes from what stands there. The mapped place of a
// cone can be up to about 0.1 m wrong, so a beam can pass through the place and miss the cone.
constexpr double kPlaceRadius = 0.3;
// Farther away, a small error of the yaw moves the beam off the cone.
constexpr double kBeamMaxRange = 15.0;

// A cone is old when the car drove this far since its last sighting. The pose drifts with the
// driven distance, so the car can then see the cone at another place of the map.
constexpr double kOldAfter = 30.0;
// An old cone that is seen again this near to its place did not move. The pose of a clean lap has
// errors of up to 0.15 m.
constexpr double kSamePlace = 0.3;
// An old cone that the car comes this near to without a sighting leaves the map. Farther away,
// too many cones stand behind others.
constexpr double kOldNear = 15.0;

// Without a plane, ground returns in fewer cells of 2.5 m than this are probably from cones, and
// the ground stays flat. With 10, more scans without a ground return lose cones. With 14, a tilted
// car with few ground returns gets false cones.
constexpr std::size_t kFewestCells = 12;
// The noise of the pose is smaller than this step, so a car that stands drives no distance.
constexpr double kDriveStep = 1.0;

// The odometry's origin moved if the pose moved this much more than its speed explains. The
// largest such step in 314,000 recorded odometry messages is 0.0043 m and 0.0026 rad.
constexpr double kJumpDistance = 0.3;
constexpr double kJumpTurn = 0.1;
// The speed explains the motion over a gap in the odometry of at most this time. The safety node
// stops the car well before that.
constexpr double kMaxOdometryGapSec = 0.5;

template <typename T>
void erase_at(std::vector<T> & values, std::size_t index)
{
  if (index < values.size()) {
    values.erase(values.begin() + static_cast<std::ptrdiff_t>(index));
  }
}

Point transform_point(const Point & p, const Eigen::Isometry3d & transform)
{
  Point out{};
  for (int row = 0; row < 3; ++row) {
    out[static_cast<std::size_t>(row)] = transform(row, 0) * p[0] + transform(row, 1) * p[1] +
                                         transform(row, 2) * p[2] + transform(row, 3);
  }
  return out;
}

// Moves base_link points to map. Without deskew, every point takes base_to_map. With it, each
// takes the base pose at its own time. Between the poses at the first and last point time, the
// base moves at a constant rate, in a line and about one rotation axis.
class PointRegistration
{
public:
  PointRegistration(
    const Eigen::Isometry3d & base_to_map, const std::optional<Deskew> & deskew, std::size_t points)
  : base_to_map_(&base_to_map), moving_(deskew.has_value())
  {
    if (
      deskew && (deskew->times_ns.size() != points || deskew->first_ns < 0 ||
                 deskew->last_ns < deskew->first_ns || !deskew->first.matrix().allFinite() ||
                 !deskew->last.matrix().allFinite())) {
      throw std::invalid_argument(
        "Deskew needs one time for each point, 0 <= first_ns <= last_ns and finite poses");
    }
    if (deskew) {
      times_ns_ = deskew->times_ns;
      first_ns_ = static_cast<double>(deskew->first_ns);
      span_ns_ = static_cast<double>(deskew->last_ns - deskew->first_ns);
      rotation_ = Eigen::Quaterniond(deskew->first.linear());
      turn_ = Eigen::AngleAxisd(rotation_.conjugate() * Eigen::Quaterniond(deskew->last.linear()));
      start_ = deskew->first.translation();
      travel_ = deskew->last.translation() - deskew->first.translation();
    }
  }

  // Each point's time, or none without deskew.
  std::span<const double> times_ns() const { return times_ns_; }

  Point to_map(const Point & point, double time_ns) const
  {
    if (!moving_) {
      return transform_point(point, *base_to_map_);
    }
    const double fraction = span_ns_ > 0.0 ? (time_ns - first_ns_) / span_ns_ : 0.0;
    const Eigen::Quaterniond rotation =
      rotation_ * Eigen::Quaterniond(Eigen::AngleAxisd(fraction * turn_.angle(), turn_.axis()));
    const Eigen::Vector3d out =
      rotation * Eigen::Vector3d(point[0], point[1], point[2]) + start_ + fraction * travel_;
    return {out.x(), out.y(), out.z()};
  }

private:
  const Eigen::Isometry3d * base_to_map_;
  bool moving_;
  std::span<const double> times_ns_;
  double first_ns_ = 0.0;
  double span_ns_ = 0.0;
  Eigen::Quaterniond rotation_ = Eigen::Quaterniond::Identity();
  Eigen::AngleAxisd turn_ = Eigen::AngleAxisd::Identity();
  Eigen::Vector3d start_ = Eigen::Vector3d::Zero();
  Eigen::Vector3d travel_ = Eigen::Vector3d::Zero();
};

int confirmations(const DetectorConfig & config)
{
  if (
    config.side_confirmations < 1 ||
    config.side_confirmations > std::numeric_limits<int>::max() / 2) {
    throw std::invalid_argument("side_confirmations must be positive and fit doubled in an int");
  }
  return static_cast<int>(config.side_confirmations);
}
}  // namespace

CarBox car_box(
  double wheel_radius_m, double body_front_x_m, double half_track_m, double wheel_width_m)
{
  return {
    -(wheel_radius_m + 0.3), body_front_x_m + 0.25, half_track_m + wheel_width_m / 2.0 + 0.12};
}

DetectorCore::DetectorCore(const DetectorConfig & config)
: config_(config),
  sensor_heights_(config.height_filter_frame == "sensor"),
  stable_sides_(confirmations(config))
{
  // The shell truncates this period to integer nanoseconds.
  const double period_ns = 1.0 / config.publish_hz * 1e9;
  if (!std::isfinite(config.publish_hz) || config.publish_hz <= 0.0 || period_ns >= 0x1p63) {
    throw std::invalid_argument("publish_hz must produce a finite timer period below 2^63 ns");
  }
  if (
    config.sensor_transform_source != "tf" && config.sensor_transform_source != "vehicle_config") {
    throw std::invalid_argument("sensor_transform_source must be tf or vehicle_config");
  }
  if (config.height_filter_frame != "base_link" && config.height_filter_frame != "sensor") {
    throw std::invalid_argument("height_filter_frame must be base_link or sensor");
  }
  if (config.ground_model != "band" && config.ground_model != "plane") {
    throw std::invalid_argument("ground_model must be band or plane");
  }
  if (config.ground_model == "plane" && config.height_filter_frame != "base_link") {
    // The fit looks for the ground near z = 0, which only base_link has.
    throw std::invalid_argument(
      "ground_model plane, the default, needs height_filter_frame base_link. Set ground_model "
      "band to cut in the sensor frame");
  }
  if (config.min_cone_sightings < 1 || config.max_empty_scans < 0) {
    throw std::invalid_argument(
      "min_cone_sightings must be positive and max_empty_scans nonnegative");
  }
  config.ground_fit.validate();
  if (
    !std::isfinite(config.stack_window_sec) || config.stack_window_sec < 0.0 ||
    config.stack_window_sec * 1e9 >=
      static_cast<double>(std::numeric_limits<std::int64_t>::max()) ||
    config.stack_max_frames < 1) {
    throw std::invalid_argument(
      "Stack window must be finite and nonnegative and frame limit positive");
  }
}

int DetectorCore::process(
  std::span<const float> xyz, std::int64_t stamp_ns, const Eigen::Isometry3d & sensor_to_base,
  const Eigen::Isometry3d & base_to_map, const std::optional<Deskew> & deskew)
{
  if (xyz.size() % 3 != 0) {
    throw std::invalid_argument("xyz must contain complete point triples");
  }
  if (!sensor_to_base.matrix().allFinite() || !base_to_map.matrix().allFinite()) {
    throw std::invalid_argument("Transforms must be finite");
  }
  const PointRegistration registration(base_to_map, deskew, xyz.size() / 3);
  const auto times = registration.times_ns();
  base_.clear();
  base_.reserve(xyz.size() / 3);
  base_times_ns_.clear();
  for (std::size_t i = 0; i < xyz.size(); i += 3) {
    const Point point{xyz[i], xyz[i + 1], xyz[i + 2]};
    if (
      !std::isfinite(point[0]) || !std::isfinite(point[1]) || !std::isfinite(point[2]) ||
      (!times.empty() && !std::isfinite(times[i / 3]))) {
      continue;
    }
    // The cloud's z is float32, so round the limits to float32 too. A point on a limit drops.
    if (
      sensor_heights_ && (!(xyz[i + 2] > static_cast<float>(config_.ground_z_min)) ||
                          !(xyz[i + 2] < static_cast<float>(config_.ground_z_max)))) {
      continue;
    }
    base_.push_back(transform_point(point, sensor_to_base));
    base_times_ns_.push_back(times.empty() ? 0.0 : times[i / 3]);
  }
  const Point sensor{
    sensor_to_base.translation().x(), sensor_to_base.translation().y(),
    sensor_to_base.translation().z()};
  // The constructor allows the plane only with base_link heights.
  const bool plane = config_.ground_model == "plane";
  if (plane) {
    last_ground = fit_ground_plane(
      base_, sensor[0], sensor[1], config_.ground_fit,
      {config_.car_x_min, config_.car_x_max, config_.car_half_width});
    ++ground_frames;
    if (!last_ground->valid()) {
      ++ground_fallbacks;
    }
  }
  // Each point's height above the plane or, without one, above base_link's origin.
  heights_.clear();
  double sensor_height = sensor[2];
  last_relief.reset();
  relief_.clear();
  if (plane && last_ground->valid()) {
    const GroundPlane & ground = *last_ground;
    const double scale = ground.scale();
    for (const Point & point : base_) {
      heights_.push_back(ground.height_above(point, scale));
    }
    sensor_height = ground.height_above(sensor, scale);
  } else {
    for (const Point & point : base_) {
      heights_.push_back(point[2]);
    }
  }
  if (plane) {
    // A scan with too little ground for a fit needs the relief most. Without it, a tilted car
    // sees the few ground returns that are left as cones (#551).
    relief_.fit(
      base_, heights_, sensor[0], sensor[1],
      {config_.car_x_min, config_.car_x_max, config_.car_half_width},
      last_ground->valid() ? 1 : kFewestCells);
    last_relief = relief_.peak();
  }
  map_to_base_ = base_to_map.inverse();
  // The filters work in base_link at each point's own time, where the car box and the ground
  // do not move.
  std::vector<Point> mapped;
  mapped.reserve(base_.size());
  beams_.clear();
  for (std::size_t i = 0; i < base_.size(); ++i) {
    const Point & point = base_[i];
    const double point_time_ns = base_times_ns_[i];
    const double dx = point[0] - sensor[0];
    const double dy = point[1] - sensor[1];
    const double distance = std::sqrt(dx * dx + dy * dy);
    if (config_.max_empty_scans > 0) {
      // Outside its own range the detector uses no return, so it would not see a cone there.
      const double end = std::min({distance - kPlaceRadius, kBeamMaxRange, config_.max_range});
      if (config_.min_range < end) {
        const Point from = registration.to_map(sensor, point_time_ns);
        const Point to = registration.to_map(point, point_time_ns);
        beams_.push_back(
          {from[0], from[1], (to[0] - from[0]) / distance, (to[1] - from[1]) / distance,
           sensor_height, (heights_[i] - sensor_height) / distance, end});
      }
    }
    const double z = heights_[i] - relief_.at(point[0], point[1]);
    if (!sensor_heights_ && (!(z > config_.ground_z_min) || !(z < config_.ground_z_max))) {
      continue;
    }
    if (
      point[0] > config_.car_x_min && point[0] < config_.car_x_max &&
      point[1] > -config_.car_half_width && point[1] < config_.car_half_width) {
      continue;
    }
    if (distance > config_.min_range && distance < config_.max_range) {
      mapped.push_back(registration.to_map(point, point_time_ns));
    }
  }
  const auto clusters = cluster(stack_scan(stamp_ns, std::move(mapped)));
  std::vector<lhr_perception_common::Point2> detections;
  for (const auto & group : clusters) {
    if (!is_cone(group)) {
      continue;
    }
    lhr_perception_common::Point2 centroid{};
    for (const Point & point : group) {
      centroid[0] += point[0];
      centroid[1] += point[1];
    }
    const auto count = static_cast<double>(group.size());
    detections.push_back({centroid[0] / count, centroid[1] / count});
  }
  last_scan = ScanDetections{stamp_ns, detections};
  drive_to({base_to_map.translation().x(), base_to_map.translation().y()});
  const int added = update_map(detections, stamp_ns);
  const double yaw = std::atan2(base_to_map(1, 0), base_to_map(0, 0));
  update_side_classification(
    {stamp_ns, base_to_map.translation().x(), base_to_map.translation().y(), yaw});
  return added;
}

int DetectorCore::update_map(
  const std::vector<lhr_perception_common::Point2> & detections, std::int64_t stamp_ns)
{
  // A tool or a test can set cone_map, so give each of its cones an id.
  while (cone_ids.size() < cone_map.size()) {
    cone_ids.push_back(next_id_++);
  }
  cone_ids.resize(cone_map.size());
  evidence_.resize(cone_map.size(), {0, driven_});
  // The cones and the candidates share one association, so that each detection goes to the
  // nearest place of either kind.
  const std::size_t mapped = cone_map.size();
  auto places = cone_map;
  for (const auto & candidate : candidates_) {
    places.push_back(candidate.cone);
  }
  const auto matches =
    lhr_perception_common::match_detections(detections, places, config_.dedup_radius);
  std::vector<bool> seen(places.size());
  std::vector<bool> moved(mapped);
  for (std::size_t detection = 0; detection < detections.size(); ++detection) {
    if (!matches[detection]) {
      continue;
    }
    const std::size_t index = *matches[detection];
    seen[index] = true;
    const auto & [x, y] = detections[detection];
    if (
      index < mapped && is_old(evidence_[index]) &&
      std::hypot(x - cone_map[index][0], y - cone_map[index][1]) > kSamePlace) {
      // The pose drifted, so the old sightings say nothing about the new place.
      moved[index] = true;
      places[index] = {x, y, 1.0};
    }
  }
  std::copy_n(places.begin(), mapped, cone_map.begin());
  for (std::size_t index = mapped; index-- > 0;) {
    if (moved[index]) {
      // The drift can put another cone of the track at this place. So the cone starts again,
      // with a new id and no side.
      const auto again = cone_map[index];
      erase_cone(index);
      add_cone(again);
    } else if (is_gone(cone_map[index], seen[index], evidence_[index])) {
      erase_cone(index);
    }
  }
  const std::size_t kept = cone_map.size();
  std::vector<Candidate> waiting;
  const auto place_candidate = [&](const Candidate & candidate) {
    if (is_confirmed(candidate)) {
      add_cone(candidate.cone);
    } else {
      waiting.push_back(candidate);
    }
  };
  for (std::size_t index = 0; index < candidates_.size(); ++index) {
    auto candidate = candidates_[index];
    candidate.cone = places[mapped + index];
    const bool sighted = seen[mapped + index];
    if (is_gone(candidate.cone, sighted, candidate.evidence)) {
      continue;
    }
    if (sighted) {
      place_candidate(candidate);
    } else {
      waiting.push_back(candidate);
    }
  }
  for (std::size_t index = 0; index < detections.size(); ++index) {
    if (!matches[index]) {
      place_candidate({{detections[index][0], detections[index][1], 1.0}, stamp_ns, {0, driven_}});
    }
  }
  candidates_ = std::move(waiting);
  return static_cast<int>(cone_map.size() - kept);
}

bool DetectorCore::has_return(const lhr_perception_common::Cone & place) const
{
  const auto & scan = history_.back().second;
  return std::any_of(scan.begin(), scan.end(), [&place](const Point & point) {
    const double dx = point[0] - place[0];
    const double dy = point[1] - place[1];
    return dx * dx + dy * dy < kPlaceRadius * kPlaceRadius;
  });
}

bool DetectorCore::shows_empty(const lhr_perception_common::Cone & place) const
{
  // The sensor hardly moves during a scan, so the first beam tells how far away the place is.
  // This keeps the cost low: the map holds the whole track, and few of its cones are near.
  if (
    beams_.empty() ||
    std::hypot(place[0] - beams_.front().x, place[1] - beams_.front().y) > kBeamMaxRange) {
    return false;
  }
  // The heights of a beam are above the plane, and the cone stands on the ground.
  const Eigen::Vector3d at = map_to_base_ * Eigen::Vector3d(place[0], place[1], 0.0);
  const double ground = relief_.at(at.x(), at.y());
  return std::any_of(beams_.begin(), beams_.end(), [this, &place, ground](const Beam & beam) {
    const double dx = place[0] - beam.x;
    const double dy = place[1] - beam.y;
    // Most beams pass to the side, so test that first.
    if (std::abs(dx * beam.direction_y - dy * beam.direction_x) >= kBeamHalfWidth) {
      return false;
    }
    const double along = dx * beam.direction_x + dy * beam.direction_y;
    const double height = beam.height + along * beam.climb - ground;
    return along > config_.min_range && along < beam.end && height > kBeamLow && height < kBeamHigh;
  });
}

void DetectorCore::drive_to(const lhr_perception_common::Point2 & car)
{
  car_ = car;
  const double step = std::hypot(car[0] - driven_to_[0], car[1] - driven_to_[1]);
  if (step >= kDriveStep) {
    driven_ += step;
    driven_to_ = car;
  }
}

bool DetectorCore::is_old(const Evidence & evidence) const
{
  return driven_ - evidence.seen_at > kOldAfter;
}

bool DetectorCore::is_gone(
  const lhr_perception_common::Cone & place, bool seen, Evidence & evidence) const
{
  if (seen) {
    evidence = {0, driven_};
    return false;
  }
  if (is_old(evidence) && std::hypot(place[0] - car_[0], place[1] - car_[1]) < kOldNear) {
    return true;
  }
  auto & empty_scans = evidence.empty_scans;
  const bool empty = config_.max_empty_scans > 0 && shows_empty(place);
  // A return from the place resets the count too, whatever its cluster is. Two cones that stand
  // 0.5 m apart can make one cluster, and then one of them has no detection. To keep the cost
  // low, look for a return only when there is a count to reset.
  if ((empty || empty_scans > 0) && has_return(place)) {
    empty_scans = 0;
    return false;
  }
  if (empty) {
    ++empty_scans;
  }
  return empty && empty_scans >= config_.max_empty_scans;
}

bool DetectorCore::is_confirmed(const Candidate & candidate) const
{
  // Stacked scans repeat one return for the whole window. So the scan of the first sighting
  // must leave the stack before another sighting can confirm it.
  return config_.min_cone_sightings == 1 ||
         (candidate.cone[2] >= static_cast<double>(config_.min_cone_sightings) &&
          history_.front().first > candidate.first_ns);
}

void DetectorCore::add_cone(const lhr_perception_common::Cone & cone)
{
  cone_map.push_back(cone);
  cone_ids.push_back(next_id_++);
  evidence_.push_back({0, driven_});
}

void DetectorCore::erase_cone(std::size_t index)
{
  erase_at(cone_map, index);
  erase_at(cone_ids, index);
  erase_at(evidence_, index);
  erase_at(side_votes, index);
  erase_at(cone_sides, index);
  stable_sides_.erase(index);
}

void DetectorCore::clear()
{
  history_.clear();
  last_scan_ns.reset();
  cone_map.clear();
  cone_ids.clear();
  evidence_.clear();
  candidates_.clear();
  side_votes.clear();
  cone_sides.clear();
  stable_sides_ = lhr_perception_common::StableSideLabels(confirmations(config_));
  last_side_pose_.reset();
}

bool DetectorCore::observe_odometry(const OdometrySample & sample)
{
  // One bad message is no jump. The next good one is compared with the last good one.
  const std::array values{sample.x, sample.y, sample.yaw, sample.speed, sample.yaw_rate};
  if (!std::all_of(
        values.begin(), values.end(), [](double value) { return std::isfinite(value); })) {
    return false;
  }
  const auto last = std::exchange(last_odometry_, sample);
  if (!last) {
    return false;
  }
  const double elapsed = std::clamp(
    (static_cast<double>(sample.stamp_ns) - static_cast<double>(last->stamp_ns)) * 1e-9, 0.0,
    kMaxOdometryGapSec);
  const double moved = std::hypot(sample.x - last->x, sample.y - last->y);
  const double turned = std::abs(std::remainder(sample.yaw - last->yaw, 2.0 * std::numbers::pi));
  const double speed = std::max(std::abs(sample.speed), std::abs(last->speed));
  const double yaw_rate = std::max(std::abs(sample.yaw_rate), std::abs(last->yaw_rate));
  const bool jumped =
    moved > speed * elapsed + kJumpDistance || turned > yaw_rate * elapsed + kJumpTurn;
  if (jumped) {
    clear();
  }
  return jumped;
}

bool DetectorCore::observe_mission(std::string_view state)
{
  const bool reset = state == "OFF" && !mission_state_.empty() && mission_state_ != "OFF";
  mission_state_ = state;
  if (reset) {
    clear();
  }
  return reset;
}

bool DetectorCore::observe_selection(std::string_view mission)
{
  // The first message only says what was selected before this node started.
  const bool selected = selected_mission_ && *selected_mission_ != mission && !mission.empty();
  selected_mission_ = mission;
  if (selected) {
    clear();
  }
  return selected;
}

std::vector<Point> DetectorCore::stack_scan(std::int64_t stamp_ns, std::vector<Point> points)
{
  if (last_scan_ns && stamp_ns < *last_scan_ns) {
    clear();
  }
  if (last_scan_ns == stamp_ns) {
    history_.pop_back();
  }
  last_scan_ns = stamp_ns;
  history_.emplace_back(stamp_ns, std::move(points));
  const auto window = static_cast<std::int64_t>(config_.stack_window_sec * 1e9);
  while (history_.size() > static_cast<std::size_t>(config_.stack_max_frames) ||
         (history_.size() > 1 && stamp_ns >= std::numeric_limits<std::int64_t>::min() + window &&
          history_.front().first <= stamp_ns - window)) {
    history_.pop_front();
  }
  std::size_t total = 0;
  for (const auto & frame : std::views::values(history_)) {
    total += frame.size();
  }
  std::vector<Point> out;
  out.reserve(total);
  for (const auto & frame : std::views::values(history_)) {
    out.insert(out.end(), frame.begin(), frame.end());
  }
  return out;
}

std::vector<std::vector<Point>> DetectorCore::cluster(const std::vector<Point> & points) const
{
  if (points.empty() || static_cast<std::int64_t>(points.size()) < config_.min_cluster_points) {
    return {};
  }
  const std::size_t count = points.size();
  std::vector<std::size_t> parents(count);
  std::iota(parents.begin(), parents.end(), 0);
  const auto root = [&parents](std::size_t index) {
    while (parents[index] != index) {
      parents[index] = parents[parents[index]];
      index = parents[index];
    }
    return index;
  };
  const auto join = [&parents, &root](std::size_t a, std::size_t b) {
    a = root(a);
    b = root(b);
    parents[std::max(a, b)] = std::min(a, b);
  };
  const double radius = std::abs(config_.cluster_radius);
  const double radius_sq = radius * radius;
  const auto linked = [&points, radius_sq](std::size_t a, std::size_t b) {
    const double dx = points[a][0] - points[b][0];
    const double dy = points[a][1] - points[b][1];
    return dx * dx + dy * dy <= radius_sq;
  };
  // A cell is smaller than r/sqrt(2), so its points form one component.
  const double cell = radius / std::numbers::sqrt2 * (1.0 - 1e-9);
  using Cell = std::pair<std::int64_t, std::int64_t>;
  std::map<Cell, std::vector<std::size_t>> cells;
  bool grid_ok = std::isfinite(cell) && cell > 0.0;
  for (std::size_t i = 0; grid_ok && i < count; ++i) {
    const double x = std::floor(points[i][0] / cell);
    const double y = std::floor(points[i][1] / cell);
    grid_ok = std::isfinite(x) && std::isfinite(y) && std::abs(x) < 1e12 && std::abs(y) < 1e12;
    if (grid_ok) {
      cells[{static_cast<std::int64_t>(x), static_cast<std::int64_t>(y)}].push_back(i);
    }
  }
  if (grid_ok) {
    for (const auto & indices : std::views::values(cells)) {
      for (std::size_t index : indices) {
        join(indices.front(), index);
      }
    }
    for (const auto & [key, indices] : cells) {
      for (int dx = -2; dx <= 2; ++dx) {
        for (int dy = -2; dy <= 2; ++dy) {
          const Cell next{key.first + dx, key.second + dy};
          if (next <= key) {
            continue;
          }
          const auto found = cells.find(next);
          if (found == cells.end() || root(indices.front()) == root(found->second.front())) {
            continue;
          }
          bool connected = false;
          for (std::size_t a : indices) {
            for (std::size_t b : found->second) {
              if (linked(a, b)) {
                join(a, b);
                connected = true;
                break;
              }
            }
            if (connected) {
              break;
            }
          }
        }
      }
    }
  } else {
    // Zero radius and extreme coordinates retain exact pairwise semantics.
    for (std::size_t i = 0; i < count; ++i) {
      for (std::size_t j = i + 1; j < count; ++j) {
        if (root(i) != root(j) && linked(i, j)) {
          join(i, j);
        }
      }
    }
  }
  std::map<std::size_t, std::vector<Point>> groups;
  for (std::size_t i = 0; i < count; ++i) {
    groups[root(i)].push_back(points[i]);
  }
  std::vector<std::vector<Point>> out;
  for (auto & group : std::views::values(groups)) {
    if (static_cast<std::int64_t>(group.size()) >= config_.min_cluster_points) {
      out.push_back(std::move(group));
    }
  }
  return out;
}

bool DetectorCore::is_cone(const std::vector<Point> & points) const
{
  if (points.empty() || static_cast<std::int64_t>(points.size()) > config_.max_cluster_points) {
    return false;
  }
  Point low = points.front();
  Point high = low;
  for (const auto & point : points) {
    for (std::size_t i = 0; i < 2; ++i) {
      low[i] = std::min(low[i], point[i]);
      high[i] = std::max(high[i], point[i]);
    }
  }
  return high[0] - low[0] <= config_.max_cluster_extent &&
         high[1] - low[1] <= config_.max_cluster_extent;
}

void DetectorCore::update_side_classification(const lhr_perception_common::Pose2D & pose)
{
  if (!config_.classify_sides) {
    cone_sides.assign(cone_map.size(), 0);
    return;
  }
  side_votes.resize(cone_map.size(), 0.0);
  cone_sides = stable_sides_.labels(cone_map.size());
  if (!last_side_pose_) {
    last_side_pose_ = pose;
    return;
  }
  const double travelled = std::hypot(pose.x - last_side_pose_->x, pose.y - last_side_pose_->y);
  if (pose.stamp_ns <= last_side_pose_->stamp_ns || travelled < config_.side_update_distance) {
    return;
  }
  last_side_pose_ = pose;
  // An optional from the start, so classify_cone_sides takes it without a copy.
  std::optional<std::vector<double>> observations(std::in_place);
  observations->reserve(cone_map.size());
  for (const auto & entry : cone_map) {
    observations->push_back(lhr_perception_common::vehicle_relative_side_vote(
      entry[0], entry[1], pose, config_.min_range, config_.side_vote_max_range,
      config_.side_vote_max_forward, config_.side_vote_max_lateral, config_.side_vote_deadband));
  }
  if (std::none_of(observations->begin(), observations->end(), [](double v) { return v != 0.0; })) {
    cone_sides = stable_sides_.update(std::vector<int>(cone_map.size(), 0));
    return;
  }
  for (std::size_t i = 0; i < observations->size(); ++i) {
    if ((*observations)[i] != 0.0) {
      side_votes[i] = 0.5 * side_votes[i] + (*observations)[i];
    }
  }
  cone_sides = stable_sides_.update(lhr_perception_common::classify_cone_sides(
    cone_map, side_votes, config_.boundary_link_distance, config_.boundary_gap_distance,
    config_.boundary_gap_angle_deg * (std::numbers::pi / 180.0), observations));
}
}  // namespace lhr_lidar_cone_detector
