#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstddef>
#include <stdexcept>
#include <vector>

#include "lhr_perception_common/perception.hpp"

namespace py = pybind11;
namespace common = lhr_perception_common;

namespace
{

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

std::vector<common::Cone> cones_from(const py::object & object)
{
  std::vector<common::Cone> result;
  if (py::isinstance<py::buffer>(object)) {
    const auto info = object.cast<py::buffer>().request();
    if (
      info.format != py::format_descriptor<double>::format() || info.ndim != 2 ||
      (info.shape[1] != 2 && info.shape[1] != 3) || !row_major(info)) {
      throw std::invalid_argument(
        "Positions must be a contiguous float64 array of shape (N, 2) or (N, 3)");
    }
    const auto * data = static_cast<const double *>(info.ptr);
    for (py::ssize_t row = 0; row < info.shape[0]; ++row) {
      const auto offset = row * info.shape[1];
      result.push_back(
        {data[offset], data[offset + 1], info.shape[1] == 3 ? data[offset + 2] : 1.});
    }
  } else {
    for (const auto row : object.cast<py::sequence>()) {
      const auto values = py::cast<py::sequence>(row);
      if (py::len(values) < 2) {
        throw std::invalid_argument("Each cone needs x and y coordinates");
      }
      result.push_back(
        {py::cast<double>(values[0]), py::cast<double>(values[1]),
         py::len(values) > 2 ? py::cast<double>(values[2]) : 1.});
    }
  }
  return result;
}

std::vector<double> votes_from(const py::object & object)
{
  if (!py::isinstance<py::buffer>(object)) {
    return object.cast<std::vector<double>>();
  }
  const auto info = object.cast<py::buffer>().request();
  if (
    info.format != py::format_descriptor<double>::format() || info.ndim != 1 || !row_major(info)) {
    throw std::invalid_argument("Votes must be a contiguous float64 vector");
  }
  if (info.size == 0) {
    return {};
  }
  const auto * data = static_cast<const double *>(info.ptr);
  return {data, data + info.size};
}

common::Pose2D pose_from(const py::object & pose)
{
  return {
    py::cast<std::int64_t>(pose.attr("stamp_ns")), py::cast<double>(pose.attr("x")),
    py::cast<double>(pose.attr("y")), py::cast<double>(pose.attr("yaw"))};
}

}  // namespace

PYBIND11_MODULE(lhr_perception_common_core, module)
{
  module.doc() = "Shared cone mapping and side classification without ROS.";
  module.attr("UNKNOWN") = 0;
  module.attr("LEFT") = 1;
  module.attr("RIGHT") = -1;
  py::class_<common::Pose2D>(module, "Pose2D")
    .def(
      py::init<std::int64_t, double, double, double>(), py::arg("stamp_ns"), py::arg("x"),
      py::arg("y"), py::arg("yaw"))
    .def_readwrite("stamp_ns", &common::Pose2D::stamp_ns)
    .def_readwrite("x", &common::Pose2D::x)
    .def_readwrite("y", &common::Pose2D::y)
    .def_readwrite("yaw", &common::Pose2D::yaw);
  py::class_<common::StableSideLabels>(module, "StableSideLabels")
    .def(py::init<int>(), py::arg("confirmations") = 2)
    .def("labels", &common::StableSideLabels::labels, py::arg("size"))
    .def("update", &common::StableSideLabels::update, py::arg("proposed"));
  module.def(
    "update_cone_map",
    [](const py::object & detections, py::list cone_map, double radius) {
      std::vector<common::Point2> points;
      for (const auto & cone : cones_from(detections)) {
        points.push_back({cone[0], cone[1]});
      }
      auto cones = cones_from(cone_map);
      const auto original_size = cones.size();
      const int added = common::update_cone_map(points, cones, radius);
      for (std::size_t index = 0; index < original_size; ++index) {
        const auto entry = cone_map[index].cast<py::list>();
        for (std::size_t column = 0; column < 3; ++column) {
          entry[column] = cones[index][column];
        }
      }
      for (std::size_t index = original_size; index < cones.size(); ++index) {
        cone_map.append(py::cast(cones[index]));
      }
      return added;
    },
    py::arg("detections"), py::arg("cone_map"), py::arg("association_radius"));
  module.def(
    "vehicle_relative_side_vote",
    [](
      double x, double y, const py::object & pose, double min_distance, double max_distance,
      double max_forward, double max_lateral, double lateral_deadband) {
      return common::vehicle_relative_side_vote(
        x, y, pose_from(pose), min_distance, max_distance, max_forward, max_lateral,
        lateral_deadband);
    },
    py::arg("cone_x"), py::arg("cone_y"), py::arg("pose"), py::arg("min_distance") = .8,
    py::arg("max_distance") = 7., py::arg("max_forward") = 3., py::arg("max_lateral") = 5.,
    py::arg("lateral_deadband") = .5);
  module.def(
    "classify_cone_sides",
    [](
      const py::object & positions, const py::object & votes, double link_distance,
      double gap_distance, double max_gap_angle, const py::object & fresh_votes) {
      std::optional<std::vector<double>> fresh;
      if (!fresh_votes.is_none()) {
        fresh = votes_from(fresh_votes);
      }
      return common::classify_cone_sides(
        cones_from(positions), votes_from(votes), link_distance, gap_distance, max_gap_angle,
        fresh);
    },
    py::arg("cone_positions"), py::arg("side_votes"), py::arg("link_distance") = 3.,
    py::arg("gap_distance") = 3.3, py::arg("max_gap_angle") = .6981317007977318,
    py::arg("fresh_votes") = py::none());
}
