// Buffer checks avoid the incompatible NumPy C API in the Jazzy image.
#include <pybind11/functional.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cmath>
#include <cstdint>
#include <limits>
#include <memory>
#include <span>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_camera_lidar_fusion/fusion.hpp"

namespace py = pybind11;
namespace fusion = lhr_camera_lidar_fusion;

namespace
{

// The parameters in FUSION_DEFAULTS, in its order. Exactly one member pointer is set.
struct Setting
{
  const char * name;
  double fusion::FusionConfig::*real;
  std::int64_t fusion::FusionConfig::*integer;
};

using C = fusion::FusionConfig;
constexpr std::array<Setting, 10> kSettings{{
  {"process_hz", &C::process_hz, nullptr},
  {"map_max_age_sec", &C::map_max_age_sec, nullptr},
  {"camera_max_age_sec", &C::camera_max_age_sec, nullptr},
  {"sample_height_m", &C::sample_height_m, nullptr},
  {"max_color_range_m", &C::max_color_range_m, nullptr},
  {"pixel_margin", &C::pixel_margin, nullptr},
  {"vote_window", nullptr, &C::vote_window},
  {"min_color_votes", nullptr, &C::min_color_votes},
  {"min_color_fraction", &C::min_color_fraction, nullptr},
  {"id_reset_distance_m", &C::id_reset_distance_m, nullptr},
}};

py::dict fusion_defaults()
{
  const fusion::FusionConfig config;
  py::dict result;
  for (const auto & setting : kSettings) {
    if (setting.real != nullptr) {
      result[setting.name] = py::float_(config.*setting.real);
    } else {
      result[setting.name] = py::int_(config.*setting.integer);
    }
  }
  return result;
}

// Accepts an int for a float parameter, and nothing but an int for an integer parameter. A bool
// or another wrong type becomes a value that the check refuses.
void validate_settings(const py::object & values)
{
  fusion::FusionConfig config;
  for (const auto & setting : kSettings) {
    const py::object value = values[setting.name];
    const bool integer = PyLong_CheckExact(value.ptr()) != 0;
    if (setting.real != nullptr) {
      config.*setting.real = integer || PyFloat_CheckExact(value.ptr()) != 0
                               ? value.cast<double>()
                               : std::numeric_limits<double>::quiet_NaN();
    } else {
      config.*setting.integer = integer ? value.cast<std::int64_t>() : 0;
    }
  }
  fusion::validate_settings(config);
}

fusion::CameraCalibration calibration(const py::handle & info)
{
  const py::object roi = info.attr("roi");
  return {
    info.attr("width").cast<std::int64_t>(),
    info.attr("height").cast<std::int64_t>(),
    info.attr("p").cast<std::vector<double>>(),
    info.attr("r").cast<std::vector<double>>(),
    info.attr("d").cast<std::vector<double>>(),
    info.attr("binning_x").cast<std::int64_t>(),
    info.attr("binning_y").cast<std::int64_t>(),
    {roi.attr("x_offset").cast<std::int64_t>(), roi.attr("y_offset").cast<std::int64_t>(),
     roi.attr("width").cast<std::int64_t>(), roi.attr("height").cast<std::int64_t>(),
     roi.attr("do_rectify").cast<bool>()}};
}

// Takes a NumPy array or nested sequences.
Eigen::Matrix4d matrix_from(const py::object & matrix)
{
  const py::object array =
    py::module_::import("numpy").attr("ascontiguousarray")(matrix, py::arg("dtype") = "float64");
  const auto info = array.cast<py::buffer>().request();
  if (info.ndim != 2 || info.shape[0] != 4 || info.shape[1] != 4) {
    throw std::invalid_argument("Require a finite map-to-optical transform");
  }
  return Eigen::Map<const Eigen::Matrix<double, 4, 4, Eigen::RowMajor>>(
    static_cast<const double *>(info.ptr));
}

fusion::ConePositions positions_from(const py::dict & cones)
{
  fusion::ConePositions result;
  for (const auto & [cone_id, position] : cones) {
    result.emplace_back(cone_id.cast<fusion::ConeId>(), position.cast<fusion::Point3>());
  }
  return result;
}

py::dict positions_to(const fusion::ConePositions & positions)
{
  py::dict result;
  for (const auto & [cone_id, p] : positions) {
    result[py::int_(cone_id)] = py::make_tuple(p[0], p[1], p[2]);
  }
  return result;
}

py::dict pixels_to(const fusion::Pixels & pixels)
{
  py::dict result;
  for (const auto & [cone_id, pixel] : pixels) {
    result[py::int_(cone_id)] = py::make_tuple(pixel.u, pixel.v, pixel.max_width);
  }
  return result;
}

fusion::Pixels pixels_from(const py::dict & pixels)
{
  fusion::Pixels result;
  for (const auto & [cone_id, pixel] : pixels) {
    const auto [u, v, max_width] = pixel.cast<std::array<double, 3>>();
    result.emplace_back(cone_id.cast<fusion::ConeId>(), fusion::ConePixel{u, v, max_width});
  }
  return result;
}

std::vector<lhr_perception_common::ColorRegion> regions_from(const py::iterable & regions)
{
  std::vector<lhr_perception_common::ColorRegion> result;
  for (const auto & region : regions) {
    result.push_back(
      {region.attr("color").cast<std::string>(), region.attr("x").cast<int>(),
       region.attr("y").cast<int>(), region.attr("width").cast<int>(),
       region.attr("height").cast<int>(), region.attr("area").cast<int>()});
  }
  return result;
}

py::dict snapshot_to(const fusion::Snapshot & snapshot)
{
  py::list adds;
  for (const auto & add : snapshot.adds) {
    adds.append(py::make_tuple(add.id, add.ns, add.source_index));
  }
  py::dict result;
  result["deletions"] = snapshot.deletions;
  result["adds"] = adds;
  return result;
}

py::dict outputs_to(const fusion::Outputs & outputs)
{
  py::list publications;
  for (const auto & publication : outputs.publications) {
    publications.append(py::make_tuple(publication.classified, snapshot_to(publication.snapshot)));
  }
  py::dict result;
  result["publications"] = publications;
  result["warnings"] = outputs.warnings;
  result["dropped_cones"] = outputs.dropped_cones;
  result["reset"] = outputs.reset;
  result["accepted_map"] = outputs.accepted_map;
  return result;
}

bool row_major(const py::buffer_info & info)
{
  if (info.size == 0) {
    return true;
  }
  py::ssize_t expected = info.itemsize;
  for (std::size_t d = info.shape.size(); d-- > 0;) {
    if (info.shape[d] > 1 && info.strides[d] != expected) {
      return false;
    }
    expected *= info.shape[d];
  }
  return true;
}

// Keeps the Python buffer exported, so its bytes cannot move while the core queues them.
struct HeldImage
{
  py::buffer_info info;
  std::string encoding;
};

}  // namespace

