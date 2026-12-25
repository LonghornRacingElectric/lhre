#include "lhr_lidar_cone_detector/ground_relief.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <initializer_list>
#include <utility>

namespace lhr_lidar_cone_detector
{
namespace
{
using Eigen::Index;
using Band = Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor>;

// The knots of the grid cover the range of the detector on each side of the sensor.
constexpr double kReach = 20.0;
constexpr double kSpacing = 2.5;
constexpr Index kSide = 17;
constexpr Index kKnots = kSide * kSide;
static_assert(kSpacing * (kSide - 1) == 2.0 * kReach);
// A knot has a common term only with the knots up to two rows before it.
constexpr Index kBand = 2 * kSide;

// Each square gives one sample, the mean of its lowest returns. So a cone, which is narrower than
// a square, counts as little as one ground return, however many returns it has.
constexpr double kSquare = 0.5;
constexpr std::size_t kSquares = 80;
static_assert(kSquare * kSquares == 2.0 * kReach);
// The lowest returns are those up to this far above the lowest one. The lowest one alone is too
// low by the noise of the sensor: near the car, with many returns in a square, by 0.02 m.
constexpr double kLowest = 0.06;
// Nearer to the sensor there is only the car. The plane's candidates start there too.
constexpr double kNearest = 1.0;
// Ground is at most this far from the plane, plus this much for each metre from the sensor. The
// rest is a wall, a person or a tree.
constexpr double kNearHeight = 0.1;
constexpr double kSteepest = 0.1;

// The cost of a bend of the ground, against the cost of a sample that is not on it. A stiffer
// ground goes on straight where there are few ground returns, and does not go up to a lone cone.
constexpr double kStiffness = 5.0;
// Keeps a part of the grid without any sample near the plane.
constexpr double kPull = 1e-3;
// A sample's cost grows with its distance from the ground and not with the square of it, down to
// this distance, which is the noise of the sensor. So a few samples that are not on the ground
// cannot move it.
constexpr double kNoise = 0.02;
// The part of that cost for a sample above the ground. One below it has the rest. A cone stands
// on the ground, and nothing is below it.
constexpr double kAbove = 0.2;
constexpr int kPasses = 3;
// These passes put the ground below the middle of its own noise, by 0.03 m on real asphalt. So
// one last pass takes only the samples this near to the ground, and each has the same cost.
constexpr double kOnGround = 0.05;

void add_term(Band & band, Index row, Index column, double value)
{
  if (column <= row) {
    band(row, kBand - row + column) += value;
  }
}

// Adds the square of a sum of knots, each with its factor.
void add_square(Band & band, std::initializer_list<std::pair<Index, double>> sum)
{
  for (const auto & [row, a] : sum) {
    for (const auto & [column, b] : sum) {
      add_term(band, row, column, a * b);
    }
  }
}

Band make_stiffness()
{
  Band band = Band::Zero(kKnots, kBand + 1);
  const double bend = std::sqrt(kStiffness);
  for (Index row = 0; row < kSide; ++row) {
    for (Index column = 0; column < kSide; ++column) {
      const Index knot = row * kSide + column;
      add_term(band, knot, knot, kPull);
      if (row + 2 < kSide) {
        add_square(band, {{knot, bend}, {knot + kSide, -2.0 * bend}, {knot + 2 * kSide, bend}});
      }
      if (column + 2 < kSide) {
        add_square(band, {{knot, bend}, {knot + 1, -2.0 * bend}, {knot + 2, bend}});
      }
    }
  }
  return band;
}

// Solves band * x = right by a Cholesky factorization in place. band holds the lower half of a
// symmetric positive definite matrix: row i has its columns i - kBand to i.
Eigen::VectorXd solve(Band & band, Eigen::VectorXd right)
{
  const auto part = [&band](Index row, Index first, Index last) {
    return band.row(row).segment(kBand - row + first, last - first);
  };
  for (Index row = 0; row < kKnots; ++row) {
    const Index first = std::max<Index>(row - kBand, 0);
    for (Index other = first; other < row; ++other) {
      double & term = band(row, kBand - row + other);
      term = (term - part(row, first, other).dot(part(other, first, other))) / band(other, kBand);
    }
    const auto before = part(row, first, row);
    band(row, kBand) = std::sqrt(band(row, kBand) - before.squaredNorm());
    right[row] = (right[row] - before.dot(right.segment(first, row - first))) / band(row, kBand);
  }
  for (Index row = kKnots; row-- > 0;) {
    const Index first = std::max<Index>(row - kBand, 0);
    right[row] /= band(row, kBand);
    right.segment(first, row - first) -= right[row] * part(row, first, row).transpose();
  }
  return right;
}
}  // namespace

GroundRelief::GroundRelief()
: stiffness_(make_stiffness()), knots_(Eigen::VectorXd::Zero(kKnots)), squares_(kSquares * kSquares)
{
}

void GroundRelief::clear()
{
  knots_.setZero();
  peak_.reset();
}

GroundRelief::Place GroundRelief::locate(double x, double y) const
{
  constexpr auto kLast = static_cast<double>(kSide - 1);
  const double row = std::clamp((x - origin_x_) / kSpacing, 0.0, kLast);
  const double column = std::clamp((y - origin_y_) / kSpacing, 0.0, kLast);
  const auto first_row = std::min(static_cast<Index>(row), kSide - 2);
  const auto first_column = std::min(static_cast<Index>(column), kSide - 2);
  const double a = row - static_cast<double>(first_row);
  const double b = column - static_cast<double>(first_column);
  return {
    first_row * kSide + first_column, {(1.0 - a) * (1.0 - b), (1.0 - a) * b, a * (1.0 - b), a * b}};
}

double GroundRelief::value(const Place & place) const
{
  const auto & [knot, weights] = place;
  return weights[0] * knots_[knot] + weights[1] * knots_[knot + 1] +
         weights[2] * knots_[knot + kSide] + weights[3] * knots_[knot + kSide + 1];
}

void GroundRelief::take_samples(
  std::span<const Point> points, std::span<const double> heights, double sensor_x, double sensor_y,
  const CarBox & car_box)
{
  std::fill(squares_.begin(), squares_.end(), Square{});
  returns_.clear();
  for (std::size_t i = 0; i < points.size(); ++i) {
    const double x = points[i][0];
    const double y = points[i][1];
    const double row = (x - origin_x_) / kSquare;
    const double column = (y - origin_y_) / kSquare;
    constexpr auto kEnd = static_cast<double>(kSquares);
    if (!(row >= 0.0) || !(row < kEnd) || !(column >= 0.0) || !(column < kEnd)) {
      continue;
    }
    const double distance =
      std::sqrt((x - sensor_x) * (x - sensor_x) + (y - sensor_y) * (y - sensor_y));
    const bool on_car = x > car_box.x_min && x < car_box.x_max && std::abs(y) < car_box.half_width;
    if (
      distance >= kNearest && !on_car &&
      std::abs(heights[i]) <= kNearHeight + kSteepest * distance) {
      const std::size_t square =
        static_cast<std::size_t>(row) * kSquares + static_cast<std::size_t>(column);
      returns_.push_back({square, {x, y, heights[i]}});
      squares_[square].lowest = std::min(squares_[square].lowest, heights[i]);
    }
  }
  for (const auto & [index, point] : returns_) {
    Square & square = squares_[index];
    if (point[2] <= square.lowest + kLowest) {
      square.count += 1.0;
      for (std::size_t axis = 0; axis < point.size(); ++axis) {
        square.sum[axis] += point[axis];
      }
    }
  }
  samples_.clear();
  for (const Square & square : squares_) {
    if (square.count > 0.0) {
      const Point mean{
        square.sum[0] / square.count, square.sum[1] / square.count, square.sum[2] / square.count};
      samples_.push_back({mean, locate(mean[0], mean[1])});
    }
  }
}

void GroundRelief::fit(
  std::span<const Point> points, std::span<const double> heights, double sensor_x, double sensor_y,
  const CarBox & car_box, std::size_t fewest_cells)
{
  clear();
  origin_x_ = sensor_x - kReach;
  origin_y_ = sensor_y - kReach;
  take_samples(points, heights, sensor_x, sensor_y, car_box);
  // A cell is the space between four knots. A cone can have samples in some squares, but they
  // are in one or two cells.
  std::array<bool, kKnots> cells{};
  for (const auto & [point, place] : samples_) {
    cells[static_cast<std::size_t>(place.knot)] = true;
  }
  const auto seen = static_cast<std::size_t>(std::count(cells.begin(), cells.end(), true));
  if (samples_.empty() || seen < fewest_cells) {
    return;
  }
  // Least squares again and again. Each pass trusts a sample less if it is far from the ground
  // of the pass before, so that the sum of the distances becomes small, not that of their squares.
  for (int pass = 0; pass <= kPasses; ++pass) {
    Band band = stiffness_;
    Eigen::VectorXd right = Eigen::VectorXd::Zero(kKnots);
    for (const auto & [point, place] : samples_) {
      double trust = 1.0;
      if (pass > 0) {
        const double above = point[2] - value(place);
        if (pass < kPasses) {
          trust = 2.0 * (above > 0.0 ? kAbove : 1.0 - kAbove) / std::max(std::abs(above), kNoise);
        } else {
          trust = std::abs(above) <= kOnGround ? 1.0 / kNoise : 0.0;
        }
      }
      const std::array<Index, 4> knots{
        place.knot, place.knot + 1, place.knot + kSide, place.knot + kSide + 1};
      for (std::size_t i = 0; i < knots.size(); ++i) {
        for (std::size_t j = 0; j <= i; ++j) {
          add_term(band, knots[i], knots[j], trust * place.weights[i] * place.weights[j]);
        }
        right[knots[i]] += trust * place.weights[i] * point[2];
      }
    }
    knots_ = solve(band, std::move(right));
  }
  for (const auto & [point, place] : samples_) {
    const double ground = value(place);
    if (
      std::abs(point[2] - ground) <= kOnGround &&
      (!peak_ || std::abs(ground) > std::abs(peak_->height))) {
      peak_ = {ground, point[0], point[1]};
    }
  }
}
}  // namespace lhr_lidar_cone_detector
