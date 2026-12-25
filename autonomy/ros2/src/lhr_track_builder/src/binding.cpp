// The track builder's C++ core for the Python tests, the parity adapter and the pipeline
// tests of lhr_gazebo and lhr_demo.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <cstdint>
#include <optional>
#include <stdexcept>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

#include "delaunay.hpp"
#include "lhr_track_builder/track_builder.hpp"

namespace py = pybind11;

namespace lhr_track_builder
{
namespace
{

using PointList = std::vector<std::pair<double, double>>;
using PairList = std::vector<std::optional<ConePair>>;

std::vector<Point> to_points(const PointList & points)
{
  std::vector<Point> result;
  result.reserve(points.size());
  for (const auto & [x, y] : points) {
    result.push_back({x, y});
  }
  return result;
}

py::tuple to_tuple(const Point & point) { return py::make_tuple(point.x, point.y); }

py::list to_list(const std::vector<Point> & points)
{
  py::list result;
  for (const auto & point : points) {
    result.append(to_tuple(point));
  }
  return result;
}

py::dict to_dict(const std::vector<Cone> & cones)
{
  py::dict result;
  for (const auto & cone : cones) {
    result[py::int_(cone.id)] = to_tuple(cone.position);
  }
  return result;
}

std::optional<Pairs> to_pairs(const std::optional<PairList> & pairs)
{
  if (!pairs) {
    return std::nullopt;
  }
  return Pairs{*pairs};
}

}  // namespace

PYBIND11_MODULE(lhr_track_builder_core, m)
{
  m.doc() = "The track builder's C++ core, for tests and tools.";
  m.attr("LEFT") = static_cast<int>(ConeSide::kLeft);
  m.attr("RIGHT") = static_cast<int>(ConeSide::kRight);
  m.attr("UNKNOWN") = static_cast<int>(ConeSide::kUnknown);

  py::class_<TrackBuilderConfig>(m, "TrackBuilderConfig")
    .def(py::init<>())
    .def_readwrite("frame_id", &TrackBuilderConfig::frame_id)
    .def_readwrite("publish_hz", &TrackBuilderConfig::publish_hz)
    .def_readwrite("max_points", &TrackBuilderConfig::max_points)
    .def_readwrite("pairing_strategy", &TrackBuilderConfig::pairing_strategy)
    .def_readwrite("cone_topic", &TrackBuilderConfig::cone_topic)
    .def_readwrite("track_width", &TrackBuilderConfig::track_width)
    .def_readwrite("track_width_tolerance", &TrackBuilderConfig::track_width_tolerance)
    .def_readwrite("planning_horizon_m", &TrackBuilderConfig::planning_horizon_m)
    .def_readwrite("max_path_gap_m", &TrackBuilderConfig::max_path_gap_m)
    .def_readwrite("max_path_turn_deg", &TrackBuilderConfig::max_path_turn_deg)
    .def_readwrite("boundary_use_color", &TrackBuilderConfig::boundary_use_color)
    .def_readwrite("chaining_alg", &TrackBuilderConfig::chaining_alg)
    .def_readwrite("min_step_m", &TrackBuilderConfig::min_step_m)
    .def_readwrite("max_step_m", &TrackBuilderConfig::max_step_m)
    .def_readwrite("max_turn_deg", &TrackBuilderConfig::max_turn_deg)
    .def_readwrite("distance_weight", &TrackBuilderConfig::distance_weight)
    .def_readwrite("heading_weight", &TrackBuilderConfig::heading_weight)
    .def_readwrite("beam_width", &TrackBuilderConfig::beam_width)
    .def_readwrite("beam_depth", &TrackBuilderConfig::beam_depth);

  py::class_<ConePair>(m, "ConePair")
    .def(
      py::init([](
                 const std::pair<double, double> & axis, double width,
                 const std::optional<std::pair<double, double>> & forward, bool colored) {
        ConePair pair{
          .axis = {axis.first, axis.second}, .width = width, .forward = {}, .colored = colored};
        if (forward) {
          pair.forward = Point{forward->first, forward->second};
        }
        return pair;
      }),
      py::arg("axis"), py::arg("width"), py::arg("forward") = py::none(),
      py::arg("colored") = false)
    .def_property_readonly("axis", [](const ConePair & pair) { return to_tuple(pair.axis); })
    .def_readonly("width", &ConePair::width)
    .def_readonly("colored", &ConePair::colored)
    .def_property_readonly("forward", [](const ConePair & pair) -> py::object {
      if (!pair.forward) {
        return py::none();
      }
      return to_tuple(*pair.forward);
    });

  py::class_<TrackBuilderCore>(m, "TrackBuilderCore")
    .def(py::init<const TrackBuilderConfig &>(), py::arg("config"))
    .def(
      "cones",
      [](TrackBuilderCore & core, const py::sequence & observations) {
        std::vector<ConeObservation> cones;
        cones.reserve(py::len(observations));
        for (const auto & observation : observations) {
          const auto [side, id, x, y] =
            observation.cast<std::tuple<int, std::int32_t, double, double>>();
          if (side < 0 || side > static_cast<int>(ConeSide::kUnknown)) {
            throw std::invalid_argument("A cone side must be LEFT, RIGHT or UNKNOWN.");
          }
          cones.push_back({static_cast<ConeSide>(side), id, x, y});
        }
        core.cones(cones);
      },
      py::arg("observations"))
    .def("odom", &TrackBuilderCore::odom, py::arg("x"), py::arg("y"), py::arg("yaw"))
    .def("tick", [](TrackBuilderCore & core) { return to_list(core.tick()); })
    .def_property_readonly(
      "left_cones", [](const TrackBuilderCore & core) { return to_dict(core.left_cones()); })
    .def_property_readonly(
      "right_cones", [](const TrackBuilderCore & core) { return to_dict(core.right_cones()); })
    .def_property_readonly(
      "unknown_cones", [](const TrackBuilderCore & core) { return to_dict(core.unknown_cones()); })
    .def_property_readonly("dropped_cones", &TrackBuilderCore::dropped_cones)
    .def_property_readonly("odom_finite", &TrackBuilderCore::odom_finite)
    .def(
      "boundary_candidates",
      [](TrackBuilderCore & core) {
        const auto & candidates = core.boundary_candidates();
        return py::make_tuple(to_list(candidates.midpoints), candidates.pairs);
      })
    .def(
      "chain_midpoints",
      [](TrackBuilderCore & core, const PointList & points, const std::optional<PairList> & pairs) {
        return to_list(core.chain_midpoints(to_points(points), to_pairs(pairs)));
      },
      py::arg("midpoints"), py::arg("pairs") = py::none())
    .def(
      "chain_path_from_vehicle",
      [](TrackBuilderCore & core, const PointList & points, const std::optional<PairList> & pairs) {
        return to_list(core.chain_path_from_vehicle(to_points(points), to_pairs(pairs)));
      },
      py::arg("points"), py::arg("pairs") = py::none())
    .def(
      "chain_path_without_vehicle",
      [](TrackBuilderCore & core, const PointList & points, const std::optional<PairList> & pairs) {
        return to_list(core.chain_path_without_vehicle(to_points(points), to_pairs(pairs)));
      },
      py::arg("points"), py::arg("pairs") = py::none())
    .def(
      "constrained_greedy",
      [](
        TrackBuilderCore & core, const PointList & points, std::size_t start,
        const std::optional<PairList> & pairs) {
        return to_list(core.constrained_greedy(to_points(points), start, to_pairs(pairs)));
      },
      py::arg("points"), py::arg("start"), py::arg("pairs") = py::none())
    .def(
      "fixed_width_beam_search",
      [](
        TrackBuilderCore & core, const PointList & points, std::size_t start,
        const std::optional<PairList> & pairs) {
        return to_list(core.fixed_width_beam_search(to_points(points), start, to_pairs(pairs)));
      },
      py::arg("points"), py::arg("start"), py::arg("pairs") = py::none())
    .def(
      "end_before_loop",
      [](const TrackBuilderCore & core, const PointList & points) {
        return to_list(core.end_before_loop(to_points(points)));
      },
      py::arg("points"));

  m.def(
    "split_long_steps",
    [](const PointList & points) { return to_list(split_long_steps(to_points(points))); },
    py::arg("points"));
  m.def(
    "pair_classified_cones",
    [](
      const PointList & left, const PointList & right, double track_width, double width_tolerance) {
      return to_list(
        pair_classified_cones(to_points(left), to_points(right), track_width, width_tolerance));
    },
    py::arg("left_cones"), py::arg("right_cones"), py::arg("track_width"),
    py::arg("width_tolerance"));
  m.def("python_hypot", &python_hypot, py::arg("x"), py::arg("y"));
  m.def(
    "python_dist",
    [](const std::pair<double, double> & a, const std::pair<double, double> & b) {
      return python_dist({a.first, a.second}, {b.first, b.second});
    },
    py::arg("p"), py::arg("q"));
  m.def("python_square", &python_square, py::arg("x"));
  m.def(
    "delaunay_triangles",
    [](const PointList & points) -> py::object {
      Delaunay delaunay;
      std::vector<std::array<std::size_t, 3>> triangles;
      if (!delaunay.triangulate(to_points(points), triangles)) {
        return py::none();
      }
      return py::cast(triangles);
    },
    py::arg("points"),
    "The triangles scipy.spatial.Delaunay(points).simplices gives, or None where it raises "
    "QhullError.");
}

}  // namespace lhr_track_builder
