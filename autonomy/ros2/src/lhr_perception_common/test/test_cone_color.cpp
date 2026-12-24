#include <gtest/gtest.h>

#include <algorithm>
#include <cstdint>
#include <functional>
#include <limits>
#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>
#include <random>
#include <span>
#include <stdexcept>
#include <string>
#include <tuple>
#include <vector>

#include "lhr_perception_common/cone_color.hpp"

namespace lhr_perception_common
{
namespace
{

// libopencv and libtbb are not built with TSan, so TSan cannot see TBB join
// its workers and reports false races inside OpenCV. One OpenCV thread keeps
// the work on the test thread, so TSan checks only our code. Production keeps
// OpenCV's thread pool, as Python's cv2 does.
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

ImageView view(const Bytes & data, std::int64_t width, std::int64_t height, const char * encoding)
{
  return {data, width, height, static_cast<std::int64_t>(data.size()) / height, encoding};
}

// An RGB image of one background colour, with rectangles painted on it.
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

  void paint(int x0, int y0, int x1, int y1, const Pixel & pixel)
  {
    for (int y = y0; y < y1; ++y) {
      for (int x = x0; x < x1; ++x) {
        std::copy(pixel.begin(), pixel.end(), rgb.begin() + (y * width + x) * 3);
      }
    }
  }

