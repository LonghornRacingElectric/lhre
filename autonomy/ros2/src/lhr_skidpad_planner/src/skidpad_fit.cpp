#include "lhr_skidpad_planner/skidpad_fit.hpp"

#include <Eigen/SVD>
#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <numbers>
#include <stdexcept>
#include <tuple>
#include <vector>

namespace lhr_skidpad_planner
{
namespace
{

constexpr std::array<double, 4> kRadii{
  kInnerConeRadius, kOuterConeRadius, kInnerConeRadius, kOuterConeRadius};
constexpr double kHalfSeparation = kCenterSeparation / 2.0;
constexpr std::array<double, 4> kOffsets{
  -kHalfSeparation, -kHalfSeparation, kHalfSeparation, kHalfSeparation};
constexpr double kTurn = 2.0 * std::numbers::pi;
constexpr double kLossScale = 0.1;
constexpr double kSolveTolerance = 1e-8;
constexpr int kMaxEvaluations = 50;
constexpr double kRadiansPerDegree = std::numbers::pi / 180.0;
// Headings that find_layout() tries on each side. At the default limit of 10 degrees they are
// 2 degrees apart. The search then starts at most 0.3 m beside the layout because of the
// heading, and the rings are 3.2 m apart.
constexpr int kSearchSteps = 10;
// No cone stands on the path of the correct layout. A wrong layout puts its path across many
// cones. A few wrong detections there must not stop the start, so the limit is one cone on the
// path for four cones on the rings.
constexpr std::ptrdiff_t kConesPerBlocker = 4;

struct Observation
{
  Point point;
  std::size_t ring;
};

class Rings
{
public:
  explicit Rings(const Pose & pose)
  : cos_yaw_(std::cos(pose.yaw)),
    sin_yaw_(std::sin(pose.yaw)),
    centers_{{
      {pose.x - kHalfSeparation * cos_yaw_, pose.y - kHalfSeparation * sin_yaw_},
      {pose.x + kHalfSeparation * cos_yaw_, pose.y + kHalfSeparation * sin_yaw_},
    }}
  {
  }

  Point center(std::size_t ring) const { return centers_.at(ring / 2); }

  RadialResidual radial(Point point, std::size_t ring) const
  {
    const auto c = center(ring);
    const double dx = point.x - c.x;
    const double dy = point.y - c.y;
    const double distance = std::hypot(dx, dy);
    // A detection at the center has no usable radial direction.
    const double safe = std::max(distance, 1e-9);
    return {
      distance - kRadii.at(ring),
      {-dx / safe, -dy / safe, kOffsets.at(ring) * (dx * sin_yaw_ - dy * cos_yaw_) / safe}};
  }

