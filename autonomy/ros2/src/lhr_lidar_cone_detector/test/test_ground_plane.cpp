#include <gtest/gtest.h>

#include <Eigen/Geometry>
#include <array>
#include <cmath>
#include <functional>
#include <limits>
#include <numbers>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

#include "lhr_lidar_cone_detector/detector.hpp"
#include "lhr_lidar_cone_detector/ground_plane.hpp"

using lhr_lidar_cone_detector::CarBox;
using lhr_lidar_cone_detector::DetectorConfig;
using lhr_lidar_cone_detector::DetectorCore;
using lhr_lidar_cone_detector::fit_ground_plane;
using lhr_lidar_cone_detector::GroundFitConfig;
using lhr_lidar_cone_detector::GroundFitReason;
using lhr_lidar_cone_detector::GroundPlane;
using lhr_lidar_cone_detector::ReliefPeak;
using Point = std::array<double, 3>;

namespace
{
constexpr CarBox kCar{-0.6, 2.5, 0.8};
// x > 0 and x < 0 at once: no point is on this car.
constexpr CarBox kNoCar{0.0, 0.0, 0.0};

// A deterministic ring of points around the origin on z = slope_x x + slope_y y + height.
std::vector<Point> ground(double slope_x, double slope_y, double height, int rings = 20)
{
  std::vector<Point> out;
  for (int ring = 0; ring < rings; ++ring) {
    const double radius = 2.0 + 0.6 * ring;
    for (int step = 0; step < 36; ++step) {
      const double angle = step * std::numbers::pi / 18.0;
      const double x = radius * std::cos(angle);
      const double y = radius * std::sin(angle);
      out.push_back({x, y, slope_x * x + slope_y * y + height});
    }
  }
  return out;
}

GroundPlane fit(
  const std::vector<Point> & points, const GroundFitConfig & config = {}, const CarBox & car = kCar)
{
  return fit_ground_plane(points, 0.0, 0.0, config, car);
}
}  // namespace

TEST(GroundPlane, RecoversSlopesAndOffset)
{
  const auto plane = fit(ground(0.02, -0.01, 0.05));
  ASSERT_EQ(plane.reason, GroundFitReason::ok);
  EXPECT_NEAR(plane.slope_x, 0.02, 1e-12);
  EXPECT_NEAR(plane.slope_y, -0.01, 1e-12);
  EXPECT_NEAR(plane.height, 0.05, 1e-12);
  EXPECT_NEAR(plane.roll(), std::atan(0.01), 1e-12);
  EXPECT_NEAR(plane.offset(), 0.05 / std::sqrt(1.0 + 0.02 * 0.02 + 0.01 * 0.01), 1e-12);
  EXPECT_EQ(plane.inliers, plane.candidates);
  EXPECT_NEAR(plane.height_above({4.0, 1.0, 0.08 - 0.01 + 0.05 + 0.3}), 0.3, 1e-3);
}

TEST(GroundPlane, HeightsAreNormalToThePlane)
{
  // A slope of 3 in 4: a point 1 m above it is 0.8 m from it.
  const GroundPlane slope{0.75, 0.0, 0.0, 3, 3, GroundFitReason::ok};
  EXPECT_NEAR(slope.height_above({4.0, 9.0, 4.0}), 0.8, 1e-12);
}

TEST(GroundPlane, EmptyAndSparseScansHaveNoCoefficients)
{
  const auto empty = fit({});
  EXPECT_EQ(empty.reason, GroundFitReason::too_few_points);
  EXPECT_EQ(empty.candidates, 0);
  EXPECT_TRUE(std::isnan(empty.slope_x));
  EXPECT_FALSE(empty.valid());
  // 5 rings of 36 points: 180 candidates, under the 200 the fit needs.
  EXPECT_EQ(fit(ground(0.0, 0.0, 0.0, 5)).reason, GroundFitReason::too_few_points);
}

TEST(GroundPlane, CandidatesOnOneLineOrANarrowStripAreDegenerate)
{
  // A strip 0.2 m wide has a least-squares plane, but a few centimeters of noise can tilt it.
  for (const double width : {0.0, 0.2}) {
    SCOPED_TRACE(width);
    std::vector<Point> strip;
    for (int i = 0; i < 400; ++i) {
      strip.push_back({3.0 + 0.025 * i, 2.0 + width * (i % 2), 0.0});
    }
    EXPECT_EQ(fit(strip).reason, GroundFitReason::degenerate);
  }
}

TEST(GroundPlane, TrimsLeaveTooFewInliersOnTwoLevels)
{
  // Interleaved rings at 0 m and 0.2 m: no plane holds 200 within 8 cm.
  auto points = ground(0.0, 0.0, 0.0, 5);
  for (const auto & point : ground(0.0, 0.0, 0.2, 5)) {
    points.push_back({point[0] + 0.1, point[1], point[2]});
  }
  EXPECT_EQ(fit(points).reason, GroundFitReason::too_few_inliers);
}

