#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstddef>
#include <cstdint>
#include <span>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_camera_color_classifier/classifier.hpp"

namespace py = pybind11;
namespace common = lhr_perception_common;
using lhr_camera_color_classifier::ClassifierConfig;

namespace
{

using Bounds = std::vector<std::pair<std::string, std::vector<std::int64_t>>>;

bool row_major(const py::buffer_info & info)
{
  py::ssize_t expected = info.itemsize;
  for (std::size_t dimension = info.shape.size(); dimension-- > 0;) {
    if (info.shape[dimension] > 1 && info.strides[dimension] != expected) {
      return false;
    }
    expected *= info.shape[dimension];
  }
  return true;
}

// A memoryview of shape (height, width, 3) needs no NumPy headers and is a buffer NumPy reads.
py::object rgb_view(const std::vector<std::uint8_t> & rgb, std::int64_t width, std::int64_t height)
{
  return py::module_::import("builtins")
    .attr("memoryview")(py::bytes(reinterpret_cast<const char *>(rgb.data()), rgb.size()))
    .attr("cast")("B", py::make_tuple(height, width, 3));
}

// Reads the attributes, so any object with a region's fields works, such as the ColorRegion of
// lhr_perception_common_core.
std::vector<common::ColorRegion> regions_from(const py::iterable & regions)
{
  std::vector<common::ColorRegion> result;
  for (const auto region : regions) {
    result.push_back(
      {py::cast<std::string>(region.attr("color")), py::cast<int>(region.attr("x")),
       py::cast<int>(region.attr("y")), py::cast<int>(region.attr("width")),
       py::cast<int>(region.attr("height")), py::cast<int>(region.attr("area"))});
  }
  return result;
}

}  // namespace

PYBIND11_MODULE(lhr_camera_color_classifier_core, module)
{
  module.doc() = "The camera color classifier's debug image, without ROS.";
  py::class_<ClassifierConfig>(module, "ClassifierConfig")
    .def(py::init<>())
    .def(
      py::init([](const Bounds & thresholds, std::int64_t min_region_area) {
        return ClassifierConfig{
          min_region_area, lhr_perception_common::color_thresholds(thresholds, min_region_area)};
      }),
      py::arg("thresholds"), py::arg("min_region_area"))
    .def_readonly("min_region_area", &ClassifierConfig::min_region_area)
    .def_readonly("thresholds", &ClassifierConfig::thresholds);
  module.def(
    "color_thresholds", &lhr_perception_common::color_thresholds, py::arg("bounds"),
    py::arg("min_area"));
  module.def(
    "debug_image",
    [](
      const py::buffer & data, std::int64_t width, std::int64_t height, std::int64_t step,
      const std::string & encoding, const ClassifierConfig & config) {
      const auto info = data.request();
      if (!row_major(info)) {
        throw std::invalid_argument("Image data must be contiguous");
      }
      const auto rgb = lhr_camera_color_classifier::debug_image(
        {{static_cast<const std::uint8_t *>(info.ptr),
          static_cast<std::size_t>(info.size * info.itemsize)},
         width,
         height,
         step,
         encoding},
        config);
      return rgb_view(rgb, width, height);
    },
    py::arg("data"), py::arg("width"), py::arg("height"), py::arg("step"), py::arg("encoding"),
    py::arg("config"));
  module.def(
    "annotate_regions",
    [](const py::buffer & rgb, const py::iterable & regions) {
      const auto info = rgb.request();
      if (
        info.format != py::format_descriptor<std::uint8_t>::format() || info.ndim != 3 ||
        info.shape[2] != 3 || !row_major(info)) {
        throw std::invalid_argument("Expected a contiguous uint8 RGB image");
      }
      const auto * begin = static_cast<const std::uint8_t *>(info.ptr);
      std::vector<std::uint8_t> result(begin, begin + info.size);
      lhr_camera_color_classifier::annotate_regions(
        result, info.shape[1], info.shape[0], regions_from(regions));
      return rgb_view(result, info.shape[1], info.shape[0]);
    },
    py::arg("rgb"), py::arg("regions"));
}
