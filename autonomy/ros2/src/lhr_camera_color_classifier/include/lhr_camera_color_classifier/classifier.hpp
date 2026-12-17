#pragma once

#include <cstdint>
#include <span>
#include <string>
#include <utility>
#include <vector>

#include "lhr_perception_common/cone_color.hpp"

// The port of lhr_perception/camera_color_classifier.py and annotate_regions in cone_color.py.
namespace lhr_camera_color_classifier
{

// The parameters of the Python node, with its defaults.
struct ClassifierConfig
{
  std::int64_t min_region_area = lhr_perception_common::kDefaultMinRegionArea;
  lhr_perception_common::ColorThresholds thresholds =
    lhr_perception_common::default_color_thresholds();
};

// Draws a box and a label for each region on packed RGB rows, as annotate_regions does.
void annotate_regions(
  std::span<std::uint8_t> rgb, std::int64_t width, std::int64_t height,
  const std::vector<lhr_perception_common::ColorRegion> & regions);

// The debug image of one frame: packed RGB rows, height * width * 3 bytes.
// Throws std::invalid_argument with Python's message for a frame the node drops.
std::vector<std::uint8_t> debug_image(
  const lhr_perception_common::ImageView & image, const ClassifierConfig & config);

}  // namespace lhr_camera_color_classifier
