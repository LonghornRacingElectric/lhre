// The mission core for Python: the package's Python tests and the parity
// adapter (lhr_mission_manager.parity) run the core through it. States, laps
// and note levels cross as strings.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstddef>
#include <cstdint>
#include <optional>
#include <string>
#include <string_view>

#include "lhr_mission_manager/autocross_lap.hpp"
#include "lhr_mission_manager/mission_core.hpp"
#include "lhr_mission_manager/skidpad_laps.hpp"

namespace py = pybind11;

namespace
{

using lhr_mission_manager::MissionConfig;
using lhr_mission_manager::Note;
using lhr_mission_manager::Pose;

// MissionConfig(**fields): every field has a default, and any other name is
// an error.
MissionConfig make_config(const py::kwargs & kwargs)
{
  MissionConfig config;
  for (const auto & [key, value] : kwargs) {
    const auto name = py::cast<std::string>(key);
    if (name == "mission") {
      config.mission = py::cast<std::string>(value);
    } else if (name == "auto_go") {
      config.auto_go = py::cast<bool>(value);
    } else if (name == "ready_hold_sec") {
      config.ready_hold_sec = py::cast<double>(value);
    } else if (name == "require_safety_heartbeat") {
      config.require_safety_heartbeat = py::cast<bool>(value);
    } else if (name == "safety_settle_s") {
      config.safety_settle_s = py::cast<double>(value);
    } else if (name == "require_shutdown_circuit") {
      config.require_shutdown_circuit = py::cast<bool>(value);
    } else if (name == "autocross_finish_m") {
      config.autocross_finish_m = py::cast<double>(value);
    } else if (name == "keep_lapping") {
      config.keep_lapping = py::cast<bool>(value);
    } else {
      throw py::type_error("MissionConfig() got an unexpected keyword argument '" + name + "'");
    }
  }
  return config;
}

// A pose as an (x, y, yaw) tuple, or None.
py::object pose_tuple(const std::optional<Pose> & pose)
{
  if (!pose) {
    return py::none();
  }
  return py::make_tuple(pose->x, pose->y, pose->yaw);
}

std::string level_name(Note::Level level) { return level == Note::Level::ERROR ? "error" : "info"; }

}  // namespace

