#include "lhr_camera_lidar_fusion/fusion.hpp"

#include <algorithm>
#include <cmath>
#include <iterator>
#include <map>
#include <ranges>
#include <stdexcept>
#include <string_view>
#include <utility>

namespace lhr_camera_lidar_fusion
{
namespace
{

FusionConfig validated(FusionConfig config)
{
  validate_settings(config);
  lhr_perception_common::validate_color_config(config.thresholds, config.min_region_area);
  return config;
}

template <typename Entry>
void push_bounded(std::deque<Entry> & queue, Entry entry, std::size_t limit)
{
  queue.push_back(std::move(entry));
  if (queue.size() > limit) {
    queue.pop_front();
  }
}

template <typename Entry>
void keep_from(std::deque<Entry> & queue, std::int64_t oldest)
{
  std::erase_if(queue, [oldest](const Entry & entry) { return entry.stamp_ns < oldest; });
}

bool is_lidar_namespace(const std::string & ns)
{
  return ns == "cones" || ns == "left_cones" || ns == "right_cones";
}

// Reports no dropped cones: the rejection covers the whole snapshot.
Outputs rejected_map()
{
  Outputs outputs;
  outputs.warnings.emplace_back("Rejecting malformed LiDAR map snapshot");
  return outputs;
}

}  // namespace

std::array<double, 3> marker_color(const std::string & ns)
{
  constexpr std::array<std::pair<std::string_view, std::array<double, 3>>, 7> kColors{{
    {"blue_cones", {0., .3, 1.}},
    {"left_cones", {0., .3, 1.}},
    {"yellow_cones", {1., 1., 0.}},
    {"right_cones", {1., 1., 0.}},
    {"orange_cones", {1., .5, 0.}},
    {"unknown_cones", {.5, .5, .5}},
    {"cones", {.5, .5, .5}},
  }};
  for (const auto & [name, color] : kColors) {
    if (name == ns) {
      return color;
    }
  }
  throw std::out_of_range("No marker color for namespace " + ns);
}

FusionCore::FusionCore(FusionConfig config, std::int64_t now_ns)
: config_(validated(std::move(config))), evidence_(new_evidence()), last_clock_(now_ns)
{
}

ColorEvidence FusionCore::new_evidence() const
{
  return {
    config_.vote_window, config_.min_color_votes, config_.min_color_fraction,
    config_.id_reset_distance_m};
}

void FusionCore::reset(std::int64_t now_ns, Outputs & outputs)
{
  // Replayed timestamps must not resolve to poses from the old run. The shell clears its TF
  // buffer, which keeps the static rig chain.
  outputs.reset = true;
  images_.clear();
  infos_.clear();
  map_history_.clear();
  current_map_.clear();
  evidence_ = new_evidence();
  last_image_stamp_ = last_map_stamp_ = processed_stamp_ = 0;
  newest_stamp_ = 0;
  publish_map(now_ns, outputs);
}

void FusionCore::prune(std::int64_t stamp_ns)
{
  newest_stamp_ = std::max(stamp_ns, newest_stamp_);
  const std::int64_t oldest = newest_stamp_ - kHistoryNs;
  keep_from(images_, oldest);
  keep_from(infos_, oldest);
  keep_from(map_history_, oldest);
}

Outputs FusionCore::on_map(
  const std::vector<MapMarker> & markers, const MarkersEqual & equal, std::int64_t now_ns)
{
  Outputs outputs;
  if (markers.empty() || std::any_of(markers.begin(), markers.end(), [](const MapMarker & marker) {
        return marker.action == kMarkerDeleteAll;
      })) {
    reset(now_ns, outputs);
    return outputs;
  }
  std::vector<std::size_t> adds;
  for (std::size_t index = 0; index < markers.size(); ++index) {
    if (markers[index].action == kMarkerAdd && is_lidar_namespace(markers[index].ns)) {
      adds.push_back(index);
    }
  }
  if (adds.empty()) {
    outputs.warnings.emplace_back("Fusion expects a complete LiDAR map snapshot");
    return outputs;
  }
  const std::int64_t stamp = markers[adds.front()].stamp_ns;
  std::vector<CurrentCone> current;
  std::map<ConeId, std::size_t> slots;
  for (const auto index : adds) {
    const auto & marker = markers[index];
    if (stamp <= 0 || marker.stamp_ns != stamp || marker.frame_id != "map") {
      return rejected_map();
    }
    if (!std::all_of(marker.position.begin(), marker.position.end(), [](double v) {
          return std::isfinite(v);
        })) {
      // One bad cone must not stop the planner's cone topic (#564).
      ++outputs.dropped_cones;
      continue;
    }
    const auto slot = slots.find(marker.id);
    if (slot == slots.end()) {
      slots.emplace(marker.id, current.size());
      current.push_back({marker.id, marker.ns, index, marker.position});
    } else if (equal(current[slot->second].source_index, index)) {
      // Equal markers are one cone. It keeps its place in the order and takes the last marker.
      current[slot->second].source_index = index;
    } else {
      return rejected_map();
    }
  }
  if (current.empty()) {
    // Not an empty map: the cones exist, but nothing says where. Keep the last map.
    // Its stamp stops, so safety_node can see it is stale.
    return outputs;
  }
  if (stamp < last_map_stamp_) {
    reset(now_ns, outputs);
  }
  last_map_stamp_ = stamp;
  current_map_ = std::move(current);
  outputs.accepted_map = true;
  ConePositions positions;
  positions.reserve(current_map_.size());
  for (const auto & cone : current_map_) {
    positions.emplace_back(cone.id, cone.position);
  }
  auto generations = evidence_.update_map(positions);
  push_bounded(
    map_history_, MapEntry{stamp, std::move(positions), std::move(generations)}, kMaxMaps);
  prune(stamp);
  publish_map(now_ns, outputs);
  return outputs;
}

Outputs FusionCore::on_image(CameraImage image)
{
  Outputs outputs;
  const std::int64_t stamp = image.stamp_ns;
  if (stamp <= 0 || image.frame_id.empty()) {
    outputs.warnings.emplace_back("Fusion requires positive image stamps and an optical frame");
    return outputs;
  }
  if (stamp < last_image_stamp_) {
    // A late image is not evidence that the map or ROS clock restarted.
    return outputs;
  }
  last_image_stamp_ = stamp;
  if (stamp > processed_stamp_) {
    push_bounded(images_, std::move(image), kMaxImages);
    prune(stamp);
  }
  return outputs;
}

void FusionCore::on_info(CameraInfo info)
{
  const std::int64_t stamp = info.stamp_ns;
  if (stamp > 0) {
    push_bounded(infos_, std::move(info), kMaxInfos);
    prune(stamp);
  }
}

Outputs FusionCore::process(std::int64_t now_ns, const TransformLookup & lookup)
{
  Outputs outputs;
  if (now_ns < last_clock_) {
    reset(now_ns, outputs);
  }
  last_clock_ = now_ns;
  prune(now_ns);
  const double map_max_age_ns = config_.map_max_age_sec * 1e9;
  for (const auto & image : std::views::reverse(images_)) {
    const std::int64_t stamp = image.stamp_ns;
    if (stamp <= processed_stamp_) {
      continue;
    }
    const auto info = std::find_if(infos_.rbegin(), infos_.rend(), [&](const CameraInfo & entry) {
      return entry.stamp_ns == stamp && entry.frame_id == image.frame_id &&
             entry.calibration.width == image.view.width &&
             entry.calibration.height == image.view.height;
    });
    const auto snapshot =
      std::find_if(map_history_.rbegin(), map_history_.rend(), [&](const MapEntry & entry) {
        const std::int64_t age = stamp - entry.stamp_ns;
        return age >= 0 && at_most(age, map_max_age_ns);
      });
    if (info == infos_.rend() || snapshot == map_history_.rend()) {
      continue;
    }
    Pixels pixels;
    std::vector<lhr_perception_common::ColorRegion> regions;
    try {
      validate_calibration(info->calibration);
      const Eigen::Matrix4d transform = lookup(image.frame_id, stamp);
      pixels = project_cones(
        snapshot->positions, transform, info->calibration, config_.sample_height_m,
        config_.max_color_range_m);
      regions = lhr_perception_common::classify_regions(
        image.view, config_.thresholds, config_.min_region_area);
    } catch (const std::invalid_argument & error) {
      outputs.warnings.emplace_back(error.what());
      continue;
    } catch (const TransformUnavailable & error) {
      outputs.warnings.emplace_back(error.what());
      continue;
    }
    const auto colors = associate_regions(pixels, regions, config_.pixel_margin);
    evidence_.observe(colors, stamp, snapshot->generations);
    processed_stamp_ = stamp;
    keep_from(images_, stamp + 1);
    publish_map(now_ns, outputs);
    return outputs;
  }
  // Camera loss must update the latched fallback even if LiDAR is idle.
  publish_classified(now_ns, outputs);
  return outputs;
}

Snapshot FusionCore::output_snapshot(bool classified, std::int64_t now_ns) const
{
  Snapshot snapshot;
  std::vector<std::string> namespaces;
  namespaces.reserve(current_map_.size());
  if (classified) {
    const auto labels = evidence_.visible_labels(now_ns, config_.camera_max_age_sec * 1e9);
    for (const auto & cone : current_map_) {
      const auto label = labels.find(cone.id);
      namespaces.push_back(resolve_cone_namespace(
        label == labels.end() ? std::nullopt : std::optional<std::string>(label->second), cone.ns));
    }
  } else {
    const auto labels = evidence_.labels();
    for (const auto & cone : current_map_) {
      const auto & label = labels.at(cone.id);
      namespaces.push_back((label && !label->empty() ? *label : "unknown") + "_cones");
    }
  }
  std::set<MarkerKey> active;
  for (std::size_t i = 0; i < current_map_.size(); ++i) {
    active.emplace(namespaces[i], current_map_[i].id);
  }
  const auto & published = classified ? classified_keys : published_keys;
  std::set_difference(
    published.begin(), published.end(), active.begin(), active.end(),
    std::back_inserter(snapshot.deletions));
  for (std::size_t i = 0; i < current_map_.size(); ++i) {
    snapshot.adds.push_back({current_map_[i].id, namespaces[i], current_map_[i].source_index});
  }
  return snapshot;
}

Outputs FusionCore::publish_map(std::int64_t now_ns)
{
  Outputs outputs;
  publish_map(now_ns, outputs);
  return outputs;
}

void FusionCore::publish_map(std::int64_t now_ns, Outputs & outputs)
{
  auto snapshot = output_snapshot(false, now_ns);
  published_keys.clear();
  for (const auto & add : snapshot.adds) {
    published_keys.emplace(add.ns, add.id);
  }
  outputs.publications.push_back({false, std::move(snapshot)});
  publish_classified(now_ns, outputs);
}

void FusionCore::publish_classified(std::int64_t now_ns, Outputs & outputs)
{
  auto snapshot = output_snapshot(true, now_ns);
  classified_keys.clear();
  for (const auto & add : snapshot.adds) {
    classified_keys.emplace(add.ns, add.id);
  }
  outputs.publications.push_back({true, std::move(snapshot)});
}

}  // namespace lhr_camera_lidar_fusion
