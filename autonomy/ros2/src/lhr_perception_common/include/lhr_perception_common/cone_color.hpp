#pragma once

#include <array>
#include <cstdint>
#include <span>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace lhr_perception_common
{

// OpenCV HSV: hue 0..179, saturation and value 0..255.
using HsvBounds = std::array<std::int64_t, 6>;  // lo_h, lo_s, lo_v, hi_h, hi_s, hi_v
// Regions come out in this order, so it follows Python's DEFAULT_THRESHOLDS.
using ColorThresholds = std::vector<std::pair<std::string, HsvBounds>>;

ColorThresholds default_color_thresholds();
inline constexpr std::int64_t kDefaultMinRegionArea = 25;

struct ColorRegion
{
  std::string color;
  int x;
  int y;
  int width;
  int height;
  int area;
};

// A ROS image buffer. The data is not copied.
struct ImageView
{
  std::span<const std::uint8_t> data;
  std::int64_t width;
  std::int64_t height;
  std::int64_t step;
  std::string_view encoding;  // rgb8, bgr8, rgba8 or bgra8
};

void validate_color_config(const ColorThresholds & thresholds, std::int64_t min_area);

// Converts the <color>_hsv integer arrays and validates them with min_area.
// A wrong length fails where validate_config would fail for it.
ColorThresholds color_thresholds(
  const std::vector<std::pair<std::string, std::vector<std::int64_t>>> & bounds,
  std::int64_t min_area);

// Packed RGB rows, height * width * 3 bytes.
std::vector<std::uint8_t> decode_image(const ImageView & image);

std::vector<ColorRegion> classify_regions(
  const ImageView & image, const ColorThresholds & thresholds, std::int64_t min_area);

}  // namespace lhr_perception_common
