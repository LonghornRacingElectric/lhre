// Buffer checks avoid the incompatible NumPy C API in the Jazzy image.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstddef>
#include <optional>
#include <span>
#include <stdexcept>
#include <string>
#include <tuple>
#include <vector>

#include "lhr_lidar_cone_detector/detector.hpp"

namespace py = pybind11;
namespace detector = lhr_lidar_cone_detector;

namespace
{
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

std::span<const float> points_view(const py::buffer & xyz)
{
  const auto info = xyz.request();
  const bool shape_ok =
    (info.ndim == 2 && info.shape[1] == 3) || (info.ndim == 1 && info.shape[0] % 3 == 0);
  if (info.format != py::format_descriptor<float>::format() || !shape_ok || !row_major(info)) {
    throw std::invalid_argument("xyz must be contiguous float32 with shape (N, 3) or (3N,)");
  }
  return {static_cast<const float *>(info.ptr), static_cast<std::size_t>(info.size)};
}

std::vector<detector::DetectorCore::Point> double_points(const py::buffer & points, bool xy = false)
{
  const auto info = points.request();
  if (
    info.format != py::format_descriptor<double>::format() || info.ndim != 2 ||
    (info.shape[1] != 3 && (!xy || info.shape[1] != 2)) || !row_major(info)) {
    throw std::invalid_argument(
      "points must be contiguous float64 with shape (N, 3), or (N, 2) for is_cone");
  }
  const auto * data = static_cast<const double *>(info.ptr);
  std::vector<detector::DetectorCore::Point> out;
  out.reserve(static_cast<std::size_t>(info.shape[0]));
  for (py::ssize_t i = 0; i < info.shape[0]; ++i) {
    const auto offset = i * info.shape[1];
    out.push_back({data[offset], data[offset + 1], info.shape[1] == 3 ? data[offset + 2] : 0.0});
  }
  return out;
}

std::span<const double> times_view(const py::buffer & times)
{
  const auto info = times.request();
  if (
    info.format != py::format_descriptor<double>::format() || info.ndim != 1 || !row_major(info)) {
    throw std::invalid_argument("times must be contiguous float64 with shape (N,)");
  }
  return {static_cast<const double *>(info.ptr), static_cast<std::size_t>(info.size)};
}

Eigen::Isometry3d transform_from(const py::object & matrix)
{
  Eigen::Isometry3d transform = Eigen::Isometry3d::Identity();
  if (matrix.is_none()) {
    return transform;
  }
  const auto info = matrix.cast<py::buffer>().request();
  if (
    info.format != py::format_descriptor<double>::format() || info.ndim != 2 ||
    info.shape[0] != 4 || info.shape[1] != 4 || !row_major(info)) {
    throw std::invalid_argument("transform must be a contiguous 4x4 float64 array");
  }
  transform.matrix() = Eigen::Map<const Eigen::Matrix<double, 4, 4, Eigen::RowMajor>>(
    static_cast<const double *>(info.ptr));
  return transform;
}
detector::GroundFitReason reason_from(const std::string & name)
{
  for (const auto reason :
       {detector::GroundFitReason::ok, detector::GroundFitReason::too_few_points,
        detector::GroundFitReason::too_few_inliers, detector::GroundFitReason::degenerate,
        detector::GroundFitReason::tilt, detector::GroundFitReason::offset}) {
    if (name == detector::reason_name(reason)) {
      return reason;
    }
  }
  throw std::invalid_argument("Unknown ground fit reason: " + name);
}
}  // namespace