TEST(GroundPlane, OneTrimPassRemovesTheReturnsOfAWall)
{
  // The wall is at 10 m on one side. Its returns tilt the first fit, but not the second.
  auto points = ground(0.0, 0.0, 0.0);
  const auto on_ground = static_cast<std::int64_t>(points.size());
  for (int i = 0; i < 40; ++i) {
    points.push_back({10.0, -2.0 + 0.1 * i, 0.25});
  }
  GroundFitConfig config;
  config.trim_passes = 1;
  const auto plane = fit(points, config, kNoCar);
  EXPECT_EQ(plane.reason, GroundFitReason::ok);
  EXPECT_EQ(plane.candidates, on_ground + 40);
  EXPECT_EQ(plane.inliers, on_ground);
  EXPECT_NEAR(plane.slope_x, 0.0, 1e-12);
  EXPECT_NEAR(plane.height, 0.0, 1e-12);
}

TEST(GroundPlane, RejectsImplausibleTiltAndOffsetAtTheirLimits)
{
  GroundFitConfig wide;
  wide.window = 3.0;
  const auto tilted = fit(ground(std::tan(8.0 * std::numbers::pi / 180.0), 0.0, 0.0), wide);
  EXPECT_EQ(tilted.reason, GroundFitReason::tilt);
  EXPECT_NEAR(tilted.pitch(), 8.0 * std::numbers::pi / 180.0, 1e-9);
  EXPECT_EQ(fit(ground(0.0, 0.0, 0.2)).reason, GroundFitReason::offset);
  EXPECT_EQ(fit(ground(0.0, 0.0, -0.2)).reason, GroundFitReason::offset);
  EXPECT_EQ(fit(ground(0.0, 0.0, 0.14)).reason, GroundFitReason::ok);
  EXPECT_EQ(fit(ground(0.0, 0.0, -0.14)).reason, GroundFitReason::ok);
}

TEST(GroundPlane, RingWindowAndCarBoxExcludeCandidates)
{
  auto points = ground(0.0, 0.0, 0.0);
  EXPECT_EQ(fit(points, {}, kNoCar).candidates, 720);
  const auto expected = fit(points).candidates;
  // Ring 0 has 5 points inside the car box, at 0, 10 and 20 degrees each side.
  EXPECT_EQ(expected, 715);
  points.push_back({1.0, 0.0, 0.1});     // inside the car box
  points.push_back({-0.9, 0.0, 0.0});    // inside min_range
  points.push_back({16.0, 0.0, 0.0});    // beyond max_range
  points.push_back({5.0, 5.0, 0.31});    // above the window
  points.push_back({-5.0, 5.0, -0.31});  // below the window
  EXPECT_EQ(fit(points).candidates, expected);
}

TEST(GroundPlane, SubsamplesToMaxPoints)
{
  GroundFitConfig config;
  config.max_points = 360;
  config.min_inliers = 3;
  // 720 points, every second one kept.
  EXPECT_EQ(fit(ground(0.0, 0.0, 0.0), config, kNoCar).candidates, 360);
  config.max_points = 719;
  EXPECT_EQ(fit(ground(0.0, 0.0, 0.0), config, kNoCar).candidates, 360);
  config.max_points = 720;
  EXPECT_EQ(fit(ground(0.0, 0.0, 0.0), config, kNoCar).candidates, 720);
}

TEST(GroundPlane, ValidateRefusesEachBadThreshold)
{
  EXPECT_NO_THROW(GroundFitConfig{}.validate());
  const std::vector<std::function<void(GroundFitConfig &)>> changes{
    [](auto & c) { c.min_range = 5.0, c.max_range = 4.0; },
    [](auto & c) { c.min_range = -1.0; },
    [](auto & c) { c.window = 0.0; },
    [](auto & c) { c.inlier_threshold = -0.1; },
    [](auto & c) { c.max_offset = 0.0; },
    [](auto & c) { c.min_spread = -1.0; },
    [](auto & c) { c.max_tilt_deg = 0.0; },
    [](auto & c) { c.max_tilt_deg = 90.0; },
    [](auto & c) { c.trim_passes = -1; },
    [](auto & c) { c.min_inliers = 2; },
    [](auto & c) { c.min_inliers = 6000; },
    [](auto & c) { c.window = std::numeric_limits<double>::infinity(); },
    [](auto & c) { c.max_offset = std::numeric_limits<double>::quiet_NaN(); },
  };
  for (std::size_t i = 0; i < changes.size(); ++i) {
    SCOPED_TRACE(i);
    GroundFitConfig config;
    changes[i](config);
    EXPECT_THROW(config.validate(), std::invalid_argument);
  }
}

