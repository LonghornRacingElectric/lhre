// The safety core for Python tests and tools. Fault is a real IntEnum built
// from the C++ names, so test_fault_codes_are_stable checks the C++ table.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <array>
#include <cstddef>
#include <optional>
#include <string>
#include <utility>

#include "lhr_safety/latch.hpp"
#include "lhr_safety/monitors.hpp"
#include "lhr_safety/safety_core.hpp"

namespace py = pybind11;

namespace pybind11::detail
{

// Fault crosses as the module's IntEnum: any int in range comes in, and
// every Fault goes out as lhr_safety_core.Fault(code).
template <>
struct type_caster<lhr_safety::Fault>
{
  PYBIND11_TYPE_CASTER(lhr_safety::Fault, const_name("Fault"));

  bool load(handle src, bool /*convert*/)
  {
    if (!PyLong_Check(src.ptr())) {
      return false;
    }
    const long code = PyLong_AsLong(src.ptr());
    if (code < 0 || static_cast<std::size_t>(code) >= lhr_safety::kFaultNames.size()) {
      PyErr_Clear();
      return false;
    }
    value = static_cast<lhr_safety::Fault>(code);
    return true;
  }

  static handle cast(lhr_safety::Fault fault, return_value_policy /*policy*/, handle /*parent*/)
  {
    // The enum's members by code, looked up on the first call and kept for
    // the interpreter's life: calling the enum every time cost more than the
    // check it reports on.
    static const handle members = [] {
      const object enum_class = module_::import("lhr_safety_core").attr("Fault");
      tuple all(lhr_safety::kFaultNames.size());
      for (std::size_t code = 0; code < lhr_safety::kFaultNames.size(); ++code) {
        all[code] = enum_class(code);
      }
      return all.release();
    }();
    return handle(PyTuple_GET_ITEM(members.ptr(), static_cast<Py_ssize_t>(fault))).inc_ref();
  }
};

}  // namespace pybind11::detail

