#include "lhr_track_builder/track_builder.hpp"

#include <algorithm>
#include <array>
#include <cfloat>
#include <cmath>
#include <limits>
#include <numbers>
#include <stdexcept>
#include <utility>

#include "assignment.hpp"
#include "delaunay.hpp"

namespace lhr_track_builder
{

// A cone pair as a gate that the path passes through.
struct Gate
{
  Point middle;
  // Unit vector along the pair, to the right of travel.
  Point across;
  double half_width = 0.0;

  // side is -1 for the left cone and 1 for the right cone.
  Point at(double side) const
  {
    return {middle.x + side * half_width * across.x, middle.y + side * half_width * across.y};
  }
};

namespace
{

// The README says how each constant got its value.
// The width filter also accepts consecutive cones on one boundary, which lean further than this.
constexpr double kMaxPairLeanDeg = 30.0;
// A boundary pair beside the current gate runs across it, so it turns further than this.
constexpr double kMaxPairTurnDeg = 50.0;
// A bridge reaches further, so it has a smaller limit.
constexpr double kMaxBridgeTurnDeg = 45.0;
// Limit of a step to the next colored gate when a hairpin leaves no other step.
constexpr double kMaxTightTurnDeg = 60.0;
// Lets the chain bridge sparse or wide sections past the normal step and width limits.
constexpr double kFallbackFactor = 2.0;
// Limit for a pair that shares a cone with the current gate (#669). The pairs between staggered
// cones and in a tight hairpin lean further than kMaxPairLeanDeg.
constexpr double kMaxAdjacentLeanDeg = 50.0;
// The rules let the cones of one boundary stand 5 m apart, and max_step_m is usually 4 m.
constexpr double kConeSpacingFactor = 1.25;
// The pair of a start gate cone and a lane cone can end the path (#669). So the chain tries the
// other steps of a path shorter than kShortPathM, and takes one that adds kMinLongerM.
constexpr double kShortPathM = 15.0;
constexpr double kMinLongerM = 2.0;
// A path that ends without a turn is no dead end, but the end of the mapped lane.
constexpr double kMaxRetryTurnFactor = 2.0;
// Bounds the time of one tick.
constexpr int kMaxRetries = 50;
// Limits of a step past a cone that has no partner (#617).
constexpr double kLoneConeStepFactor = 2.5;
constexpr double kMaxLoneConeTurnDeg = 60.0;
// Limits of a path beside the cones of one side, where the other side has a hole (#681). The turn
// is between two steps along the cones, and also between two steps of the path.
constexpr double kMaxSideTurnDeg = 45.0;
// A line to the lane next to this one turns, and then it turns back.
constexpr double kMaxTurnBackDeg = 20.0;
constexpr std::size_t kMaxSideCones = 8;
// While no gate closes the hole, a cone of the other side must not look like the next cone.
constexpr double kMaxOpenTurnDeg = 30.0;
constexpr double kMaxSpacingRatio = 1.5;
// The positions of a cone and of the end of its pair differ only by rounding.
constexpr double kSamePointM = 1e-6;
// Keeps pure_pursuit's curvature window at the resolution it was tuned for.
constexpr double kMaxPublishedSpacingM = 1.5;
// Ends a whole-lap chain, because pure_pursuit takes an open path.
constexpr double kLoopArcFactor = 4.0;
constexpr double kInfinity = std::numeric_limits<double>::infinity();

double radians(double degrees) { return degrees * (std::numbers::pi / 180.0); }

// CPython's vector_norm for two nonnegative values. Its math.hypot and
// math.dist use it, and std::hypot rounds differently.
double vector_norm(double a, double b)
{
  const bool found_nan = std::isnan(a) || std::isnan(b);
  double max = 0.0;
  for (const double value : {a, b}) {
    if (value > max) {
      max = value;
    }
  }
  if (std::isinf(max)) {
    return max;
  }
  if (found_nan) {
    return std::numeric_limits<double>::quiet_NaN();
  }
  if (max == 0.0) {
    return max;
  }
  int max_exponent = 0;
  std::frexp(max, &max_exponent);
  if (max_exponent < -1023) {
    return DBL_MIN * vector_norm(a / DBL_MIN, b / DBL_MIN);
  }
  const double scale = std::ldexp(1.0, -max_exponent);
  double sum = 1.0;
  double low_products = 0.0;
  double low_sums = 0.0;
  const auto accumulate = [&](double product, double product_low) {
    const double total = sum + product;
    low_sums += (sum - total) + product;
    sum = total;
    low_products += product_low;
  };
  for (double value : {a, b}) {
    value *= scale;
    const double square = value * value;
    accumulate(square, std::fma(value, value, -square));
  }
  double root = std::sqrt(sum - 1.0 + (low_products + low_sums));
  const double square = -root * root;
  accumulate(square, std::fma(-root, root, -square));
  const double residual = sum - 1.0 + (low_products + low_sums);
  root += residual / (2.0 * root);
  return root / scale;
}

// A NaN fails these comparisons, so it is never inside the range.
bool within(double low, double value, double high) { return low <= value && value <= high; }

double norm(double x, double y) { return std::sqrt(x * x + y * y); }

double dot(const Point & a, const Point & b) { return a.x * b.x + a.y * b.y; }

// The end of a Python slice [:stop]: a negative stop counts from the end.
std::size_t python_stop(std::size_t size, std::int64_t stop)
{
  const auto length = static_cast<std::int64_t>(size);
  const std::int64_t end =
    stop < 0 ? std::max<std::int64_t>(length + stop, 0) : std::min(stop, length);
  return static_cast<std::size_t>(end);
}

// The angle from b to a, in (-pi, pi].
double turn_between(double a, double b) { return std::atan2(std::sin(a - b), std::cos(a - b)); }

// Whether a cone pair crosses a path that runs along direction. Colors do not replace this
// test: one wrong color makes a pair of two cones on one boundary look like a gate (#616).
bool pair_faces(const ConePair * pair, double direction, double max_lean_deg = kMaxPairLeanDeg)
{
  if (!pair) {
    return true;
  }
  const double along =
    std::fabs(pair->axis.x * std::cos(direction) + pair->axis.y * std::sin(direction));
  return along <= std::sin(radians(max_lean_deg));
}

// Whether a cone pair turns at most max_turn_deg from the previous one.
bool pair_follows(const ConePair * pair, const ConePair * previous, double max_turn_deg)
{
  if (!pair || !previous) {
    return true;
  }
  return std::fabs(dot(pair->axis, previous->axis)) >= std::cos(radians(max_turn_deg));
}

const ConePair * pair_at(const std::optional<Pairs> & pairs, std::size_t index)
{
  if (!pairs) {
    return nullptr;
  }
  const auto & pair = (*pairs)[index];
  return pair ? &*pair : nullptr;
}

Gate gate_along(const Point & middle, const ConePair & pair, double direction)
{
  const Point right{std::sin(direction), -std::cos(direction)};
  const double sign = dot(pair.axis, right) < 0.0 ? -1.0 : 1.0;
  return {middle, {sign * pair.axis.x, sign * pair.axis.y}, pair.width / 2.0};
}

// The cones of a gate, of which the next gate keeps one and replaces the other with a new cone.
struct SharedCone
{
  Point kept;
  Point replaced;
  Point next;
};

// Empty when the gates share no cone.
std::optional<SharedCone> shared_cone(const Gate & from, const Gate & to, double same_cone_m)
{
  for (const double a : {-1.0, 1.0}) {
    for (const double b : {-1.0, 1.0}) {
      if (python_dist(from.at(a), to.at(b)) < same_cone_m) {
        return SharedCone{from.at(a), from.at(-a), to.at(-b)};
      }
    }
  }
  return std::nullopt;
}

// The width of the lane between the kept cone and the boundary with the two other cones.
double lane_width(const SharedCone & cones)
{
  const Point line{cones.next.x - cones.replaced.x, cones.next.y - cones.replaced.y};
  const Point across{cones.kept.x - cones.replaced.x, cones.kept.y - cones.replaced.y};
  return std::fabs(line.x * across.y - line.y * across.x) / norm(line.x, line.y);
}

// The distance of a point from the line through a and b, positive on the lane's side of a
// boundary. side is -1 for the left boundary and 1 for the right one.
double inside(const Point & a, const Point & b, const Point & point, double side)
{
  const Point line{b.x - a.x, b.y - a.y};
  const Point offset{point.x - a.x, point.y - a.y};
  return side * (offset.y * line.x - offset.x * line.y) / norm(line.x, line.y);
}

bool turns_back(double turn, double next_turn)
{
  return turn * next_turn < 0.0 &&
         std::min(std::fabs(turn), std::fabs(next_turn)) > radians(kMaxTurnBackDeg);
}

double direction_to(const Point & from, const Point & to)
{
  return std::atan2(to.y - from.y, to.x - from.x);
}

// The point at a distance from cone i of a side, square to the line of the cones. The line needs
// one more cone after this one.
Point beside(std::span<const Point> line, std::size_t i, double side, double distance)
{
  double direction = direction_to(line[i], line[i + 1]);
  if (i > 0) {
    direction += turn_between(direction_to(line[i - 1], line[i]), direction) / 2.0;
  }
  return {
    line[i].x - side * distance * std::sin(direction),
    line[i].y + side * distance * std::cos(direction)};
}

double segment_distance(const Point & from, const Point & to, const Point & point)
{
  const Point segment{to.x - from.x, to.y - from.y};
  const Point offset{point.x - from.x, point.y - from.y};
  const double along = std::clamp(dot(offset, segment) / dot(segment, segment), 0.0, 1.0);
  return norm(offset.x - along * segment.x, offset.y - along * segment.y);
}

void check_start(std::span<const Point> points, std::size_t start)
{
  if (start >= points.size()) {
    throw std::out_of_range("The start index is outside the points.");
  }
}

void check_pairs(std::span<const Point> points, const std::optional<Pairs> & pairs)
{
  if (pairs && pairs->size() != points.size()) {
    throw std::invalid_argument("Give one pair, or None, for each point.");
  }
}

}  // namespace

double python_hypot(double x, double y) { return vector_norm(std::fabs(x), std::fabs(y)); }

double python_dist(const Point & a, const Point & b)
{
  return vector_norm(std::fabs(a.x - b.x), std::fabs(a.y - b.y));
}

double python_square(double x)
{
  // GCC folds pow(x, 2.0) into x * x, which differs from the pow() of the C library in the
  // last bit.
  volatile double exponent = 2.0;
  return std::pow(x, exponent);
}

std::vector<Point> split_long_steps(std::span<const Point> points)
{
  std::vector<Point> result;
  if (points.empty()) {
    return result;
  }
  result.push_back(points.front());
  for (std::size_t i = 1; i < points.size(); ++i) {
    const Point & start = points[i - 1];
    const Point & end = points[i];
    const double steps = std::ceil(python_dist(start, end) / kMaxPublishedSpacingM);
    if (!std::isfinite(steps)) {
      throw std::invalid_argument("Cannot split a step of infinite or NaN length.");
    }
    const auto count = static_cast<std::int64_t>(steps);
    for (std::int64_t k = 1; k < count; ++k) {
      const auto fraction = static_cast<double>(k);
      result.push_back(
        {start.x + (end.x - start.x) * fraction / steps,
         start.y + (end.y - start.y) * fraction / steps});
    }
    result.push_back(end);
  }
  return result;
}

std::vector<Point> pair_classified_cones(
  std::span<const Point> left, std::span<const Point> right, double track_width,
  double width_tolerance)
{
  std::vector<Point> midpoints;
  if (left.empty() || right.empty()) {
    return midpoints;
  }
  const std::size_t left_count = left.size();
  const std::size_t right_count = right.size();
  const std::size_t size = left_count + right_count;
  const double minimum_width = track_width - width_tolerance;
  const double maximum_width = track_width + width_tolerance;
  constexpr double kForbiddenCost = 1'000'000.0;

  std::vector<double> costs(size * size, kForbiddenCost);
  std::vector<char> valid(left_count * right_count, 0);
  for (std::size_t i = 0; i < left_count; ++i) {
    for (std::size_t j = 0; j < right_count; ++j) {
      const double distance = norm(left[i].x - right[j].x, left[i].y - right[j].y);
      if (distance >= minimum_width && distance <= maximum_width) {
        valid[i * right_count + j] = 1;
        costs[i * size + j] = distance;
      }
    }
    for (std::size_t j = right_count; j < size; ++j) {
      costs[i * size + j] = maximum_width;
    }
  }
  for (std::size_t i = left_count; i < size; ++i) {
    for (std::size_t j = 0; j < size; ++j) {
      costs[i * size + j] = j < right_count ? maximum_width : 0.0;
    }
  }

  const auto columns = linear_sum_assignment(costs, size);
  for (std::size_t row = 0; row < left_count; ++row) {
    const std::size_t column = columns[row];
    if (column >= right_count || !valid[row * right_count + column]) {
      continue;
    }
    midpoints.push_back(
      {(left[row].x + right[column].x) / 2.0, (left[row].y + right[column].y) / 2.0});
  }
  return midpoints;
}

TrackBuilderCore::TrackBuilderCore(const TrackBuilderConfig & config)
: max_points_(config.max_points),
  track_width_(config.track_width),
  track_width_tolerance_(config.track_width_tolerance),
  boundary_use_color_(config.boundary_use_color),
  min_step_m_(config.min_step_m),
  max_step_m_(config.max_step_m),
  max_turn_rad_(radians(config.max_turn_deg)),
  distance_weight_(config.distance_weight),
  heading_weight_(config.heading_weight),
  beam_width_(config.beam_width),
  beam_depth_(config.beam_depth),
  planning_horizon_m_(config.planning_horizon_m),
  max_path_gap_m_(config.max_path_gap_m),
  min_turn_cos_(std::cos(radians(config.max_path_turn_deg))),
  delaunay_(std::make_unique<Delaunay>())
{
  // A NaN fails every comparison, so without this a bad value would only show
  // as a wrong path (#565).
  const std::array<std::pair<const char *, double>, 11> floats{
    {{"publish_hz", config.publish_hz},
     {"track_width", config.track_width},
     {"track_width_tolerance", config.track_width_tolerance},
     {"planning_horizon_m", config.planning_horizon_m},
     {"max_path_gap_m", config.max_path_gap_m},
     {"max_path_turn_deg", config.max_path_turn_deg},
     {"min_step_m", config.min_step_m},
     {"max_step_m", config.max_step_m},
     {"max_turn_deg", config.max_turn_deg},
     {"distance_weight", config.distance_weight},
     {"heading_weight", config.heading_weight}}};
  for (const auto & [name, value] : floats) {
    if (!std::isfinite(value)) {
      throw std::invalid_argument(std::string("Set ") + name + " to a finite value.");
    }
  }
  const bool steps_ordered = 0.0 <= config.min_step_m && config.min_step_m < config.max_step_m;
  if (!steps_ordered) {
    throw std::invalid_argument("Require 0 <= min_step_m < max_step_m");
  }
  const bool turn_in_range = 0.0 < config.max_turn_deg && config.max_turn_deg <= 180.0;
  if (!turn_in_range) {
    throw std::invalid_argument("Require 0 < max_turn_deg <= 180");
  }
  if (
    config.distance_weight < 0.0 || config.heading_weight < 0.0 ||
    std::max(config.distance_weight, config.heading_weight) == 0.0) {
    throw std::invalid_argument("Chaining weights must be nonnegative with at least one positive");
  }
  if (config.beam_width <= 0) {
    throw std::invalid_argument("beam_width must be a positive integer");
  }
  if (config.beam_depth <= 0) {
    throw std::invalid_argument("beam_depth must be a positive integer");
  }

  const std::string & strategy = config.pairing_strategy;
  if (strategy == "boundary_graph") {
    pairing_ = Pairing::kBoundaryGraph;
  } else if (strategy == "nearest") {
    pairing_ = Pairing::kNearest;
  } else if (strategy == "boundary") {
    pairing_ = Pairing::kBoundary;
  } else if (strategy == "classified") {
    pairing_ = Pairing::kClassified;
  } else {
    throw std::invalid_argument(
      "Unknown pairing_strategy '" + strategy + "'; choose nearest, boundary, classified");
  }

  const std::string & chaining = config.chaining_alg;
  if (chaining == "greedy") {
    chaining_ = Chaining::kGreedy;
  } else if (chaining == "constrained_greedy") {
    chaining_ = Chaining::kConstrainedGreedy;
  } else if (chaining == "fixed_width_beam_search") {
    chaining_ = Chaining::kBeamSearch;
  } else {
    throw std::invalid_argument(
      "Unknown chaining_alg '" + chaining +
      "'; choose greedy, constrained_greedy, fixed_width_beam_search");
  }
}

TrackBuilderCore::~TrackBuilderCore() = default;
TrackBuilderCore::TrackBuilderCore(TrackBuilderCore &&) noexcept = default;
TrackBuilderCore & TrackBuilderCore::operator=(TrackBuilderCore &&) noexcept = default;

void TrackBuilderCore::cones(std::span<const ConeObservation> observations)
{
  for (const auto & observation : observations) {
    if (static_cast<std::size_t>(observation.side) >= sides_.size()) {
      throw std::invalid_argument("A cone side must be left (0), right (1) or unknown (2).");
    }
  }
  cone_points_stale_ = true;
  triangulated_.reset();
  candidates_.reset();
  for (auto & side : sides_) {
    side.clear();
  }
  // Drop a NaN or infinite cone (#555). Qhull refuses a NaN, and an
  // exception from the timer would stop the whole component container.
  dropped_cones_ = 0;
  for (const auto & observation : observations) {
    if (!std::isfinite(observation.x) || !std::isfinite(observation.y)) {
      ++dropped_cones_;
      continue;
    }
    sides_[static_cast<std::size_t>(observation.side)].push_back(
      {observation.id, {observation.x, observation.y}});
  }
  // A repeated ID moves its cone: the first place of the ID, with its last position.
  for (auto & side : sides_) {
    id_order_.clear();
    for (std::size_t i = 0; i < side.size(); ++i) {
      id_order_.emplace_back(side[i].id, i);
    }
    std::sort(id_order_.begin(), id_order_.end());
    const auto repeated = std::adjacent_find(
      id_order_.begin(), id_order_.end(),
      [](const auto & a, const auto & b) { return a.first == b.first; });
    if (repeated == id_order_.end()) {
      continue;
    }
    std::vector<char> keep(side.size(), 1);
    for (std::size_t first = 0; first < id_order_.size();) {
      std::size_t last = first;
      while (last + 1 < id_order_.size() && id_order_[last + 1].first == id_order_[first].first) {
        keep[id_order_[++last].second] = 0;
      }
      side[id_order_[first].second].position = side[id_order_[last].second].position;
      first = last + 1;
    }
    std::size_t kept = 0;
    for (std::size_t i = 0; i < side.size(); ++i) {
      if (keep[i]) {
        side[kept++] = side[i];
      }
    }
    side.resize(kept);
  }
}

void TrackBuilderCore::odom(double x, double y, double yaw)
{
  vehicle_x_ = x;
  vehicle_y_ = y;
  vehicle_yaw_ = yaw;
  have_odom_ = true;
  odom_finite_ = std::isfinite(x) && std::isfinite(y) && std::isfinite(yaw);
}

std::vector<Point> TrackBuilderCore::tick()
{
  if (!odom_finite_) {
    return {};
  }
  switch (pairing_) {
    case Pairing::kNearest:
      return pair_nearest();
    case Pairing::kBoundary:
      return pair_boundary();
    case Pairing::kClassified:
      return pair_classified();
    case Pairing::kBoundaryGraph:
      return pair_boundary_graph();
  }
  return {};
}

const std::vector<Point> & TrackBuilderCore::cone_points()
{
  if (cone_points_stale_) {
    cone_points_.clear();
    for (const auto & side : sides_) {
      for (const auto & cone : side) {
        cone_points_.push_back(cone.position);
      }
    }
    cone_points_stale_ = false;
  }
  return cone_points_;
}

int TrackBuilderCore::cone_color(std::size_t index) const
{
  if (index < sides_[0].size()) {
    return 1;
  }
  return index < sides_[0].size() + sides_[1].size() ? -1 : 0;
}

bool TrackBuilderCore::triangulate()
{
  if (!triangulated_) {
    // cones() dropped every NaN and infinite cone, so Qhull gets finite points.
    triangulated_ = delaunay_->triangulate(cone_points(), triangles_);
  }
  return *triangulated_;
}

const std::vector<TrackBuilderCore::Edge> & TrackBuilderCore::unique_edges()
{
  edges_.clear();
  edges_.reserve(triangles_.size() * 3);
  for (const auto & triangle : triangles_) {
    for (std::size_t i = 0; i < 3; ++i) {
      const auto [first, second] = std::minmax(triangle[i], triangle[(i + 1) % 3]);
      edges_.emplace_back(first, second);
    }
  }
  std::sort(edges_.begin(), edges_.end());
  edges_.erase(std::unique(edges_.begin(), edges_.end()), edges_.end());
  return edges_;
}

std::vector<Point> TrackBuilderCore::pair_classified()
{
  const auto sorted_points = [](std::vector<Cone> cones) {
    std::sort(
      cones.begin(), cones.end(), [](const Cone & a, const Cone & b) { return a.id < b.id; });
    std::vector<Point> points;
    points.reserve(cones.size());
    for (const auto & cone : cones) {
      points.push_back(cone.position);
    }
    return points;
  };
  const auto left = sorted_points(sides_[0]);
  const auto right = sorted_points(sides_[1]);
  return chain_midpoints(
    pair_classified_cones(left, right, track_width_, track_width_tolerance_), std::nullopt);
}

std::vector<Point> TrackBuilderCore::pair_nearest()
{
  const auto & left = sides_[0];
  const auto & right = sides_[1];
  if (left.empty() || right.empty()) {
    return {};
  }
  std::vector<const Cone *> left_by_id;
  left_by_id.reserve(left.size());
  for (const auto & cone : left) {
    left_by_id.push_back(&cone);
  }
  std::sort(left_by_id.begin(), left_by_id.end(), [](const Cone * a, const Cone * b) {
    return a->id < b->id;
  });
  std::vector<char> used(right.size(), 0);
  std::vector<Point> midpoints;
  for (const Cone * cone : left_by_id) {
    const auto [lx, ly] = cone->position;
    double best_distance = kInfinity;
    std::optional<std::size_t> best;
    for (std::size_t j = 0; j < right.size(); ++j) {
      if (used[j]) {
        continue;
      }
      const double distance =
        python_square(lx - right[j].position.x) + python_square(ly - right[j].position.y);
      if (distance < best_distance) {
        best_distance = distance;
        best = j;
      }
    }
    if (best) {
      used[*best] = 1;
      const auto [rx, ry] = right[*best].position;
      midpoints.push_back({(lx + rx) / 2.0, (ly + ry) / 2.0});
    }
  }
  return chain_midpoints(std::move(midpoints), std::nullopt);
}

std::vector<Point> TrackBuilderCore::pair_boundary()
{
  const auto & candidates = boundary_candidates();
  return chain_midpoints(candidates.midpoints, Pairs{candidates.pairs});
}

const BoundaryCandidates & TrackBuilderCore::boundary_candidates()
{
  // Assigned only after a successful compute.
  if (!candidates_) {
    candidates_ = collect_boundary_candidates();
  }
  return *candidates_;
}

BoundaryCandidates TrackBuilderCore::collect_boundary_candidates()
{
  BoundaryCandidates candidates;
  const auto & positions = cone_points();
  if (positions.size() < 3 || !triangulate()) {
    return candidates;
  }
  const double minimum_width = track_width_ - track_width_tolerance_;
  // Wider pairs are only for the chain's fallback.
  const double fallback_width = track_width_ + kFallbackFactor * track_width_tolerance_;
  for (const auto & [first, second] : unique_edges()) {
    const int first_color = cone_color(first);
    const int second_color = cone_color(second);
    // Without the color filter, this is the original geometry-only pairing.
    if (boundary_use_color_ && first_color != 0 && first_color == second_color) {
      continue;
    }
    const Point & a = positions[first];
    const Point & b = positions[second];
    const double distance = python_dist(a, b);
    // Delaunay never joins coincident cones, so every pair has a direction.
    const bool accepted = 0.0 < distance && within(minimum_width, distance, fallback_width);
    if (!accepted) {
      continue;
    }
    const double dx = b.x - a.x;
    const double dy = b.y - a.y;
    const double length = std::hypot(dx, dy);
    const Point axis{dx / length, dy / length};
    candidates.midpoints.push_back({(a.x + b.x) / 2.0, (a.y + b.y) / 2.0});
    ConePair pair{
      .axis = axis,
      .width = length,
      .forward = std::nullopt,
      .colored = boundary_use_color_ && first_color * second_color < 0};
    const int side = boundary_use_color_ ? first_color - second_color : 0;
    if (side != 0) {
      const double sign = side > 0 ? 1.0 : -1.0;
      pair.forward = Point{-sign * axis.y, sign * axis.x};
    }
    candidates.pairs.emplace_back(pair);
  }
  return candidates;
}

// Width alone cannot tell a cross-track pair from an edge along one boundary. So this
// connects midpoints only through shared triangles, then selects a bounded forward corridor.
// A global nearest-neighbour tour can join separate track sections, or run back down a
// boundary as unseen cones enter the map.
std::vector<Point> TrackBuilderCore::pair_boundary_graph()
{
  const auto & pts = cone_points();
  if (pts.size() < 4 || !triangulate()) {
    return {};
  }
  const std::size_t count = pts.size();
  const auto & edges = unique_edges();
  const auto edge_index = [&edges](const Edge & edge) {
    return static_cast<std::size_t>(
      std::lower_bound(edges.begin(), edges.end(), edge) - edges.begin());
  };

  const double lo = track_width_ - track_width_tolerance_;
  const double hi = track_width_ + track_width_tolerance_;
  // Short nearest-neighbour edges estimate each boundary's tangent without colors. Long
  // edges along that tangent are skipped boundary cones, not cross-track pairs.
  std::vector<std::optional<Point>> tangents(count);
  for (std::size_t i = 0; i < count; ++i) {
    double nearest_distance = kInfinity;
    std::size_t nearest = 0;
    for (std::size_t k = 0; k < count; ++k) {
      const double distance = k == i ? kInfinity : norm(pts[k].x - pts[i].x, pts[k].y - pts[i].y);
      if (distance < nearest_distance) {
        nearest_distance = distance;
        nearest = k;
      }
    }
    if (0.5 < nearest_distance && nearest_distance < lo) {
      tangents[i] = Point{
        (pts[nearest].x - pts[i].x) / nearest_distance,
        (pts[nearest].y - pts[i].y) / nearest_distance};
    }
  }

  const std::size_t edge_count = edges.size();
  std::vector<char> is_candidate(edge_count, 0);
  std::vector<Point> midpoints(edge_count);
  std::vector<Point> normals(edge_count);
  std::vector<double> widths(edge_count, 0.0);
  bool any_candidate = false;
  const double diagonal_limit = python_hypot(hi, max_path_gap_m_);
  for (std::size_t e = 0; e < edge_count; ++e) {
    const auto [a, b] = edges[e];
    const Point delta{pts[b].x - pts[a].x, pts[b].y - pts[a].y};
    const double width = norm(delta.x, delta.y);
    if (!within(lo, width, diagonal_limit)) {
      continue;
    }
    const bool along_boundary = std::ranges::any_of(std::array{a, b}, [&](std::size_t i) {
      return tangents[i] && std::fabs(dot(*tangents[i], delta)) / width > 0.85;
    });
    if (along_boundary) {
      continue;
    }
    // A same-boundary edge that skips an observed cone is not a cross-track pair. Diagonals
    // through curved corridors stay: they connect the triangles into a continuous path.
    const double width_squared = width * width;
    bool skips_cone = false;
    for (std::size_t k = 0; k < count && !skips_cone; ++k) {
      const double projection =
        ((pts[k].x - pts[a].x) * delta.x + (pts[k].y - pts[a].y) * delta.y) / width_squared;
      const double closest_x = pts[a].x + projection * delta.x;
      const double closest_y = pts[a].y + projection * delta.y;
      const double clearance = norm(pts[k].x - closest_x, pts[k].y - closest_y);
      skips_cone = projection > 1e-6 && projection < 1.0 - 1e-6 && clearance < 0.25;
    }
    if (skips_cone) {
      continue;
    }
    is_candidate[e] = 1;
    any_candidate = true;
    widths[e] = width;
    midpoints[e] = {(pts[a].x + pts[b].x) / 2.0, (pts[a].y + pts[b].y) / 2.0};
    normals[e] = {-delta.y / width, delta.x / width};
  }
  if (!any_candidate || !have_odom_) {
    return {};
  }

  std::vector<std::vector<std::size_t>> graph(edge_count);
  for (const auto & triangle : triangles_) {
    std::array<std::size_t, 3> valid{};
    std::size_t valid_count = 0;
    for (std::size_t i = 0; i < 3; ++i) {
      const auto [first, second] = std::minmax(triangle[i], triangle[(i + 1) % 3]);
      const std::size_t e = edge_index({first, second});
      if (is_candidate[e]) {
        valid[valid_count++] = e;
      }
    }
    for (std::size_t i = 0; i < valid_count; ++i) {
      for (std::size_t j = 0; j < valid_count; ++j) {
        if (valid[i] != valid[j]) {
          graph[valid[i]].push_back(valid[j]);
        }
      }
    }
  }
  for (auto & neighbours : graph) {
    std::sort(neighbours.begin(), neighbours.end());
    neighbours.erase(std::unique(neighbours.begin(), neighbours.end()), neighbours.end());
  }

  const Point vehicle{vehicle_x_, vehicle_y_};
  const Point heading{std::cos(vehicle_yaw_), std::sin(vehicle_yaw_)};
  // The nearest candidate may be the end of a partially observed corridor, so a seed needs
  // a link forward.
  const auto has_forward_link = [&](std::size_t edge) {
    for (const std::size_t other : graph[edge]) {
      const Point delta{
        midpoints[other].x - midpoints[edge].x, midpoints[other].y - midpoints[edge].y};
      const double gap = norm(delta.x, delta.y);
      if (gap > 1e-6 && gap <= max_path_gap_m_) {
        const Point direction{delta.x / gap, delta.y / gap};
        if (
          dot(direction, heading) >= min_turn_cos_ &&
          std::fabs(dot(normals[other], direction)) >= min_turn_cos_) {
          return true;
        }
      }
    }
    return false;
  };

  struct Route
  {
    double score;
    std::vector<Point> points;
  };
  std::optional<Route> best;
  std::vector<char> visited(edge_count, 0);
  for (std::size_t start = 0; start < edge_count; ++start) {
    const bool seed = is_candidate[start] &&
                      norm(midpoints[start].x - vehicle.x, midpoints[start].y - vehicle.y) <=
                        max_path_gap_m_ * 2.5 &&
                      std::fabs(dot(normals[start], heading)) >= min_turn_cos_;
    if (!seed || !has_forward_link(start)) {
      continue;
    }
    std::size_t current = start;
    std::vector<Point> ordered{midpoints[current]};
    std::fill(visited.begin(), visited.end(), 0);
    visited[current] = 1;
    Point direction_now = heading;
    double length = 0.0;
    double turn_cost = 0.0;
    while (static_cast<std::int64_t>(ordered.size()) < max_points_) {
      struct Choice
      {
        double cost;
        double gap;
        std::size_t edge;
        Point direction;
      };
      std::optional<Choice> choice;
      for (const std::size_t edge : graph[current]) {
        if (visited[edge]) {
          continue;
        }
        const Point delta{
          midpoints[edge].x - midpoints[current].x, midpoints[edge].y - midpoints[current].y};
        const double gap = norm(delta.x, delta.y);
        if (gap < 1e-6 || gap > max_path_gap_m_) {
          continue;
        }
        const Point direction{delta.x / gap, delta.y / gap};
        const double forward = dot(direction, direction_now);
        const double alignment = std::fabs(dot(normals[edge], direction));
        const double cross_width = widths[edge] * alignment;
        if (forward < min_turn_cos_ || alignment < min_turn_cos_ || !within(lo, cross_width, hi)) {
          continue;
        }
        const double cost =
          2.0 - forward - alignment + std::fabs(cross_width - track_width_) / track_width_;
        // Ascending edges, so with a strict comparison the lowest (cost, gap, edge) wins.
        if (!choice || cost < choice->cost || (cost == choice->cost && gap < choice->gap)) {
          choice = Choice{cost, gap, edge, direction};
        }
      }
      if (!choice) {
        break;
      }
      if (length + choice->gap > planning_horizon_m_) {
        break;
      }
      ordered.push_back(midpoints[choice->edge]);
      visited[choice->edge] = 1;
      current = choice->edge;
      direction_now = choice->direction;
      length += choice->gap;
      turn_cost += choice->cost;
    }
    if (ordered.size() < 2) {
      continue;
    }
    // Do not select a nearby dead end when a continuous corridor exists: require some of
    // the route ahead of the car.
    double ahead = -kInfinity;
    for (const auto & point : ordered) {
      ahead = std::max(ahead, dot({point.x - vehicle.x, point.y - vehicle.y}, heading));
    }
    if (ahead <= 0.1) {
      continue;
    }
    const double score = norm(midpoints[start].x - vehicle.x, midpoints[start].y - vehicle.y) +
                         track_width_ * (1.0 - std::fabs(dot(normals[start], heading))) +
                         0.4 * turn_cost - 0.4 * length;
    // Ascending starts, so with a strict comparison the lowest (score, start) wins.
    if (!best || score < best->score) {
      best = Route{score, std::move(ordered)};
    }
  }
  return best ? std::move(best->points) : std::vector<Point>{};
}

std::vector<Point> TrackBuilderCore::chain_midpoints(
  std::vector<Point> midpoints, std::optional<Pairs> pairs)
{
  check_pairs(midpoints, pairs);
  if (midpoints.size() > 2 || (!midpoints.empty() && sectored(chaining_))) {
    midpoints = have_odom_ ? chain_path_from_vehicle(midpoints, pairs)
                           : chain_path_without_vehicle(midpoints, pairs);
    if (pairs && sectored(chaining_)) {
      midpoints = split_long_steps(std::span<const Point>(midpoints).first(loop_cut(midpoints)));
    }
  }
  midpoints.resize(python_stop(midpoints.size(), max_points_));
  return midpoints;
}

bool TrackBuilderCore::sectored(Chaining chaining)
{
  return chaining == Chaining::kConstrainedGreedy || chaining == Chaining::kBeamSearch;
}

std::vector<Point> TrackBuilderCore::run_chaining(
  Chaining chaining, std::span<const Point> points, std::size_t start, std::optional<Pairs> pairs,
  std::optional<double> heading)
{
  switch (chaining) {
    case Chaining::kGreedy:
      return greedy_chain_path(points, start);
    case Chaining::kConstrainedGreedy:
      return constrained_greedy(points, start, pairs, heading);
    case Chaining::kBeamSearch:
      return fixed_width_beam_search(points, start, pairs, heading);
  }
  return {};
}

std::vector<Point> TrackBuilderCore::chain_path_from_vehicle(
  std::span<const Point> points, std::optional<Pairs> pairs)
{
  check_pairs(points, pairs);
  if (points.empty()) {
    return {};
  }
  const Point vehicle{vehicle_x_, vehicle_y_};
  // The car is between the boundaries, so it faces its first pair. A pair beyond one bridged
  // step is another part of the course, and its colors would let it pass from anywhere.
  const auto faces_car = [&](std::size_t i) {
    return python_dist(points[i], vehicle) <= kFallbackFactor * max_step_m_ &&
           pair_faces(pair_at(pairs, i), vehicle_yaw_);
  };
  // The first nearest of the candidates of one kind.
  struct Nearest
  {
    std::size_t index = 0;
    double distance = kInfinity;
    bool found = false;

    void offer(std::size_t i, double candidate)
    {
      if (!found || candidate < distance) {
        index = i;
        distance = candidate;
        found = true;
      }
    }
  };
  Nearest nearest;
  Nearest nearest_facing;
  Nearest last_passed;
  // Whether a gate within one step holds the car between its cones.
  bool at_gate = false;
  const Point forward{std::cos(vehicle_yaw_), std::sin(vehicle_yaw_)};
  for (std::size_t i = 0; i < points.size(); ++i) {
    const double distance =
      python_square(points[i].x - vehicle.x) + python_square(points[i].y - vehicle.y);
    nearest.offer(i, distance);
    if (pairs && faces_car(i)) {
      nearest_facing.offer(i, distance);
      const ConePair & pair = *pair_at(pairs, i);
      const double beside = dot(pair.axis, {vehicle.x - points[i].x, vehicle.y - points[i].y});
      at_gate =
        at_gate || (distance <= max_step_m_ * max_step_m_ && std::fabs(beside) <= pair.width / 2.0);
      const Point offset{points[i].x - vehicle.x, points[i].y - vehicle.y};
      if (dot(offset, forward) <= 0.0 && distance <= max_step_m_ * max_step_m_) {
        last_passed.offer(i, distance);
      }
    }
  }
  const std::size_t start = nearest_facing.found ? nearest_facing.index : nearest.index;

  // The sector algorithms choose the direction before they extend the path.
  if (sectored(chaining_)) {
    if (pairs && !at_gate) {
      if (auto path = path_beside_a_side(points, pairs); !path.empty()) {
        return path;
      }
    }
    // The controller estimates the curvature from the path on both sides of the car. A path that
    // starts ahead of the car hides the bend that the car is in, so it starts at the last gate.
    if (last_passed.found && last_passed.index != start) {
      const Point & last = points[last_passed.index];
      const double heading = std::atan2(points[start].y - last.y, points[start].x - last.x);
      if (
        python_dist(last, points[start]) >= min_step_m_ &&
        std::fabs(turn_between(heading, vehicle_yaw_)) <= radians(kMaxPairLeanDeg)) {
        auto ordered = run_chaining(chaining_, points, start, pairs, heading);
        ordered.insert(ordered.begin(), last);
        return ordered;
      }
    }
    return run_chaining(chaining_, points, start, pairs);
  }
  auto ordered = run_chaining(chaining_, points, start, pairs);
  if (ordered.size() >= 2) {
    const double path_angle = std::atan2(ordered[1].y - ordered[0].y, ordered[1].x - ordered[0].x);
    const double angle_diff =
      std::atan2(std::sin(path_angle - vehicle_yaw_), std::cos(path_angle - vehicle_yaw_));
    if (std::fabs(angle_diff) > std::numbers::pi / 2) {
      std::reverse(ordered.begin(), ordered.end());
    }
  }
  return ordered;
}

std::vector<Point> TrackBuilderCore::chain_path_without_vehicle(
  std::span<const Point> points, std::optional<Pairs> pairs)
{
  check_pairs(points, pairs);
  if (points.empty()) {
    return {};
  }
  return run_chaining(chaining_, points, 0, pairs);
}

std::vector<Point> TrackBuilderCore::greedy_chain_path(
  std::span<const Point> points, std::size_t start)
{
  check_start(points, start);
  std::vector<Point> ordered{points[start]};
  std::vector<char> remaining(points.size(), 1);
  remaining[start] = 0;
  for (std::size_t left = points.size() - 1; left > 0; --left) {
    const Point last = ordered.back();
    std::size_t best = 0;
    double best_distance = kInfinity;
    bool found = false;
    for (std::size_t j = 0; j < points.size(); ++j) {
      if (!remaining[j]) {
        continue;
      }
      const double distance =
        python_square(points[j].x - last.x) + python_square(points[j].y - last.y);
      if (!found || distance < best_distance) {
        best = j;
        best_distance = distance;
        found = true;
      }
    }
    ordered.push_back(points[best]);
    remaining[best] = 0;
  }
  return ordered;
}

std::optional<double> TrackBuilderCore::initial_heading(
  std::span<const Point> points, std::size_t start) const
{
  if (have_odom_) {
    return vehicle_yaw_;
  }
  std::optional<std::size_t> nearest;
  double nearest_distance = kInfinity;
  for (std::size_t j = 0; j < points.size(); ++j) {
    const double distance = python_dist(points[start], points[j]);
    const bool separated = distance > 0.0 && distance >= min_step_m_;
    if (j == start || !separated) {
      continue;
    }
    if (!nearest || distance < nearest_distance) {
      nearest = j;
      nearest_distance = distance;
    }
  }
  if (!nearest) {
    return std::nullopt;
  }
  return std::atan2(points[*nearest].y - points[start].y, points[*nearest].x - points[start].x);
}

void TrackBuilderCore::sector_steps(
  std::span<const Point> points, std::optional<Pairs> pairs, std::span<const char> remaining,
  std::size_t current, double heading)
{
  steps_.clear();
  fallbacks_.clear();
  redundant_.clear();
  const auto [x, y] = points[current];
  const ConePair * previous = pair_at(pairs, current);
  for (std::size_t j = 0; j < points.size(); ++j) {
    if (!remaining[j]) {
      continue;
    }
    const double dx = points[j].x - x;
    const double dy = points[j].y - y;
    const double distance = python_hypot(dx, dy);
    if (distance == 0.0 || distance < min_step_m_) {
      redundant_.push_back(j);
      continue;
    }
    const ConePair * pair = pair_at(pairs, j);
    if (distance > max_step_m_ || (pair && pair->width > track_width_ + track_width_tolerance_)) {
      if (pair) {
        if (
          const auto step =
            bridge(points[current], previous, heading, points[j], *pair, kMaxBridgeTurnDeg)) {
          fallbacks_.push_back({step->score, j, step->heading, {}});
        }
      }
      continue;
    }
    const double candidate_heading = std::atan2(dy, dx);
    const double heading_error = turn_between(candidate_heading, heading);
    if (std::fabs(heading_error) > max_turn_rad_) {
      continue;
    }
    const bool faces =
      (pair_faces(pair, candidate_heading) && pair_follows(pair, previous, kMaxPairTurnDeg)) ||
      pair_faces(pair, heading + heading_error / 2.0);
    if (faces) {
      steps_.push_back({step_score(distance, heading_error), j, candidate_heading, {}});
    }
  }
}

double TrackBuilderCore::step_score(double distance, double heading_error) const
{
  return distance_weight_ * distance / max_step_m_ +
         heading_weight_ * python_square(heading_error / max_turn_rad_);
}

std::optional<TrackBuilderCore::Bridge> TrackBuilderCore::bridge(
  const Point & from, const ConePair * previous, double heading, const Point & to,
  const ConePair & pair, double max_turn_deg) const
{
  const double dx = to.x - from.x;
  const double dy = to.y - from.y;
  const double distance = python_hypot(dx, dy);
  const double direction = std::atan2(dy, dx);
  const double heading_error = turn_between(direction, heading);
  if (
    distance < min_step_m_ || distance > kFallbackFactor * max_step_m_ ||
    std::fabs(heading_error) > max_turn_rad_ || !pair_faces(&pair, direction) ||
    !pair_follows(&pair, previous, max_turn_deg) ||
    (pair.forward && pair.forward->x * dx + pair.forward->y * dy <= 0.0)) {
    return std::nullopt;
  }
  return Bridge{step_score(distance, heading_error), direction};
}

bool TrackBuilderCore::lane_is_open(const Point & from, const Point & to)
{
  const double clearance = (track_width_ - track_width_tolerance_) / 2.0;
  return std::ranges::none_of(cone_points(), [&](const Point & cone) {
    return segment_distance(from, to, cone) < clearance;
  });
}

void TrackBuilderCore::tight_turn_steps(
  std::span<const Point> points, std::optional<Pairs> pairs, std::span<const char> remaining,
  std::size_t current, double heading)
{
  const ConePair * previous = pair_at(pairs, current);
  if (!previous) {
    return;
  }
  const Gate from = gate_along(points[current], *previous, heading);
  for (std::size_t j = 0; j < points.size(); ++j) {
    const ConePair * pair = pair_at(pairs, j);
    if (
      !remaining[j] || !pair || !pair->colored ||
      pair->width > track_width_ + track_width_tolerance_ ||
      python_dist(points[current], points[j]) > kConeSpacingFactor * max_step_m_) {
      continue;
    }
    const auto step =
      bridge(points[current], previous, heading, points[j], *pair, kMaxTightTurnDeg);
    if (!step) {
      continue;
    }
    // One wrong color makes a pair from a cone of the current gate and the next cone on the
    // same boundary. The next gate of a hairpin has two other cones.
    const Gate to = gate_along(points[j], *pair, step->heading);
    const bool other_cones = std::ranges::all_of(std::array{-1.0, 1.0}, [&](double side) {
      return python_dist(from.at(side), to.at(side)) > min_step_m_;
    });
    if (other_cones && lane_is_open(points[current], points[j])) {
      fallbacks_.push_back({step->score, j, step->heading, {}});
    }
  }
}

std::optional<TrackBuilderCore::Step> TrackBuilderCore::lone_cone_step(
  const Point & start, const ConePair & previous, double heading, const Point & end,
  const ConePair & pair)
{
  const Gate from = gate_along(start, previous, heading);
  const Gate to = gate_along(end, pair, std::atan2(end.y - start.y, end.x - start.x));
  if (dot(from.across, to.across) <= 0.0) {
    return std::nullopt;
  }
  const Point sum{from.across.x + to.across.x, from.across.y + to.across.y};
  const double sum_length = norm(sum.x, sum.y);
  const Point across{sum.x / sum_length, sum.y / sum_length};
  const double half_width = (from.half_width + to.half_width) / 2.0;
  const ConePair beside{
    .axis = across, .width = 2.0 * half_width, .forward = std::nullopt, .colored = false};

  std::optional<Step> best;
  for (const Point & cone : cone_points()) {
    for (const double side : {-1.0, 1.0}) {
      // The line from the cone of one gate to the cone of the other gate on this side. When
      // the gates share this cone, the values below are NaN and no cone passes a test.
      const Point first = from.at(side);
      const Point last = to.at(side);
      const Point line{last.x - first.x, last.y - first.y};
      const double length = norm(line.x, line.y);
      const Point offset{cone.x - first.x, cone.y - first.y};
      const double along = dot(offset, line) / length;
      const double inward = side * (offset.y * line.x - offset.x * line.y) / length;
      const bool between = min_step_m_ < along && along < length - min_step_m_;
      // Straight ahead of each gate, the cone must also be on this side of the middle.
      const auto on_side = [&](const Gate & gate) {
        return side * dot({cone.x - gate.middle.x, cone.y - gate.middle.y}, gate.across) > 0.0;
      };
      if (
        !between || !within(-half_width, inward, track_width_tolerance_) || !on_side(from) ||
        !on_side(to)) {
        continue;
      }
      const Point via{cone.x - side * half_width * across.x, cone.y - side * half_width * across.y};
      const auto in = bridge(start, &previous, heading, via, beside, kMaxBridgeTurnDeg);
      if (!in) {
        continue;
      }
      const auto out = bridge(via, &beside, in->heading, end, pair, kMaxBridgeTurnDeg);
      if (!out || (best && best->score <= in->score + out->score)) {
        continue;
      }
      if (lane_is_open(start, via) && lane_is_open(via, end)) {
        best = Step{in->score + out->score, 0, out->heading, {via}};
      }
    }
  }
  return best;
}

void TrackBuilderCore::lone_cone_steps(
  std::span<const Point> points, std::optional<Pairs> pairs, std::span<const char> remaining,
  std::size_t current, double heading)
{
  const ConePair * previous = pair_at(pairs, current);
  if (!previous) {
    return;
  }
  for (std::size_t j = 0; j < points.size(); ++j) {
    const ConePair * pair = pair_at(pairs, j);
    if (
      !remaining[j] || !pair || !pair_follows(pair, previous, kMaxLoneConeTurnDeg) ||
      python_dist(points[current], points[j]) > kLoneConeStepFactor * max_step_m_) {
      continue;
    }
    if (auto step = lone_cone_step(points[current], *previous, heading, points[j], *pair)) {
      step->index = j;
      fallbacks_.push_back(*step);
    }
  }
}

void TrackBuilderCore::adjacent_steps(
  std::span<const Point> points, std::optional<Pairs> pairs, std::span<const char> remaining,
  std::size_t current, double heading)
{
  adjacent_.clear();
  const ConePair * previous = pair_at(pairs, current);
  if (!previous) {
    return;
  }
  const Gate from = gate_along(points[current], *previous, heading);
  for (std::size_t j = 0; j < points.size(); ++j) {
    const ConePair * pair = pair_at(pairs, j);
    if (!remaining[j] || !pair) {
      continue;
    }
    const double dx = points[j].x - points[current].x;
    const double dy = points[j].y - points[current].y;
    const double distance = python_hypot(dx, dy);
    const double direction = std::atan2(dy, dx);
    const double heading_error = turn_between(direction, heading);
    if (
      distance < min_step_m_ || distance > max_step_m_ ||
      std::fabs(heading_error) > max_turn_rad_ ||
      !pair_faces(pair, heading + heading_error / 2.0, kMaxAdjacentLeanDeg) ||
      (pair->forward && pair->forward->x * dx + pair->forward->y * dy <= 0.0)) {
      continue;
    }
    // Three cones of one boundary give a narrow lane. Colors do not replace this test, because one
    // color can be wrong (#616).
    const auto cones = shared_cone(from, gate_along(points[j], *pair, direction), min_step_m_);
    if (cones && lane_width(*cones) >= track_width_ - track_width_tolerance_ / 2.0) {
      adjacent_.push_back({step_score(distance, heading_error), j, direction, {}});
    }
  }
}

std::optional<std::size_t> TrackBuilderCore::cone_at(const Point & point)
{
  const auto & cones = cone_points();
  const auto cone = std::ranges::find_if(
    cones, [&](const Point & other) { return python_dist(other, point) < kSamePointM; });
  if (cone == cones.end()) {
    return std::nullopt;
  }
  return static_cast<std::size_t>(cone - cones.begin());
}

std::optional<double> TrackBuilderCore::side_width(
  const Point & a, const Point & b, const Point & partner, double side) const
{
  const double width = inside(a, b, partner, side);
  if (!within(
        track_width_ - track_width_tolerance_, width, track_width_ + track_width_tolerance_)) {
    return std::nullopt;
  }
  return width;
}

std::optional<std::size_t> TrackBuilderCore::next_on_side(
  std::size_t cone, double heading, const Side & side, double reach, double max_turn_deg)
{
  const auto & cones = cone_points();
  std::optional<std::size_t> best;
  double best_score = kInfinity;
  for (std::size_t i = 0; i < cones.size(); ++i) {
    // Blue is 1 and on the left, which is -1.
    const bool other_color =
      boundary_use_color_ && cone_color(i) * side.of_heading * side.travel > 0.0;
    const double distance = python_dist(cones[cone], cones[i]);
    if (i == cone || other_color || distance < min_step_m_ || distance > reach) {
      continue;
    }
    const double turn = turn_between(direction_to(cones[cone], cones[i]), heading);
    const double score = step_score(distance, turn);
    if (std::fabs(turn) <= radians(max_turn_deg) && score < best_score) {
      best_score = score;
      best = i;
    }
  }
  return best;
}

bool TrackBuilderCore::follow(
  Line & line, const Side & side, const Gate * from, double reach, double max_turn_deg)
{
  const auto & cones = cone_points();
  const auto next = next_on_side(line.cone, line.heading, side, reach, max_turn_deg);
  if (!next) {
    return false;
  }
  const double direction = direction_to(cones[line.cone], cones[*next]);
  const double turn = turn_between(direction, line.heading);
  if (turns_back(line.turn, turn)) {
    return false;
  }
  if (from && line.cones.size() == 1 && (!boundary_use_color_ || cone_color(*next) == 0)) {
    // With no color, a cone that is nearer to the other cone of the gate and straighter ahead of
    // it is a cone of the other side.
    const Point other = from->at(-side.of_heading);
    const double other_turn = turn_between(direction_to(other, cones[*next]), line.heading);
    if (
      python_dist(other, cones[*next]) < python_dist(line.cones.back(), cones[*next]) &&
      std::fabs(other_turn) < std::fabs(turn)) {
      return false;
    }
  }
  line.cone = *next;
  line.cones.push_back(cones[*next]);
  line.heading = direction;
  line.turn = turn;
  return true;
}

bool TrackBuilderCore::borders_other_lane(
  std::span<const Point> points, std::optional<Pairs> pairs, const Line & line, double side) const
{
  for (std::size_t j = 0; j < points.size(); ++j) {
    const ConePair * pair = pair_at(pairs, j);
    if (
      pair && pair->width <= track_width_ + track_width_tolerance_ &&
      pair_faces(pair, line.heading) &&
      python_dist(gate_along(points[j], *pair, line.heading).at(-side), line.cones.back()) <
        kSamePointM) {
      return true;
    }
  }
  return false;
}

bool TrackBuilderCore::add_point(Way & way, const Point & point)
{
  if (way.path.empty()) {
    way.path.push_back(point);
    return true;
  }
  const Point last = way.path.back();
  const double distance = python_dist(last, point);
  if (distance < min_step_m_) {
    return true;
  }
  const double direction = direction_to(last, point);
  const double turn = turn_between(direction, way.heading);
  if (std::fabs(turn) > radians(kMaxSideTurnDeg) || !lane_is_open(last, point)) {
    return false;
  }
  way.path.push_back(point);
  way.heading = direction;
  way.length += distance;
  way.score += step_score(distance, turn);
  return true;
}

std::optional<TrackBuilderCore::Step> TrackBuilderCore::side_step(
  const Line & side_line, const Side & side, const Gate * from, double heading, const Point & end,
  const ConePair & pair)
{
  const std::span<const Point> line = side_line.cones;
  const std::size_t last = line.size() - 1;
  const Gate to = gate_along(end, pair, side_line.heading);
  auto width = side_width(line[last - 1], line[last], to.at(-side.of_heading), side.of_heading);
  const double normal = std::atan2(to.across.x, -to.across.y);
  const Point travel{
    side.travel * std::cos(side_line.heading), side.travel * std::sin(side_line.heading)};
  if (
    !width || !pair_faces(&pair, side_line.heading) ||
    turns_back(side_line.turn, turn_between(normal, side_line.heading)) ||
    (pair.forward && dot(*pair.forward, travel) <= 0.0)) {
    return std::nullopt;
  }
  Way way{{}, heading};
  if (from) {
    way.path.push_back(from->middle);
    const auto first = side_width(line[0], line[1], from->at(-side.of_heading), side.of_heading);
    width = first ? (*first + *width) / 2.0 : *width;
  }
  for (std::size_t i = 0; i < last; ++i) {
    const bool added = add_point(way, beside(line, i, side.of_heading, *width / 2.0));
    // The path is already in the middle of the gate, which can lean, so its cone can be ahead.
    if (!added && (!from || i > 0)) {
      return std::nullopt;
    }
  }
  if (!add_point(way, end)) {
    return std::nullopt;
  }
  // The step goes through the points between the two gates.
  const auto first = way.path.begin() + (from ? 1 : 0);
  const auto stop = way.path.back() == end ? way.path.end() - 1 : way.path.end();
  return Step{way.score, 0, way.heading, {first, stop}};
}

std::optional<TrackBuilderCore::Step> TrackBuilderCore::follow_side(
  std::span<const Point> points, std::optional<Pairs> pairs, std::span<const char> remaining,
  std::size_t cone, const Side & side, const Gate * from, double heading)
{
  const auto & cones = cone_points();
  Line line{{cones[cone]}, cone, heading};
  while (line.cones.size() <= kMaxSideCones) {
    if (!follow(line, side, from, kFallbackFactor * max_step_m_, kMaxSideTurnDeg)) {
      return std::nullopt;
    }
    // The functions above pass a hole of one cone, inside their own limits.
    if (from && line.cones.size() < 4) {
      continue;
    }
    std::optional<Step> best;
    double best_score = kInfinity;
    for (std::size_t j = 0; j < points.size(); ++j) {
      const ConePair * pair = pair_at(pairs, j);
      if (!pair || (!remaining.empty() && !remaining[j])) {
        continue;
      }
      const Point end = gate_along(points[j], *pair, line.heading).at(side.of_heading);
      if (python_dist(end, cones[line.cone]) > kSamePointM) {
        continue;
      }
      auto step = side_step(line, side, from, heading, points[j], *pair);
      if (step && step->score < best_score) {
        best_score = step->score;
        step->index = j;
        best = std::move(step);
      }
    }
    if (best) {
      return best;
    }
  }
  return std::nullopt;
}

void TrackBuilderCore::side_steps(
  std::span<const Point> points, std::optional<Pairs> pairs, std::span<const char> remaining,
  std::size_t current, double heading)
{
  const ConePair * previous = pair_at(pairs, current);
  if (!previous) {
    return;
  }
  const Gate from = gate_along(points[current], *previous, heading);
  for (const double side : {-1.0, 1.0}) {
    if (const auto cone = cone_at(from.at(side))) {
      if (auto step = follow_side(points, pairs, remaining, *cone, {side, 1.0}, &from, heading)) {
        fallbacks_.push_back(std::move(*step));
      }
    }
  }
}

std::vector<Point> TrackBuilderCore::open_side(
  std::span<const Point> points, std::optional<Pairs> pairs, std::size_t cone, double side,
  const Gate * from, double heading, double length)
{
  const Side behind{-side, -1.0};
  const double back = heading + std::numbers::pi;
  const double reach = kFallbackFactor * max_step_m_;
  const auto gate = follow_side(points, pairs, {}, cone, behind, nullptr, back);
  const auto previous = next_on_side(cone, back, behind, reach, kMaxSideTurnDeg);
  if (!gate || !previous) {
    return {};
  }
  const auto & cones = cone_points();
  const double max_spacing =
    std::min(kMaxSpacingRatio * python_dist(cones[*previous], cones[cone]), reach);
  Line side_line{{cones[cone]}, cone, direction_to(cones[*previous], cones[cone])};
  while (side_line.cones.size() <= kMaxSideCones &&
         follow(side_line, {side, 1.0}, from, max_spacing, kMaxOpenTurnDeg)) {
    if (borders_other_lane(points, pairs, side_line, side)) {
      side_line.cones.pop_back();
      break;
    }
  }
  const std::span<const Point> line = side_line.cones;
  double distance = python_dist(gate->via.front(), line[0]);
  Way way{{}, heading, length};
  if (from && line.size() > 1) {
    way.path.push_back(from->middle);
    if (const auto width = side_width(line[0], line[1], from->at(-side), side)) {
      distance = *width / 2.0;
    }
  }
  const std::size_t first = way.path.size();
  // The lane can end at the last cone, so the path ends at the cone before it.
  for (std::size_t i = first; i + 1 < line.size() && way.length < kShortPathM; ++i) {
    if (!add_point(way, beside(line, i, side, distance))) {
      break;
    }
  }
  return {way.path.begin() + static_cast<std::ptrdiff_t>(first), way.path.end()};
}

void TrackBuilderCore::extend_beside_a_side(
  std::span<const Point> points, std::optional<Pairs> pairs, Chain & chain)
{
  const ConePair * pair = pair_at(pairs, chain.current);
  if (!pair) {
    return;
  }
  const Gate from = gate_along(points[chain.current], *pair, chain.heading);
  std::vector<Point> longest;
  for (const double side : {-1.0, 1.0}) {
    if (const auto cone = cone_at(from.at(side))) {
      auto open = open_side(points, pairs, *cone, side, &from, chain.heading, chain.length);
      if (open.size() > longest.size()) {
        longest = std::move(open);
      }
    }
  }
  chain.path.insert(chain.path.end(), longest.begin(), longest.end());
}

std::vector<Point> TrackBuilderCore::path_beside_a_side(
  std::span<const Point> points, std::optional<Pairs> pairs)
{
  const auto & cones = cone_points();
  const Point car{vehicle_x_, vehicle_y_};
  const double reach = kFallbackFactor * max_step_m_;
  struct Start
  {
    // The nearest cone behind the car wins, and without one the nearest cone ahead.
    std::pair<bool, double> order;
    std::vector<Point> path;
    std::optional<Step> gate;
  };
  std::optional<Start> best;
  for (const double side : {-1.0, 1.0}) {
    for (std::size_t i = 0; i < cones.size(); ++i) {
      if (
        python_dist(cones[i], car) > reach || (boundary_use_color_ && cone_color(i) * side > 0.0)) {
        continue;
      }
      const auto next = next_on_side(i, vehicle_yaw_, {side, 1.0}, reach, kMaxPairLeanDeg);
      if (!next) {
        continue;
      }
      const Point line{cones[*next].x - cones[i].x, cones[*next].y - cones[i].y};
      const double length = norm(line.x, line.y);
      const double along = dot(line, {car.x - cones[i].x, car.y - cones[i].y}) / length;
      const std::pair order{along < 0.0, std::fabs(along)};
      if (
        along > length || !within(0.0, inside(cones[i], cones[*next], car, side), track_width_) ||
        (best && best->order <= order)) {
        continue;
      }
      const double heading = std::atan2(line.y, line.x);
      if (auto step = follow_side(points, pairs, {}, i, {side, 1.0}, nullptr, heading)) {
        best = Start{order, std::move(step->via), step};
      } else if (auto open = open_side(points, pairs, i, side, nullptr, heading, 0.0);
                 !open.empty()) {
        best = Start{order, std::move(open), std::nullopt};
      }
    }
  }
  if (!best) {
    return {};
  }
  if (best->gate) {
    const auto rest =
      run_chaining(chaining_, points, best->gate->index, pairs, best->gate->heading);
    best->path.insert(best->path.end(), rest.begin(), rest.end());
  }
  return best->path;
}

const std::vector<TrackBuilderCore::Step> & TrackBuilderCore::next_steps(
  std::span<const Point> points, std::optional<Pairs> pairs, Chain & chain, double max_bridge_m)
{
  sector_steps(points, pairs, chain.remaining, chain.current, chain.heading);
  // Suppress close duplicates so they cannot rejoin later.
  for (const std::size_t j : redundant_) {
    chain.remaining[j] = 0;
  }
  std::erase_if(fallbacks_, [&](const Step & step) {
    return python_dist(points[chain.current], points[step.index]) > max_bridge_m;
  });
  adjacent_steps(points, pairs, chain.remaining, chain.current, chain.heading);
  if (!steps_.empty()) {
    return steps_;
  }
  if (fallbacks_.empty()) {
    tight_turn_steps(points, pairs, chain.remaining, chain.current, chain.heading);
  }
  if (!fallbacks_.empty()) {
    return fallbacks_;
  }
  lone_cone_steps(points, pairs, chain.remaining, chain.current, chain.heading);
  if (fallbacks_.empty() && !adjacent_.empty()) {
    return adjacent_;
  }
  if (fallbacks_.empty()) {
    side_steps(points, pairs, chain.remaining, chain.current, chain.heading);
  }
  return fallbacks_;
}

bool TrackBuilderCore::step_before(const Step & a, const Step & b)
{
  // Exact score ties use the input index.
  return a.score < b.score || (a.score == b.score && a.index < b.index);
}

void TrackBuilderCore::take(std::span<const Point> points, Chain & chain, const Step & step)
{
  chain.length += python_dist(points[chain.current], points[step.index]);
  chain.sharpest_turn =
    std::max(chain.sharpest_turn, std::fabs(turn_between(step.heading, chain.heading)));
  chain.path.insert(chain.path.end(), step.via.begin(), step.via.end());
  chain.path.push_back(points[step.index]);
  chain.remaining[step.index] = 0;
  chain.current = step.index;
  chain.heading = step.heading;
}

void TrackBuilderCore::keep_others(
  std::span<const Point> points, const Chain & chain, std::size_t taken,
  std::vector<Option> & others)
{
  const auto first = static_cast<std::ptrdiff_t>(others.size());
  std::vector<std::size_t> kept{taken};
  for (auto * const steps : {&steps_, &adjacent_, &fallbacks_}) {
    std::sort(steps->begin(), steps->end(), step_before);
    for (const Step & step : *steps) {
      // A longer step can go to a different part of the course.
      const bool near =
        python_dist(points[chain.current], points[step.index]) <= kConeSpacingFactor * max_step_m_;
      if (near && std::ranges::find(kept, step.index) == kept.end()) {
        kept.push_back(step.index);
        others.push_back({chain, step});
      }
    }
  }
  std::reverse(others.begin() + first, others.end());
}

void TrackBuilderCore::extend(
  std::span<const Point> points, std::optional<Pairs> pairs, Chain & chain, bool retry,
  std::vector<Option> * others)
{
  const double max_bridge_m = retry ? kConeSpacingFactor * max_step_m_ : kInfinity;
  while (!retry || chain.length < kShortPathM + kMinLongerM) {
    const auto & steps = next_steps(points, pairs, chain, max_bridge_m);
    if (steps.empty()) {
      return;
    }
    const Step best = *std::min_element(steps.begin(), steps.end(), step_before);
    if (others && chain.length < kShortPathM) {
      keep_others(points, chain, best.index, *others);
    }
    take(points, chain, best);
  }
}

std::vector<Point> TrackBuilderCore::constrained_greedy(
  std::span<const Point> points, std::size_t start, std::optional<Pairs> pairs,
  std::optional<double> heading)
{
  if (points.empty()) {
    return {};
  }
  check_start(points, start);
  check_pairs(points, pairs);
  if (!heading) {
    heading = initial_heading(points, start);
  }
  if (!heading) {
    return {points[start]};
  }
  Chain best{{points[start]}, std::vector<char>(points.size(), 1), start, *heading};
  best.remaining[start] = 0;
  // Without pairs, no step shows that a path is wrong, so there is nothing to try again.
  std::vector<Option> others;
  extend(points, pairs, best, false, pairs ? &others : nullptr);
  // At the end of the mapped lane, another step can go to a different part of the course.
  const double max_turn = kMaxRetryTurnFactor * best.sharpest_turn;
  int retries = 0;
  while (best.length < kShortPathM && !others.empty() && retries < kMaxRetries) {
    // The last option is the deepest one, so the path changes as late as possible.
    auto [chain, step] = std::move(others.back());
    others.pop_back();
    if (std::fabs(turn_between(step.heading, chain.heading)) >= max_turn) {
      continue;
    }
    ++retries;
    take(points, chain, step);
    extend(points, pairs, chain, true, &others);
    if (chain.length >= best.length + kMinLongerM) {
      best = std::move(chain);
    }
  }
  if (retries > 0 && best.length >= kShortPathM) {
    extend(points, pairs, best, false, nullptr);
  }
  if (best.length < kShortPathM) {
    extend_beside_a_side(points, pairs, best);
  }
  return best.path;
}

std::vector<Point> TrackBuilderCore::fixed_width_beam_search(
  std::span<const Point> points, std::size_t start, std::optional<Pairs> pairs,
  std::optional<double> heading)
{
  if (points.empty()) {
    return {};
  }
  check_start(points, start);
  check_pairs(points, pairs);
  struct State
  {
    std::vector<std::size_t> path;
    // For each point of the path, the points beside the cones without a partner before it.
    std::vector<std::vector<Point>> via;
    std::vector<char> remaining;
    double heading = 0.0;
    double cost = 0.0;
  };
  if (!heading) {
    heading = initial_heading(points, start);
  }
  if (!heading) {
    return {points[start]};
  }
  std::vector<State> beam{
    {{start},
     std::vector<std::vector<Point>>(1),
     std::vector<char>(points.size(), 1),
     *heading,
     0.0}};
  beam.front().remaining[start] = 0;

  // A child of beam[parent], built as a State only if it survives.
  struct Extension
  {
    double cost;
    std::size_t parent;
    std::size_t index;
    double heading;
    std::vector<Point> via;
  };
  const auto add = [](
                     std::vector<Extension> & extensions, const std::vector<Step> & options,
                     std::size_t parent, double cost) {
    for (const auto & step : options) {
      extensions.push_back({cost + step.score, parent, step.index, step.heading, step.via});
    }
  };
  // Parent paths all have one length, so this is the order of the child paths.
  const auto before = [&beam](const Extension & a, const Extension & b) {
    const auto path_before = [&] {
      if (a.parent != b.parent) {
        const auto order = beam[a.parent].path <=> beam[b.parent].path;
        if (order != 0) {
          return order < 0;
        }
      }
      return a.index < b.index;
    };
    return a.cost < b.cost || (a.cost == b.cost && path_before());
  };

  std::vector<Extension> normal;
  std::vector<Extension> bridged;
  std::vector<State> next;
  for (std::int64_t depth = 0; depth < beam_depth_; ++depth) {
    normal.clear();
    bridged.clear();
    for (std::size_t parent = 0; parent < beam.size(); ++parent) {
      auto & state = beam[parent];
      sector_steps(points, pairs, state.remaining, state.path.back(), state.heading);
      for (const std::size_t j : redundant_) {
        state.remaining[j] = 0;
      }
      add(normal, steps_, parent, state.cost);
      add(bridged, fallbacks_, parent, state.cost);
    }
    for (const auto more_steps :
         {&TrackBuilderCore::tight_turn_steps, &TrackBuilderCore::lone_cone_steps,
          &TrackBuilderCore::adjacent_steps, &TrackBuilderCore::side_steps}) {
      if (!normal.empty() || !bridged.empty()) {
        break;
      }
      for (std::size_t parent = 0; parent < beam.size(); ++parent) {
        const auto & state = beam[parent];
        fallbacks_.clear();
        adjacent_.clear();
        (this->*more_steps)(points, pairs, state.remaining, state.path.back(), state.heading);
        add(bridged, fallbacks_, parent, state.cost);
        add(bridged, adjacent_, parent, state.cost);
      }
    }
    // A path that needs a fallback never beats one that does not. The beam bridges only at a
    // depth where no retained path takes a normal step, so every survivor has bridged the
    // same number of times.
    auto & extensions = normal.empty() ? bridged : normal;
    if (extensions.empty()) {
      break;
    }
    // All extensions have equal depth, so a dead end cannot win on a low cost.
    const auto keep = std::min(extensions.size(), static_cast<std::size_t>(beam_width_));
    std::partial_sort(
      extensions.begin(), extensions.begin() + static_cast<std::ptrdiff_t>(keep), extensions.end(),
      before);
    next.clear();
    for (std::size_t k = 0; k < keep; ++k) {
      const auto & extension = extensions[k];
      const auto & parent = beam[extension.parent];
      auto & child = next.emplace_back(
        State{parent.path, parent.via, parent.remaining, extension.heading, extension.cost});
      child.path.push_back(extension.index);
      child.via.push_back(extension.via);
      child.remaining[extension.index] = 0;
    }
    std::swap(beam, next);
  }
  std::vector<Point> result;
  result.reserve(beam.front().path.size());
  const auto & path = beam.front().path;
  for (std::size_t i = 0; i < path.size(); ++i) {
    const auto & via = beam.front().via[i];
    result.insert(result.end(), via.begin(), via.end());
    result.push_back(points[path[i]]);
  }
  return result;
}

std::size_t TrackBuilderCore::loop_cut(std::span<const Point> points) const
{
  double travelled = 0.0;
  for (std::size_t index = 1; index < points.size(); ++index) {
    travelled += python_dist(points[index - 1], points[index]);
    if (
      travelled > kLoopArcFactor * max_step_m_ &&
      python_dist(points[index], points[0]) < max_step_m_) {
      return index;
    }
  }
  return points.size();
}

std::vector<Point> TrackBuilderCore::end_before_loop(std::span<const Point> points) const
{
  const auto kept = points.first(loop_cut(points));
  return {kept.begin(), kept.end()};
}

}  // namespace lhr_track_builder
