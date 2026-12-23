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
// base moves at a constant rate, in a line and about one rotation axis, as deskew_to_map in the
// Python node.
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
  // The period that Python's create_timer truncates to integer nanoseconds.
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
    // NumPy compares float32 z with the limits rounded to float32, so this does too.
    if (
      sensor_heights_ && (!(xyz[i + 2] > static_cast<float>(config_.ground_z_min)) ||
                          !(xyz[i + 2] < static_cast<float>(config_.ground_z_max)))) {
      continue;
    }
    base_.push_back(transform_point(point, sensor_to_base));
    base_times_ns_.push_back(times.empty() ? 0.0 : times[i / 3]);
  }
  const double sensor_x = sensor_to_base.translation().x();
  const double sensor_y = sensor_to_base.translation().y();
  // The constructor allows the plane only with base_link heights.
  const bool plane = config_.ground_model == "plane";
  if (plane) {
    last_ground = fit_ground_plane(
      base_, sensor_x, sensor_y, config_.ground_fit,
      {config_.car_x_min, config_.car_x_max, config_.car_half_width});
    ++ground_frames;
    if (!last_ground->valid()) {
      ++ground_fallbacks;
    }
  }
  const bool use_plane = plane && last_ground->valid();
  const double scale = use_plane ? last_ground->scale() : 0.0;
  // Read the optional once, out of the loop. clang-tidy's optional check loses it in the loop.
  const GroundPlane * ground = use_plane ? &*last_ground : nullptr;
  // The filters work in base_link at each point's own time, where the car box and the ground
  // do not move.
  std::vector<Point> mapped;
  mapped.reserve(base_.size());
  auto time_ns = base_times_ns_.cbegin();
  for (const Point & point : base_) {
    const double point_time_ns = *time_ns++;
    if (!sensor_heights_) {
      const double z = ground != nullptr ? ground->height_above(point, scale) : point[2];
      if (!(z > config_.ground_z_min) || !(z < config_.ground_z_max)) {
        continue;
      }
    }
    if (
      point[0] > config_.car_x_min && point[0] < config_.car_x_max &&
      point[1] > -config_.car_half_width && point[1] < config_.car_half_width) {
      continue;
    }
    const double dx = point[0] - sensor_x;
    const double dy = point[1] - sensor_y;
    const double distance = std::sqrt(dx * dx + dy * dy);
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
  const int added =
    lhr_perception_common::update_cone_map(detections, cone_map, config_.dedup_radius);
  const double yaw = std::atan2(base_to_map(1, 0), base_to_map(0, 0));
  update_side_classification(
    {stamp_ns, base_to_map.translation().x(), base_to_map.translation().y(), yaw});
  return added;
}

std::vector<Point> DetectorCore::stack_scan(std::int64_t stamp_ns, std::vector<Point> points)
{
  if (last_scan_ns && stamp_ns < *last_scan_ns) {
    history_.clear();
    cone_map.clear();
    side_votes.clear();
    cone_sides.clear();
    stable_sides_ = lhr_perception_common::StableSideLabels(confirmations(config_));
    last_side_pose_.reset();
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
