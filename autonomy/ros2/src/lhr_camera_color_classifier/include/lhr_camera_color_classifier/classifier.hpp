#pragma once

#include <cstdint>
#include <span>
#include <string>
#include <utility>
#include <vector>

#include "lhr_perception_common/cone_color.hpp"

// Finds the blue, yellow and orange patches in a camera image and draws them on a debug image.
// It only shows candidates. It never changes the LiDAR map.
namespace lhr_camera_color_classifier
{

// The node parameters and their defaults.
struct ClassifierConfig
{
  std::int64_t min_region_area = lhr_perception_common::kDefaultMinRegionArea;
  lhr_perception_common::ColorThresholds thresholds =
    lhr_perception_common::default_color_thresholds();
};

// Draws a box and a label for each region on packed RGB rows, in place.
// Throws std::invalid_argument for an unknown color or a wrong buffer size.
void annotate_regions(
  std::span<std::uint8_t> rgb, std::int64_t width, std::int64_t height,
  const std::vector<lhr_perception_common::ColorRegion> & regions);

// The debug image of one frame: packed RGB rows, height * width * 3 bytes.
// Throws std::invalid_argument for a frame the node drops. The node logs the message.
std::vector<std::uint8_t> debug_image(
  const lhr_perception_common::ImageView & image, const ClassifierConfig & config);

}  // namespace lhr_camera_color_classifier