namespace
{

using lhr_safety::SafetyConfig;
template <typename T>
using Field = std::pair<const char *, T SafetyConfig::*>;

// Every SafetyConfig field by its Python name, for the keyword constructor
// and the read-only attributes. Two typed tables, not one of variants:
// clang-analyzer loses member pointers that go through std::visit.
const std::array<Field<bool>, 5> kBoolFields = {{
  {"monitor_lidar", &SafetyConfig::monitor_lidar},
  {"monitor_imu", &SafetyConfig::monitor_imu},
  {"monitor_wheels", &SafetyConfig::monitor_wheels},
  {"monitor_perception", &SafetyConfig::monitor_perception},
  {"require_steer_measurement", &SafetyConfig::require_steer_measurement},
}};
const std::array<Field<double>, 24> kDoubleFields = {{
  {"wheelbase_m", &SafetyConfig::wheelbase_m},
  {"max_speed_mps", &SafetyConfig::max_speed_mps},
  {"lidar_timeout_s", &SafetyConfig::lidar_timeout_s},
  {"perception_timeout_s", &SafetyConfig::perception_timeout_s},
  {"odom_timeout_s", &SafetyConfig::odom_timeout_s},
  {"imu_timeout_s", &SafetyConfig::imu_timeout_s},
  {"wheel_timeout_s", &SafetyConfig::wheel_timeout_s},
  {"mission_timeout_s", &SafetyConfig::mission_timeout_s},
  {"cmd_timeout_s", &SafetyConfig::cmd_timeout_s},
  {"path_timeout_s", &SafetyConfig::path_timeout_s},
  {"max_position_std_m", &SafetyConfig::max_position_std_m},
  {"max_speed_factor", &SafetyConfig::max_speed_factor},
  {"geofence_radius_m", &SafetyConfig::geofence_radius_m},
  {"max_steer_rate_rad_s", &SafetyConfig::max_steer_rate_rad_s},
  {"max_steer_rad", &SafetyConfig::max_steer_rad},
  {"steer_angle_tol_rad", &SafetyConfig::steer_angle_tol_rad},
  {"steer_lag_s", &SafetyConfig::steer_lag_s},
  {"steer_angle_window_s", &SafetyConfig::steer_angle_window_s},
  {"steer_angle_timeout_s", &SafetyConfig::steer_angle_timeout_s},
  {"steer_min_speed_mps", &SafetyConfig::steer_min_speed_mps},
  {"steer_yaw_rate_tol", &SafetyConfig::steer_yaw_rate_tol},
  {"steer_rel_tol", &SafetyConfig::steer_rel_tol},
  {"steer_window_s", &SafetyConfig::steer_window_s},
  {"teleop_max_speed_mps", &SafetyConfig::teleop_max_speed_mps},
}};

// Set the field called name from a Python value; false if there is none.
template <typename T, std::size_t N>
bool set_field(
  SafetyConfig & config, const std::array<Field<T>, N> & fields, const std::string & name,
  const py::handle & value)
{
  for (const auto & [field, member] : fields) {
    if (name == field) {
      config.*member = py::cast<T>(value);
      return true;
    }
  }
  return false;
}

// SafetyConfig(wheelbase_m=..., max_speed_mps=..., **thresholds), like a
// dataclass: the vehicle numbers are required, any other name is an error.
SafetyConfig make_config(const py::kwargs & kwargs)
{
  SafetyConfig config;
  for (const char * required : {"wheelbase_m", "max_speed_mps"}) {
    if (!kwargs.contains(required)) {
      throw py::type_error(
        std::string("SafetyConfig() missing required argument: '") + required + "'");
    }
  }
  for (const auto & [key, value] : kwargs) {
    const auto name = py::cast<std::string>(key);
    if (
      !set_field(config, kBoolFields, name, value) &&
      !set_field(config, kDoubleFields, name, value)) {
      throw py::type_error("SafetyConfig() got an unexpected keyword argument '" + name + "'");
    }
  }
  return config;
}
py::tuple status_tuple(const lhr_safety::Tick & tick)
{
  const lhr_safety::StatusFields fields = lhr_safety::status_fields(tick);
  py::list values;
  for (const auto & [key, value] : fields.values) {
    values.append(py::make_tuple(key, value));
  }
  return py::make_tuple(fields.level, fields.message, values);
}

}  // namespace