  RingMatch nearest(Point point) const
  {
    const double left = std::hypot(point.x - centers_[0].x, point.y - centers_[0].y);
    const double right = std::hypot(point.x - centers_[1].x, point.y - centers_[1].y);
    const std::array<double, 4> residuals{
      left - kRadii[0], left - kRadii[1], right - kRadii[2], right - kRadii[3]};
    RingMatch best{residuals.front(), 0};
    for (std::size_t ring = 1; ring < residuals.size(); ++ring) {
      if (std::abs(residuals[ring]) < std::abs(best.residual)) {
        best = {residuals[ring], ring};
      }
    }
    return best;
  }

private:
  double cos_yaw_;
  double sin_yaw_;
  std::array<Point, 2> centers_;
};

bool finite(const Pose & pose)
{
  return std::isfinite(pose.x) && std::isfinite(pose.y) && std::isfinite(pose.yaw);
}

std::vector<Point> unique_points(std::span<const Point> points)
{
  std::vector<Point> finite;
  for (const auto & point : points) {
    if (std::isfinite(point.x) && std::isfinite(point.y)) {
      finite.push_back(point);
    }
  }
  std::ranges::sort(finite, [](const Point & a, const Point & b) {
    return std::tie(a.x, a.y) < std::tie(b.x, b.y);
  });
  std::vector<Point> kept;
  for (const auto & point : finite) {
    // Repeated detections must count as one cone.
    if (std::ranges::none_of(kept, [&point](const Point & other) {
          return std::hypot(point.x - other.x, point.y - other.y) < 0.4;
        })) {
      kept.push_back(point);
    }
  }
  return kept;
}

std::vector<RingMatch> match(const Pose & pose, std::span<const Point> points)
{
  const Rings rings(pose);
  std::vector<RingMatch> matches;
  matches.reserve(points.size());
  for (const auto & point : points) {
    matches.push_back(rings.nearest(point));
  }
  return matches;
}

std::vector<Observation> inliers(
  std::span<const Point> points, std::span<const RingMatch> matches, double threshold)
{
  std::vector<Observation> selected;
  selected.reserve(points.size());
  for (std::size_t i = 0; i < points.size(); ++i) {
    if (std::abs(matches[i].residual) <= threshold) {
      selected.push_back({points[i], matches[i].ring});
    }
  }
  return selected;
}

bool stable_matches(
  std::span<const RingMatch> before, std::span<const RingMatch> after, double threshold)
{
  return std::ranges::equal(before, after, [threshold](const RingMatch & a, const RingMatch & b) {
    return a.ring == b.ring &&
           (std::abs(a.residual) <= threshold) == (std::abs(b.residual) <= threshold);
  });
}

struct Linearization
{
  Eigen::MatrixXd jacobian;
  Eigen::VectorXd residual;
  double cost = 0.0;
};

Linearization linearize(const Pose & pose, std::span<const Observation> observations, bool robust)
{
  const auto rows = static_cast<Eigen::Index>(observations.size());
  Linearization model{Eigen::MatrixXd(rows, 3), Eigen::VectorXd(rows)};
  const Rings rings(pose);
  for (Eigen::Index row = 0; row < rows; ++row) {
    const auto & [point, ring] = observations[static_cast<std::size_t>(row)];
    const auto radial = rings.radial(point, ring);
    const double scaled = radial.residual / kLossScale;
    const double weight = robust ? std::sqrt(1.0 + scaled * scaled) : 1.0;
    // Scale the Jacobian and residual to preserve the soft-L1 gradient and curvature.
    const double jac_scale = 1.0 / (weight * std::sqrt(weight));
    model.residual(row) = radial.residual / (weight * jac_scale);
    model.jacobian.row(row) =
      jac_scale * Eigen::Map<const Eigen::RowVector3d>(radial.jacobian.data());
    // This is scale^2 * (sqrt(1 + scaled^2) - 1) without cancellation.
    model.cost += radial.residual * radial.residual / (1.0 + weight);
  }
  return model;
}

Eigen::Vector3d trust_region_step(const Linearization & model, double radius)
{
  const Eigen::JacobiSVD<Eigen::MatrixXd> svd(
    model.jacobian, Eigen::ComputeThinU | Eigen::ComputeThinV);
  const Eigen::Vector3d singular = svd.singularValues();
  const Eigen::Vector3d projected = svd.matrixU().transpose() * model.residual;
  if (svd.rank() == 3) {
    const Eigen::Vector3d step = projected.cwiseQuotient(singular);
    if (step.norm() <= radius) {
      return -svd.matrixV() * step;
    }
  }

  // A damped step has norm that decreases with damping.
  const Eigen::Vector3d squared = singular.cwiseAbs2();
  const Eigen::Vector3d gradient = singular.cwiseProduct(projected);
  double low = 0.0;
  double high = gradient.norm() / radius;
  Eigen::Vector3d step = Eigen::Vector3d::Zero();
  for (int iteration = 0; iteration < 48; ++iteration) {
    const double damping = (low + high) / 2.0;
    step = gradient.cwiseQuotient((squared.array() + damping).matrix());
    if (step.norm() > radius) {
      low = damping;
    } else {
      high = damping;
    }
  }
  return -svd.matrixV() * step;
}

std::optional<Pose> refine(Pose pose, std::span<const Observation> observations)
{
  // A layout can be at the map origin, so the size of the pose must not limit the first step.
  // A radius of 1e-15 stops the solver at its start.
  double radius = std::max(1.0, Eigen::Vector3d(pose.x, pose.y, pose.yaw).norm());
  auto model = linearize(pose, observations, true);
  for (int evaluation = 1; evaluation < kMaxEvaluations; ++evaluation) {
    const Eigen::Vector3d gradient = model.jacobian.transpose() * model.residual;
    if (gradient.lpNorm<Eigen::Infinity>() < kSolveTolerance) {
      return pose;
    }
    const Eigen::Vector3d step = trust_region_step(model, radius);
    const Pose trial{pose.x + step.x(), pose.y + step.y(), pose.yaw + step.z()};
    auto next = linearize(trial, observations, true);
    const double change = model.cost - next.cost;
    const double predicted = -gradient.dot(step) - 0.5 * (model.jacobian * step).squaredNorm();
    const double step_size = step.norm();
    const double ratio = predicted > 0.0 ? change / predicted : 0.0;
    if (ratio < 0.25) {
      radius = 0.25 * step_size;
    } else if (ratio > 0.75 && step_size > 0.95 * radius) {
      radius *= 2.0;
    }

    const double scale = Eigen::Vector3d(pose.x, pose.y, pose.yaw).norm();
    const bool small_step = step_size < kSolveTolerance * (kSolveTolerance + scale);
    const bool small_cost = change < kSolveTolerance * model.cost && ratio > 0.25;
    if (change > 0.0) {
      pose = trial;
      model = std::move(next);
    }
    if (small_step || small_cost) {
      return pose;
    }
  }
  return std::nullopt;
}

double arc_coverage(const Rings & rings, std::span<const Observation> selected, std::size_t circle)
{
  const auto center = rings.center(2 * circle);
  std::vector<double> angles;
  for (const auto & observation : selected) {
    if (observation.ring / 2 == circle) {
      const double angle =
        std::atan2(observation.point.y - center.y, observation.point.x - center.x);
      angles.push_back(angle < 0.0 ? angle + kTurn : angle);
    }
  }
  std::ranges::sort(angles);
  double largest_gap = angles.front() + kTurn - angles.back();
  for (std::size_t i = 1; i < angles.size(); ++i) {
    largest_gap = std::max(largest_gap, angles[i] - angles[i - 1]);
  }
  return (kTurn - largest_gap) * (180.0 / std::numbers::pi);
}

// A layout that the solver stopped at, and the ring of each cone in it.
struct Solution
{
  Pose pose;
  std::vector<RingMatch> matches;
};

std::optional<Solution> solve(
  std::span<const Point> unique, Pose pose, const FitConfig & limits, std::size_t minimum)
{
  const double threshold = limits.fit_inlier_distance;
  auto matches = match(pose, unique);
  for (int iteration = 0; iteration < 12; ++iteration) {
    // The coarse passes can recover a staging error larger than the inlier distance.
    const double gate = iteration < 2 ? std::max(1.0, threshold) : threshold;
    const auto selected = inliers(unique, matches, gate);
    if (selected.size() / 2 < minimum) {
      return std::nullopt;
    }
    const auto refined = refine(pose, selected);
    if (!refined) {
      return std::nullopt;
    }
    pose = *refined;
    pose.yaw = lhr_mission_manager::wrap(pose.yaw);
    auto updated = match(pose, unique);
    if (iteration >= 2 && stable_matches(matches, updated, threshold)) {
      return Solution{pose, std::move(updated)};
    }
    matches = std::move(updated);
  }
  return std::nullopt;
}

// Whether the cones prove the layout: enough of them, on each ring and round each circle.
std::optional<LayoutFit> validate_fit(
  const Solution & solution, const FitConfig & limits, std::span<const Point> points)
{
  const auto & [pose, matches] = solution;
  LayoutFit fit{pose, 0.0, {}, {}};
  double squared_error = 0.0;
  for (const auto & [residual, ring] : matches) {
    if (std::abs(residual) <= limits.fit_inlier_distance) {
      squared_error += residual * residual;
      ++fit.rings.at(ring);
      ++fit.support.at(ring / 2);
    }
  }
  if (
    std::ranges::min(fit.support) < limits.fit_min_cones_per_circle ||
    std::ranges::min(fit.rings) < 2) {
    return std::nullopt;
  }
  fit.rms = std::sqrt(squared_error / (fit.support[0] + fit.support[1]));
  if (fit.rms > limits.fit_rms_limit) {
    return std::nullopt;
  }
  const Rings rings(pose);
  const auto selected = inliers(points, matches, limits.fit_inlier_distance);
  if (
    arc_coverage(rings, selected, 0) < limits.fit_min_arc_deg ||
    arc_coverage(rings, selected, 1) < limits.fit_min_arc_deg) {
    return std::nullopt;
  }
  // Low error can hide a layout whose pose is not observable.
  const auto model = linearize(pose, selected, false);
  Eigen::JacobiSVD<Eigen::MatrixXd> svd(model.jacobian);
  svd.setThreshold(
    std::numeric_limits<double>::epsilon() *
    static_cast<double>(std::max(model.jacobian.rows(), model.jacobian.cols())));
  return svd.rank() == 3 ? std::optional<LayoutFit>(fit) : std::nullopt;
}

// The cones that stand where the car would drive: on the lane from the car to the timing line,
// and on the two circles. The path is 3 m wide, and a cone can be fit_inlier_distance off.
std::ptrdiff_t blockers(
  const Pose & layout, const Pose & car, std::span<const Point> points, const FitConfig & limits)
{
  const double half_width = lhr_mission_manager::kLaneHalfWidth - limits.fit_inlier_distance;
  const double start_y = lhr_mission_manager::to_layout(car, layout).y;
  return std::ranges::count_if(points, [&layout, half_width, start_y](const Point & point) {
    const auto [x, y, yaw] = lhr_mission_manager::to_layout({point.x, point.y, 0.0}, layout);
    const double circle = std::min(
      std::abs(std::hypot(x + kHalfSeparation, y) - kMidRadius),
      std::abs(std::hypot(x - kHalfSeparation, y) - kMidRadius));
    return circle < half_width || (std::abs(x) < half_width && y > start_y && y < 0.0);
  });
}

}  // namespace

RadialResidual layout_residual(const Pose & pose, Point point, std::size_t ring)
{
  return Rings(pose).radial(point, ring);
}

RingMatch nearest_ring(const Pose & pose, Point point) { return Rings(pose).nearest(point); }

std::optional<LayoutFit> fit_layout(
  std::span<const Point> points, const Pose & prior, const FitConfig & limits)
{
  const auto unique = unique_points(points);
  const auto minimum = static_cast<std::size_t>(limits.fit_min_cones_per_circle);
  if (limits.fit_min_cones_per_circle < 3 || unique.size() / 2 < minimum || !finite(prior)) {
    return std::nullopt;
  }
  const auto solution = solve(unique, prior, limits, minimum);
  if (
    !solution ||
    std::hypot(solution->pose.x - prior.x, solution->pose.y - prior.y) > limits.fit_max_offset_m ||
    std::abs(lhr_mission_manager::wrap(solution->pose.yaw - prior.yaw)) >
      limits.fit_max_heading_deg * kRadiansPerDegree) {
    return std::nullopt;
  }
  return validate_fit(*solution, limits, unique);
}

std::optional<LayoutFit> find_layout(
  std::span<const Point> points, const Pose & car, double ahead, const FitConfig & limits)
{
  const auto unique = unique_points(points);
  const auto minimum = static_cast<std::size_t>(limits.fit_min_cones_per_circle);
  if (limits.fit_min_cones_per_circle < 3 || unique.size() / 2 < minimum || !finite(car)) {
    return std::nullopt;
  }
  const double turn =
    2.0 * limits.fit_max_heading_deg * kRadiansPerDegree / static_cast<double>(kSearchSteps);
  std::optional<Solution> best;
  std::ptrdiff_t most = 0;
  for (int i = 0; i <= 2 * kSearchSteps; ++i) {
    // From straight ahead to the sides, so that the straight one wins if two are equal.
    const int step = i % 2 == 0 ? i / 2 : -(i + 1) / 2;
    const double yaw = car.yaw + turn * step;
    auto solution = solve(
      unique,
      {car.x + ahead * std::cos(yaw), car.y + ahead * std::sin(yaw),
       lhr_mission_manager::wrap(yaw - std::numbers::pi / 2.0)},
      limits, minimum);
    if (!solution) {
      continue;
    }
    const auto count = std::ranges::count_if(solution->matches, [&limits](const RingMatch & match) {
      return std::abs(match.residual) <= limits.fit_inlier_distance;
    });
    if (count > most) {
      most = count;
      best = std::move(solution);
    }
  }
  // Only the layout with the most cones counts. If it does not pass, the next one is not a
  // substitute: it can pass by chance, some meters from the correct place.
  const auto fit = best ? validate_fit(*best, limits, unique) : std::nullopt;
  if (!fit || kConesPerBlocker * blockers(fit->pose, car, unique, limits) > most) {
    return std::nullopt;
  }
  return fit;
}

std::array<int, 2> color_check(
  const Pose & pose, std::span<const Point> points, std::span<const int> colors,
  double inlier_distance)
{
  if (points.size() != colors.size()) {
    throw std::invalid_argument("Each point must have one color.");
  }
  std::array<int, 2> counts{};
  const Rings rings(pose);
  for (std::size_t i = 0; i < points.size(); ++i) {
    const auto [residual, ring] = rings.nearest(points[i]);
    if (std::abs(residual) <= inlier_distance) {
      const std::size_t count = colors[i] == kRingColors.at(ring) ? 0 : 1;
      ++counts.at(count);
    }
  }
  return counts;
}

}  // namespace lhr_skidpad_planner
