#include "lhr_perception_common/perception.hpp"

#include <libqhull_r/qhull_ra.h>

#include <Eigen/Core>
#include <Eigen/Eigenvalues>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <limits>
#include <numeric>
#include <set>
#include <stdexcept>
#include <tuple>
#include <utility>

namespace lhr_perception_common
{
namespace
{

// Two fragments whose votes oppose each other by this much never join. Keep it below a nominal
// 7 m vote (about 0.12), so that weak noise can merge without erasing opposing sides. Tune it
// again when the observation weights or the corridor limits change.
constexpr double kMinOpposingSideVote = .1;

int sign(double vote)
{
  if (vote > 0.) {
    return 1;
  }
  return vote < 0. ? -1 : 0;
}

// The connected boundary fragments and their vote sums.
class DisjointSet
{
public:
  explicit DisjointSet(const std::vector<double> & votes)
  : parents_(votes.size()), sizes_(votes.size(), 1), votes_(votes)
  {
    std::iota(parents_.begin(), parents_.end(), 0U);
  }

  std::size_t find(std::size_t item)
  {
    while (parents_[item] != item) {
      parents_[item] = parents_[parents_[item]];
      item = parents_[item];
    }
    return item;
  }

  // Joins two fragments, unless both have opposing side evidence. Returns whether they are one.
  bool unite(std::size_t first, std::size_t second)
  {
    first = find(first);
    second = find(second);
    if (first == second) {
      return true;
    }
    if (
      votes_[first] * votes_[second] < 0. &&
      std::min(std::abs(votes_[first]), std::abs(votes_[second])) >= kMinOpposingSideVote) {
      return false;
    }
    if (sizes_[first] < sizes_[second]) {
      std::swap(first, second);
    }
    parents_[second] = first;
    sizes_[first] += sizes_[second];
    votes_[first] += votes_[second];
    return true;
  }

private:
  std::vector<std::size_t> parents_;
  std::vector<std::size_t> sizes_;
  std::vector<double> votes_;
};

class Triangulation
{
public:
  Triangulation() { qh_zero(&state_, stderr); }
  ~Triangulation()
  {
    qh_freeqhull(&state_, !qh_ALL);
    int remaining = 0;
    int bytes = 0;
    qh_memfreeshort(&state_, &remaining, &bytes);
  }
  Triangulation(const Triangulation &) = delete;
  Triangulation & operator=(const Triangulation &) = delete;
  Triangulation(Triangulation &&) = delete;
  Triangulation & operator=(Triangulation &&) = delete;

