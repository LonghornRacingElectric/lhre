// The pursuit core for Python: the package's Python tests and the parity
// adapter (lhr_control.parity) run the core through it.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

#include "lhr_control/pursuit.hpp"

namespace py = pybind11;

namespace
{

using lhr_control::Point;
using lhr_control::PursuitCommand;
using lhr_control::PursuitConfig;
using lhr_control::PursuitCore;
using lhr_control::PursuitTarget;

constexpr std::array<std::string_view, 16> kConfigFields{
  "lookahead_dist",
  "lookahead_min",
  "lookahead_curvature_gain",
  "max_steer",
  "wheelbase",
  "control_hz",
  "closed_path",
  "path_timeout_sec",
  "wait_for_mission",
  "a_lat_max",
  "v_min",
  "v_max",
  "kappa_eps",
  "curvature_window",
  "max_accel",
  "max_decel"};

// PursuitConfig(**fields): any other name is an error.
PursuitConfig make_config(const py::kwargs & kwargs)
{
  PursuitConfig config;
  const py::object view = py::cast(&config, py::return_value_policy::reference);
  for (const auto & [key, value] : kwargs) {
    const auto name = py::cast<std::string>(key);
    if (std::ranges::find(kConfigFields, name) == kConfigFields.end()) {
      throw py::type_error("PursuitConfig() got an unexpected keyword argument '" + name + "'");
    }
    py::setattr(view, key, value);
  }
  return config;
}

// The points of a list of (x, y) pairs.
std::vector<Point> to_points(const py::iterable & points)
{
  std::vector<Point> path;
  path.reserve(py::len_hint(points));
  for (const py::handle item : points) {
    const auto [x, y] = item.cast<std::array<double, 2>>();
    path.push_back({x, y});
  }
  return path;
}

}  // namespace

PYBIND11_MODULE(lhr_control_core, m)
{
  m.doc() = "The pure pursuit core: steering and speed planning with no ROS.";

  py::class_<PursuitConfig>(m, "PursuitConfig")
    .def(py::init(&make_config))
    .def_readwrite("lookahead_dist", &PursuitConfig::lookahead_dist)
    .def_readwrite("lookahead_min", &PursuitConfig::lookahead_min)
    .def_readwrite("lookahead_curvature_gain", &PursuitConfig::lookahead_curvature_gain)
    .def_readwrite("max_steer", &PursuitConfig::max_steer)
    .def_readwrite("wheelbase", &PursuitConfig::wheelbase)
    .def_readwrite("control_hz", &PursuitConfig::control_hz)
    .def_readwrite("closed_path", &PursuitConfig::closed_path)
    .def_readwrite("path_timeout_sec", &PursuitConfig::path_timeout_sec)
    .def_readwrite("wait_for_mission", &PursuitConfig::wait_for_mission)
    .def_readwrite("a_lat_max", &PursuitConfig::a_lat_max)
    .def_readwrite("v_min", &PursuitConfig::v_min)
    .def_readwrite("v_max", &PursuitConfig::v_max)
    .def_readwrite("kappa_eps", &PursuitConfig::kappa_eps)
    .def_readwrite("curvature_window", &PursuitConfig::curvature_window)
    .def_readwrite("max_accel", &PursuitConfig::max_accel)
    .def_readwrite("max_decel", &PursuitConfig::max_decel);

  py::class_<PursuitTarget>(m, "PursuitTarget")
    .def_readonly("x", &PursuitTarget::x)
    .def_readonly("y", &PursuitTarget::y)
    .def_readonly("curvature", &PursuitTarget::curvature);

  py::class_<PursuitCommand>(m, "PursuitCommand")
    .def_readonly("speed", &PursuitCommand::speed)
    .def_readonly("steering_angle", &PursuitCommand::steering_angle)
    .def_readonly("target", &PursuitCommand::target);

  m.def(
    "yaw_from_quaternion", &lhr_control::yaw_from_quaternion, py::arg("x"), py::arg("y"),
    py::arg("z"), py::arg("w"));
  m.def("python_hypot", &lhr_control::python_hypot, py::arg("x"), py::arg("y"));
  m.def(
    "closest_index",
    [](const py::iterable & path, double x, double y) {
      return lhr_control::closest_index(to_points(path), x, y);
    },
    py::arg("path"), py::arg("x"), py::arg("y"));
  m.def(
    "estimate_curvature",
    [](const py::iterable & path, std::size_t index, std::int64_t window, bool closed) {
      return lhr_control::estimate_curvature(to_points(path), index, window, closed);
    },
    py::arg("path"), py::arg("idx"), py::arg("window"), py::arg("closed"));
  m.def(
    "find_lookahead",
    [](const py::iterable & path, double x, double y, double yaw, double lookahead, bool closed)
      -> py::object {
      const auto goal = lhr_control::find_lookahead(to_points(path), x, y, yaw, lookahead, closed);
      if (!goal) {
        return py::none();
      }
      return py::make_tuple(goal->index, goal->x, goal->y);
    },
    py::arg("path"), py::arg("x"), py::arg("y"), py::arg("yaw"), py::arg("lookahead"),
    py::arg("closed"));
  m.def(
    "remaining_distance",
    [](const py::iterable & path, std::size_t closest, double x, double y) {
      return lhr_control::remaining_distance(to_points(path), closest, x, y);
    },
    py::arg("path"), py::arg("closest"), py::arg("x"), py::arg("y"));

  py::class_<PursuitCore>(m, "PursuitCore")
    .def(py::init<const PursuitConfig &>(), py::arg("config"))
    .def_property_readonly("config", &PursuitCore::config, py::return_value_policy::copy)
    .def_property_readonly("lookahead", &PursuitCore::lookahead)
    .def_property("previous_speed", &PursuitCore::previous_speed, &PursuitCore::set_previous_speed)
    .def_property_readonly("non_finite_input", &PursuitCore::non_finite_input)
    .def(
      "centerline",
      [](PursuitCore & self, const py::iterable & points, std::int64_t stamp_ns) {
        auto path = to_points(points);
        self.swap_centerline(path, stamp_ns);
      },
      py::arg("points"), py::arg("stamp_ns"))
    .def(
      "odom", &PursuitCore::odom, py::arg("x"), py::arg("y"), py::arg("qx"), py::arg("qy"),
      py::arg("qz"), py::arg("qw"), py::arg("speed") = py::none())
    .def(
      "mission_status", &PursuitCore::mission_status, py::arg("status"),
      py::arg("stamp_ns") = py::none())
    .def("mission_selected", &PursuitCore::mission_selected, py::arg("mission"))
    .def("mission_complete", &PursuitCore::mission_complete, py::arg("complete"))
    .def("tick", &PursuitCore::tick, py::arg("stamp_ns"));
}
