#include "lhr_perception_common/transforms.hpp"

#include <cmath>
#include <stdexcept>

namespace lhr_perception_common
{

Eigen::Matrix4d rigid_transform_matrix(
  const std::array<double, 4> & quaternion_xyzw, const std::array<double, 3> & translation)
{
  const auto [qx, qy, qz, qw] = quaternion_xyzw;
  // NumPy's norm sums in its BLAS's order, which depends on the CPU. The README gives the
  // tolerance that follows.
  const double norm = std::sqrt(qx * qx + qy * qy + qz * qz + qw * qw);
  if (!std::isfinite(norm) || norm == 0.) {
    throw std::invalid_argument("Transform quaternion must be finite and nonzero");
  }
  const double x = qx / norm;
  const double y = qy / norm;
  const double z = qz / norm;
  const double w = qw / norm;
  Eigen::Matrix4d matrix = Eigen::Matrix4d::Identity();
  matrix.topLeftCorner<3, 3>() << 1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w),
    2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w), 2 * (x * z - y * w),
    2 * (y * z + x * w), 1 - 2 * (x * x + y * y);
  matrix.topRightCorner<3, 1>() << translation[0], translation[1], translation[2];
  if (!matrix.allFinite()) {
    throw std::invalid_argument("Transform translation must be finite");
  }
  return matrix;
}

}  // namespace lhr_perception_common