  ImageView image() const { return view(rgb, width, height, "rgb8"); }
};

// Re-encodes packed RGB with padding bytes after each row.
Bytes encode(const Canvas & canvas, const std::string & encoding, int padding)
{
  Bytes result;
  for (int y = 0; y < canvas.height; ++y) {
    for (int x = 0; x < canvas.width; ++x) {
      const auto * pixel = canvas.rgb.data() + (y * canvas.width + x) * 3;
      if (encoding.front() == 'b') {
        result.insert(result.end(), {pixel[2], pixel[1], pixel[0]});
      } else {
        result.insert(result.end(), {pixel[0], pixel[1], pixel[2]});
      }
      if (encoding.size() == 5) {
        result.push_back(static_cast<std::uint8_t>(x * 37 + y));
      }
    }
    result.insert(result.end(), static_cast<std::size_t>(padding), 99);
  }
  return result;
}

using Summary = std::vector<std::tuple<std::string, int, int, int, int, int>>;

Summary summary(const std::vector<ColorRegion> & regions)
{
  Summary result;
  for (const auto & region : regions) {
    result.emplace_back(region.color, region.x, region.y, region.width, region.height, region.area);
  }
  return result;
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

}  // namespace

TEST(ConeColor, DefaultsKeepPythonOrderAndValues)
{
  const auto defaults = default_color_thresholds();
  ASSERT_EQ(defaults.size(), 3U);
  EXPECT_EQ(
    defaults[0], (std::pair<std::string, HsvBounds>{"blue", {100, 100, 50, 130, 255, 255}}));
  EXPECT_EQ(
    defaults[1], (std::pair<std::string, HsvBounds>{"yellow", {20, 100, 50, 35, 255, 255}}));
  EXPECT_EQ(defaults[2], (std::pair<std::string, HsvBounds>{"orange", {5, 100, 50, 19, 255, 255}}));
  EXPECT_EQ(kDefaultMinRegionArea, 25);
}

TEST(ConeColor, ValidationLimitsAndMessages)
{
  EXPECT_NO_THROW(validate_color_config({{"blue", {0, 0, 0, 179, 255, 255}}}, 1));
  EXPECT_NO_THROW(validate_color_config({{"orange", {7, 7, 7, 7, 7, 7}}}, 1));
  EXPECT_NO_THROW(validate_color_config({}, 1));
  EXPECT_EQ(
    message([] { validate_color_config(default_color_thresholds(), 0); }),
    "min_region_area must be a positive integer");
  EXPECT_EQ(
    message([] { validate_color_config({{"red", {0, 0, 0, 1, 1, 1}}}, 1); }),
    "red: expected six HSV bounds");
  for (const HsvBounds & bounds : std::vector<HsvBounds>{
         {0, 0, 0, 180, 255, 255},
         {0, 0, 0, 179, 256, 255},
         {0, 0, 0, 179, 255, 256},
         {-1, 0, 0, 10, 255, 255},
         {0, -1, 0, 10, 255, 255},
         {20, 0, 0, 10, 255, 255},
         {0, 0, 9, 10, 255, 8}}) {
    EXPECT_EQ(
      message([&] { validate_color_config({{"blue", bounds}}, 1); }), "blue: invalid HSV range");
  }
  // classify_regions checks the configuration before the image, as Python does.
  EXPECT_EQ(
    message([] { classify_regions({{}, 0, 0, 0, "mono8"}, default_color_thresholds(), 0); }),
    "min_region_area must be a positive integer");
}

TEST(ConeColor, ClassifiesRegionsAndRejectsNoiseAndNeutralBackground)
{
  Canvas canvas(120, 80, {120, 120, 120});
  canvas.paint(10, 10, 25, 30, {0, 0, 255});
  canvas.paint(40, 10, 55, 30, {255, 255, 0});
  canvas.paint(70, 10, 85, 30, {255, 100, 0});
  canvas.paint(10, 50, 12, 52, {0, 0, 255});
  canvas.paint(40, 50, 55, 70, {255, 255, 255});
  EXPECT_EQ(
    summary(classify_regions(canvas.image(), default_color_thresholds(), kDefaultMinRegionArea)),
    (Summary{
      {"blue", 10, 10, 15, 20, 300},
      {"yellow", 40, 10, 15, 20, 300},
      {"orange", 70, 10, 15, 20, 300}}));
}

TEST(ConeColor, MinimumAreaIsInclusiveAndThresholdsApply)
{
  Canvas canvas(10, 10, {0, 0, 0});
  canvas.paint(2, 2, 4, 4, {255, 0, 0});
  EXPECT_TRUE(classify_regions(canvas.image(), default_color_thresholds(), 4).empty());
  const ColorThresholds red_as_blue{{"blue", {0, 100, 100, 0, 255, 255}}};
  EXPECT_TRUE(classify_regions(canvas.image(), red_as_blue, 5).empty());
  EXPECT_EQ(
    summary(classify_regions(canvas.image(), red_as_blue, 4)), (Summary{{"blue", 2, 2, 2, 2, 4}}));
  EXPECT_TRUE(classify_regions(canvas.image(), {}, 1).empty());
}

TEST(ConeColor, DiagonalPixelsJoinOneRegion)
{
  Canvas canvas(4, 4, {0, 0, 0});
  canvas.paint(0, 0, 1, 1, {0, 0, 255});
  canvas.paint(1, 1, 2, 2, {0, 0, 255});
  canvas.paint(3, 3, 4, 4, {0, 0, 255});
  EXPECT_EQ(
    summary(classify_regions(canvas.image(), default_color_thresholds(), 1)),
    (Summary{{"blue", 0, 0, 2, 2, 2}, {"blue", 3, 3, 1, 1, 1}}));
}

TEST(ConeColor, SinglePixelAndAllZeroImages)
{
  Canvas pixel(1, 1, {255, 100, 0});
  EXPECT_EQ(
    summary(classify_regions(pixel.image(), default_color_thresholds(), 1)),
    (Summary{{"orange", 0, 0, 1, 1, 1}}));
  Canvas black(7, 5, {0, 0, 0});
  EXPECT_TRUE(classify_regions(black.image(), default_color_thresholds(), 1).empty());
}

TEST(ConeColor, DecodePaddedRowsAndChannelOrder)
{
  for (const auto & [encoding, pixel] : std::vector<std::pair<std::string, Pixel>>{
         {"rgb8", {10, 20, 30}},
         {"bgr8", {30, 20, 10}},
         {"rgba8", {10, 20, 30, 255}},
         {"bgra8", {30, 20, 10, 255}}}) {
    Bytes data(pixel);
    data.insert(data.end(), {99, 99});
    data.insert(data.end(), pixel.begin(), pixel.end());
    data.insert(data.end(), {88, 88});
    const auto step = static_cast<std::int64_t>(pixel.size()) + 2;
    EXPECT_EQ(decode_image({data, 1, 2, step, encoding}), (Bytes{10, 20, 30, 10, 20, 30}))
      << encoding;
  }
}

TEST(ConeColor, EveryEncodingClassifiesLikePackedRgb)
{
  std::mt19937 random(373);
  std::uniform_int_distribution<int> byte(0, 255);
  Canvas canvas(23, 17, {0, 0, 0});
  for (auto & value : canvas.rgb) {
    value = static_cast<std::uint8_t>(byte(random));
  }
  canvas.paint(3, 2, 11, 9, {0, 0, 255});
  canvas.paint(12, 8, 20, 16, {255, 220, 0});
  const ColorThresholds wide{
    {"blue", {0, 0, 0, 179, 255, 120}}, {"yellow", {0, 100, 100, 60, 255, 255}}};
  for (const auto & thresholds : {default_color_thresholds(), wide}) {
    const auto expected = summary(classify_regions(canvas.image(), thresholds, 1));
    ASSERT_FALSE(expected.empty());
    for (const char * encoding : {"rgb8", "bgr8", "rgba8", "bgra8"}) {
      for (int padding : {0, 1, 5}) {
        const auto data = encode(canvas, encoding, padding);
        const auto image = view(data, canvas.width, canvas.height, encoding);
        EXPECT_EQ(decode_image(image), canvas.rgb) << encoding << padding;
        EXPECT_EQ(summary(classify_regions(image, thresholds, 1)), expected) << encoding << padding;
      }
    }
  }
}

// classify_regions converts BGR and four-channel frames in place. Python reverses the channels
// and drops alpha first. Check every 24-bit colour gives the same HSV pixel both ways.
TEST(ConeColor, DirectConversionsMatchRgbForEveryColour)
{
  cv::Mat rgb(4096, 4096, CV_8UC3);
  cv::Mat rgba(4096, 4096, CV_8UC4);
  for (int index = 0; index < 1 << 24; ++index) {
    const auto red = static_cast<std::uint8_t>(index >> 16);
    const auto green = static_cast<std::uint8_t>(index >> 8);
    const auto blue = static_cast<std::uint8_t>(index);
    rgb.at<cv::Vec3b>(index >> 12, index & 4095) = {red, green, blue};
    // Alpha changes from pixel to pixel, so a conversion that reads it fails.
    rgba.at<cv::Vec4b>(index >> 12, index & 4095) = {
      red, green, blue, static_cast<std::uint8_t>(index * 7)};
  }
  cv::Mat expected;
  cv::cvtColor(rgb, expected, cv::COLOR_RGB2HSV);
  cv::Mat bgr;
  cv::cvtColor(rgb, bgr, cv::COLOR_RGB2BGR);
  cv::Mat bgra;
  cv::cvtColor(rgba, bgra, cv::COLOR_RGBA2BGRA);
  for (const auto & [input, code] :
       {std::pair{bgr, cv::COLOR_BGR2HSV}, std::pair{rgba, cv::COLOR_RGB2HSV},
        std::pair{bgra, cv::COLOR_BGR2HSV}}) {
    cv::Mat hsv;
    cv::cvtColor(input, hsv, code);
    ASSERT_EQ(hsv.type(), CV_8UC3);
    EXPECT_EQ(cv::norm(hsv, expected, cv::NORM_INF), 0.) << input.channels() << code;
  }
}

TEST(ConeColor, RejectsUnsupportedOrMalformedImages)
{
  const auto thresholds = default_color_thresholds();
  const std::vector<std::tuple<ImageView, std::string>> cases{
    {{{}, 1, 1, 1, "mono8"}, "Unsupported image encoding: mono8"},
    {{{}, 1, 1, 3, ""}, "Unsupported image encoding: "},
    {{{}, 2, 1, 3, "rgb8"}, "Invalid image dimensions or row stride"},
    {{{}, 1, 1, 3, "rgba8"}, "Invalid image dimensions or row stride"},
    {{{}, 0, 1, 0, "rgb8"}, "Invalid image dimensions or row stride"},
    {{{}, 1, 0, 3, "rgb8"}, "Invalid image dimensions or row stride"},
    {{{}, 1, 1, -3, "rgb8"}, "Invalid image dimensions or row stride"},
    {{{},
      std::numeric_limits<std::int64_t>::max() / 2,
      1,
      std::numeric_limits<std::int64_t>::max(),
      "rgb8"},
     "Invalid image dimensions or row stride"},
    {{{}, 1, 2, 3, "rgb8"}, "Image data length does not match height * step"},
  };
  for (const auto & [image, expected] : cases) {
    EXPECT_EQ(message([&] { decode_image(image); }), expected);
    EXPECT_EQ(message([&] { classify_regions(image, thresholds, 1); }), expected);
  }
  const Bytes three(3);
  EXPECT_EQ(
    message([&] { decode_image({three, 1, 2, 3, "rgb8"}); }),
    "Image data length does not match height * step");
  const Bytes four(4);
  EXPECT_EQ(
    message([&] { decode_image({four, 1, 1, 3, "rgb8"}); }),
    "Image data length does not match height * step");
  EXPECT_EQ(
    message([&] {
      decode_image(
        {four, std::numeric_limits<std::int64_t>::max() / 4, 1,
         std::numeric_limits<std::int64_t>::max() / 4 * 3, "rgb8"});
    }),
    "Image data length does not match height * step");
}

TEST(Thresholds, ConvertsParametersAndRejectsInOrder)
{
  const auto defaults = default_color_thresholds();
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
  EXPECT_EQ(
    message([&] { color_thresholds({{"red", {0, 0, 0, 1, 1, 1}}}, 1); }),
    "red: expected six HSV bounds");
}

}  // namespace lhr_perception_common