PYBIND11_MODULE(lhr_mission_manager_core, m)
{
  m.doc() = "The mission core: the state machine and the skidpad lap count with no ROS.";

  using lhr_mission_manager::State;
  py::dict state_num;
  for (const State state :
       {State::OFF, State::READY, State::DRIVING, State::FINISHED, State::EMERGENCY}) {
    const std::string name(lhr_mission_manager::state_name(state));
    const std::string constant = "STATE_" + name;
    m.attr(constant.c_str()) = name;
    state_num[py::str(name)] = lhr_mission_manager::state_number(state);
  }
  m.attr("STATE_NUM") = state_num;
  py::list missions;
  for (const auto mission : lhr_mission_manager::kMissions) {
    missions.append(std::string(mission));
  }
  m.attr("MISSIONS") = missions;
  py::list driven_missions;
  for (const auto mission : lhr_mission_manager::kDrivenMissions) {
    driven_missions.append(std::string(mission));
  }
  m.attr("DRIVEN_MISSIONS") = driven_missions;
  m.attr("ACCEL_FINISH_M") = lhr_mission_manager::kAccelFinishM;
  m.attr("STOPPED_MPS") = lhr_mission_manager::kStoppedMps;
  m.attr("FINISH_STILL_S") = lhr_mission_manager::kFinishStillS;
  m.attr("HELD_MPS") = lhr_mission_manager::kHeldMps;
  m.attr("HELD_S") = lhr_mission_manager::kHeldS;
  m.attr("STANDSTILL_S") = lhr_mission_manager::kStandstillS;
  m.attr("HEARTBEAT_GAP_S") = lhr_mission_manager::kHeartbeatGapS;
  m.attr("PLANNER_CHANGE_S") = lhr_mission_manager::kPlannerChangeS;

  py::class_<MissionConfig>(m, "MissionConfig")
    .def(py::init(&make_config))
    .def_readonly("mission", &MissionConfig::mission)
    .def_readonly("auto_go", &MissionConfig::auto_go)
    .def_readonly("ready_hold_sec", &MissionConfig::ready_hold_sec)
    .def_readonly("require_safety_heartbeat", &MissionConfig::require_safety_heartbeat)
    .def_readonly("safety_settle_s", &MissionConfig::safety_settle_s)
    .def_readonly("require_shutdown_circuit", &MissionConfig::require_shutdown_circuit)
    .def_readonly("autocross_finish_m", &MissionConfig::autocross_finish_m)
    .def_readonly("keep_lapping", &MissionConfig::keep_lapping);

  py::class_<Note>(m, "Note")
    .def_property_readonly("level", [](const Note & note) { return level_name(note.level); })
    .def_readonly("text", &Note::text);

  using lhr_mission_manager::Tick;
  py::class_<Tick>(m, "Tick")
    .def_property_readonly(
      "state", [](const Tick & tick) { return std::string(state_name(tick.state)); })
    .def_readonly("complete", &Tick::complete)
    .def_readonly("hold_brake", &Tick::hold_brake)
    .def_readonly("state_num", &Tick::state_num)
    .def_readonly("notes", &Tick::notes);

  using lhr_mission_manager::SkidpadLaps;
  py::class_<SkidpadLaps>(m, "SkidpadLaps")
    .def(
      py::init<double, double>(), py::arg("gate_half_width") = lhr_mission_manager::kLaneHalfWidth,
      py::arg("max_heading_error") = SkidpadLaps().max_heading_error())
    .def(
      "update",
      [](SkidpadLaps & self, double x, double y, double yaw) -> std::optional<std::string> {
        const auto event = self.update(x, y, yaw);
        if (!event) {
          return std::nullopt;
        }
        return std::string(*event);
      },
      py::arg("x"), py::arg("y"), py::arg("yaw"))
    .def_property_readonly("complete", &SkidpadLaps::complete)
    .def_property_readonly("started", &SkidpadLaps::started)
    .def_property_readonly(
      "laps",
      [](const SkidpadLaps & self) {
        py::list laps;
        for (const auto lap : self.laps()) {
          laps.append(std::string(lap));
        }
        return laps;
      })
    .def_property_readonly("failed", &SkidpadLaps::failed)
    .def_property_readonly("gate_half_width", &SkidpadLaps::gate_half_width)
    .def_property_readonly("max_heading_error", &SkidpadLaps::max_heading_error);

  using lhr_mission_manager::AutocrossLap;
  py::class_<AutocrossLap>(m, "AutocrossLap")
    .def_property_readonly("started", &AutocrossLap::started)
    .def_property_readonly("travel", &AutocrossLap::travel)
    .def_property_readonly("turn", &AutocrossLap::turn);

  m.def(
    "to_layout",
    [](double x, double y, double yaw, const py::sequence & layout) {
      const Pose local = lhr_mission_manager::to_layout(
        Pose{x, y, yaw},
        Pose{
          py::cast<double>(layout[0]), py::cast<double>(layout[1]), py::cast<double>(layout[2])});
      return py::make_tuple(local.x, local.y, local.yaw);
    },
    py::arg("x"), py::arg("y"), py::arg("yaw"), py::arg("layout"));
  m.def(
    "yaw_from_quaternion", &lhr_mission_manager::yaw_from_quaternion, py::arg("x"), py::arg("y"),
    py::arg("z"), py::arg("w"));

  using lhr_mission_manager::MissionCore;
  py::class_<MissionCore>(m, "MissionCore")
    .def(py::init<MissionConfig>(), py::arg("config"))
    .def_property_readonly("config", &MissionCore::config)
    .def_property_readonly("known_mission", &MissionCore::known_mission)
    .def_property_readonly("driven_mission", &MissionCore::driven_mission)
    .def_property_readonly(
      "state", [](const MissionCore & self) { return std::string(state_name(self.state())); })
    .def_property_readonly("complete", &MissionCore::complete)
    .def_property_readonly("hold_brake", &MissionCore::hold_brake)
    .def_property_readonly("path_available", &MissionCore::path_available)
    .def_property_readonly("current_speed", &MissionCore::current_speed)
    .def_property_readonly("odom_finite", &MissionCore::odom_finite)
    .def_property_readonly("pose", [](const MissionCore & self) { return pose_tuple(self.pose()); })
    .def_property_readonly(
      "start_pose", [](const MissionCore & self) { return pose_tuple(self.start_pose()); })
    .def_property_readonly(
      "skidpad_layout", [](const MissionCore & self) { return pose_tuple(self.skidpad_layout()); })
    .def_property_readonly(
      "skidpad_laps", &MissionCore::skidpad_laps, py::return_value_policy::reference_internal)
    .def_property_readonly(
      "autocross_lap", &MissionCore::autocross_lap, py::return_value_policy::reference_internal)
    .def_property_readonly("last_heartbeat", &MissionCore::last_heartbeat)
    .def_property_readonly("mission", &MissionCore::mission)
    .def("on_select", &MissionCore::on_select, py::arg("mission"), py::arg("now_ns"))
    .def("on_go", &MissionCore::on_go, py::arg("data"))
    .def("on_emergency", &MissionCore::on_emergency, py::arg("data"))
    .def("on_reset", &MissionCore::on_reset, py::arg("data"))
    .def("on_centerline", &MissionCore::on_centerline, py::arg("poses"))
    .def("on_teleop_ready", &MissionCore::on_teleop_ready, py::arg("data"))
    .def(
      "on_odom", &MissionCore::on_odom, py::arg("x"), py::arg("y"), py::arg("qx"), py::arg("qy"),
      py::arg("qz"), py::arg("qw"), py::arg("vx"), py::arg("vy"))
    .def(
      "on_layout", &MissionCore::on_layout, py::arg("x"), py::arg("y"), py::arg("qx"),
      py::arg("qy"), py::arg("qz"), py::arg("qw"))
    .def("on_cones", &MissionCore::on_cones, py::arg("cones"))
    .def("on_heartbeat", &MissionCore::on_heartbeat, py::arg("now_ns"))
    .def("on_shutdown_closed", &MissionCore::on_shutdown_closed, py::arg("data"), py::arg("now_ns"))
    .def("on_brake_applied", &MissionCore::on_brake_applied, py::arg("data"), py::arg("now_ns"))
    .def("safety_settled", &MissionCore::safety_settled, py::arg("now_ns"))
    .def("safety_lost", &MissionCore::safety_lost, py::arg("now_ns"))
    .def("tick", &MissionCore::tick, py::arg("now_ns"))
    .def("distance_driven", &MissionCore::distance_driven);
}
