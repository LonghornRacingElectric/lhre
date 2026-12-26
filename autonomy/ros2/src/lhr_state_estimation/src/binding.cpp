#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include "lhr_state_estimation/ekf.hpp"
#include "lhr_state_estimation/inputs.hpp"

namespace py = pybind11;
namespace lhr_state_estimation
{
namespace
{

template <typename Filter>
py::object state_array(const Filter & filter)
{
  // Copy the buffer before returning it so Python can keep a snapshot.
  const auto view =
    py::memoryview::from_buffer(filter.state().data(), {kStateDim}, {sizeof(double)});
  return py::module_::import("numpy").attr("array")(view, py::arg("copy") = true);
}

template <typename Filter>
py::object covariance_array(const Filter & filter)
{
  constexpr auto kElementBytes = static_cast<py::ssize_t>(sizeof(double));
  const auto & covariance = filter.covariance();
  const auto view = py::memoryview::from_buffer(
    covariance.data(), {kStateDim, kStateDim},
    {covariance.rowStride() * kElementBytes, covariance.colStride() * kElementBytes});
  return py::module_::import("numpy").attr("array")(view, py::arg("copy") = true);
}

}  // namespace

PYBIND11_MODULE(lhr_state_estimation_core, m)
{
  m.doc() = "Planar state estimation core for tests and tools.";
  m.attr("STATE_DIM") = kStateDim;
  m.attr("IDX_X") = kX;
  m.attr("IDX_Y") = kY;
  m.attr("IDX_YAW") = kYaw;
  m.attr("IDX_V") = kV;
  m.attr("IDX_YAW_RATE") = kYawRate;
  m.attr("MAX_INTERVAL_S") = kMaxIntervalS;
  m.def("wrap_angle", &wrap_angle, py::arg("angle"));
  m.def(
    "body_speed", &body_speed, py::arg("rear_left_rad_s"), py::arg("rear_right_rad_s"),
    py::arg("wheel_radius_m"));

  py::class_<ImuSample>(m, "ImuSample")
    .def_readonly("accel_x", &ImuSample::accel_x)
    .def_readonly("yaw_rate", &ImuSample::yaw_rate);
  m.def(
    "imu_sample", &imu_sample, py::arg("frame_id"), py::arg("acceleration"),
    py::arg("angular_velocity"), py::arg("lidar_rpy_rad"));
  m.def(
    "rear_wheel_rates", &rear_wheel_rates, py::arg("names"), py::arg("velocities"),
    py::arg("rear_names"));

  py::class_<VehicleEkf>(m, "VehicleEkf")
    .def(py::init<double, double>(), py::arg("sigma_accel") = 1.0, py::arg("sigma_yaw_accel") = 1.0)
    .def("reset", &VehicleEkf::reset, py::arg("x") = 0.0, py::arg("y") = 0.0, py::arg("yaw") = 0.0)
    .def("predict", &VehicleEkf::predict, py::arg("dt"), py::arg("accel_x") = 0.0)
    .def("update_speed", &VehicleEkf::update_speed, py::arg("speed"), py::arg("variance"))
    .def("update_yaw_rate", &VehicleEkf::update_yaw_rate, py::arg("yaw_rate"), py::arg("variance"))
    .def_property_readonly("x", &state_array<VehicleEkf>)
    .def_property_readonly("P", &covariance_array<VehicleEkf>)
    .def_property_readonly(
      "pose",
      [](const VehicleEkf & filter) {
        const auto & state = filter.state();
        return py::make_tuple(state(kX), state(kY), state(kYaw));
      })
    .def_property_readonly("twist", [](const VehicleEkf & filter) {
      const auto & state = filter.state();
      return py::make_tuple(state(kV), state(kYawRate));
    });

  py::class_<EkfConfig>(m, "EkfConfig")
    .def(py::init<>())
    .def_readwrite("sigma_accel", &EkfConfig::sigma_accel)
    .def_readwrite("sigma_yaw_accel", &EkfConfig::sigma_yaw_accel)
    .def_readwrite("speed_variance", &EkfConfig::speed_variance)
    .def_readwrite("yaw_rate_variance", &EkfConfig::yaw_rate_variance)
    .def_readwrite("wheel_radius", &EkfConfig::wheel_radius)
    .def_readwrite("init_x", &EkfConfig::init_x)
    .def_readwrite("init_y", &EkfConfig::init_y)
    .def_readwrite("init_yaw", &EkfConfig::init_yaw)
    .def_readwrite("await_initial_pose", &EkfConfig::await_initial_pose)
    .def_readwrite("max_interval_s", &EkfConfig::max_interval_s);

  py::class_<EkfEstimate>(m, "EkfEstimate")
    .def_readonly("x", &EkfEstimate::x)
    .def_readonly("y", &EkfEstimate::y)
    .def_readonly("yaw", &EkfEstimate::yaw)
    .def_readonly("v", &EkfEstimate::v)
    .def_readonly("yaw_rate", &EkfEstimate::yaw_rate)
    .def_readonly("variance", &EkfEstimate::variance);

  py::class_<EkfCore>(m, "EkfCore")
    .def(py::init<EkfConfig, std::int64_t>(), py::arg("config"), py::arg("start_ns"))
    .def("seed_pose", &EkfCore::seed_pose, py::arg("x"), py::arg("y"), py::arg("yaw"))
    .def("imu", &EkfCore::imu, py::arg("accel_x"), py::arg("yaw_rate"))
    .def("wheels", &EkfCore::wheels, py::arg("rear_left_rad_s"), py::arg("rear_right_rad_s"))
    .def("tick", &EkfCore::tick, py::arg("stamp_ns"))
    .def_property_readonly("interval_refused", &EkfCore::interval_refused)
    .def_property_readonly("x", &state_array<EkfCore>)
    .def_property_readonly("P", &covariance_array<EkfCore>);
}

}  // namespace lhr_state_estimation
