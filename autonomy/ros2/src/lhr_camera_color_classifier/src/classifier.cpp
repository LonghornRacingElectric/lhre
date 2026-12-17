#include "lhr_camera_color_classifier/classifier.hpp"

#include <algorithm>
#include <array>
#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>
#include <stdexcept>
#include <string_view>

namespace lhr_camera_color_classifier
{
namespace
{

// annotate_regions' colors, in RGB order because the image is RGB.
cv::Scalar box_color(std::string_view color)
{
  constexpr std::array<std::pair<std::string_view, std::array<double, 3>>, 3> kColors{{
    {"blue", {0., 128., 255.}},
    {"yellow", {255., 255., 0.}},
    {"orange", {255., 128., 0.}},
  }};
  for (const auto & [name, rgb] : kColors) {
    if (name == color) {
      return {rgb[0], rgb[1], rgb[2]};
    }
  }
  throw std::invalid_argument("Unknown region color: " + std::string(color));
}

}  // namespace

lhr_perception_common::ColorThresholds color_thresholds(
  const std::vector<std::pair<std::string, std::vector<std::int64_t>>> & bounds,
  std::int64_t min_area)
{
  lhr_perception_common::ColorThresholds result;
  for (const auto & [color, values] : bounds) {
    if (values.size() != 6U) {
      // validate_config checks min_area and the earlier colors first.
      lhr_perception_common::validate_color_config(result, min_area);
      throw std::invalid_argument(color + ": expected six HSV bounds");
    }
    lhr_perception_common::HsvBounds converted{};
    std::copy(values.begin(), values.end(), converted.begin());
    result.emplace_back(color, converted);
  }
  lhr_perception_common::validate_color_config(result, min_area);
  return result;
}

void annotate_regions(
  std::span<std::uint8_t> rgb, std::int64_t width, std::int64_t height,
  const std::vector<lhr_perception_common::ColorRegion> & regions)
{
  if (
    width < 1 || height < 1 ||
    rgb.size() != static_cast<std::size_t>(width) * static_cast<std::size_t>(height) * 3U) {
    throw std::invalid_argument("Expected packed RGB rows of height * width * 3 bytes");
  }
  // decode_image limits both sides to int.
  cv::Mat image(static_cast<int>(height), static_cast<int>(width), CV_8UC3, rgb.data());
  for (const auto & region : regions) {
    const auto color = box_color(region.color);
    cv::rectangle(
      image, cv::Point(region.x, region.y),
      cv::Point(region.x + region.width - 1, region.y + region.height - 1), color, 2);
    cv::putText(
      image, region.color, cv::Point(region.x, std::max(12, region.y - 4)),
      cv::FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv::LINE_AA);
  }
}

std::vector<std::uint8_t> debug_image(
  const lhr_perception_common::ImageView & image, const ClassifierConfig & config)
{
  // Python decodes first, so a bad frame fails with decode_image's message.
  auto rgb = lhr_perception_common::decode_image(image);
  // Segmentation reads the message bytes. Only the output buffer is a copy.
  const auto regions =
    lhr_perception_common::classify_regions(image, config.thresholds, config.min_region_area);
  annotate_regions(rgb, image.width, image.height, regions);
  return rgb;
}

}  // namespace lhr_camera_color_classifier
