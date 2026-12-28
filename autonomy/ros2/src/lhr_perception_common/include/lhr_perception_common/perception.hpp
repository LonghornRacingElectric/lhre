#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <vector>

namespace lhr_perception_common
{

using Cone = std::array<double, 3>;
using Point2 = std::array<double, 2>;

struct Pose2D
{
  std::int64_t stamp_ns;
  double x;
  double y;
  double yaw;
};

// Moves each cone that one scan sees again to the mean of its detections. Returns the index of
// each detection's cone, or none for a detection that is no cone of the map.
std::vector<std::optional<std::size_t>> match_detections(
  const std::vector<Point2> & detections, std::vector<Cone> & cone_map, double radius);

// Associates one scan with the map and returns the number of new cones.
int update_cone_map(
  const std::vector<Point2> & detections, std::vector<Cone> & cone_map, double radius);

// A weighted side observation of a cone inside the corridor beside the vehicle.
double vehicle_relative_side_vote(
  double x, double y, const Pose2D & pose, double min_distance = .8, double max_distance = 7.,
  double max_forward = 3., double max_lateral = 5., double lateral_deadband = .5);

// Shares votes along each boundary fragment. With fresh_votes, only a fragment that has a
// nonzero fresh vote gets a side.
std::vector<int> classify_cone_sides(
  const std::vector<Cone> & cones, const std::vector<double> & side_votes,
  double link_distance = 3., double gap_distance = 3.3, double max_gap_angle = .6981317007977318,
  const std::optional<std::vector<double>> & fresh_votes = std::nullopt);

// Confirms side labels. A reversal needs twice the confirmations, so a label does not flicker.
class StableSideLabels
{
public:
  explicit StableSideLabels(int confirmations = 2);
  const std::vector<int> & labels(std::size_t size);
  const std::vector<int> & update(const std::vector<int> & proposed);
  // Forgets the cone at index. The label and evidence of each later cone move down by one.
  void erase(std::size_t index);

private:
  std::int64_t confirmations_;
  std::vector<int> labels_;
  std::vector<int> pending_;
  std::vector<std::int64_t> counts_;
};

}  // namespace lhr_perception_common
