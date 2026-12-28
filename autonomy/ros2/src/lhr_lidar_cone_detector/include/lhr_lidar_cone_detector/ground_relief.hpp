#pragma once

#include <Eigen/Core>
#include <array>
#include <cstddef>
#include <limits>
#include <optional>
#include <span>
#include <utility>
#include <vector>

#include "lhr_lidar_cone_detector/ground_plane.hpp"

// Follows ground that one plane does not fit: a rise or a fall ahead, a crest, a dip or a crown.
//
// The relief is the height of the ground above the plane. Without it, the returns of ground that
// rises ahead are far enough above the plane for the height cut, and become false cones that
// never leave the map (#610). Behind a crest, the plane is above the ground and hides cones.
//
// Distances are in metres in base_link.
namespace lhr_lidar_cone_detector
{
class GroundRelief
{
public:
  using Point = std::array<double, 3>;

  GroundRelief();
  // Finds the relief of one scan. heights has the height of each point above the plane. After a
  // rejected fit, that is the height above base_link z = 0. The same scan always gives the same
  // relief. It is flat if the ground returns are in fewer than fewest_cells cells of the grid.
  void fit(
    std::span<const Point> points, std::span<const double> heights, double sensor_x,
    double sensor_y, const CarBox & car_box, std::size_t fewest_cells = 1);
  // Makes the ground flat.
  void clear();
  // The ground's height above the plane at a place. Beyond the grid it is that of the nearest
  // edge.
  double at(double x, double y) const { return value(locate(x, y)); }
  // None without a return from the ground, or with too few of them.
  const std::optional<ReliefPeak> & peak() const { return peak_; }

private:
  // A place between four knots of the grid: the first of them, and the weight of each.
  struct Place
  {
    Eigen::Index knot;
    std::array<double, 4> weights;
  };
  // The returns of a square: x, y and the height above the plane.
  struct Square
  {
    double lowest = std::numeric_limits<double>::infinity();
    // Over the lowest returns only.
    Point sum{};
    double count = 0.0;
  };
  // The ground at one square.
  struct Sample
  {
    Point point;
    Place place;
  };

  Place locate(double x, double y) const;
  double value(const Place & place) const;
  void take_samples(
    std::span<const Point> points, std::span<const double> heights, double sensor_x,
    double sensor_y, const CarBox & car_box);

  using Band = Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor>;
  // The cost of a bend, which does not change from scan to scan.
  Band stiffness_;
  // The place of the first knot.
  double origin_x_ = 0.0;
  double origin_y_ = 0.0;
  // The ground's height above the plane at each knot.
  Eigen::VectorXd knots_;
  std::optional<ReliefPeak> peak_;
  // Reused by each scan.
  std::vector<Square> squares_;
  std::vector<std::pair<std::size_t, Point>> returns_;
  std::vector<Sample> samples_;
};
}  // namespace lhr_lidar_cone_detector
