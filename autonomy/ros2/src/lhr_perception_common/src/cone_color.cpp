#include "lhr_perception_common/cone_color.hpp"

#include <algorithm>
#include <cstddef>
#include <limits>
#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>
#include <stdexcept>

namespace lhr_perception_common
{
namespace
{

// Runs Python's decode_image checks in its order and returns the channel count.
std::int64_t checked_channels(const ImageView & image)
{
  std::int64_t channels = 0;
  if (image.encoding == "rgb8" || image.encoding == "bgr8") {
    channels = 3;
  } else if (image.encoding == "rgba8" || image.encoding == "bgra8") {
    channels = 4;
  } else {
    throw std::invalid_argument("Unsupported image encoding: " + std::string(image.encoding));
  }
  // step / channels < width is step < width * channels without the overflow.
  if (image.width < 1 || image.height < 1 || image.step / channels < image.width) {
    throw std::invalid_argument("Invalid image dimensions or row stride");
  }
  const auto step = static_cast<std::size_t>(image.step);
  if (
    image.data.size() % step != 0 ||
    image.data.size() / step != static_cast<std::size_t>(image.height)) {
    throw std::invalid_argument("Image data length does not match height * step");
  }
  // shortcut: OpenCV sizes are int, so a frame over 2^31 pixels a side fails here, not in
  // Python. No camera comes near it.
  if (
    image.width > std::numeric_limits<int>::max() ||
    image.height > std::numeric_limits<int>::max()) {
    throw std::invalid_argument("Image is too large");
  }
  return channels;
}

bool blue_first(const ImageView & image) { return image.encoding.front() == 'b'; }

// A header over the caller's bytes avoids a copy. OpenCV only reads it.
cv::Mat pixel_header(const ImageView & image, std::int64_t channels)
{
  return {
    static_cast<int>(image.height), static_cast<int>(image.width),
    CV_8UC(static_cast<int>(channels)),
    // NOLINTNEXTLINE(cppcoreguidelines-pro-type-const-cast): cv::Mat has no const header.
    const_cast<std::uint8_t *>(image.data.data()), static_cast<std::size_t>(image.step)};
}

}  // namespace

ColorThresholds default_color_thresholds()
{
  return {
    {"blue", {100, 100, 50, 130, 255, 255}},
    {"yellow", {20, 100, 50, 35, 255, 255}},
    {"orange", {5, 100, 50, 19, 255, 255}}};
}

void validate_color_config(const ColorThresholds & thresholds, std::int64_t min_area)
{
  if (min_area < 1) {
    throw std::invalid_argument("min_region_area must be a positive integer");
  }
  const auto defaults = default_color_thresholds();
  constexpr std::array<std::int64_t, 3> kMaximum{179, 255, 255};
  for (const auto & [color, bounds] : thresholds) {
    if (std::none_of(defaults.begin(), defaults.end(), [&](const auto & entry) {
          return entry.first == color;
        })) {
      throw std::invalid_argument(color + ": expected six HSV bounds");
    }
    for (std::size_t channel = 0; channel < 3; ++channel) {
      const auto low = bounds[channel];
      const auto high = bounds[channel + 3];
      if (low < 0 || low > high || high > kMaximum.at(channel)) {
        throw std::invalid_argument(color + ": invalid HSV range");
      }
    }
  }
}

std::vector<std::uint8_t> decode_image(const ImageView & image)
{
  const auto channels = checked_channels(image);
  const auto pixels = pixel_header(image, channels);
  std::vector<std::uint8_t> rgb(static_cast<std::size_t>(image.width * image.height * 3));
  cv::Mat packed(pixels.rows, pixels.cols, CV_8UC3, rgb.data());
  if (channels == 4) {
    cv::cvtColor(pixels, packed, blue_first(image) ? cv::COLOR_BGRA2RGB : cv::COLOR_RGBA2RGB);
  } else if (blue_first(image)) {
    cv::cvtColor(pixels, packed, cv::COLOR_BGR2RGB);
  } else {
    pixels.copyTo(packed);
  }
  return rgb;
}

std::vector<ColorRegion> classify_regions(
  const ImageView & image, const ColorThresholds & thresholds, std::int64_t min_area)
{
  validate_color_config(thresholds, min_area);
  const auto pixels = pixel_header(image, checked_channels(image));
  // The HSV conversions skip a fourth channel, as Python's rgb[:, :, :3] does.
  cv::Mat hsv;
  cv::cvtColor(pixels, hsv, blue_first(image) ? cv::COLOR_BGR2HSV : cv::COLOR_RGB2HSV);
  std::vector<ColorRegion> regions;
  cv::Mat mask;
  cv::Mat labels;
  cv::Mat stats;
  cv::Mat centroids;
  for (const auto & [color, bounds] : thresholds) {
    cv::Scalar low;
    cv::Scalar high;
    for (std::size_t channel = 0; channel < 3; ++channel) {
      // Validation keeps each bound in 0..255, so the conversion to double is exact.
      low[static_cast<int>(channel)] = static_cast<double>(bounds.at(channel));
      high[static_cast<int>(channel)] = static_cast<double>(bounds.at(channel + 3));
    }
    cv::inRange(hsv, low, high, mask);
    const int count = cv::connectedComponentsWithStats(mask, labels, stats, centroids, 8);
    for (int label = 1; label < count; ++label) {
      const int area = stats.at<int>(label, cv::CC_STAT_AREA);
      if (area >= min_area) {
        regions.push_back(
          {color, stats.at<int>(label, cv::CC_STAT_LEFT), stats.at<int>(label, cv::CC_STAT_TOP),
           stats.at<int>(label, cv::CC_STAT_WIDTH), stats.at<int>(label, cv::CC_STAT_HEIGHT),
           area});
      }
    }
  }
  return regions;
}

ColorThresholds color_thresholds(
  const std::vector<std::pair<std::string, std::vector<std::int64_t>>> & bounds,
  std::int64_t min_area)
{
  ColorThresholds result;
  for (const auto & [color, values] : bounds) {
    if (values.size() != 6U) {
      // validate_config checks min_area and the earlier colors first.
      validate_color_config(result, min_area);
      throw std::invalid_argument(color + ": expected six HSV bounds");
    }
    HsvBounds converted{};
    std::copy(values.begin(), values.end(), converted.begin());
    result.emplace_back(color, converted);
  }
  validate_color_config(result, min_area);
  return result;
}

}  // namespace lhr_perception_common
