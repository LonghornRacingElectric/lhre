// A port of SciPy's rectangular_lsap.cpp (author PM Larsen), so that ties
// break as scipy.optimize.linear_sum_assignment breaks them. It implements
// the shortest augmenting path algorithm of DF Crouse, "On implementing 2D
// rectangular assignment algorithms", IEEE Transactions on Aerospace and
// Electronic Systems 52(4):1679-1696, 2016.
//
// SciPy's license for that file:
//
// Redistribution and use in source and binary forms, with or without
// modification, are permitted provided that the following conditions
// are met:
//
// 1. Redistributions of source code must retain the above copyright
//    notice, this list of conditions and the following disclaimer.
//
// 2. Redistributions in binary form must reproduce the above
//    copyright notice, this list of conditions and the following
//    disclaimer in the documentation and/or other materials provided
//    with the distribution.
//
// 3. Neither the name of the copyright holder nor the names of its
//    contributors may be used to endorse or promote products derived
//    from this software without specific prior written permission.
//
// THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
// "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
// LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
// A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
// OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
// SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
// LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
// DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
// THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
// (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
// OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

#include "assignment.hpp"

#include <cmath>
#include <limits>
#include <stdexcept>
#include <utility>

namespace lhr_track_builder
{
namespace
{

constexpr std::size_t kNone = std::numeric_limits<std::size_t>::max();
constexpr double kInfinity = std::numeric_limits<double>::infinity();

struct Solver
{
  std::span<const double> cost;
  std::size_t size;
  std::vector<double> u;
  std::vector<double> v;
  std::vector<double> shortest_path_costs;
  std::vector<std::size_t> path;
  std::vector<std::size_t> col4row;
  std::vector<std::size_t> row4col;
  std::vector<bool> scanned_rows;
  std::vector<bool> scanned_columns;
  std::vector<std::size_t> remaining;

  // Returns the sink column and the path's reduced cost.
  std::pair<std::size_t, double> augmenting_path(std::size_t row)
  {
    double min_value = 0.0;
    std::size_t remaining_count = size;
    for (std::size_t it = 0; it < size; ++it) {
      // Reverse order gives a constant matrix the identity solution.
      remaining[it] = size - it - 1;
    }
    scanned_rows.assign(size, false);
    scanned_columns.assign(size, false);
    shortest_path_costs.assign(size, kInfinity);

    std::size_t sink = kNone;
    while (sink == kNone) {
      std::size_t index = kNone;
      double lowest = kInfinity;
      scanned_rows[row] = true;
      for (std::size_t it = 0; it < remaining_count; ++it) {
        const std::size_t j = remaining[it];
        const double reduced = min_value + cost[row * size + j] - u[row] - v[j];
        if (reduced < shortest_path_costs[j]) {
          path[j] = row;
          shortest_path_costs[j] = reduced;
        }
        // Among equal costs, prefer a column that ends the path.
        if (
          shortest_path_costs[j] < lowest ||
          (shortest_path_costs[j] == lowest && row4col[j] == kNone)) {
          lowest = shortest_path_costs[j];
          index = it;
        }
      }
      min_value = lowest;
      if (min_value == kInfinity) {
        throw std::invalid_argument("The cost matrix is infeasible.");
      }
      const std::size_t j = remaining[index];
      if (row4col[j] == kNone) {
        sink = j;
      } else {
        row = row4col[j];
      }
      scanned_columns[j] = true;
      remaining[index] = remaining[--remaining_count];
    }
    return {sink, min_value};
  }
};

}  // namespace

std::vector<std::size_t> linear_sum_assignment(std::span<const double> cost, std::size_t size)
{
  if (cost.size() != size * size) {
    throw std::invalid_argument("The cost matrix must be square.");
  }
  for (const double value : cost) {
    if (std::isnan(value) || value == -kInfinity) {
      throw std::invalid_argument("The cost matrix contains invalid numeric entries.");
    }
  }
  Solver solver{
    .cost = cost,
    .size = size,
    .u = std::vector<double>(size, 0.0),
    .v = std::vector<double>(size, 0.0),
    .shortest_path_costs = std::vector<double>(size),
    .path = std::vector<std::size_t>(size, kNone),
    .col4row = std::vector<std::size_t>(size, kNone),
    .row4col = std::vector<std::size_t>(size, kNone),
    .scanned_rows = std::vector<bool>(size),
    .scanned_columns = std::vector<bool>(size),
    .remaining = std::vector<std::size_t>(size)};

  for (std::size_t current_row = 0; current_row < size; ++current_row) {
    const auto [sink, min_value] = solver.augmenting_path(current_row);

    solver.u[current_row] += min_value;
    for (std::size_t i = 0; i < size; ++i) {
      if (solver.scanned_rows[i] && i != current_row) {
        solver.u[i] += min_value - solver.shortest_path_costs[solver.col4row[i]];
      }
    }
    for (std::size_t j = 0; j < size; ++j) {
      if (solver.scanned_columns[j]) {
        solver.v[j] -= min_value - solver.shortest_path_costs[j];
      }
    }

    std::size_t j = sink;
    while (true) {
      const std::size_t i = solver.path[j];
      solver.row4col[j] = i;
      std::swap(solver.col4row[i], j);
      if (i == current_row) {
        break;
      }
    }
  }
  return solver.col4row;
}

}  // namespace lhr_track_builder
