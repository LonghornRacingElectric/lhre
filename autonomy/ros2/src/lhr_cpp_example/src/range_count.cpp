#include "lhr_cpp_example/range_count.hpp"

namespace lhr_cpp_example {

std::size_t count_in_range(std::span<const float> xyz,
                           const RangeConfig& config,
                           const Eigen::Isometry3d& sensor_to_vehicle) {
  // Squared limits, so the loop takes no square roots.
  const double min2 = config.min_range * config.min_range;
  const double max2 = config.max_range * config.max_range;
  std::size_t count = 0;
  for (std::size_t i = 0; i + 2 < xyz.size(); i += 3) {
    const Eigen::Vector3d point =
        sensor_to_vehicle * Eigen::Vector3d(static_cast<double>(xyz[i]),
                                            static_cast<double>(xyz[i + 1]),
                                            static_cast<double>(xyz[i + 2]));
    const double r2 = point.head<2>().squaredNorm();
    if (r2 >= min2 && r2 < max2) {
      ++count;
    }
  }
  return count;
}

}  // namespace lhr_cpp_example
