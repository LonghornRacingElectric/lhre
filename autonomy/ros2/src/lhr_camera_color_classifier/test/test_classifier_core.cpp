#include <gtest/gtest.h>

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <opencv2/core.hpp>
#include <stdexcept>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

#include "lhr_camera_color_classifier/classifier.hpp"

namespace lhr_camera_color_classifier
{
namespace
{

// libopencv and libtbb are not built with TSan, so TSan reports false races inside OpenCV.
// One OpenCV thread keeps the work on the test thread. Production keeps the thread pool.
class OpenCvOnTestThread : public ::testing::Environment
{
public:
  void SetUp() override { cv::setNumThreads(1); }
};

// gtest takes ownership of the environment.
const auto * const kOpenCvOnTestThread =
  ::testing::AddGlobalTestEnvironment(new OpenCvOnTestThread);

using Bytes = std::vector<std::uint8_t>;
using Pixel = std::vector<std::uint8_t>;
using lhr_perception_common::ImageView;

const Pixel kBlue{0, 0, 255};
const Pixel kYellow{255, 255, 0};
const Pixel kOrange{255, 100, 0};
const Pixel kGrey{120, 120, 120};

// Packed RGB rows of one background color, with rectangles painted on them.
struct Canvas
{
  int width;
  int height;
  Bytes rgb;

  Canvas(int canvas_width, int canvas_height, const Pixel & background)
  : width(canvas_width), height(canvas_height)
  {
    for (int index = 0; index < width * height; ++index) {
      rgb.insert(rgb.end(), background.begin(), background.end());
    }
  }

  // Rows y0..y1 and columns x0..x1, both half open.
  void paint(int x0, int y0, int x1, int y1, const Pixel & pixel)
  {
    for (int y = y0; y < y1; ++y) {
      for (int x = x0; x < x1; ++x) {
        std::copy(pixel.begin(), pixel.end(), rgb.begin() + (y * width + x) * 3);
      }
    }
  }

  Pixel at(const Bytes & image, int x, int y) const
  {
    const auto offset = static_cast<std::ptrdiff_t>((y * width + x) * 3);
    return {image.begin() + offset, image.begin() + offset + 3};
  }

