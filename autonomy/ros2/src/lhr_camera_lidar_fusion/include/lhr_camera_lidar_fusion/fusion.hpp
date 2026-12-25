#pragma once

#include <Eigen/Core>
#include <array>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <functional>
#include <memory>
#include <optional>
#include <set>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_camera_lidar_fusion/geometry.hpp"
#include "lhr_perception_common/cone_color.hpp"

// The logic of the camera_lidar_fusion node. It gives the LiDAR cones the colors that the
// camera sees, and it never changes a position. An image votes only with its own CameraInfo and
// the transform at its own stamp. The LiDAR map is always published, with or without a camera.
// The shell converts messages, owns TF and publishes what the core decides.
namespace lhr_camera_lidar_fusion
{

// Queued inputs older than this behind the newest stamp are dropped.
inline constexpr std::int64_t kHistoryNs = 2'000'000'000;
inline constexpr std::size_t kMaxImages = 60;
inline constexpr std::size_t kMaxInfos = 60;
inline constexpr std::size_t kMaxMaps = 30;
// visualization_msgs/Marker actions.
inline constexpr std::int32_t kMarkerAdd = 0;
inline constexpr std::int32_t kMarkerDelete = 2;
inline constexpr std::int32_t kMarkerDeleteAll = 3;

// One marker of a /lhr/sensor/cones_detected message.
struct MapMarker
{
  ConeId id = 0;
  std::string ns;
  std::int32_t action = kMarkerAdd;
  std::int64_t stamp_ns = 0;
  std::string frame_id;
  Point3 position{};
};

// An image the core queues without a copy. owner keeps view's bytes alive.
struct CameraImage
{
  std::int64_t stamp_ns = 0;
  std::string frame_id;
  lhr_perception_common::ImageView view;
  std::shared_ptr<const void> owner;
};

struct CameraInfo
{
  std::int64_t stamp_ns = 0;
  std::string frame_id;
  CameraCalibration calibration;
};

// One output marker: a copy of the source marker at source_index, with ns and color changed.
struct ConeMarker
{
  ConeId id = 0;
  std::string ns;
  std::size_t source_index = 0;
};

using MarkerKey = std::pair<std::string, ConeId>;

// One published MarkerArray, after its leading DELETEALL. Every DELETE and the DELETEALL
// carry the stamp of the first add's source marker, or the current time if adds is empty.
// The DELETEALL keeps a zero stamp if the snapshot has no markers.
struct Snapshot
{
  std::vector<MarkerKey> deletions;
  std::vector<ConeMarker> adds;
};

struct Publication
{
  bool classified = false;  // /lhr/perception/cones_classified, else cones_fused
  Snapshot snapshot;
};

struct Outputs
{
  std::vector<Publication> publications;
  // The shell logs each one. One throttle of 5 s covers them all.
  std::vector<std::string> warnings;
  // The cones that on_map dropped for a NaN or an infinite position (#564). The shell logs
  // the count through its own throttle, so another warning cannot hide it.
  std::size_t dropped_cones = 0;
  // The core reset: the shell clears its TF buffer. No lookup follows in the same call.
  bool reset = false;
  // on_map kept the message: later adds index into its markers.
  bool accepted_map = false;
};

// The lookup throws this for a TF error. The core warns and tries the next image. The image
// stays in its queue, so a transform that comes later still finds it.
class TransformUnavailable : public std::runtime_error
{
public:
  using std::runtime_error::runtime_error;
};

// Returns the map to optical-frame matrix at stamp_ns, or throws TransformUnavailable or
// std::invalid_argument.
using TransformLookup =
  std::function<Eigen::Matrix4d(const std::string & optical_frame, std::int64_t stamp_ns)>;
// Compares every field of two markers of the message.
using MarkersEqual = std::function<bool(std::size_t, std::size_t)>;

// The RGB of an output namespace. Throws std::out_of_range if unknown.
std::array<double, 3> marker_color(const std::string & ns);

class FusionCore
{
public:
  struct CurrentCone
  {
    ConeId id = 0;
    std::string ns;
    std::size_t source_index = 0;
    Point3 position{};
  };
  struct MapEntry
  {
    std::int64_t stamp_ns = 0;
    ConePositions positions;
    Generations generations;
  };

  // Validates the settings, then the colors. Throws std::invalid_argument.
  FusionCore(FusionConfig config, std::int64_t now_ns);

  const FusionConfig & config() const { return config_; }
  // Drops each cone with a NaN or an infinite position. If no cone is left, the last map and
  // its stamp stay.
  Outputs on_map(
    const std::vector<MapMarker> & markers, const MarkersEqual & equal, std::int64_t now_ns);
  Outputs on_image(CameraImage image);
  void on_info(CameraInfo info);
  Outputs process(std::int64_t now_ns, const TransformLookup & lookup);
  Snapshot output_snapshot(bool classified, std::int64_t now_ns) const;
  Outputs publish_map(std::int64_t now_ns);

  const std::deque<CameraImage> & images() const { return images_; }
  const std::deque<CameraInfo> & infos() const { return infos_; }
  const std::deque<MapEntry> & map_history() const { return map_history_; }
  const std::vector<CurrentCone> & current_map() const { return current_map_; }
  const ColorEvidence & evidence() const { return evidence_; }
  std::int64_t processed_stamp() const { return processed_stamp_; }
  std::int64_t last_image_stamp() const { return last_image_stamp_; }
  std::int64_t last_map_stamp() const { return last_map_stamp_; }
  std::int64_t newest_stamp() const { return newest_stamp_; }
  std::int64_t last_clock() const { return last_clock_; }

  // The keys of the last published ADD markers. The next output deletes the ones that ended.
  std::set<MarkerKey> published_keys;
  std::set<MarkerKey> classified_keys;

private:
  ColorEvidence new_evidence() const;
  void reset(std::int64_t now_ns, Outputs & outputs);
  void prune(std::int64_t stamp_ns);
  void publish_map(std::int64_t now_ns, Outputs & outputs);
  void publish_classified(std::int64_t now_ns, Outputs & outputs);

  FusionConfig config_;
  std::deque<CameraImage> images_;
  std::deque<CameraInfo> infos_;
  std::deque<MapEntry> map_history_;
  std::vector<CurrentCone> current_map_;
  ColorEvidence evidence_;
  std::int64_t last_image_stamp_ = 0;
  std::int64_t last_map_stamp_ = 0;
  std::int64_t processed_stamp_ = 0;
  std::int64_t newest_stamp_ = 0;
  std::int64_t last_clock_ = 0;
};

}  // namespace lhr_camera_lidar_fusion
