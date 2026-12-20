#pragma once

#include <cstddef>
#include <span>
#include <vector>

namespace lhr_track_builder
{

// The column for each row that minimizes the total cost of a square, row-major
// cost matrix, as scipy.optimize.linear_sum_assignment returns it. Throws
// std::invalid_argument for NaN or -inf costs.
std::vector<std::size_t> linear_sum_assignment(std::span<const double> cost, std::size_t size);

}  // namespace lhr_track_builder
