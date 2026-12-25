#pragma once

#include <Eigen/Core>
#include <array>

namespace lhr_perception_common
{

// x, y, z, w for a ROS roll, pitch, yaw rotation in radians (fixed-axis XYZ).
std::array<double, 4> rpy_quaternion(double roll, double pitch, double yaw);

// The quaternion is x, y, z, w and need not be normalized.
Eigen::Matrix4d rigid_transform_matrix(
  const std::array<double, 4> & quaternion_xyzw, const std::array<double, 3> & translation);

}  // namespace lhr_perception_common
