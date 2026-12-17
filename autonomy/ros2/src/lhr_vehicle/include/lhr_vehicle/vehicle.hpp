// Orion's physical parameters for C++ nodes. The loader itself is the
// repo's shared vehicle/loader/cpp (namespace vehicle_loader), which knows
// nothing of ROS. This header adds the ament lookup of the installed files
// and keeps the lhr_vehicle names that the node shells use.
#pragma once

#include <filesystem>

#include "vehicle_loader/vehicle.hpp"

namespace lhr_vehicle
{

using vehicle_loader::Brakes;
using vehicle_loader::Imu;
using vehicle_loader::load_vehicle;
using vehicle_loader::StereoCamera;
using vehicle_loader::Vec3;
using vehicle_loader::Vehicle;

// The installed autonomy.yml, found through the ament index. vehicle.yml is
// installed beside it. Throws std::runtime_error naming where it looked if
// there is none. Unlike the Python config_path() there is no source-tree
// fallback: a C++ node only runs from an install.
std::filesystem::path config_path();

// Parses config_path() and the vehicle.yml in the same folder, with the
// errors of load_vehicle(path).
Vehicle load_vehicle();

}  // namespace lhr_vehicle
