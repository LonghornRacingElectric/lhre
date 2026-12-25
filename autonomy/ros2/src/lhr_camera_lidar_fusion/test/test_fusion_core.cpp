#include <gtest/gtest.h>

#include <Eigen/Core>
#include <array>
#include <cstdint>
#include <limits>
#include <map>
#include <memory>
#include <opencv2/core.hpp>
#include <optional>
#include <set>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_camera_lidar_fusion/fusion.hpp"

namespace lhr_camera_lidar_fusion
{
namespace
{

// libopencv and libtbb are not built with TSan, so TSan cannot see TBB join
// its workers and reports false races inside OpenCV. One OpenCV thread keeps
// the work on the test thread, so TSan checks only our code. Production keeps
// OpenCV's thread pool.
class OpenCvOnTestThread : public ::testing::Environment
{
public:
  void SetUp() override { cv::setNumThreads(1); }
};

// gtest takes ownership of the environment.
const auto * const kOpenCvOnTestThread =
  ::testing::AddGlobalTestEnvironment(new OpenCvOnTestThread);

constexpr std::int64_t kSec = 1'000'000'000;
constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
constexpr double kInf = std::numeric_limits<double>::infinity();
using Rgb = std::array<std::uint8_t, 3>;
constexpr Rgb kBlue{0, 0, 255};
constexpr Rgb kYellow{255, 255, 0};
constexpr Rgb kOrange{255, 100, 0};

// A planar map. Its displayed side must not become a camera color.
std::vector<MapMarker> snapshot(
  std::int64_t stamp = 10 * kSec, const std::string & ns = "left_cones", double x = 0.,
  ConeId id = 7)
{
  return {{id, ns, kMarkerAdd, stamp, "map", {x, 0., 5.}}};
}

// A snapshot with one marker for each (ID, x).
std::vector<MapMarker> cones(
  const std::vector<std::pair<ConeId, double>> & places, std::int64_t stamp)
{
  std::vector<MapMarker> markers;
  for (const auto & [id, x] : places) {
    markers.push_back(snapshot(stamp, "left_cones", x, id)[0]);
  }
  return markers;
}

// Marker equality on the fields the core sees, as the shell compares whole messages.
MarkersEqual equal_in(const std::vector<MapMarker> & markers)
{
  return [&markers](std::size_t a, std::size_t b) {
    const auto & p = markers[a];
    const auto & q = markers[b];
    return p.id == q.id && p.ns == q.ns && p.action == q.action && p.stamp_ns == q.stamp_ns &&
           p.frame_id == q.frame_id && p.position == q.position;
  };
}

CameraCalibration ideal()
{
  CameraCalibration info;
  info.width = 100;
  info.height = 80;
  info.p = {100., 0., 50., 0., 0., 100., 40., 0., 0., 0., 1., 0.};
  info.r = {1., 0., 0., 0., 1., 0., 0., 0., 1.};
  info.d = std::vector<double>(5, 0.);
  return info;
}

CameraInfo info_at(std::int64_t stamp) { return {stamp, "camera_optical", ideal()}; }

// The ideal camera's image with a colored patch at the center.
CameraImage image_at(std::int64_t stamp, Rgb color = kBlue)
{
  auto bytes = std::make_shared<std::vector<std::uint8_t>>(80U * 300U, 0U);
  for (std::size_t row = 35; row < 51; ++row) {
    for (std::size_t column = 45; column < 56; ++column) {
      for (std::size_t channel = 0; channel < 3; ++channel) {
        (*bytes)[row * 300U + column * 3U + channel] = color[channel];
      }
    }
  }
  return {stamp, "camera_optical", {*bytes, 100, 80, 300, "rgb8"}, bytes};
}

// A TF buffer holding map-to-optical transforms at exact stamps only.
struct Transforms
{
  std::map<std::int64_t, Eigen::Matrix4d> at;
  std::vector<std::int64_t> asked;

  void insert(std::int64_t stamp, double x = 0.)
  {
    Eigen::Matrix4d matrix = Eigen::Matrix4d::Identity();
    matrix(0, 3) = x;
    at[stamp] = matrix;
  }

  TransformLookup lookup()
  {
    return [this](const std::string & frame, std::int64_t stamp) {
      asked.push_back(stamp);
      const auto found = at.find(stamp);
      if (frame != "camera_optical" || found == at.end()) {
        throw TransformUnavailable("no transform at " + std::to_string(stamp));
      }
      return found->second;
    };
  }
};

class FusionCoreTest : public ::testing::Test
{
protected:
  Outputs map(std::vector<MapMarker> markers, std::int64_t now = 0)
  {
    maps_.push_back(std::move(markers));
    return core_.on_map(maps_.back(), equal_in(maps_.back()), now);
  }