PYBIND11_MODULE(lhr_safety_core, m)
{
  m.doc() = "The safety node's core: its checks, its latch and what joins them.";

  py::list members;
  for (std::size_t code = 0; code < lhr_safety::kFaultNames.size(); ++code) {
    members.append(py::make_tuple(std::string(lhr_safety::kFaultNames.at(code)), code));
  }
  m.attr("Fault") = py::module_::import("enum").attr("IntEnum")(
    "Fault", members, py::arg("module") = "lhr_safety_core");

  py::tuple armed(lhr_safety::kArmedStates.size());
  for (std::size_t i = 0; i < lhr_safety::kArmedStates.size(); ++i) {
    armed[i] = std::string(lhr_safety::kArmedStates.at(i));
  }
  m.attr("ARMED_STATES") = armed;
  // For the parity adapter, which counts the returns as the shell does.
  m.attr("MIN_LIDAR_RETURNS") = lhr_safety::kMinLidarReturns;
  m.attr("LIDAR_NEAR_M") = lhr_safety::kLidarNearM;
  m.attr("LIDAR_FAR_M") = lhr_safety::kLidarFarM;

  auto config = py::class_<SafetyConfig>(m, "SafetyConfig").def(py::init(&make_config));
  for (const auto & [field, member] : kBoolFields) {
    config.def_readonly(field, member);
  }
  for (const auto & [field, member] : kDoubleFields) {
    config.def_readonly(field, member);
  }

  using lhr_safety::SafetyMonitor;
  py::class_<SafetyMonitor>(m, "SafetyMonitor")
    .def(py::init<const SafetyConfig &, double>(), py::arg("config"), py::arg("now"))
    .def("on_clock", &SafetyMonitor::on_clock, py::arg("now"), py::arg("stamp"))
    .def(
      "on_lidar", &SafetyMonitor::on_lidar, py::arg("now"), py::arg("delay") = 0.0,
      py::arg("sees") = true)
    .def("on_imu", &SafetyMonitor::on_imu, py::arg("now"), py::arg("yaw_rate"))
    .def("on_wheels", &SafetyMonitor::on_wheels, py::arg("now"))
    .def(
      "on_mission", &SafetyMonitor::on_mission, py::arg("now"), py::arg("armed"),
      py::arg("driving") = false)
    .def("on_cone_map", &SafetyMonitor::on_cone_map, py::arg("now"), py::arg("stamp"))
    .def("on_selected", &SafetyMonitor::on_selected, py::arg("mission"))
    .def(
      "on_command", &SafetyMonitor::on_command, py::arg("now"), py::arg("steering_angle"),
      py::arg("speed") = 0.0)
    .def("on_path", &SafetyMonitor::on_path, py::arg("now"))
    .def(
      "on_odom", &SafetyMonitor::on_odom, py::arg("now"), py::arg("x"), py::arg("y"), py::arg("vx"),
      py::arg("vy"), py::arg("yaw_rate"), py::arg("var_x"), py::arg("var_y"))
    .def("on_steering", &SafetyMonitor::on_steering, py::arg("now"), py::arg("angle"))
    .def("check", &SafetyMonitor::check, py::arg("now"))
    // Only test_monitors.py reads it, hence the underscore.
    .def_property_readonly("_last_cone_map", &SafetyMonitor::last_cone_map);

  using lhr_safety::Decision;
  py::class_<Decision>(m, "Decision")
    .def_readonly("emergency", &Decision::emergency)
    .def_readonly("heartbeat", &Decision::heartbeat)
    .def_readonly("shown", &Decision::shown)
    .def_readonly("newly_tripped", &Decision::newly_tripped)
    .def_readonly("newly_armed", &Decision::newly_armed);

  using lhr_safety::SafetyLatch;
  py::class_<SafetyLatch>(m, "SafetyLatch")
    .def(py::init<>())
    .def("step", &SafetyLatch::step, py::arg("fault"), py::arg("mission_state"))
    .def("reset", &SafetyLatch::reset)
    .def_property_readonly("tripped", &SafetyLatch::tripped)
    .def_property_readonly("counter", &SafetyLatch::counter);

  using lhr_safety::Tick;
  py::class_<Tick>(m, "Tick")
    .def_readonly("decision", &Tick::decision)
    .def_readonly("live", &Tick::live)
    .def_readonly("counter", &Tick::counter)
    .def_readonly("mission_state", &Tick::mission_state);

  using lhr_safety::SafetyCore;
  py::class_<SafetyCore>(m, "SafetyCore")
    .def(py::init<const SafetyConfig &, double>(), py::arg("config"), py::arg("now"))
    .def_property_readonly(
      "monitor", [](SafetyCore & self) -> SafetyMonitor & { return self.monitor(); },
      py::return_value_policy::reference_internal)
    .def_property_readonly(
      "latch", [](const SafetyCore & self) -> const SafetyLatch & { return self.latch(); },
      py::return_value_policy::reference_internal)
    .def_property_readonly("mission_state", &SafetyCore::mission_state)
    .def("on_mission_status", &SafetyCore::on_mission_status, py::arg("now"), py::arg("state"))
    .def("on_reset", &SafetyCore::on_reset, py::arg("requested"))
    .def("tick", py::overload_cast<double>(&SafetyCore::tick), py::arg("now"))
    .def(
      "tick", py::overload_cast<double, double>(&SafetyCore::tick), py::arg("now"),
      py::arg("stamp"));

  m.def("status_fields", &status_tuple, py::arg("tick"));
}
