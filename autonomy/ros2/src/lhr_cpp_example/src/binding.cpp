// The example core for Python tests and tools. Arrays come in through the
// buffer protocol, not pybind11/numpy.h or eigen.h, which crash under the
// NumPy 2 in our Docker images (ADR-020).
#include <pybind11/pybind11.h>

#include <cstddef>
#include <span>
#include <stdexcept>

#include "lhr_cpp_example/range_count.hpp"

namespace py = pybind11;

namespace {

// True if the buffer is one dense row-major block. Checking only the last
// stride isn't enough: a column slice such as points[:, :2] passes that but
// skips memory between rows.
bool row_major(const py::buffer_info& info) {
  py::ssize_t expected = info.itemsize;
  for (std::size_t d = info.shape.size(); d-- > 0;) {
    if (info.shape[d] > 1 && info.strides[d] != expected) {
      return false;
    }
    expected *= info.shape[d];
  }
  return true;
}

// Points arrive as (N, 3) or flat (3N,). Without the shape check a dense
// (N, 2) array would be read as xyz triples and give a wrong answer silently.
std::span<const float> points_view(const py::buffer& xyz) {
  const py::buffer_info info = xyz.request();
  const bool shape_ok = (info.ndim == 2 && info.shape[1] == 3) ||
                        (info.ndim == 1 && info.shape[0] % 3 == 0);
  if (info.format != py::format_descriptor<float>::format() || !shape_ok ||
      !row_major(info)) {
    throw std::invalid_argument(
        "xyz must be a contiguous float32 array of shape (N, 3) or (3N,)");
  }
  return {static_cast<const float*>(info.ptr),
          static_cast<std::size_t>(info.size)};
}

Eigen::Isometry3d transform_from(const py::object& matrix) {
  Eigen::Isometry3d transform = Eigen::Isometry3d::Identity();
  if (matrix.is_none()) {
    return transform;
  }
  const py::buffer_info info = matrix.cast<py::buffer>().request();
  if (info.format != py::format_descriptor<double>::format() ||
      info.ndim != 2 || info.shape[0] != 4 || info.shape[1] != 4 ||
      !row_major(info)) {
    throw std::invalid_argument(
        "sensor_to_vehicle must be a contiguous 4x4 float64 array");
  }
  transform.matrix() =
      Eigen::Map<const Eigen::Matrix<double, 4, 4, Eigen::RowMajor>>(
          static_cast<const double*>(info.ptr));
  return transform;
}

}  // namespace

PYBIND11_MODULE(lhr_cpp_example_core, m) {
  m.doc() = "The lhr_cpp_example core, for tests and tools.";
  py::class_<lhr_cpp_example::RangeConfig>(m, "RangeConfig")
      .def(py::init<>())
      .def_readwrite("min_range", &lhr_cpp_example::RangeConfig::min_range)
      .def_readwrite("max_range", &lhr_cpp_example::RangeConfig::max_range);
  m.def(
      "count_in_range",
      [](const py::buffer& xyz, const lhr_cpp_example::RangeConfig& config,
         const py::object& sensor_to_vehicle) {
        return lhr_cpp_example::count_in_range(
            points_view(xyz), config, transform_from(sensor_to_vehicle));
      },
      py::arg("xyz"), py::arg("config"),
      py::arg("sensor_to_vehicle") = py::none());
}