  std::set<std::pair<std::size_t, std::size_t>> edges(std::vector<double> & points)
  {
    const auto size = points.size() / 2;
    if (size > static_cast<std::size_t>(std::numeric_limits<int>::max())) {
      throw std::length_error("Too many cone positions");
    }
    // SciPy uses these options for two-dimensional Delaunay triangulation.
    std::array<char, 27> options{"qhull d Qbb Qc Qz Q12 Qt"};
    // Collinear cones make Qhull fail with a long report on every scan. The caller handles
    // the failure, so send the report to /dev/null.
    // qh_fprintf aborts on a null file, so stderr stays the fallback.
    static std::FILE * const quiet = std::fopen("/dev/null", "w");
    if (
      qh_new_qhull(
        &state_, 2, static_cast<int>(size), points.data(), 0, options.data(), nullptr,
        quiet != nullptr ? quiet : stderr) != 0) {
      return {};
    }
    std::set<std::pair<std::size_t, std::size_t>> result;
    for (const facetT * facet = state_.facet_list; facet && facet->next; facet = facet->next) {
      if (facet->upperdelaunay) {
        continue;
      }
      std::vector<std::size_t> vertices;
      const int count = qh_setsize(&state_, facet->vertices);
      for (int index = 0; index < count; ++index) {
        const auto * vertex = static_cast<const vertexT *>(facet->vertices->e[index].p);
        const int id = qh_pointid(&state_, vertex->point);
        if (id >= 0 && static_cast<std::size_t>(id) < size) {
          vertices.push_back(static_cast<std::size_t>(id));
        }
      }
      for (std::size_t first = 0; first < vertices.size(); ++first) {
        for (std::size_t second = first + 1; second < vertices.size(); ++second) {
          result.emplace(
            std::min(vertices[first], vertices[second]),
            std::max(vertices[first], vertices[second]));
        }
      }
    }
    return result;
  }

private:
  qhT state_{};
};

Eigen::Vector2d difference(const Cone & first, const Cone & second)
{
  return {second[0] - first[0], second[1] - first[1]};
}

}  // namespace

std::vector<std::optional<std::size_t>> match_detections(
  const std::vector<Point2> & detections, std::vector<Cone> & cone_map, double radius)
{
  const double radius_sq = radius * radius;
  std::vector<std::tuple<double, std::size_t, std::size_t>> candidates;
  for (std::size_t detection = 0; detection < detections.size(); ++detection) {
    for (std::size_t cone = 0; cone < cone_map.size(); ++cone) {
      const double dx = detections[detection][0] - cone_map[cone][0];
      const double dy = detections[detection][1] - cone_map[cone][1];
      const double distance_sq = dx * dx + dy * dy;
      if (distance_sq < radius_sq) {
        candidates.emplace_back(distance_sq, detection, cone);
      }
    }
  }
  // Resolve the closest pairs first. Association is then independent of the map insertion
  // order, and one cone cannot take two detections from the same scan.
  std::sort(candidates.begin(), candidates.end());
  std::vector<std::optional<std::size_t>> matches(detections.size());
  std::vector<bool> matched_cones(cone_map.size());
  for (const auto & [distance, detection, cone] : candidates) {
    if (matches[detection] || matched_cones[cone]) {
      continue;
    }
    auto & entry = cone_map[cone];
    const double count = entry[2];
    entry[0] = (entry[0] * count + detections[detection][0]) / (count + 1.);
    entry[1] = (entry[1] * count + detections[detection][1]) / (count + 1.);
    entry[2] = count + 1.;
    matches[detection] = cone;
    matched_cones[cone] = true;
  }
  return matches;
}

int update_cone_map(
  const std::vector<Point2> & detections, std::vector<Cone> & cone_map, double radius)
{
  const auto matches = match_detections(detections, cone_map, radius);
  int added = 0;
  for (std::size_t index = 0; index < detections.size(); ++index) {
    if (!matches[index]) {
      cone_map.push_back({detections[index][0], detections[index][1], 1.});
      ++added;
    }
  }
  return added;
}

double vehicle_relative_side_vote(
  double x, double y, const Pose2D & pose, double min_distance, double max_distance,
  double max_forward, double max_lateral, double lateral_deadband)
{
  const double dx = x - pose.x;
  const double dy = y - pose.y;
  const double cosine = std::cos(pose.yaw);
  const double sine = std::sin(pose.yaw);
  const double forward = cosine * dx + sine * dy;
  const double lateral = -sine * dx + cosine * dy;
  const double distance = std::hypot(dx, dy);
  if (
    distance < min_distance || distance > max_distance || forward < 0. || forward > max_forward ||
    std::abs(lateral) < lateral_deadband || std::abs(lateral) > max_lateral) {
    return 0.;
  }
  return (lateral > 0. ? 1. : -1.) / (1. + .15 * distance * distance);
}

std::vector<int> classify_cone_sides(
  const std::vector<Cone> & cones, const std::vector<double> & side_votes, double link_distance,
  double gap_distance, double max_gap_angle, const std::optional<std::vector<double>> & fresh_votes)
{
  if (cones.size() != side_votes.size()) {
    throw std::invalid_argument("cone_positions and side_votes must have equal length");
  }
  if (fresh_votes && fresh_votes->size() != side_votes.size()) {
    throw std::invalid_argument("fresh_votes and side_votes must have equal length");
  }
  std::vector<int> unlinked;
  std::vector<double> points;
  for (std::size_t index = 0; index < cones.size(); ++index) {
    unlinked.push_back(!fresh_votes || (*fresh_votes)[index] != 0. ? sign(side_votes[index]) : 0);
    points.push_back(cones[index][0]);
    points.push_back(cones[index][1]);
  }
  if (cones.size() < 3) {
    return unlinked;
  }
  if (std::any_of(points.begin(), points.end(), [](double value) { return std::isnan(value); })) {
    throw std::invalid_argument("Points cannot contain NaN");
  }
  Triangulation triangulation;
  const auto edges = triangulation.edges(points);
  if (edges.empty()) {
    return unlinked;
  }
  // Grow nearby fragments before wider links, which can cross the track.
  std::vector<std::tuple<double, std::size_t, std::size_t>> ordered;
  ordered.reserve(edges.size());
  for (const auto & [first, second] : edges) {
    ordered.emplace_back(difference(cones[first], cones[second]).norm(), first, second);
  }
  std::sort(ordered.begin(), ordered.end());
  DisjointSet components(side_votes);
  std::vector<std::vector<std::size_t>> neighbors(cones.size());
  for (const auto & [distance, first, second] : ordered) {
    if (distance <= link_distance && components.unite(first, second)) {
      neighbors[first].push_back(second);
      neighbors[second].push_back(first);
    }
  }
  // The boundary direction around each cone.
  std::vector<std::optional<Eigen::Vector2d>> tangents(cones.size());
  for (std::size_t index = 0; index < cones.size(); ++index) {
    if (neighbors[index].empty()) {
      continue;
    }
    Eigen::Matrix2d covariance = Eigen::Matrix2d::Zero();
    for (const auto neighbor : neighbors[index]) {
      const auto vector = difference(cones[index], cones[neighbor]);
      covariance += vector * vector.transpose();
    }
    const Eigen::SelfAdjointEigenSolver<Eigen::Matrix2d> solver(covariance);
    tangents[index] = solver.eigenvectors().col(1);
  }
  const double minimum_alignment = std::cos(max_gap_angle);
  for (const auto & [distance, first, second] : ordered) {
    if (
      distance <= link_distance || distance > gap_distance ||
      components.find(first) == components.find(second)) {
      continue;
    }
    const Eigen::Vector2d direction = difference(cones[first], cones[second]) / distance;
    double alignment = std::numeric_limits<double>::infinity();
    if (tangents[first]) {
      alignment = std::min(alignment, std::abs(direction.dot(*tangents[first])));
    }
    if (tangents[second]) {
      alignment = std::min(alignment, std::abs(direction.dot(*tangents[second])));
    }
    if ((tangents[first] || tangents[second]) && alignment >= minimum_alignment) {
      components.unite(first, second);
    }
  }
  std::vector<double> component_votes(cones.size());
  std::vector<bool> observed(cones.size());
  for (std::size_t index = 0; index < cones.size(); ++index) {
    const auto root = components.find(index);
    component_votes[root] += side_votes[index];
    observed[root] = observed[root] || !fresh_votes || (*fresh_votes)[index] != 0.;
  }
  std::vector<int> result;
  for (std::size_t index = 0; index < cones.size(); ++index) {
    const auto root = components.find(index);
    result.push_back(observed[root] ? sign(component_votes[root]) : 0);
  }
  return result;
}

StableSideLabels::StableSideLabels(int confirmations) : confirmations_(confirmations)
{
  if (confirmations < 1) {
    throw std::invalid_argument("confirmations must be positive");
  }
}

const std::vector<int> & StableSideLabels::labels(std::size_t size)
{
  if (size < labels_.size()) {
    throw std::invalid_argument("cone map cannot shrink");
  }
  labels_.resize(size);
  pending_.resize(size);
  counts_.resize(size);
  return labels_;
}

const std::vector<int> & StableSideLabels::update(const std::vector<int> & proposed)
{
  labels(proposed.size());
  for (std::size_t index = 0; index < proposed.size(); ++index) {
    const int side = proposed[index];
    if (side == 0 || side == labels_[index]) {
      pending_[index] = 0;
      counts_[index] = 0;
      continue;
    }
    if (side == pending_[index]) {
      ++counts_[index];
    } else {
      pending_[index] = side;
      counts_[index] = 1;
    }
    const auto required = confirmations_ * (labels_[index] == 0 ? 1 : 2);
    if (counts_[index] >= required) {
      labels_[index] = side;
      pending_[index] = 0;
      counts_[index] = 0;
    }
  }
  return labels_;
}

void StableSideLabels::erase(std::size_t index)
{
  // A cone that labels() has not counted yet has no state here.
  if (index < labels_.size()) {
    const auto offset = static_cast<std::ptrdiff_t>(index);
    labels_.erase(labels_.begin() + offset);
    pending_.erase(pending_.begin() + offset);
    counts_.erase(counts_.begin() + offset);
  }
}

}  // namespace lhr_perception_common