TEST(GroundPlane, RecordIsJsonWithNullForMissingValues)
{
  const GroundPlane empty{
    std::nan(""), std::nan(""), std::nan(""), 2, 0, GroundFitReason::too_few_points};
  EXPECT_EQ(
    lhr_lidar_cone_detector::ground_record_json(empty, std::nullopt, 7, 1, 1),
    "{\"stamp_ns\": 7, \"reason\": \"too_few_points\", \"roll_rad\": null, \"pitch_rad\": null, "
    "\"offset_m\": null, \"relief_m\": null, \"relief_x_m\": null, \"relief_y_m\": null, "
    "\"candidates\": 2, \"inliers\": 0, \"frames\": 1, \"fallbacks\": 1}");
  const GroundPlane level{0.0, -0.0, 0.0, 300, 300, GroundFitReason::ok};
  EXPECT_EQ(
    lhr_lidar_cone_detector::ground_record_json(level, ReliefPeak{-0.25, 12.5, -3.0}, 1, 2, 0),
    "{\"stamp_ns\": 1, \"reason\": \"ok\", \"roll_rad\": 0.0, \"pitch_rad\": 0.0, "
    "\"offset_m\": 0.0, \"relief_m\": -0.25, \"relief_x_m\": 12.5, \"relief_y_m\": -3.0, "
    "\"candidates\": 300, \"inliers\": 300, \"frames\": 2, \"fallbacks\": 0}");
}

TEST(DetectorGround, PlaneDropsTiltedGroundThatTheBandKeeps)
{
  // Ground pitched 3 degrees: beyond about 1 m ahead it rises into the band.
  const double slope = std::tan(3.0 * std::numbers::pi / 180.0);
  std::vector<float> xyz;
  for (const auto & point : ground(slope, 0.0, 0.0)) {
    for (const double value : point) {
      xyz.push_back(static_cast<float>(value));
    }
  }
  const auto identity = Eigen::Isometry3d::Identity();
  DetectorConfig config;
  config.classify_sides = false;
  config.min_cluster_points = 1;
  config.min_cone_sightings = 1;
  DetectorCore plane(config);
  plane.process(xyz, 1, identity, identity);
  ASSERT_TRUE(plane.last_ground.has_value());
  EXPECT_TRUE(plane.last_ground->valid());
  EXPECT_TRUE(plane.cone_map.empty());
  EXPECT_EQ(plane.ground_frames, 1);
  EXPECT_EQ(plane.ground_fallbacks, 0);
  config.ground_model = "band";
  DetectorCore band(config);
  band.process(xyz, 1, identity, identity);
  EXPECT_FALSE(band.cone_map.empty());
  EXPECT_FALSE(band.last_ground.has_value());
  EXPECT_EQ(band.ground_frames, 0);
}

TEST(DetectorGround, RejectedPlaneFallsBackToTheBandAndCounts)
{
  DetectorConfig config;
  config.min_cluster_points = 1;
  config.min_cone_sightings = 1;
  config.classify_sides = false;
  config.min_range = 0.0;
  DetectorCore core(config);
  const auto identity = Eigen::Isometry3d::Identity();
  const std::vector<float> two{7.F, 2.F, .25F, 7.F, 1.F, 0.F};
  EXPECT_EQ(core.process(two, 1, identity, identity), 1);
  EXPECT_EQ(core.last_ground->reason, GroundFitReason::too_few_points);
  EXPECT_EQ(core.ground_fallbacks, 1);
  core.process(two, 2, identity, identity);
  EXPECT_EQ(core.ground_frames, 2);
  EXPECT_EQ(core.ground_fallbacks, 2);
}

TEST(DetectorGround, LastScanHoldsDetectionsBeforeTheMapMergesThem)
{
  DetectorConfig config;
  config.min_cluster_points = 1;
  config.classify_sides = false;
  config.stack_window_sec = 0.0;
  DetectorCore core(config);
  const auto identity = Eigen::Isometry3d::Identity();
  EXPECT_FALSE(core.last_scan.has_value());
  core.process(std::vector<float>{7.F, 2.F, .25F}, 1, identity, identity);
  core.process(std::vector<float>{7.2F, 2.F, .25F}, 2, identity, identity);
  ASSERT_TRUE(core.last_scan.has_value());
  EXPECT_EQ(core.last_scan->stamp_ns, 2);
  ASSERT_EQ(core.last_scan->positions.size(), 1U);
  EXPECT_NEAR(core.last_scan->positions[0][0], 7.2, 1e-6);
  ASSERT_EQ(core.cone_map.size(), 1U);
  EXPECT_NEAR(core.cone_map[0][0], 7.1, 1e-6);
  core.process(std::vector<float>{}, 3, identity, identity);
  EXPECT_TRUE(core.last_scan->positions.empty());
}

TEST(DetectorGround, ConstructorRefusesBadGroundSettings)
{
  DetectorConfig config;
  config.ground_model = "mesh";
  EXPECT_THROW(DetectorCore{config}, std::invalid_argument);
  config.ground_model = "plane";
  config.height_filter_frame = "sensor";
  EXPECT_THROW(DetectorCore{config}, std::invalid_argument);
  config.ground_model = "band";
  EXPECT_NO_THROW(DetectorCore{config});
  config.ground_fit.window = 0.0;
  EXPECT_THROW(DetectorCore{config}, std::invalid_argument);
}
