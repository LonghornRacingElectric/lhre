#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstddef>
#include <optional>
#include <stdexcept>
#include <vector>

#include "lhr_skidpad_planner/skidpad_core.hpp"

namespace py = pybind11;

namespace lhr_skidpad_planner
{
namespace
{

using PoseArray = std::array<double, 3>;

Pose pose_from(const PoseArray & value) { return {value[0], value[1], value[2]}; }

PoseArray pose_array(const Pose & pose) { return {pose.x, pose.y, pose.yaw}; }

std::vector<Point> points_from(const py::buffer & buffer)
{
  const auto info = buffer.request();
  if (
    info.format != py::format_descriptor<double>::format() || info.ndim != 2 ||
    info.shape[1] != 2 ||
    (info.shape[0] > 0 &&
     (info.strides[1] != info.itemsize || info.strides[0] != 2 * info.itemsize))) {
    throw std::invalid_argument("Use a contiguous float64 array of shape (N, 2).");
  }

  const auto * data = static_cast<const double *>(info.ptr);
  std::vector<Point> points;
  points.reserve(static_cast<std::size_t>(info.shape[0]));
  for (py::ssize_t i = 0; i < info.size; i += 2) {
    points.push_back({data[i], data[i + 1]});
  }
  return points;
}

std::vector<std::array<double, 2>> points_array(std::span<const Point> points)
{
  std::vector<std::array<double, 2>> result;
  result.reserve(points.size());
  for (const Point point : points) {
    result.push_back({point.x, point.y});
  }
  return result;
}

// Visit each planner parameter with its node name. nose_m is not a parameter.
template <typename Config, typename Visit>
void visit_parameters(Config & config, const Visit & visit)
{
  visit("fit_inlier_distance", config.fit_inlier_distance);
  visit("fit_rms_limit", config.fit_rms_limit);
  visit("fit_min_cones_per_circle", config.fit_min_cones_per_circle);
  visit("fit_min_arc_deg", config.fit_min_arc_deg);
  visit("fit_max_offset_m", config.fit_max_offset_m);
  visit("fit_max_heading_deg", config.fit_max_heading_deg);
  visit("fit_stable_frames", config.fit_stable_frames);
  visit("fit_stable_m", config.fit_stable_m);
  visit("fit_range_m", config.fit_range_m);
  visit("refit_max_step_m", config.refit_max_step_m);
  visit("refit_max_step_deg", config.refit_max_step_deg);
  visit("refit_gain", config.refit_gain);
  visit("route_ahead_m", config.route_ahead_m);
  visit("exit_distance_m", config.exit_distance_m);
  visit("max_cte_m", config.max_cte_m);
  visit("odom_timeout_s", config.odom_timeout_s);
}

template <typename T>
void read(const py::dict & config, const char * name, T & value)
{
  if (config.contains(name)) {
    value = config[name].cast<T>();
  }
}

PlannerConfig config_from(const py::dict & values)
{
  PlannerConfig config;
  visit_parameters(
    config, [&values](const char * name, auto & value) { read(values, name, value); });
  read(values, "nose_m", config.nose_m);
  return config;
}

py::dict planner_defaults()
{
  const PlannerConfig config;
  py::dict values;
  visit_parameters(
    config, [&values](const char * name, const auto & value) { values[name] = value; });
  return values;
}

py::object fit_dict(const std::optional<LayoutFit> & fit)
{
  if (!fit) {
    return py::none();
  }
  py::dict result;
  result["pose"] = pose_array(fit->pose);
  result["rms"] = fit->rms;
  result["support"] = fit->support;
  result["rings"] = fit->rings;
  return result;
}

}  // namespace
}  // namespace lhr_skidpad_planner

PYBIND11_MODULE(lhr_skidpad_planner_core, module)
{
  using namespace lhr_skidpad_planner;
  py::module_::import("lhr_mission_manager_core");
  module.attr("SEGMENTS") = py::tuple(py::cast(SkidpadRoute::kSegments));
  module.attr("RING_COLORS") = py::tuple(py::cast(kRingColors));
  // The one source of the planner's parameter defaults: the launch file reads them here.
  module.def("planner_defaults", &planner_defaults);
  py::class_<SkidpadRoute>(module, "SkidpadRoute")
    .def(
      py::init<double, double, double, double>(), py::arg("start_y"), py::arg("exit_y"),
      py::arg("max_cte"), py::arg("spacing") = 0.2)
    .def(
      "update",
      [](SkidpadRoute & self, double x, double y, double yaw) { self.update({x, y, yaw}); })
    .def(
      "window",
      [](const SkidpadRoute & self, double ahead, double behind) {
        return points_array(self.window(ahead, behind));
      },
      py::arg("ahead"), py::arg("behind") = 0.5)
    .def_property_readonly("label", &SkidpadRoute::label)
    .def_property_readonly("done", &SkidpadRoute::done)
    .def_property_readonly("laps", &SkidpadRoute::laps, py::return_value_policy::reference_internal)
    .def_property_readonly("cte", &SkidpadRoute::cte)
    .def_property_readonly("fault", &SkidpadRoute::fault);

  py::class_<SkidpadCore>(module, "SkidpadCore")
    .def(py::init([](const py::dict & values) { return SkidpadCore(config_from(values)); }))
    .def(
      "odom",
      [](SkidpadCore & self, const PoseArray & pose, double now) {
        self.odom(pose_from(pose), now);
      })
    .def("mission", &SkidpadCore::mission)
    .def(
      "colors",
      [](SkidpadCore & self, const py::buffer & points, const std::vector<int> & colors) {
        self.colors(points_from(points), colors);
      })
    .def(
      "cones",
      [](SkidpadCore & self, const py::buffer & points) -> std::optional<PoseArray> {
        const auto layout = self.cones(points_from(points));
        return layout ? std::optional{pose_array(*layout)} : std::nullopt;
      })
    .def("tick", [](SkidpadCore & self, double now) {
      const Tick tick = self.tick(now);
      return py::make_tuple(points_array(tick.path), tick.emergency, tick.status_json);
    });

  module.def(
    "fit_layout", [](const py::buffer & points, const PoseArray & prior, const py::dict & values) {
      return fit_dict(fit_layout(points_from(points), pose_from(prior), config_from(values)));
    });
  module.def(
    "find_layout",
    [](const py::buffer & points, const PoseArray & car, double ahead, const py::dict & values) {
      return fit_dict(find_layout(points_from(points), pose_from(car), ahead, config_from(values)));
    });
  module.def(
    "color_check", [](
                     const PoseArray & pose, const py::buffer & points,
                     const std::vector<int> & colors, double threshold) {
      return color_check(pose_from(pose), points_from(points), colors, threshold);
    });
  module.def(
    "layout_residual",
    [](const PoseArray & pose, const std::array<double, 2> & point, std::size_t ring) {
      const auto result = layout_residual(pose_from(pose), {point[0], point[1]}, ring);
      return py::make_tuple(result.residual, result.jacobian);
    });
}
