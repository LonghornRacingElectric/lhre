#include <gtest/gtest.h>

#include <Eigen/Core>
#include <cmath>
#include <cstdint>
#include <functional>
#include <limits>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_camera_lidar_fusion/geometry.hpp"

namespace lhr_camera_lidar_fusion
{
namespace
{

using lhr_perception_common::ColorRegion;
constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
constexpr double kInf = std::numeric_limits<double>::infinity();

CameraCalibration calibration()
{
  CameraCalibration info;
  info.width = 100;
  info.height = 80;
  info.p = {100., 0., 50., 0., 0., 100., 40., 0., 0., 0., 1., 0.};
  info.r = {1., 0., 0., 0., 1., 0., 0., 0., 1.};
  info.d = std::vector<double>(5, 0.);
  return info;
}

std::string message(const std::function<void()> & call)
{
  try {
    call();
  } catch (const std::invalid_argument & error) {
    return error.what();
  }
  return "";
}

TEST(Projection, UsesOpticalAxesAndKeepsMapOrder)
{
  const ConePositions points{{7, {1., -.5, 5.}}, {8, {0., 0., 2.}}};
  const auto pixels = project_cones(points, Eigen::Matrix4d::Identity(), calibration(), 0., 20.);
  const Pixels expected{{7, {70., 30.}}, {8, {50., 40.}}};
  EXPECT_EQ(pixels, expected);
}

TEST(Projection, AppliesMountRotationTranslationAndHeightBeforeTransform)
{
  // optical x = -map y, optical y = 1 - map z, optical z = map x - 2.
  Eigen::Matrix4d transform;
  transform << 0., -1., 0., 0., 0., 0., -1., 1., 1., 0., 0., -2., 0., 0., 0., 1.;
  const auto pixels = project_cones({{42, {7., -1., 0.}}}, transform, calibration(), .5, 20.);
  EXPECT_EQ(pixels, (Pixels{{42, {70., 50.}}}));
}

TEST(Projection, RejectsBehindOutsideNonfiniteAndDistantCones)
{
  const ConePositions points{{0, {0., 0., 0.}},   {1, {0., 0., -1.}},   {2, {1., 0., 2.}},
                             {3, {0., .8, 2.}},   {4, {0., 0., 20.01}}, {5, {kNan, 0., 3.}},
                             {6, {kInf, 0., 3.}}, {7, {-1., -.8, 2.}},  {8, {0., 0., 20.}}};
  const auto pixels = project_cones(points, Eigen::Matrix4d::Identity(), calibration(), 0., 20.);
  EXPECT_EQ(pixels, (Pixels{{7, {0., 0.}}, {8, {50., 40.}}}));
  EXPECT_TRUE(project_cones({}, Eigen::Matrix4d::Identity(), calibration(), 0., 20.).empty());
}

TEST(Projection, RejectsNonfiniteTransformAfterCalibration)
{
  Eigen::Matrix4d transform = Eigen::Matrix4d::Identity();
  transform(0, 3) = kNan;
  EXPECT_EQ(
    message([&] { project_cones({}, transform, calibration(), 0., 20.); }),
    "Require a finite map-to-optical transform");
  auto info = calibration();
  info.width = 0;
  EXPECT_EQ(
    message([&] { project_cones({}, transform, info, 0., 20.); }),
    "Require finite, undistorted, unbinned rectified CameraInfo");
}

TEST(Calibration, RejectsEveryUnsupportedField)
{
  const std::string ideal = "Require finite, undistorted, unbinned rectified CameraInfo";
  const std::string pinhole = "Require a left-camera pinhole projection matrix";
  const std::string roi = "Require full-image CameraInfo ROI";
  const std::vector<std::pair<std::function<void(CameraCalibration &)>, std::string>> cases{
    {[](auto & c) { c.p = std::vector<double>(12, 0.); }, pinhole},
    {[](auto & c) { c.p = std::vector<double>(12, kNan); }, ideal},
    {[](auto & c) { c.p[3] = 1.; }, pinhole},
    {[](auto & c) { c.p[5] = -100.; }, pinhole},
    {[](auto & c) { c.p[10] = 1. + 2e-9; }, pinhole},
    {[](auto & c) { c.p.pop_back(); }, ideal},
    {[](auto & c) { c.r = std::vector<double>(9, 0.); }, ideal},
    {[](auto & c) { c.r[1] = 2e-9; }, ideal},
    {[](auto & c) { c.r.push_back(0.); }, ideal},
    {[](auto & c) { c.r[0] = kInf; }, ideal},
    {[](auto & c) { c.d = {.1, 0., 0., 0., 0.}; }, ideal},
    {[](auto & c) { c.d = {kNan}; }, ideal},
    {[](auto & c) { c.binning_x = 2; }, ideal},
    {[](auto & c) { c.binning_y = 2; }, ideal},
    {[](auto & c) { c.width = 0; }, ideal},
    {[](auto & c) { c.height = 0; }, ideal},
    {[](auto & c) { c.roi.x_offset = 1; }, roi},
    {[](auto & c) { c.roi.y_offset = 1; }, roi},
    {[](auto & c) { c.roi.do_rectify = true; }, roi},
    {[](auto & c) { c.roi.width = 50; }, roi},
    {[](auto & c) { c.roi.width = 100; }, roi},
  };
  for (std::size_t i = 0; i < cases.size(); ++i) {
    auto info = calibration();
    cases[i].first(info);
    EXPECT_EQ(message([&] { validate_calibration(info); }), cases[i].second) << "case " << i;
  }
}

TEST(Calibration, AcceptsFullImageRoiTinyDeviationsAndNoDistortion)
{
  auto info = calibration();
  info.roi.width = 100;
  info.roi.height = 80;
  info.binning_x = 1;
  info.binning_y = 1;
  info.d.clear();
  info.p[1] = 1e-9;
  info.r[0] = 1. - 1e-9;
  EXPECT_NO_THROW(validate_calibration(info));
}

TEST(Association, RequiresUniqueConeAndUniquePatch)
{
  const std::vector<ColorRegion> regions{
    {"blue", 10, 10, 10, 10, 100},
    {"yellow", 30, 10, 10, 10, 100},
    {"orange", 35, 10, 10, 10, 100}};
  EXPECT_EQ(associate_regions({{1, {12., 12.}}}, regions, 0.), (ConeColors{{1, "blue"}}));
  EXPECT_TRUE(
    associate_regions({{1, {12., 12.}}, {2, {15., 15.}}, {3, {36., 12.}}}, regions, 0.).empty());
  EXPECT_EQ(associate_regions({{1, {9., 12.}}}, regions, 1.), (ConeColors{{1, "blue"}}));
  EXPECT_TRUE(associate_regions({{1, {20., 12.}}}, regions, 0.).empty());
  EXPECT_TRUE(associate_regions({}, regions, 0.).empty());
  EXPECT_TRUE(associate_regions({{1, {12., 12.}}}, {}, 0.).empty());
}

TEST(Association, MarginBoundsAreHalfOpen)
{
  const std::vector<ColorRegion> regions{{"blue", 10, 10, 10, 10, 100}};
  EXPECT_EQ(associate_regions({{1, {4., 4.}}}, regions, 6.).size(), 1U);
  EXPECT_TRUE(associate_regions({{1, {3.999, 12.}}}, regions, 6.).empty());
  EXPECT_EQ(associate_regions({{1, {25.999, 25.999}}}, regions, 6.).size(), 1U);
  EXPECT_TRUE(associate_regions({{1, {26., 12.}}}, regions, 6.).empty());
  EXPECT_TRUE(associate_regions({{1, {12., 26.}}}, regions, 6.).empty());
}

TEST(Namespace, CameraSideOverridesLidarOnlyForBlueAndYellow)
{
  EXPECT_EQ(resolve_cone_namespace("blue", "right_cones"), "left_cones");
  EXPECT_EQ(resolve_cone_namespace("yellow", "left_cones"), "right_cones");
  for (const std::string lidar : {"left_cones", "right_cones", "cones"}) {
    EXPECT_EQ(resolve_cone_namespace("orange", lidar), lidar);
    EXPECT_EQ(resolve_cone_namespace(std::nullopt, lidar), lidar);
  }
}

TEST(Settings, DefaultsMatchFusionDefaults)
{
  const FusionConfig config;
  EXPECT_EQ(config.process_hz, 10.0);
  EXPECT_EQ(config.map_max_age_sec, 0.5);
  EXPECT_EQ(config.camera_max_age_sec, 0.5);
  EXPECT_EQ(config.sample_height_m, 0.1625);
  EXPECT_EQ(config.max_color_range_m, 20.0);
  EXPECT_EQ(config.pixel_margin, 6.0);
  EXPECT_EQ(config.vote_window, 5);
  EXPECT_EQ(config.min_color_votes, 3);
  EXPECT_EQ(config.min_color_fraction, 0.7);
  EXPECT_EQ(config.id_reset_distance_m, 0.5);
  EXPECT_EQ(config.min_region_area, 25);
  EXPECT_NO_THROW(validate_settings(config));
}

TEST(Settings, InvalidValuesFailWithPythonMessages)
{
  const std::vector<std::pair<std::function<void(FusionConfig &)>, std::string>> cases{
    {[](auto & c) { c.process_hz = kNan; }, "process_hz: invalid fusion setting"},
    {[](auto & c) { c.process_hz = 0.; }, "process_hz: invalid fusion setting"},
    {[](auto & c) { c.map_max_age_sec = 0.; }, "map_max_age_sec: invalid fusion setting"},
    {[](auto & c) { c.map_max_age_sec = 2.1; }, "map_max_age_sec must not exceed 2.0"},
    {[](auto & c) { c.camera_max_age_sec = -.1; }, "camera_max_age_sec: invalid fusion setting"},
    {[](auto & c) { c.camera_max_age_sec = kInf; }, "camera_max_age_sec: invalid fusion setting"},
    {[](auto & c) { c.sample_height_m = -.1; }, "sample_height_m: invalid fusion setting"},
    {[](auto & c) { c.max_color_range_m = 0.; }, "max_color_range_m: invalid fusion setting"},
    {[](auto & c) { c.pixel_margin = -1.; }, "pixel_margin: invalid fusion setting"},
    {[](auto & c) { c.vote_window = 0; }, "vote_window: invalid fusion setting"},
    {[](auto & c) { c.min_color_votes = 0; }, "min_color_votes: invalid fusion setting"},
    {[](auto & c) { c.min_color_votes = 6; }, "min_color_votes must not exceed vote_window"},
    {[](auto & c) { c.min_color_fraction = .5; },
     "min_color_fraction must be greater than 0.5 and at most 1.0"},
    {[](auto & c) { c.min_color_fraction = 1.1; },
     "min_color_fraction must be greater than 0.5 and at most 1.0"},
    {[](auto & c) { c.id_reset_distance_m = 0.; }, "id_reset_distance_m: invalid fusion setting"},
    // The per-setting checks run in FUSION_DEFAULTS order before the cross checks.
    {[](auto & c) {
       c.map_max_age_sec = 3.;
       c.pixel_margin = kNan;
     },
     "pixel_margin: invalid fusion setting"},
    {[](auto & c) {
       c.process_hz = -1.;
       c.id_reset_distance_m = -1.;
     },
     "process_hz: invalid fusion setting"},
  };
  for (std::size_t i = 0; i < cases.size(); ++i) {
    FusionConfig config;
    cases[i].first(config);
    EXPECT_EQ(message([&] { validate_settings(config); }), cases[i].second) << "case " << i;
  }
}

TEST(Settings, ZeroHeightAndMarginAndEdgeFractionsAreValid)
{
  FusionConfig config;
  config.sample_height_m = 0.;
  config.pixel_margin = 0.;
  config.min_color_fraction = 1.;
  config.map_max_age_sec = 2.;
  config.min_color_votes = config.vote_window;
  EXPECT_NO_THROW(validate_settings(config));
}

TEST(Thresholds, ConvertsParametersAndRejectsInOrder)
{
  const auto defaults = lhr_perception_common::default_color_thresholds();
  std::vector<std::pair<std::string, std::vector<std::int64_t>>> bounds;
  for (const auto & [color, values] : defaults) {
    bounds.emplace_back(color, std::vector<std::int64_t>(values.begin(), values.end()));
  }
  EXPECT_EQ(color_thresholds(bounds, 25), defaults);
  auto short_yellow = bounds;
  short_yellow[1].second.pop_back();
  EXPECT_EQ(
    message([&] { color_thresholds(short_yellow, 25); }), "yellow: expected six HSV bounds");
  // validate_config checks the area, then each color in order.
  EXPECT_EQ(
    message([&] { color_thresholds(short_yellow, 0); }),
    "min_region_area must be a positive integer");
  auto bad_blue = short_yellow;
  bad_blue[0].second[0] = 200;
  EXPECT_EQ(message([&] { color_thresholds(bad_blue, 25); }), "blue: invalid HSV range");
  auto bad_orange = bounds;
  bad_orange[2].second.push_back(1);
  EXPECT_EQ(message([&] { color_thresholds(bad_orange, 25); }), "orange: expected six HSV bounds");
}

TEST(Distance, MatchesPythonMathDistIncludingNonfiniteInputs)
{
  EXPECT_EQ(python_dist({0., 0., 0.}, {3., 4., 0.}), 5.);
  EXPECT_EQ(python_dist({1., 2., 3.}, {1., 2., 3.}), 0.);
  EXPECT_EQ(python_dist({1e-310, 0., 0.}, {0., 0., 0.}), 1e-310);
  EXPECT_EQ(python_dist({kInf, 0., 0.}, {0., 0., 0.}), kInf);
  EXPECT_TRUE(std::isnan(python_dist({kNan, 0., 0.}, {0., 0., 0.})));
  EXPECT_EQ(python_dist({kNan, kInf, 0.}, {0., 0., 0.}), kInf);
  EXPECT_EQ(python_dist({.1, .2, .3}, {.4, .6, .3}), 0.5);
  // math.dist gives ...971 here. A sqrt of the summed squares gives ...972.
  EXPECT_EQ(
    python_dist(
      {3.9420624835005533, -3.6572001574574187, -3.1465375949560337},
      {3.9720481121788804, 1.6397111053631042, 2.219883268007824}),
    7.540334272601971);
}

TEST(Distance, ExactIntegerFloatComparison)
{
  EXPECT_TRUE(at_most(5, 5.));
  EXPECT_FALSE(at_most(6, 5.9));
  EXPECT_TRUE(at_most(-3, -2.5));
  EXPECT_FALSE(at_most(0, kNan));
  EXPECT_TRUE(at_most(std::numeric_limits<std::int64_t>::max(), 0x1p63));
  EXPECT_FALSE(at_most(std::numeric_limits<std::int64_t>::min(), -0x1p64));
  // 2^53 + 1 rounds to 2^53 as a double, but it is still greater.
  EXPECT_FALSE(at_most((std::int64_t{1} << 53) + 1, 0x1p53));
}

TEST(Evidence, VotesConfirmConflictRelabelAndIgnoreDuplicateFrames)
{
  ColorEvidence votes(5, 3, .7, .5);
  const auto generations = votes.update_map({{7, {1., 2., 0.}}});
  using Labels = std::map<ConeId, std::optional<std::string>>;
  for (const std::int64_t stamp : {1, 2}) {
    votes.observe({{7, "blue"}}, stamp, generations);
    EXPECT_EQ(votes.labels(), (Labels{{7, std::nullopt}}));
  }
  votes.observe({{7, "blue"}}, 2, generations);
  EXPECT_EQ(votes.labels(), (Labels{{7, std::nullopt}}));
  votes.observe({{7, "blue"}}, 3, generations);
  EXPECT_EQ(votes.labels(), (Labels{{7, "blue"}}));
  votes.observe({{7, "yellow"}}, 4, generations);
  EXPECT_EQ(votes.labels(), (Labels{{7, "blue"}}));
  votes.observe({{7, "yellow"}}, 5, generations);
  EXPECT_EQ(votes.labels(), (Labels{{7, std::nullopt}}));
  for (const std::int64_t stamp : {6, 7}) {
    votes.observe({{7, "yellow"}}, stamp, generations);
  }
  EXPECT_EQ(votes.labels(), (Labels{{7, "yellow"}}));
  votes.observe({}, 8, generations);
  EXPECT_EQ(votes.labels(), (Labels{{7, "yellow"}}));
}

TEST(Evidence, WindowOfOneConfirmsEachFrameAndTiesNeverConfirm)
{
  ColorEvidence single(1, 1, 1., .5);
  auto generations = single.update_map({{1, {0., 0., 0.}}});
  single.observe({{1, "blue"}}, 1, generations);
  EXPECT_EQ(single.labels().at(1), "blue");
  single.observe({{1, "orange"}}, 2, generations);
  EXPECT_EQ(single.labels().at(1), "orange");
  ColorEvidence pair(4, 2, .51, .5);
  generations = pair.update_map({{1, {0., 0., 0.}}});
  pair.observe({{1, "blue"}}, 1, generations);
  pair.observe({{1, "blue"}}, 2, generations);
  EXPECT_EQ(pair.labels().at(1), "blue");
  pair.observe({{1, "yellow"}}, 3, generations);
  pair.observe({{1, "yellow"}}, 4, generations);
  EXPECT_EQ(pair.labels().at(1), std::nullopt);
}

TEST(Evidence, IdReuseAndCumulativeMotionResetGeneration)
{
  ColorEvidence votes(5, 3, .7, .5);
  const auto old = votes.update_map({{7, {1., 2., 0.}}});
  for (const std::int64_t stamp : {1, 2, 3}) {
    votes.observe({{7, "blue"}}, stamp, old);
  }
  EXPECT_EQ(votes.labels().at(7), "blue");
  votes.update_map({{7, {1.3, 2., 0.}}});
  EXPECT_EQ(votes.labels().at(7), "blue");
  // The reference stays at the first position: 0.6 m in total resets the ID.
  const auto current = votes.update_map({{7, {1.6, 2., 0.}}});
  EXPECT_EQ(votes.labels().at(7), std::nullopt);
  EXPECT_NE(current.at(7), old.at(7));
  votes.observe({{7, "yellow"}}, 4, old);
  EXPECT_EQ(votes.labels().at(7), std::nullopt);
  votes.update_map({});
  EXPECT_TRUE(votes.labels().empty());
  votes.update_map({{7, {1.6, 2., 0.}}});
  for (const std::int64_t stamp : {5, 6, 7}) {
    votes.observe({{7, "yellow"}}, stamp, current);
  }
  EXPECT_EQ(votes.labels().at(7), std::nullopt);
}

TEST(Evidence, MotionExactlyAtResetDistanceKeepsGeneration)
{
  ColorEvidence votes(5, 3, .7, .5);
  const auto first = votes.update_map({{7, {0., 0., 0.}}});
  EXPECT_EQ(votes.update_map({{7, {.3, .4, 0.}}}), first);
  EXPECT_NE(votes.update_map({{7, {.3, .4, 1e-6}}}), first);
}

TEST(Evidence, CameraEligibilityExpiresAndConflictsUseFallback)
{
  ColorEvidence votes(5, 3, .7, .5);
  const auto generations = votes.update_map({{7, {1., 2., 0.}}});
  EXPECT_TRUE(votes.visible_labels(0, 50.).empty());
  for (const std::int64_t stamp : {100, 200}) {
    votes.observe({{7, "blue"}}, stamp, generations);
    EXPECT_TRUE(votes.visible_labels(stamp, 50.).empty());
  }
  votes.observe({{7, "blue"}}, 300, generations);
  EXPECT_EQ(votes.visible_labels(300, 50.), (ConeColors{{7, "blue"}}));
  EXPECT_EQ(votes.visible_labels(350, 50.), (ConeColors{{7, "blue"}}));
  EXPECT_TRUE(votes.visible_labels(351, 50.).empty());
  EXPECT_TRUE(votes.visible_labels(299, 50.).empty());
  EXPECT_TRUE(votes.visible_labels(300, kNan).empty());
  votes.observe({}, 400, generations);
  EXPECT_EQ(votes.labels().at(7), "blue");
  EXPECT_TRUE(votes.visible_labels(400, 50.).empty());
  votes.observe({{7, "yellow"}}, 500, generations);
  EXPECT_TRUE(votes.visible_labels(500, 50.).empty());
  votes.observe({{7, "blue"}}, 500, generations);
  EXPECT_TRUE(votes.visible_labels(500, 50.).empty());
  votes.observe({{7, "blue"}}, 600, generations);
  EXPECT_EQ(votes.visible_labels(600, 50.), (ConeColors{{7, "blue"}}));
}

TEST(Evidence, OldGenerationVisibilityCannotOverrideReusedIds)
{
  ColorEvidence votes(5, 3, .7, .5);
  const auto original = votes.update_map({{7, {1., 2., 0.}}});
  for (const std::int64_t stamp : {100, 200, 300}) {
    votes.observe({{7, "blue"}}, stamp, original);
  }
  EXPECT_EQ(votes.visible_labels(300, 50.), (ConeColors{{7, "blue"}}));
  votes.update_map({{7, {1.6, 2., 0.}}});
  EXPECT_TRUE(votes.visible_labels(300, 50.).empty());
  votes.update_map({});
  votes.update_map({{7, {1.6, 2., 0.}}});
  votes.observe({{7, "blue"}}, 400, original);
  EXPECT_TRUE(votes.visible_labels(400, 50.).empty());
}

TEST(Evidence, ConfirmedOrangeSurvivesCameraLossUntilIdReset)
{
  ColorEvidence votes(5, 3, .7, .5);
  const auto generations = votes.update_map({{7, {1., 2., 0.}}});
  for (const std::int64_t stamp : {100, 200, 300}) {
    votes.observe({{7, "orange"}}, stamp, generations);
  }
  EXPECT_EQ(votes.labels().at(7), "orange");
  EXPECT_TRUE(votes.visible_labels(1000, 50.).empty());
  votes.observe({}, 1100, generations);
  EXPECT_EQ(votes.labels().at(7), "orange");
  votes.update_map({{7, {2., 2., 0.}}});
  EXPECT_EQ(votes.labels().at(7), std::nullopt);
}

TEST(Evidence, ColorsForUnknownIdsAreIgnored)
{
  ColorEvidence votes(5, 1, .7, .5);
  const auto generations = votes.update_map({{7, {1., 2., 0.}}});
  votes.observe({{7, "blue"}, {8, "yellow"}}, 1, generations);
  EXPECT_EQ(votes.labels().size(), 1U);
  EXPECT_EQ(votes.visible_labels(1, 0.), (ConeColors{{7, "blue"}}));
}

}  // namespace
}  // namespace lhr_camera_lidar_fusion
