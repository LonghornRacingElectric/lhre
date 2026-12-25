#include <gtest/gtest.h>

#include <Eigen/Core>
#include <Eigen/Geometry>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <opencv2/core.hpp>
#include <string>
#include <utility>
#include <vector>

#include "lhr_camera_lidar_fusion/geometry.hpp"
#include "lhr_perception_common/cone_color.hpp"

// Draws cones with their stripes, as the camera of the car sees them, and gives the image to the
// segmentation and to the association.
namespace lhr_camera_lidar_fusion
{
namespace
{

// TSan cannot see into OpenCV's thread pool (test_fusion_core.cpp has the reason).
class OpenCvOnTestThread : public ::testing::Environment
{
public:
  void SetUp() override { cv::setNumThreads(1); }
};
const auto * const kOpenCvOnTestThread =
  ::testing::AddGlobalTestEnvironment(new OpenCvOnTestThread);

using Rgb = std::array<std::uint8_t, 3>;
constexpr Rgb kGround{128, 128, 128};
constexpr Rgb kBlack{0, 0, 0};
constexpr Rgb kWhite{255, 255, 255};
// The camera of vehicle/autonomy.yml: 1280 pixels and 110 deg wide, 1.15 m high and 5 deg down.
// The image keeps 440 of the 720 rows, because no cone is in the others.
constexpr int kWidth = 1280;
constexpr int kHeight = 440;
constexpr double kFocal = 448.13;
constexpr double kMiddleColumn = 639.5;
constexpr double kMiddleRow = 219.5;
constexpr double kCameraHeight = 1.15;
constexpr double kPitch = 0.0872664626;
constexpr double kBaseHeight = 0.01;

// The cones of lhr_trackgen/cone_geometry.py.
struct Cone
{
  std::string name;
  std::string color;
  Rgb paint;
  Rgb stripe;
  double height;
  double base;
  std::vector<std::pair<double, double>> stripes;
};

const std::vector<Cone> & kinds()
{
  static const std::vector<Cone> cones{
    {"small blue", "blue", {0, 51, 255}, kWhite, .325, .228, {{.16, .21}}},
    {"small yellow", "yellow", {255, 255, 0}, kBlack, .325, .228, {{.16, .21}}},
    {"small orange", "orange", {255, 89, 0}, kWhite, .325, .228, {{.16, .21}}},
    {"large orange", "orange", {255, 89, 0}, kWhite, .505, .285, {{.18, .23}, {.33, .38}}}};
  return cones;
}

// The map is x forward, y left and z up, with the origin on the ground below the camera.
Eigen::Matrix4d map_to_optical()
{
  Eigen::Matrix3d axes;
  axes << 0., -1., 0., 0., 0., -1., 1., 0., 0.;
  const Eigen::Matrix3d down =
    Eigen::AngleAxisd(kPitch, Eigen::Vector3d::UnitY()).toRotationMatrix();
  Eigen::Matrix4d matrix = Eigen::Matrix4d::Identity();
  matrix.topLeftCorner<3, 3>() = axes * down.transpose();
  matrix.topRightCorner<3, 1>() =
    -matrix.topLeftCorner<3, 3>() * Eigen::Vector3d(0., 0., kCameraHeight);
  return matrix;
}

CameraCalibration camera()
{
  CameraCalibration info;
  info.width = kWidth;
  info.height = kHeight;
  info.p = {kFocal, 0., kMiddleColumn, 0., 0., kFocal, kMiddleRow, 0., 0., 0., 1., 0.};
  info.r = {1., 0., 0., 0., 1., 0., 0., 0., 1.};
  info.d = std::vector<double>(5, 0.);
  return info;
}

// The color that a ray from the camera hits: the cone body, the top of its base or the ground.
Rgb hit(const Cone & cone, const Eigen::Vector2d & place, const Eigen::Vector3d & ray)
{
  const double slope = cone.base / 2. / cone.height;
  const Eigen::Vector2d offset = -place;
  const double to_apex = cone.height - kCameraHeight;
  // |offset + t ray|^2 = (slope (to_apex - t ray_z))^2
  const double a = ray.head<2>().squaredNorm() - slope * slope * ray.z() * ray.z();
  const double b = 2. * (offset.dot(ray.head<2>()) + slope * slope * to_apex * ray.z());
  const double c = offset.squaredNorm() - slope * slope * to_apex * to_apex;
  const double root = b * b - 4. * a * c;
  if (root >= 0.) {
    const double t = (-b - std::sqrt(root)) / (2. * a);
    const double z = kCameraHeight + t * ray.z();
    if (t > 0. && z >= kBaseHeight && z <= cone.height) {
      const bool stripe = std::any_of(
        cone.stripes.begin(), cone.stripes.end(),
        [z](const auto & band) { return band.first <= z && z <= band.second; });
      return stripe ? cone.stripe : cone.paint;
    }
  }
  if (ray.z() < 0.) {
    const Eigen::Vector2d on_base =
      offset + (kBaseHeight - kCameraHeight) / ray.z() * ray.head<2>();
    if (on_base.cwiseAbs().maxCoeff() <= cone.base / 2.) {
      return cone.paint;
    }
  }
  return kGround;
}

// The color that fusion gives to one cone on gray ground, or "none".
std::string color_of(const Cone & cone, double x, double y)
{
  const Eigen::Matrix4d matrix = map_to_optical();
  const Eigen::Matrix3d to_map = matrix.topLeftCorner<3, 3>().transpose();
  std::vector<std::uint8_t> rgb(static_cast<std::size_t>(kWidth) * kHeight * 3U, kGround[0]);
  // Only the pixels around the cone need a ray.
  const Eigen::Vector4d middle = matrix * Eigen::Vector4d(x, y, cone.height / 2., 1.);
  const double middle_u = kFocal * middle.x() / middle.z() + kMiddleColumn;
  const double middle_v = kFocal * middle.y() / middle.z() + kMiddleRow;
  const double reach = kFocal * cone.height / x + 5.;
  const auto from = [reach](double at) { return std::max(0, static_cast<int>(at - reach)); };
  const auto to = [reach](double at, int size) {
    return std::min(size, static_cast<int>(at + reach));
  };
  for (int v = from(middle_v); v < to(middle_v, kHeight); ++v) {
    for (int u = from(middle_u); u < to(middle_u, kWidth); ++u) {
      const Eigen::Vector3d ray =
        to_map * Eigen::Vector3d((u - kMiddleColumn) / kFocal, (v - kMiddleRow) / kFocal, 1.);
      const auto color = hit(cone, {x, y}, ray);
      std::copy(
        color.begin(), color.end(),
        rgb.begin() + (static_cast<std::ptrdiff_t>(v) * kWidth + u) * 3);
    }
  }
  const FusionConfig config;
  const auto regions = lhr_perception_common::classify_regions(
    {rgb, kWidth, kHeight, std::int64_t{kWidth} * 3, "rgb8"}, config.thresholds,
    config.min_region_area);
  const auto pixels = project_cones(
    {{1, {x, y, 0.}}}, matrix, camera(), config.sample_height_m, config.max_color_range_m);
  const auto colors = associate_regions(pixels, regions, config.pixel_margin);
  const auto found = colors.find(1);
  return found == colors.end() ? "none" : found->second;
}

TEST(StripedCone, GetsItsColorAtEachDistance)
{
  // One edge of a 3 m wide lane, and a cone up to 45 deg to the side, where the image stretches
  // it. From 14.75 m, the base patch of a small cone can have fewer pixels than min_region_area.
  for (const auto & cone : kinds()) {
    for (const double side : {1.5, -3.}) {
      std::string missed;
      for (double distance = 3.; distance <= 14.5; distance += .5) {
        const double x = std::sqrt(distance * distance - side * side);
        if (x < std::abs(side)) {
          continue;
        }
        const auto color = color_of(cone, x, side);
        if (color != cone.color) {
          missed += " " + std::to_string(distance).substr(0, 5) + " m: " + color;
        }
      }
      EXPECT_EQ(missed, "") << cone.name << " cone, " << side << " m to the side";
    }
  }
}

}  // namespace
}  // namespace lhr_camera_lidar_fusion