  ImageView view() const { return {rgb, width, height, width * 3, "rgb8"}; }
};

// The frame of test_classifies_regions_and_rejects_noise_and_neutral_background.
Canvas python_frame()
{
  Canvas canvas(120, 80, kGrey);
  canvas.paint(10, 10, 25, 30, kBlue);
  canvas.paint(40, 10, 55, 30, kYellow);
  canvas.paint(70, 10, 85, 30, kOrange);
  canvas.paint(10, 50, 12, 52, kBlue);
  canvas.paint(40, 50, 55, 70, {255, 255, 255});
  return canvas;
}

// Re-encodes packed RGB rows with channels per pixel, blue first or not, and padding bytes.
Bytes encode(const Canvas & canvas, int channels, bool blue_first, int padding)
{
  Bytes data;
  for (int y = 0; y < canvas.height; ++y) {
    for (int x = 0; x < canvas.width; ++x) {
      auto pixel = canvas.at(canvas.rgb, x, y);
      if (blue_first) {
        std::swap(pixel[0], pixel[2]);
      }
      data.insert(data.end(), pixel.begin(), pixel.end());
      if (channels == 4) {
        data.push_back(255);
      }
    }
    data.insert(data.end(), static_cast<std::size_t>(padding), 99);
  }
  return data;
}

std::string message(const std::function<void()> & call)
{
  try {
    call();
  } catch (const std::invalid_argument & error) {
    return error.what();
  }
  return "no exception";
}

TEST(DebugImage, BoxesAndLabelsColorRegionsAndKeepsTheRest)
{
  const auto canvas = python_frame();
  const auto output = debug_image(canvas.view(), ClassifierConfig{});
  ASSERT_EQ(output.size(), canvas.rgb.size());
  EXPECT_NE(output, canvas.rgb);
  // Boxes are 2 px wide, in annotate_regions' colors, on the region's outer pixels.
  // The label can cover the top corners, so check the bottom ones.
  EXPECT_EQ(canvas.at(output, 10, 29), (Pixel{0, 128, 255}));
  EXPECT_EQ(canvas.at(output, 24, 29), (Pixel{0, 128, 255}));
  EXPECT_EQ(canvas.at(output, 54, 29), (Pixel{255, 255, 0}));
  EXPECT_EQ(canvas.at(output, 84, 29), (Pixel{255, 128, 0}));
  // Region interiors, the 4 px noise patch and the white patch are not drawn on.
  EXPECT_EQ(canvas.at(output, 17, 20), kBlue);
  EXPECT_EQ(canvas.at(output, 77, 20), kOrange);
  EXPECT_EQ(canvas.at(output, 10, 50), kBlue);
  EXPECT_EQ(canvas.at(output, 47, 60), (Pixel{255, 255, 255}));
  EXPECT_EQ(canvas.at(output, 100, 70), kGrey);
  // The label starts above the box, whose top edge begins at row 9.
  bool labelled = false;
  for (int y = 0; y < 9; ++y) {
    for (int x = 10; x < 40; ++x) {
      labelled = labelled || canvas.at(output, x, y) != kGrey;
    }
  }
  EXPECT_TRUE(labelled);
}

TEST(DebugImage, NeutralFrameComesBackUnchanged)
{
  const Canvas canvas(9, 11, kGrey);
  EXPECT_EQ(debug_image(canvas.view(), ClassifierConfig{}), canvas.rgb);
}

TEST(DebugImage, EveryEncodingAndRowPaddingGivesTheSameImage)
{
  const auto canvas = python_frame();
  const auto expected = debug_image(canvas.view(), ClassifierConfig{});
  for (const auto & [encoding, channels, blue_first] :
       {std::tuple{"rgb8", 3, false}, std::tuple{"bgr8", 3, true}, std::tuple{"rgba8", 4, false},
        std::tuple{"bgra8", 4, true}}) {
    for (const int padding : {0, 1, 7}) {
      SCOPED_TRACE(std::string(encoding) + " padding " + std::to_string(padding));
      const auto data = encode(canvas, channels, blue_first, padding);
      const ImageView view{
        data, canvas.width, canvas.height, canvas.width * channels + padding, encoding};
      EXPECT_EQ(debug_image(view, ClassifierConfig{}), expected);
    }
  }
}

TEST(DebugImage, PythonNodeFrameKeepsTheBlueCenter)
{
  // test_image_callback_preserves_header_and_drops_bad_frames: 20 x 20 bgr8 of BGR 255, 0, 0.
  Bytes data;
  for (int index = 0; index < 400; ++index) {
    data.insert(data.end(), {255, 0, 0});
  }
  const auto output = debug_image({data, 20, 20, 60, "bgr8"}, ClassifierConfig{});
  ASSERT_EQ(output.size(), 1200U);
  EXPECT_EQ(Bytes(output.begin() + 990, output.begin() + 993), (Bytes{0, 0, 255}));
}

TEST(DebugImage, AreaCutoffIsInclusiveAndThresholdsAreConfigurable)
{
  Canvas canvas(10, 10, {0, 0, 0});
  canvas.paint(2, 2, 4, 4, {255, 0, 0});
  ClassifierConfig config;
  config.min_region_area = 4;
  EXPECT_EQ(debug_image(canvas.view(), config), canvas.rgb);
  config.thresholds = {{"blue", {0, 100, 100, 0, 255, 255}}};
  EXPECT_NE(debug_image(canvas.view(), config), canvas.rgb);
  config.min_region_area = 5;
  EXPECT_EQ(debug_image(canvas.view(), config), canvas.rgb);
}

TEST(DebugImage, RejectsMalformedFramesWithPythonMessages)
{
  const ClassifierConfig config;
  const Bytes one(1);
  const Bytes three(3);
  EXPECT_EQ(
    message([&] { debug_image({one, 1, 1, 1, "mono8"}, config); }),
    "Unsupported image encoding: mono8");
  EXPECT_EQ(
    message([&] { debug_image({three, 2, 1, 3, "rgb8"}, config); }),
    "Invalid image dimensions or row stride");
  EXPECT_EQ(
    message([&] { debug_image({three, 1, 2, 3, "rgb8"}, config); }),
    "Image data length does not match height * step");
  EXPECT_EQ(
    message([&] { debug_image({{}, 0, 1, 0, "rgb8"}, config); }),
    "Invalid image dimensions or row stride");
  EXPECT_EQ(
    message([&] { debug_image({{}, 1, 0, 3, "rgb8"}, config); }),
    "Invalid image dimensions or row stride");
  EXPECT_EQ(
    message([&] { debug_image({Bytes(7), 1, 2, 4, "rgba8"}, config); }),
    "Image data length does not match height * step");
}

TEST(DebugImage, RejectsInvalidConfiguration)
{
  const Canvas canvas(4, 4, kGrey);
  ClassifierConfig config;
  config.min_region_area = 0;
  EXPECT_EQ(
    message([&] { debug_image(canvas.view(), config); }),
    "min_region_area must be a positive integer");
  config.min_region_area = 1;
  config.thresholds = {{"blue", {20, 0, 0, 10, 255, 255}}};
  EXPECT_EQ(message([&] { debug_image(canvas.view(), config); }), "blue: invalid HSV range");
}

// The bytes of rows y0..y1 and columns x0..x1, both half open.
Bytes crop(const Canvas & canvas, int x0, int y0, int x1, int y1)
{
  Bytes result;
  for (int y = y0; y < y1; ++y) {
    const auto row = canvas.rgb.begin() + static_cast<std::ptrdiff_t>(y * canvas.width) * 3;
    result.insert(result.end(), row + x0 * 3, row + x1 * 3);
  }
  return result;
}

TEST(AnnotateRegions, OutlinesTheRegionAndWritesItsColorAboveIt)
{
  const Pixel black{0, 0, 0};
  std::vector<Bytes> labels;
  for (const auto & [color, pixel] :
       {std::pair{"blue", Pixel{0, 128, 255}}, std::pair{"yellow", Pixel{255, 255, 0}},
        std::pair{"orange", Pixel{255, 128, 0}}}) {
    SCOPED_TRACE(color);
    Canvas canvas(160, 100, black);
    annotate_regions(canvas.rgb, 160, 100, {{color, 30, 40, 90, 35, 3150}});
    // The label may cover columns 28..89 and rows 26..40. Look at the box outside that area.
    for (int y = 0; y < 100; ++y) {
      for (int x = 0; x < 160; ++x) {
        if (x >= 28 && x < 90 && y >= 26 && y < 41) {
          continue;
        }
        // 0 on the outermost pixels of the region, positive inside it and negative outside it.
        const int depth = std::min({x - 30, 119 - x, y - 40, 74 - y});
        if (depth == 0) {
          ASSERT_EQ(canvas.at(canvas.rgb, x, y), pixel) << x << " " << y;
        } else if (depth < -1 || depth > 1) {
          ASSERT_EQ(canvas.at(canvas.rgb, x, y), black) << x << " " << y;
        }
      }
    }
    // Each side is more than one pixel wide, or it disappears when a viewer scales the image.
    for (const auto & [x, y, dx, dy] :
         {std::tuple{100, 40, 0, 1}, std::tuple{100, 74, 0, 1}, std::tuple{30, 60, 1, 0},
          std::tuple{119, 60, 1, 0}}) {
      EXPECT_TRUE(
        canvas.at(canvas.rgb, x - dx, y - dy) == pixel ||
        canvas.at(canvas.rgb, x + dx, y + dy) == pixel)
        << x << " " << y;
    }
    // The label is between the top of that area and the box, in shades of the box color.
    const auto label = crop(canvas, 32, 26, 90, 38);
    for (std::size_t channel = 0; channel < 3; ++channel) {
      int brightest = 0;
      for (std::size_t index = channel; index < label.size(); index += 3) {
        brightest = std::max<int>(brightest, label[index]);
      }
      EXPECT_LE(brightest, pixel[channel]);
      EXPECT_GE(brightest, pixel[channel] * 3 / 4);
    }
    // A region at the top of the frame has no room above it. The label is in the box, complete.
    Canvas top(160, 100, black);
    annotate_regions(top.rgb, 160, 100, {{color, 30, 0, 90, 35, 3150}});
    EXPECT_EQ(crop(top, 32, 2, 90, 14), label);
    labels.push_back(label);
  }
  // The text tells the colors apart, not only the shade. Compare which pixels have ink.
  for (auto & label : labels) {
    Bytes ink;
    for (std::size_t index = 0; index < label.size(); index += 3) {
      ink.push_back(label[index] + label[index + 1] + label[index + 2] > 0 ? 1 : 0);
    }
    label = ink;
  }
  EXPECT_NE(labels[0], labels[1]);
  EXPECT_NE(labels[0], labels[2]);
  EXPECT_NE(labels[1], labels[2]);
}

TEST(AnnotateRegions, RejectsUnknownColorsAndWrongBufferSizes)
{
  Canvas canvas(20, 20, kGrey);
  EXPECT_EQ(
    message([&] { annotate_regions(canvas.rgb, 20, 20, {{"red", 1, 1, 5, 5, 25}}); }),
    "Unknown region color: red");
  EXPECT_EQ(
    message([&] { annotate_regions(canvas.rgb, 20, 19, {}); }),
    "Expected packed RGB rows of height * width * 3 bytes");
  EXPECT_EQ(
    message([&] { annotate_regions({}, 0, 20, {}); }),
    "Expected packed RGB rows of height * width * 3 bytes");
  // Boxes past the frame edge are clipped, as in OpenCV from Python.
  annotate_regions(canvas.rgb, 20, 20, {{"orange", 15, 15, 10, 10, 100}});
  EXPECT_EQ(canvas.at(canvas.rgb, 15, 15), (Pixel{255, 128, 0}));
}

TEST(Config, DefaultsMatchThePythonNode)
{
  const ClassifierConfig config;
  EXPECT_EQ(config.min_region_area, 25);
  ASSERT_EQ(config.thresholds.size(), 3U);
  EXPECT_EQ(config.thresholds[0].first, "blue");
  EXPECT_EQ(config.thresholds[1].first, "yellow");
  EXPECT_EQ(config.thresholds[2].first, "orange");
  EXPECT_EQ(
    config.thresholds[0].second, (lhr_perception_common::HsvBounds{100, 100, 50, 130, 255, 255}));
}

}  // namespace
}  // namespace lhr_camera_color_classifier
