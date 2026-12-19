#pragma once

#include <Eigen/Core>
#include <array>

namespace lhr_perception_common
{

// The quaternion is x, y, z, w and need not be normalized.
Eigen::Matrix4d rigid_transform_matrix(
  const std::array<double, 4> & quaternion_xyzw, const std::array<double, 3> & translation);

}  // namespace lhr_perception_common