PYBIND11_MODULE(lhr_lidar_cone_detector_core, module)
{
  module.doc() = "The LiDAR cone detector core for tests and offline tools.";
  using detector::GroundFitConfig;
  using detector::GroundPlane;
  py::class_<GroundFitConfig>(module, "GroundFitConfig")
    .def(py::init<>())
    .def_readwrite("max_points", &GroundFitConfig::max_points)
    .def_readwrite("min_range", &GroundFitConfig::min_range)
    .def_readwrite("max_range", &GroundFitConfig::max_range)
    .def_readwrite("window", &GroundFitConfig::window)
    .def_readwrite("inlier_threshold", &GroundFitConfig::inlier_threshold)
    .def_readwrite("trim_passes", &GroundFitConfig::trim_passes)
    .def_readwrite("min_inliers", &GroundFitConfig::min_inliers)
    .def_readwrite("min_spread", &GroundFitConfig::min_spread)
    .def_readwrite("max_tilt_deg", &GroundFitConfig::max_tilt_deg)
    .def_readwrite("max_offset", &GroundFitConfig::max_offset)
    .def("validate", &GroundFitConfig::validate);
  py::class_<GroundPlane>(module, "GroundPlane")
    .def(py::init([](
                    double slope_x, double slope_y, double height, std::int64_t candidates,
                    std::int64_t inliers, const std::string & reason) {
      return GroundPlane{slope_x, slope_y, height, candidates, inliers, reason_from(reason)};
    }))
    .def_readonly("slope_x", &GroundPlane::slope_x)
    .def_readonly("slope_y", &GroundPlane::slope_y)
    .def_readonly("height", &GroundPlane::height)
    .def_readonly("candidates", &GroundPlane::candidates)
    .def_readonly("inliers", &GroundPlane::inliers)
    .def_property_readonly(
      "reason", [](const GroundPlane & plane) { return detector::reason_name(plane.reason); })
    .def_property_readonly("valid", &GroundPlane::valid)
    .def_property_readonly("roll", &GroundPlane::roll)
    .def_property_readonly("pitch", &GroundPlane::pitch)
    .def_property_readonly("tilt", &GroundPlane::tilt)
    .def_property_readonly("offset", &GroundPlane::offset)
    .def(
      "heights",
      [](const GroundPlane & plane, const py::buffer & points) {
        std::vector<double> out;
        for (const auto & point : double_points(points)) {
          out.push_back(plane.height_above(point));
        }
        return out;
      })
    .def("__eq__", [](const GroundPlane & a, const GroundPlane & b) { return a == b; });
  py::class_<detector::ReliefPeak>(module, "ReliefPeak")
    .def_readonly("height", &detector::ReliefPeak::height)
    .def_readonly("x", &detector::ReliefPeak::x)
    .def_readonly("y", &detector::ReliefPeak::y);
  module.def(
    "fit_ground_plane",
    [](
      const py::buffer & points, const std::tuple<double, double> & sensor_xy,
      const GroundFitConfig & config, const std::tuple<double, double, double> & car_box) {
      const auto values = double_points(points);
      return detector::fit_ground_plane(
        values, std::get<0>(sensor_xy), std::get<1>(sensor_xy), config,
        {std::get<0>(car_box), std::get<1>(car_box), std::get<2>(car_box)});
    },
    py::arg("points"), py::arg("sensor_xy"), py::arg("config"), py::arg("car_box"));
  module.def("ground_record_json", &detector::ground_record_json);
  module.def(
    "car_box",
    [](double wheel_radius_m, double body_front_x_m, double half_track_m, double wheel_width_m) {
      const auto box =
        detector::car_box(wheel_radius_m, body_front_x_m, half_track_m, wheel_width_m);
      return std::make_tuple(box.x_min, box.x_max, box.half_width);
    },
    py::arg("wheel_radius_m"), py::arg("body_front_x_m"), py::arg("half_track_m"),
    py::arg("wheel_width_m"));
  py::class_<detector::DetectorConfig>(module, "DetectorConfig")
    .def(py::init<>())
    .def_readwrite("sensor_transform_source", &detector::DetectorConfig::sensor_transform_source)
    .def_readwrite("height_filter_frame", &detector::DetectorConfig::height_filter_frame)
    .def_readwrite("max_range", &detector::DetectorConfig::max_range)
    .def_readwrite("min_range", &detector::DetectorConfig::min_range)
    .def_readwrite("ground_z_min", &detector::DetectorConfig::ground_z_min)
    .def_readwrite("ground_z_max", &detector::DetectorConfig::ground_z_max)
    .def_readwrite("ground_model", &detector::DetectorConfig::ground_model)
    .def_readwrite("ground_fit", &detector::DetectorConfig::ground_fit)
    .def_readwrite("stack_window_sec", &detector::DetectorConfig::stack_window_sec)
    .def_readwrite("stack_max_frames", &detector::DetectorConfig::stack_max_frames)
    .def_readwrite("transform_wait_sec", &detector::DetectorConfig::transform_wait_sec)
    .def_readwrite("cluster_radius", &detector::DetectorConfig::cluster_radius)
    .def_readwrite("min_cluster_points", &detector::DetectorConfig::min_cluster_points)
    .def_readwrite("max_cluster_extent", &detector::DetectorConfig::max_cluster_extent)
    .def_readwrite("max_cluster_points", &detector::DetectorConfig::max_cluster_points)
    .def_readwrite("dedup_radius", &detector::DetectorConfig::dedup_radius)
    .def_readwrite("min_cone_sightings", &detector::DetectorConfig::min_cone_sightings)
    .def_readwrite("max_empty_scans", &detector::DetectorConfig::max_empty_scans)
    .def_readwrite("publish_hz", &detector::DetectorConfig::publish_hz)
    .def_readwrite("classify_sides", &detector::DetectorConfig::classify_sides)
    .def_readwrite("side_vote_max_range", &detector::DetectorConfig::side_vote_max_range)
    .def_readwrite("side_vote_max_forward", &detector::DetectorConfig::side_vote_max_forward)
    .def_readwrite("side_vote_max_lateral", &detector::DetectorConfig::side_vote_max_lateral)
    .def_readwrite("side_vote_deadband", &detector::DetectorConfig::side_vote_deadband)
    .def_readwrite("side_update_distance", &detector::DetectorConfig::side_update_distance)
    .def_readwrite("side_confirmations", &detector::DetectorConfig::side_confirmations)
    .def_readwrite("boundary_link_distance", &detector::DetectorConfig::boundary_link_distance)
    .def_readwrite("boundary_gap_distance", &detector::DetectorConfig::boundary_gap_distance)
    .def_readwrite("boundary_gap_angle_deg", &detector::DetectorConfig::boundary_gap_angle_deg)
    .def_readwrite("car_x_min", &detector::DetectorConfig::car_x_min)
    .def_readwrite("car_x_max", &detector::DetectorConfig::car_x_max)
    .def_readwrite("car_half_width", &detector::DetectorConfig::car_half_width);
  py::class_<detector::DetectorCore>(module, "DetectorCore")
    .def(py::init<const detector::DetectorConfig &>())
    .def_property_readonly("config", &detector::DetectorCore::config, py::return_value_policy::copy)
    .def_readwrite("cone_map", &detector::DetectorCore::cone_map)
    .def_readonly("cone_ids", &detector::DetectorCore::cone_ids)
    .def_readwrite("cone_sides", &detector::DetectorCore::cone_sides)
    .def_readwrite("side_votes", &detector::DetectorCore::side_votes)
    .def_readonly("last_scan_ns", &detector::DetectorCore::last_scan_ns)
    .def_property_readonly(
      "last_scan",
      [](const detector::DetectorCore & core) -> py::object {
        if (!core.last_scan) {
          return py::none();
        }
        return py::make_tuple(core.last_scan->stamp_ns, core.last_scan->positions);
      })
    .def_readonly("last_ground", &detector::DetectorCore::last_ground)
    .def_readonly("last_relief", &detector::DetectorCore::last_relief)
    .def_readonly("ground_frames", &detector::DetectorCore::ground_frames)
    .def_readonly("ground_fallbacks", &detector::DetectorCore::ground_fallbacks)
    .def("history_size", &detector::DetectorCore::history_size)
    .def("clear", &detector::DetectorCore::clear)
    .def(
      "observe_odometry",
      [](
        detector::DetectorCore & core, std::int64_t stamp_ns, double x, double y, double yaw,
        double speed,
        double yaw_rate) { return core.observe_odometry({stamp_ns, x, y, yaw, speed, yaw_rate}); },
      py::arg("stamp_ns"), py::arg("x"), py::arg("y"), py::arg("yaw"), py::arg("speed"),
      py::arg("yaw_rate"))
    .def("observe_mission", &detector::DetectorCore::observe_mission, py::arg("state"))
    .def(
      "process",
      [](
        detector::DetectorCore & core, const py::buffer & xyz, std::int64_t stamp_ns,
        const py::object & sensor_to_base, const py::object & base_to_map,
        const std::optional<py::buffer> & times,
        const std::optional<std::tuple<std::int64_t, py::object, std::int64_t, py::object>> &
          motion) {
        if (times.has_value() != motion.has_value()) {
          throw std::invalid_argument("times and motion go together");
        }
        std::optional<detector::Deskew> deskew;
        if (motion) {
          const auto & [first_ns, first, last_ns, last] = *motion;
          deskew = detector::Deskew{
            times_view(*times), first_ns, transform_from(first), last_ns, transform_from(last)};
        }
        return core.process(
          points_view(xyz), stamp_ns, transform_from(sensor_to_base), transform_from(base_to_map),
          deskew);
      },
      py::arg("xyz"), py::arg("stamp_ns"), py::arg("sensor_to_base") = py::none(),
      py::arg("base_to_map") = py::none(), py::arg("times") = py::none(),
      py::arg("motion") = py::none())
    .def(
      "stack_scan",
      [](detector::DetectorCore & core, std::int64_t stamp_ns, const py::buffer & points) {
        return core.stack_scan(stamp_ns, double_points(points));
      })
    .def(
      "cluster",
      [](const detector::DetectorCore & core, const py::buffer & points) {
        return core.cluster(double_points(points));
      })
    .def(
      "is_cone",
      [](const detector::DetectorCore & core, const py::buffer & points) {
        return core.is_cone(double_points(points, true));
      })
    .def("update_side_classification", [](detector::DetectorCore & core, const py::object & pose) {
      core.update_side_classification(
        {pose.attr("stamp_ns").cast<std::int64_t>(), pose.attr("x").cast<double>(),
         pose.attr("y").cast<double>(), pose.attr("yaw").cast<double>()});
    });
}