  // Feed one independent image and run one fusion tick.
  Outputs observe(std::int64_t stamp, Rgb color = kBlue, bool tf = true, std::int64_t now = 0)
  {
    map(snapshot(stamp));
    core_.on_info(info_at(stamp));
    core_.on_image(image_at(stamp, color));
    if (tf) {
      tf_.insert(stamp);
    }
    return core_.process(now, tf_.lookup());
  }

  std::string fused_ns() const { return core_.output_snapshot(false, 0).adds.back().ns; }
  std::string classified_ns(std::int64_t now) const
  {
    return core_.output_snapshot(true, now).adds.back().ns;
  }
  std::optional<std::string> label(ConeId id) const { return core_.evidence().labels().at(id); }
  void restart()
  {
    core_ = FusionCore(FusionConfig{}, 0);
    tf_ = Transforms{};
  }

  FusionCore core_{FusionConfig{}, 0};
  Transforms tf_;
  std::vector<std::vector<MapMarker>> maps_;
};

TEST_F(FusionCoreTest, MapWithoutCameraIsUnknownAndKeepsIdAndSource)
{
  const auto outputs = map(snapshot());
  EXPECT_TRUE(outputs.accepted_map);
  ASSERT_EQ(outputs.publications.size(), 2U);
  EXPECT_FALSE(outputs.publications[0].classified);
  EXPECT_TRUE(outputs.publications[1].classified);
  const auto & fused = outputs.publications[0].snapshot;
  EXPECT_TRUE(fused.deletions.empty());
  ASSERT_EQ(fused.adds.size(), 1U);
  EXPECT_EQ(fused.adds[0].id, 7);
  EXPECT_EQ(fused.adds[0].ns, "unknown_cones");
  EXPECT_EQ(fused.adds[0].source_index, 0U);
  EXPECT_EQ(outputs.publications[1].snapshot.adds[0].ns, "left_cones");
  EXPECT_EQ(core_.published_keys, (std::set<MarkerKey>{{"unknown_cones", 7}}));
  EXPECT_EQ(core_.classified_keys, (std::set<MarkerKey>{{"left_cones", 7}}));
}

TEST_F(FusionCoreTest, ColorsConfirmFromThreeImagesAndMissingCameraKeepsMap)
{
  for (const std::int64_t stamp : {10, 11, 12}) {
    observe(stamp * kSec);
  }
  EXPECT_EQ(fused_ns(), "blue_cones");
  core_.on_info(info_at(12 * kSec));
  core_.on_image(image_at(12 * kSec, kYellow));
  core_.process(0, tf_.lookup());
  EXPECT_EQ(fused_ns(), "blue_cones");
  map(snapshot(13 * kSec));
  EXPECT_EQ(fused_ns(), "blue_cones");
}

TEST_F(FusionCoreTest, PendingImageRetriesTfButNeverUsesLatestPose)
{
  const auto outputs = observe(10 * kSec, kBlue, false);
  EXPECT_EQ(core_.processed_stamp(), 0);
  EXPECT_EQ(outputs.warnings, std::vector<std::string>{"no transform at 10000000000"});
  tf_.insert(11 * kSec, 10.);
  core_.process(0, tf_.lookup());
  EXPECT_EQ(core_.processed_stamp(), 0);
  tf_.insert(10 * kSec);
  core_.process(0, tf_.lookup());
  EXPECT_EQ(core_.processed_stamp(), 10 * kSec);
  EXPECT_TRUE(core_.images().empty());
}

TEST_F(FusionCoreTest, IncompatibleCameraInfoNeverVotes)
{
  for (int change = 0; change < 6; ++change) {
    FusionCore core(FusionConfig{}, 0);
    const auto markers = snapshot();
    core.on_map(markers, equal_in(markers), 0);
    auto info = info_at(10 * kSec);
    if (change == 0) {
      info.stamp_ns = 9 * kSec;
    } else if (change == 1) {
      info.frame_id = "other_camera";
    } else if (change == 2) {
      info.calibration.width = 99;
    } else if (change == 3) {
      info.calibration.height = 79;
    } else if (change == 4) {
      info.calibration.d = {.1, 0., 0., 0., 0.};
    } else {
      info.calibration.roi.x_offset = 1;
    }
    Transforms tf;
    tf.insert(10 * kSec);
    core.on_info(info);
    core.on_image(image_at(10 * kSec));
    const auto outputs = core.process(0, tf.lookup());
    EXPECT_EQ(core.evidence().labels().at(7), std::nullopt) << change;
    EXPECT_EQ(core.processed_stamp(), 0) << change;
    // Calibration fails before TF is asked.
    EXPECT_TRUE(tf.asked.empty()) << change;
    EXPECT_EQ(outputs.warnings.size(), change >= 4 ? 1U : 0U) << change;
  }
}

TEST_F(FusionCoreTest, FutureOrStaleMapCannotColorCurrentImage)
{
  map(snapshot(11 * kSec));
  tf_.insert(10 * kSec);
  core_.on_info(info_at(10 * kSec));
  core_.on_image(image_at(10 * kSec));
  core_.process(0, tf_.lookup());
  EXPECT_EQ(core_.processed_stamp(), 0);
  map(snapshot(12 * kSec));
  tf_.insert(13 * kSec);
  core_.on_info(info_at(13 * kSec));
  core_.on_image(image_at(13 * kSec));
  core_.process(0, tf_.lookup());
  EXPECT_EQ(core_.processed_stamp(), 0);
}

TEST_F(FusionCoreTest, MapAgeLimitIsInclusive)
{
  map(snapshot(10 * kSec));
  core_.on_info(info_at(10 * kSec + kSec / 2));
  core_.on_image(image_at(10 * kSec + kSec / 2));
  tf_.insert(10 * kSec + kSec / 2);
  core_.process(0, tf_.lookup());
  EXPECT_EQ(core_.processed_stamp(), 10 * kSec + kSec / 2);
}

TEST_F(FusionCoreTest, NamespaceTransitionsAndRemovalLeaveNoDuplicates)
{
  map(snapshot());
  core_.publish_map(0);
  auto moved = snapshot(11 * kSec, "right_cones");
  auto deletion = moved[0];
  deletion.ns = "left_cones";
  deletion.action = kMarkerDelete;
  moved.insert(moved.begin(), deletion);
  const auto outputs = map(moved);
  EXPECT_EQ(outputs.publications[0].snapshot.adds[0].source_index, 1U);
  EXPECT_EQ(label(7), std::nullopt);
  for (const std::int64_t stamp : {12, 13, 14}) {
    observe(stamp * kSec);
  }
  core_.published_keys = {{"unknown_cones", 7}};
  const auto output = core_.output_snapshot(false, 0);
  EXPECT_EQ(output.deletions, (std::vector<MarkerKey>{{"unknown_cones", 7}}));
  ASSERT_EQ(output.adds.size(), 1U);
  EXPECT_EQ(output.adds[0].ns, "blue_cones");
  map({});
  EXPECT_TRUE(core_.current_map().empty());
  EXPECT_TRUE(core_.evidence().labels().empty());
}

TEST_F(FusionCoreTest, DeletionsAreSortedByNamespaceThenId)
{
  core_.published_keys = {{"unknown_cones", 9}, {"blue_cones", 9}, {"blue_cones", 3}};
  const auto output = core_.output_snapshot(false, 0);
  EXPECT_EQ(
    output.deletions,
    (std::vector<MarkerKey>{{"blue_cones", 3}, {"blue_cones", 9}, {"unknown_cones", 9}}));
  EXPECT_TRUE(output.adds.empty());
}

TEST_F(FusionCoreTest, MalformedSnapshotsAreRejectedAtomically)
{
  map(snapshot());
  for (int change = 0; change < 4; ++change) {
    auto markers = snapshot(11 * kSec);
    auto second = markers[0];
    second.id = 8;
    if (change == 0) {
      second.id = 7;
      second.position[0] = 2.;
    } else if (change == 1) {
      second.frame_id = "base_link";
    } else if (change == 2) {
      second.stamp_ns = 12 * kSec;
    } else {
      markers[0].stamp_ns = second.stamp_ns = 0;
    }
    markers.push_back(second);
    const auto outputs = map(markers);
    EXPECT_EQ(outputs.warnings, std::vector<std::string>{"Rejecting malformed LiDAR map snapshot"});
    EXPECT_TRUE(outputs.publications.empty());
    EXPECT_FALSE(outputs.accepted_map);
    ASSERT_EQ(core_.current_map().size(), 1U) << change;
    EXPECT_EQ(core_.last_map_stamp(), 10 * kSec);
  }
}

// The IDs of a publication's adds, in order.
std::vector<ConeId> added(const Publication & publication)
{
  std::vector<ConeId> ids;
  for (const auto & add : publication.snapshot.adds) {
    ids.push_back(add.id);
  }
  return ids;
}

TEST_F(FusionCoreTest, OneNonFiniteConeDoesNotStopTheClassifiedMap)
{
  for (const std::size_t axis : {0U, 1U, 2U}) {
    for (const double value : {kNan, kInf, -kInf}) {
      SCOPED_TRACE(std::to_string(axis) + " " + std::to_string(value));
      restart();
      for (const std::int64_t stamp : {10, 11, 12}) {
        observe(stamp * kSec);
      }
      auto markers = cones({{7, 0.}, {8, 1.}, {9, 3.}}, 13 * kSec);
      markers[1].position.at(axis) = value;
      const auto outputs = map(markers);
      EXPECT_TRUE(outputs.accepted_map);
      EXPECT_EQ(outputs.dropped_cones, 1U);
      EXPECT_TRUE(outputs.warnings.empty());
      ASSERT_EQ(outputs.publications.size(), 2U);
      EXPECT_TRUE(outputs.publications[1].classified);
      EXPECT_EQ(added(outputs.publications[1]), (std::vector<ConeId>{7, 9}));
      // The shell copies the source marker at this index, so it must skip the bad one.
      EXPECT_EQ(outputs.publications[1].snapshot.adds[1].source_index, 2U);
      EXPECT_EQ(core_.last_map_stamp(), 13 * kSec);
      EXPECT_EQ(core_.map_history().back().positions.size(), 2U);
      EXPECT_EQ(label(7), "blue");
      EXPECT_EQ(core_.evidence().labels().count(8), 0U);
      // The cone comes back with its next finite position.
      const auto next = map(cones({{7, 0.}, {8, 1.}, {9, 3.}}, 14 * kSec));
      EXPECT_EQ(next.dropped_cones, 0U);
      EXPECT_EQ(added(next.publications[1]), (std::vector<ConeId>{7, 8, 9}));
    }
  }
}

TEST_F(FusionCoreTest, DroppedConeLosesItsColorVotes)
{
  for (const std::int64_t stamp : {10, 11, 12}) {
    observe(stamp * kSec);
  }
  EXPECT_EQ(label(7), "blue");
  EXPECT_EQ(map(cones({{7, kNan}, {9, 3.}}, 13 * kSec)).dropped_cones, 1U);
  map(cones({{7, 0.}, {9, 3.}}, 14 * kSec));
  EXPECT_EQ(label(7), std::nullopt);
  EXPECT_EQ(label(9), std::nullopt);
}

TEST_F(FusionCoreTest, ConeThatLeftTheLidarMapLosesItsColorVotes)
{
  // The detector drops a false cone with a DELETE marker, and keeps the other cone (#609).
  for (const std::int64_t stamp : {10, 11, 12}) {
    observe(stamp * kSec);
  }
  ASSERT_EQ(label(7), "blue");
  auto markers = cones({{9, 3.}, {7, 0.}}, 13 * kSec);
  markers.back().action = kMarkerDelete;
  EXPECT_TRUE(map(markers).accepted_map);
  EXPECT_FALSE(core_.evidence().labels().contains(7));
  EXPECT_EQ(core_.output_snapshot(false, 0).adds.size(), 1U);
  map(cones({{7, 0.}, {9, 3.}}, 14 * kSec));
  EXPECT_EQ(label(7), std::nullopt);
}

TEST_F(FusionCoreTest, NonFiniteRepeatOfAnIdKeepsItsFinitePosition)
{
  for (const std::size_t finite : {0U, 1U}) {
    SCOPED_TRACE(finite);
    restart();
    auto markers = cones({{7, kNan}, {7, kNan}}, 11 * kSec);
    markers.at(finite).position[0] = 2.;
    const auto outputs = map(markers);
    EXPECT_TRUE(outputs.accepted_map);
    EXPECT_EQ(outputs.dropped_cones, 1U);
    ASSERT_EQ(core_.current_map().size(), 1U);
    EXPECT_EQ(core_.current_map()[0].source_index, finite);
    EXPECT_EQ(core_.current_map()[0].position, (Point3{2., 0., 5.}));
  }
}

TEST_F(FusionCoreTest, SnapshotWithNoFiniteConeKeepsTheLastMapAndItsStamp)
{
  for (const std::int64_t stamp : {10, 11, 12}) {
    observe(stamp * kSec);
  }
  const auto history = core_.map_history().size();
  const auto outputs = map(cones({{7, kNan}, {8, kInf}}, 13 * kSec));
  EXPECT_EQ(outputs.dropped_cones, 2U);
  EXPECT_TRUE(outputs.warnings.empty());
  EXPECT_TRUE(outputs.publications.empty());
  // The shell must keep the message that the last map's source indices point into.
  EXPECT_FALSE(outputs.accepted_map);
  EXPECT_FALSE(outputs.reset);
  ASSERT_EQ(core_.current_map().size(), 1U);
  EXPECT_EQ(core_.current_map()[0].id, 7);
  EXPECT_EQ(core_.map_history().size(), history);
  EXPECT_EQ(label(7), "blue");
  // The map's stamp stands still, which is what PERCEPTION_STALE reads.
  EXPECT_EQ(core_.last_map_stamp(), 12 * kSec);
  // The same is true for a snapshot older than the last map: it cannot reset the core.
  EXPECT_FALSE(map(cones({{7, kNan}}, 1 * kSec)).reset);
  EXPECT_EQ(core_.last_map_stamp(), 12 * kSec);
  EXPECT_EQ(label(7), "blue");
}

TEST_F(FusionCoreTest, NonFiniteConeDoesNotHideAMalformedSnapshot)
{
  map(snapshot());
  auto wrong_frame = cones({{7, 0.}, {8, kNan}}, 11 * kSec);
  wrong_frame[1].frame_id = "base_link";
  auto wrong_stamp = cones({{8, kNan}, {7, 0.}}, 11 * kSec);
  wrong_stamp[1].stamp_ns = 12 * kSec;
  const auto two_places = cones({{9, kNan}, {7, 0.}, {7, 2.}}, 11 * kSec);
  for (const auto & markers : {wrong_frame, wrong_stamp, two_places}) {
    const auto outputs = map(markers);
    EXPECT_EQ(outputs.warnings, std::vector<std::string>{"Rejecting malformed LiDAR map snapshot"});
    EXPECT_EQ(outputs.dropped_cones, 0U);
    EXPECT_FALSE(outputs.accepted_map);
    ASSERT_EQ(core_.current_map().size(), 1U);
    EXPECT_EQ(core_.last_map_stamp(), 10 * kSec);
  }
}

TEST_F(FusionCoreTest, IdenticalDuplicatesAreKeptOnceAndOtherMarkersIgnored)
{
  auto markers = snapshot(11 * kSec);
  markers.push_back(markers[0]);
  auto other = markers[0];
  other.ns = "debug_cones";
  other.id = 9;
  markers.insert(markers.begin(), other);
  auto deleted = markers[1];
  deleted.action = kMarkerDelete;
  deleted.id = 10;
  markers.push_back(deleted);
  const auto outputs = map(markers);
  ASSERT_TRUE(outputs.accepted_map);
  ASSERT_EQ(core_.current_map().size(), 1U);
  // The last of the equal markers.
  EXPECT_EQ(core_.current_map()[0].source_index, 2U);
}

TEST_F(FusionCoreTest, SnapshotWithoutLidarConesWarnsAndKeepsMap)
{
  map(snapshot());
  auto markers = snapshot(11 * kSec, "debug_cones");
  const auto outputs = map(markers);
  EXPECT_EQ(
    outputs.warnings, std::vector<std::string>{"Fusion expects a complete LiDAR map snapshot"});
  EXPECT_EQ(core_.last_map_stamp(), 10 * kSec);
}

TEST_F(FusionCoreTest, ZeroStampBadImageAndReplayRestartDoNotReuseEvidence)
{
  for (const std::int64_t stamp : {10, 11, 12}) {
    observe(stamp * kSec);
  }
  core_.on_info(info_at(0));
  const auto zero = core_.on_image(image_at(0));
  EXPECT_EQ(
    zero.warnings,
    std::vector<std::string>{"Fusion requires positive image stamps and an optical frame"});
  core_.process(0, tf_.lookup());
  EXPECT_EQ(label(7), "blue");
  auto mono = image_at(13 * kSec);
  mono.view.encoding = "mono8";
  core_.on_info(info_at(13 * kSec));
  core_.on_image(mono);
  map(snapshot(13 * kSec));
  tf_.insert(13 * kSec);
  const auto outputs = core_.process(0, tf_.lookup());
  EXPECT_EQ(outputs.warnings, std::vector<std::string>{"Unsupported image encoding: mono8"});
  EXPECT_EQ(label(7), "blue");
  const auto restart = map(snapshot(1 * kSec));
  EXPECT_TRUE(restart.reset);
  // The reset publishes the empty map, then the new map publishes.
  EXPECT_EQ(restart.publications.size(), 4U);
  EXPECT_TRUE(restart.publications[0].snapshot.adds.empty());
  EXPECT_EQ(label(7), std::nullopt);
  ASSERT_EQ(core_.map_history().size(), 1U);
  EXPECT_EQ(core_.map_history()[0].stamp_ns, 1 * kSec);
}

TEST_F(FusionCoreTest, ImageWithoutFrameIsRejected)
{
  auto image = image_at(10 * kSec);
  image.frame_id.clear();
  EXPECT_EQ(core_.on_image(image).warnings.size(), 1U);
  EXPECT_TRUE(core_.images().empty());
  EXPECT_EQ(core_.last_image_stamp(), 0);
}

TEST_F(FusionCoreTest, LateOrDuplicateImageKeepsMapVotesAndOrange)
{
  for (const std::int64_t late : {11 * kSec + 900'000'000, 1 * kSec, 12 * kSec}) {
    restart();
    for (const std::int64_t stamp : {10, 11, 12}) {
      observe(stamp * kSec, kOrange);
    }
    const auto history = core_.map_history().size();
    const auto outputs = core_.on_image(image_at(late));
    EXPECT_TRUE(outputs.warnings.empty());
    EXPECT_FALSE(outputs.reset);
    EXPECT_EQ(core_.current_map().size(), 1U);
    EXPECT_EQ(label(7), "orange");
    EXPECT_EQ(core_.map_history().size(), history);
    EXPECT_EQ(core_.last_image_stamp(), 12 * kSec);
    EXPECT_EQ(core_.processed_stamp(), 12 * kSec);
    EXPECT_TRUE(core_.images().empty());
    EXPECT_EQ(core_.classified_keys, (std::set<MarkerKey>{{"left_cones", 7}}));
    EXPECT_EQ(fused_ns(), "orange_cones");
    observe(13 * kSec, kOrange);
    EXPECT_EQ(core_.processed_stamp(), 13 * kSec);
    EXPECT_EQ(label(7), "orange");
  }
}

TEST_F(FusionCoreTest, HistoriesAreBoundedEvenWhenTfIsMissing)
{
  for (std::int64_t i = 0; i < 100; ++i) {
    core_.on_image(image_at(10 * kSec + i));
    core_.on_info(info_at(10 * kSec + i));
    map(snapshot(10 * kSec + i));
  }
  EXPECT_EQ(core_.images().size(), kMaxImages);
  EXPECT_EQ(core_.infos().size(), kMaxInfos);
  EXPECT_EQ(core_.map_history().size(), kMaxMaps);
  EXPECT_EQ(core_.images().front().stamp_ns, 10 * kSec + 40);
}

TEST_F(FusionCoreTest, InputsOlderThanTwoSecondsBehindTheNewestArePruned)
{
  map(snapshot(10 * kSec));
  core_.on_info(info_at(10 * kSec));
  core_.on_image(image_at(10 * kSec));
  core_.on_info(info_at(12 * kSec));
  EXPECT_EQ(core_.infos().size(), 2U);
  EXPECT_EQ(core_.images().size(), 1U);
  core_.on_info(info_at(12 * kSec + 1));
  EXPECT_EQ(core_.infos().size(), 2U);
  EXPECT_TRUE(core_.images().empty());
  EXPECT_TRUE(core_.map_history().empty());
  EXPECT_EQ(core_.newest_stamp(), 12 * kSec + 1);
  // The clock prunes too.
  core_.process(15 * kSec, tf_.lookup());
  EXPECT_TRUE(core_.infos().empty());
}

TEST_F(FusionCoreTest, ProcessUsesTheNewestMatchingImageAndDropsOlderOnes)
{
  map(snapshot(10 * kSec));
  for (const std::int64_t offset : {1, 2, 3}) {
    core_.on_info(info_at(10 * kSec + offset));
    core_.on_image(image_at(10 * kSec + offset));
  }
  tf_.insert(10 * kSec + 2);
  // The newest image has no TF: it stays queued and the next one is used.
  const auto outputs = core_.process(0, tf_.lookup());
  EXPECT_EQ(tf_.asked, (std::vector<std::int64_t>{10 * kSec + 3, 10 * kSec + 2}));
  EXPECT_EQ(core_.processed_stamp(), 10 * kSec + 2);
  ASSERT_EQ(core_.images().size(), 1U);
  EXPECT_EQ(core_.images().front().stamp_ns, 10 * kSec + 3);
  EXPECT_EQ(outputs.warnings.size(), 1U);
  ASSERT_EQ(outputs.publications.size(), 2U);
}

TEST_F(FusionCoreTest, AnInvalidNewestImageDoesNotHideAnOlderUsableOne)
{
  for (const bool bad_encoding : {true, false}) {
    SCOPED_TRACE(bad_encoding ? "encoding" : "calibration");
    restart();
    map(snapshot(10 * kSec));
    core_.on_info(info_at(10 * kSec + 1));
    core_.on_image(image_at(10 * kSec + 1));
    auto info = info_at(10 * kSec + 2);
    auto image = image_at(10 * kSec + 2);
    if (bad_encoding) {
      image.view.encoding = "mono8";
    } else {
      info.calibration.d[0] = .1;
    }
    core_.on_info(info);
    core_.on_image(image);
    tf_.insert(10 * kSec + 1);
    tf_.insert(10 * kSec + 2);
    const auto outputs = core_.process(0, tf_.lookup());
    EXPECT_EQ(outputs.warnings.size(), 1U);
    EXPECT_EQ(core_.processed_stamp(), 10 * kSec + 1);
  }
}

TEST_F(FusionCoreTest, IdleTickPublishesOnlyTheClassifiedMap)
{
  map(snapshot());
  const auto outputs = core_.process(0, tf_.lookup());
  ASSERT_EQ(outputs.publications.size(), 1U);
  EXPECT_TRUE(outputs.publications[0].classified);
  EXPECT_TRUE(outputs.warnings.empty());
  EXPECT_FALSE(outputs.reset);
}

TEST_F(FusionCoreTest, ClockReversalResetsBeforeProcessing)
{
  observe(11 * kSec, kBlue, true, 11 * kSec);
  EXPECT_EQ(core_.last_clock(), 11 * kSec);
  auto outputs = core_.process(10 * kSec + 900'000'000, tf_.lookup());
  EXPECT_TRUE(outputs.reset);
  EXPECT_TRUE(core_.current_map().empty());
  EXPECT_EQ(core_.processed_stamp(), 0);
  EXPECT_EQ(core_.last_clock(), 10 * kSec + 900'000'000);
  // The reset publishes the empty map, then the tick publishes the classified map.
  EXPECT_EQ(outputs.publications.size(), 3U);
  outputs = core_.process(10 * kSec + 900'000'000, tf_.lookup());
  EXPECT_FALSE(outputs.reset);
}

TEST_F(FusionCoreTest, DeleteAllClearsMapPendingInputsAndVotes)
{
  observe(10 * kSec);
  core_.on_image(image_at(11 * kSec));
  core_.on_info(info_at(11 * kSec));
  auto reset = snapshot();
  reset.push_back({0, "", kMarkerDeleteAll, 0, "", {}});
  const auto outputs = map(reset);
  EXPECT_TRUE(outputs.reset);
  EXPECT_FALSE(outputs.accepted_map);
  EXPECT_TRUE(core_.current_map().empty());
  EXPECT_TRUE(core_.images().empty());
  EXPECT_TRUE(core_.infos().empty());
  EXPECT_TRUE(core_.map_history().empty());
  EXPECT_TRUE(core_.evidence().labels().empty());
  EXPECT_EQ(core_.last_image_stamp(), 0);
  EXPECT_EQ(core_.newest_stamp(), 0);
  // The reset snapshot deletes what was published.
  EXPECT_EQ(
    outputs.publications[0].snapshot.deletions, (std::vector<MarkerKey>{{"unknown_cones", 7}}));
  EXPECT_TRUE(core_.published_keys.empty());
}

TEST_F(FusionCoreTest, ClassifiedMapUsesLidarSidesBeforeCameraConfirmation)
{
  map(snapshot(10 * kSec, "right_cones"));
  EXPECT_EQ(classified_ns(0), "right_cones");
  EXPECT_EQ(fused_ns(), "unknown_cones");
  map(snapshot(11 * kSec, "cones"));
  EXPECT_EQ(classified_ns(0), "cones");
}

TEST_F(FusionCoreTest, CameraOverridesOppositeLidarSideThenTimerExpiresIt)
{
  for (const std::int64_t stamp : {10, 11, 12}) {
    observe(stamp * kSec);
  }
  map(snapshot(12 * kSec, "right_cones"), 12 * kSec);
  EXPECT_EQ(classified_ns(12 * kSec), "left_cones");
  EXPECT_EQ(core_.classified_keys, (std::set<MarkerKey>{{"left_cones", 7}}));
  const auto expired = core_.output_snapshot(true, 12 * kSec + 600'000'000);
  EXPECT_EQ(expired.deletions, (std::vector<MarkerKey>{{"left_cones", 7}}));
  EXPECT_EQ(expired.adds[0].ns, "right_cones");
  core_.process(12 * kSec + 600'000'000, tf_.lookup());
  EXPECT_EQ(core_.classified_keys, (std::set<MarkerKey>{{"right_cones", 7}}));
  EXPECT_EQ(fused_ns(), "blue_cones");
}

TEST_F(FusionCoreTest, CameraAgeLimitIsInclusive)
{
  for (const std::int64_t stamp : {10, 11, 12}) {
    observe(stamp * kSec);
  }
  map(snapshot(12 * kSec, "right_cones"), 12 * kSec);
  EXPECT_EQ(classified_ns(12 * kSec + 500'000'000), "left_cones");
  EXPECT_EQ(classified_ns(12 * kSec + 500'000'001), "right_cones");
  EXPECT_EQ(classified_ns(12 * kSec - 1), "right_cones");
}

TEST_F(FusionCoreTest, UnusableCameraObservationsReturnToInferredSide)
{
  for (int reason = 0; reason < 3; ++reason) {
    restart();
    for (const std::int64_t stamp : {10, 11, 12}) {
      observe(stamp * kSec);
    }
    auto source = snapshot(13 * kSec, "right_cones");
    if (reason == 2) {
      auto second = source[0];
      second.id = 8;
      second.position[0] = .1;
      source.push_back(second);
    }
    map(source, 13 * kSec);
    auto image = image_at(13 * kSec, reason == 1 ? kYellow : kBlue);
    if (reason == 0) {
      image = image_at(13 * kSec, {0, 0, 0});
    }
    core_.on_info(info_at(13 * kSec));
    core_.on_image(image);
    tf_.insert(13 * kSec);
    core_.process(13 * kSec, tf_.lookup());
    EXPECT_EQ(core_.processed_stamp(), 13 * kSec) << reason;
    EXPECT_EQ(label(7), "blue") << reason;
    for (const auto & add : core_.output_snapshot(true, 13 * kSec).adds) {
      EXPECT_EQ(add.ns, "right_cones") << reason;
    }
  }
}

TEST_F(FusionCoreTest, NewLidarConesReachThePlannerWithoutCamera)
{
  for (const std::int64_t stamp : {10, 11, 12}) {
    observe(stamp * kSec);
  }
  for (ConeId step = 1; step <= 8; ++step) {
    const std::int64_t stamp = (12 + step) * kSec;
    auto source = snapshot(stamp);
    for (ConeId extra = 0; extra < step; ++extra) {
      source.push_back(snapshot(stamp, "cones", 2. + extra, 100 + extra)[0]);
    }
    auto outputs = map(source, stamp);
    const auto ticked = core_.process(stamp + 50'000'000, tf_.lookup());
    outputs.publications.insert(
      outputs.publications.end(), ticked.publications.begin(), ticked.publications.end());
    for (const auto & publication : outputs.publications) {
      if (!publication.classified) {
        continue;
      }
      ASSERT_EQ(publication.snapshot.adds.size(), static_cast<std::size_t>(step) + 1U);
      for (std::size_t i = 1; i < publication.snapshot.adds.size(); ++i) {
        EXPECT_EQ(publication.snapshot.adds[i].ns, "cones");
      }
    }
  }
  EXPECT_EQ(core_.processed_stamp(), 12 * kSec);
}

TEST_F(FusionCoreTest, OrangeUsesLidarGeometryForPlanningAndColorForInspection)
{
  for (const std::string ns : {"left_cones", "right_cones", "cones"}) {
    restart();
    for (const std::int64_t stamp : {10, 11, 12}) {
      observe(stamp * kSec, kOrange);
    }
    map(snapshot(12 * kSec, ns), 12 * kSec);
    EXPECT_EQ(classified_ns(12 * kSec), ns);
    EXPECT_EQ(fused_ns(), "orange_cones");
  }
}

TEST_F(FusionCoreTest, InvalidLookupMatrixIsWarnedAndRetried)
{
  map(snapshot());
  core_.on_info(info_at(10 * kSec));
  core_.on_image(image_at(10 * kSec));
  const auto outputs = core_.process(0, [](const std::string &, std::int64_t) -> Eigen::Matrix4d {
    throw std::invalid_argument("Transform quaternion must be finite and nonzero");
  });
  EXPECT_EQ(
    outputs.warnings, std::vector<std::string>{"Transform quaternion must be finite and nonzero"});
  EXPECT_EQ(core_.images().size(), 1U);
  Eigen::Matrix4d nan = Eigen::Matrix4d::Identity();
  nan(2, 3) = kNan;
  const auto again = core_.process(0, [&](const std::string &, std::int64_t) { return nan; });
  EXPECT_EQ(again.warnings, std::vector<std::string>{"Require a finite map-to-optical transform"});
}

TEST_F(FusionCoreTest, CoresShareNoState)
{
  observe(10 * kSec);
  FusionCore other(FusionConfig{}, 0);
  EXPECT_TRUE(other.current_map().empty());
  EXPECT_TRUE(other.published_keys.empty());
  EXPECT_EQ(other.processed_stamp(), 0);
}

TEST(FusionCoreConfig, RejectsSettingsBeforeColors)
{
  FusionConfig config;
  config.vote_window = 0;
  config.min_region_area = 0;
  const auto error = [&config]() -> std::string {
    try {
      const FusionCore core(config, 0);
    } catch (const std::invalid_argument & caught) {
      return caught.what();
    }
    return "";
  };
  EXPECT_EQ(error(), "vote_window: invalid fusion setting");
  config.vote_window = 5;
  EXPECT_EQ(error(), "min_region_area must be a positive integer");
}

TEST(FusionCoreConfig, EveryNamespaceHasItsMarkerColor)
{
  EXPECT_EQ(marker_color("blue_cones"), (std::array<double, 3>{0., .3, 1.}));
  EXPECT_EQ(marker_color("left_cones"), (std::array<double, 3>{0., .3, 1.}));
  EXPECT_EQ(marker_color("yellow_cones"), (std::array<double, 3>{1., 1., 0.}));
  EXPECT_EQ(marker_color("right_cones"), (std::array<double, 3>{1., 1., 0.}));
  EXPECT_EQ(marker_color("orange_cones"), (std::array<double, 3>{1., .5, 0.}));
  EXPECT_EQ(marker_color("unknown_cones"), (std::array<double, 3>{.5, .5, .5}));
  EXPECT_EQ(marker_color("cones"), (std::array<double, 3>{.5, .5, .5}));
  EXPECT_THROW(marker_color("debug_cones"), std::out_of_range);
}

}  // namespace
}  // namespace lhr_camera_lidar_fusion
