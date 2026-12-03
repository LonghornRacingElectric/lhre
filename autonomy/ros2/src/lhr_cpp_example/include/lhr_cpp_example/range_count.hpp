// The example node's core: plain C++ and Eigen, no ROS (ADR-020).
#pragma once

#include <Eigen/Geometry>
#include <cstddef>
#include <span>

namespace lhr_cpp_example {

// Range band for counting points around the car.
struct RangeConfig {
  // Closer returns are the car's own body.
  double min_range = 0.5;
  // Farther out the LiDAR is too sparse to trust.
  double max_range = 25.0;

  bool operator==(const RangeConfig&) const = default;
};

// Counts packed x, y, z points whose horizontal distance from the vehicle
// origin, after sensor_to_vehicle moves them, is in [min_range, max_range).
// A trailing partial point is ignored.
std::size_t count_in_range(std::span<const float> xyz,
                           const RangeConfig& config,
                           const Eigen::Isometry3d& sensor_to_vehicle);

}  // namespace lhr_cpp_example