PYBIND11_MODULE(lhr_camera_lidar_fusion_core, module)
{
  module.doc() = "The camera and LiDAR fusion core for parity tests and timing.";
  module.attr("FUSION_DEFAULTS") = fusion_defaults();
  module.def("validate_settings", &validate_settings);
  module.def("validate_calibration", [](const py::object & info) {
    fusion::validate_calibration(calibration(info));
  });
  module.def(
    "project_cones", [](
                       const py::dict & cones, const py::object & map_to_optical,
                       const py::object & info, double sample_height_m, double max_range_m) {
      // The calibration error comes before the transform error, as in the core.
      const auto camera = calibration(info);
      fusion::validate_calibration(camera);
      return pixels_to(fusion::project_cones(
        positions_from(cones), matrix_from(map_to_optical), camera, sample_height_m, max_range_m));
    });
  module.def(
    "associate_regions",
    [](const py::dict & pixels, const py::iterable & regions, double pixel_margin) {
      return fusion::associate_regions(pixels_from(pixels), regions_from(regions), pixel_margin);
    });
  module.def("resolve_cone_namespace", &fusion::resolve_cone_namespace);
  module.def("dist", &fusion::python_dist);
  module.def("marker_color", &fusion::marker_color);

  py::class_<fusion::ColorEvidence>(module, "ColorEvidence")
    .def(py::init<std::int64_t, std::int64_t, double, double>())
    .def(
      "update_map",
      [](fusion::ColorEvidence & evidence, const py::dict & positions) {
        return evidence.update_map(positions_from(positions));
      })
    .def("observe", &fusion::ColorEvidence::observe)
    .def("labels", &fusion::ColorEvidence::labels)
    .def("visible_labels", &fusion::ColorEvidence::visible_labels);

  auto config = py::class_<fusion::FusionConfig>(module, "FusionConfig").def(py::init<>());
  for (const auto & setting : kSettings) {
    if (setting.real != nullptr) {
      config.def_readwrite(setting.name, setting.real);
    } else {
      config.def_readwrite(setting.name, setting.integer);
    }
  }
  config.def_readwrite("min_region_area", &fusion::FusionConfig::min_region_area)
    .def_readwrite("thresholds", &fusion::FusionConfig::thresholds);

  py::class_<fusion::FusionCore>(module, "FusionCore")
    .def(py::init<fusion::FusionConfig, std::int64_t>(), py::arg("config"), py::arg("now_ns"))
    .def_property_readonly("config", &fusion::FusionCore::config, py::return_value_policy::copy)
    .def(
      "on_map",
      [](
        fusion::FusionCore & core, const py::iterable & markers, const py::function & equal,
        std::int64_t now_ns) {
        std::vector<fusion::MapMarker> decoded;
        for (const auto & item : markers) {
          const auto [id, ns, action, stamp, frame, x, y, z] = item.cast<std::tuple<
            fusion::ConeId, std::string, std::int32_t, std::int64_t, std::string, double, double,
            double>>();
          decoded.push_back({id, ns, action, stamp, frame, {x, y, z}});
        }
        const fusion::MarkersEqual same = [&equal](std::size_t a, std::size_t b) {
          return equal(a, b).cast<bool>();
        };
        return outputs_to(core.on_map(decoded, same, now_ns));
      },
      py::arg("markers"), py::arg("equal"), py::arg("now_ns"))
    .def(
      "on_image",
      [](
        fusion::FusionCore & core, std::int64_t stamp_ns, const std::string & frame_id,
        const py::buffer & data, std::int64_t width, std::int64_t height, std::int64_t step,
        const std::string & encoding) {
        auto held = std::make_shared<HeldImage>(HeldImage{data.request(), encoding});
        const auto & info = held->info;
        if (!row_major(info)) {
          throw std::invalid_argument("image data must be a contiguous buffer");
        }
        const std::span<const std::uint8_t> bytes(
          static_cast<const std::uint8_t *>(info.ptr),
          static_cast<std::size_t>(info.size * info.itemsize));
        fusion::CameraImage image{
          stamp_ns, frame_id, {bytes, width, height, step, held->encoding}, held};
        return outputs_to(core.on_image(std::move(image)));
      },
      py::arg("stamp_ns"), py::arg("frame_id"), py::arg("data"), py::arg("width"),
      py::arg("height"), py::arg("step"), py::arg("encoding"))
    .def(
      "on_info",
      [](
        fusion::FusionCore & core, std::int64_t stamp_ns, const std::string & frame_id,
        const py::object & info) { core.on_info({stamp_ns, frame_id, calibration(info)}); },
      py::arg("stamp_ns"), py::arg("frame_id"), py::arg("info"))
    .def(
      "process",
      [](fusion::FusionCore & core, std::int64_t now_ns, const py::function & lookup) {
        // The lookup returns the matrix, or the error text of a failed TF lookup.
        const fusion::TransformLookup transform = [&lookup](
                                                    const std::string & frame, std::int64_t stamp) {
          const py::object result = lookup(frame, stamp);
          if (py::isinstance<py::str>(result)) {
            throw fusion::TransformUnavailable(result.cast<std::string>());
          }
          return matrix_from(result);
        };
        return outputs_to(core.process(now_ns, transform));
      },
      py::arg("now_ns"), py::arg("lookup"))
    .def(
      "output_snapshot",
      [](const fusion::FusionCore & core, bool classified, std::int64_t now_ns) {
        return snapshot_to(core.output_snapshot(classified, now_ns));
      },
      py::arg("classified"), py::arg("now_ns"))
    .def(
      "publish_map",
      [](fusion::FusionCore & core, std::int64_t now_ns) {
        return outputs_to(core.publish_map(now_ns));
      },
      py::arg("now_ns"))
    .def_property_readonly("processed_stamp", &fusion::FusionCore::processed_stamp)
    .def_property_readonly("last_image_stamp", &fusion::FusionCore::last_image_stamp)
    .def_property_readonly("last_map_stamp", &fusion::FusionCore::last_map_stamp)
    .def_property_readonly("newest_stamp", &fusion::FusionCore::newest_stamp)
    .def_property_readonly("last_clock", &fusion::FusionCore::last_clock)
    .def(
      "images",
      [](const fusion::FusionCore & core) {
        py::list result;
        for (const auto & image : core.images()) {
          result.append(py::make_tuple(image.stamp_ns, image.frame_id));
        }
        return result;
      })
    .def(
      "infos",
      [](const fusion::FusionCore & core) {
        py::list result;
        for (const auto & info : core.infos()) {
          result.append(py::make_tuple(info.stamp_ns, info.frame_id));
        }
        return result;
      })
    .def(
      "map_history",
      [](const fusion::FusionCore & core) {
        py::list result;
        for (const auto & entry : core.map_history()) {
          result.append(py::make_tuple(
            entry.stamp_ns, positions_to(entry.positions), py::cast(entry.generations)));
        }
        return result;
      })
    .def(
      "current_map",
      [](const fusion::FusionCore & core) {
        py::list result;
        for (const auto & cone : core.current_map()) {
          result.append(py::make_tuple(cone.id, cone.ns, cone.source_index));
        }
        return result;
      })
    .def_property_readonly(
      "evidence", &fusion::FusionCore::evidence, py::return_value_policy::reference_internal)
    .def_readwrite("published_keys", &fusion::FusionCore::published_keys)
    .def_readwrite("classified_keys", &fusion::FusionCore::classified_keys);
}
