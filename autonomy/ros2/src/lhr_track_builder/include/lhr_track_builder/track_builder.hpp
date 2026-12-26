// The track builder's core: cone pairing and centerline chaining, no ROS.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <optional>
#include <span>
#include <string>
#include <utility>
#include <vector>

namespace lhr_track_builder
{

struct Point
{
  double x = 0.0;
  double y = 0.0;

  bool operator==(const Point &) const = default;
};

enum class ConeSide : std::uint8_t
{
  kLeft = 0,
  kRight = 1,
  kUnknown = 2
};

struct ConeObservation
{
  ConeSide side = ConeSide::kUnknown;
  std::int32_t id = 0;
  double x = 0.0;
  double y = 0.0;
};

struct Cone
{
  std::int32_t id = 0;
  Point position;
};

// Geometry of the cone pair behind one centerline candidate.
struct ConePair
{
  // Unit vector from one cone to the other.
  Point axis;
  // The distance between the two cones.
  double width = 0.0;
  // Travel direction that puts blue on the left, from any one known color.
  std::optional<Point> forward;
  // Whether both colors are known, one blue and one yellow.
  bool colored = false;
};

using Pairs = std::span<const std::optional<ConePair>>;

struct BoundaryCandidates
{
  std::vector<Point> midpoints;
  std::vector<std::optional<ConePair>> pairs;
};

// The node's parameters, with their defaults. The shell reads frame_id,
// publish_hz and cone_topic, and the core reads the rest. The core also
// checks that publish_hz is finite.
struct TrackBuilderConfig
{
  std::string frame_id = "map";
  double publish_hz = 5.0;
  std::int64_t max_points = 200;
  std::string pairing_strategy = "boundary";
  std::string cone_topic = "/lhr/sensor/cones_detected";
  double track_width = 3.5;
  double track_width_tolerance = 1.0;
  double planning_horizon_m = 30.0;
  double max_path_gap_m = 4.0;
  double max_path_turn_deg = 60.0;
  bool boundary_use_color = true;
  std::string chaining_alg = "constrained_greedy";
  double min_step_m = 0.3;
  double max_step_m = 4.0;
  double max_turn_deg = 70.0;
  double distance_weight = 1.0;
  double heading_weight = 1.0;
  std::int64_t beam_width = 3;
  std::int64_t beam_depth = 10;
};

// CPython's math.hypot, math.dist and x ** 2, to the last bit. The plain
// formulas round differently, and the golden files hold these values.
double python_hypot(double x, double y);
double python_dist(const Point & a, const Point & b);
double python_square(double x);

// Inserts evenly spaced points, so that pure_pursuit gets no step over 1.5 m.
std::vector<Point> split_long_steps(std::span<const Point> points);

// The midpoints of a minimum-cost one-to-one pairing inside the width gate.
std::vector<Point> pair_classified_cones(
  std::span<const Point> left, std::span<const Point> right, double track_width,
  double width_tolerance);

class Delaunay;
// A cone pair as a gate that the path passes through.
struct Gate;

class TrackBuilderCore
{
public:
  // Throws std::invalid_argument for a NaN or an infinity in any parameter,
  // an unknown pairing_strategy or chaining_alg, and a chaining parameter out
  // of its range.
  explicit TrackBuilderCore(const TrackBuilderConfig & config);
  ~TrackBuilderCore();
  TrackBuilderCore(const TrackBuilderCore &) = delete;
  TrackBuilderCore & operator=(const TrackBuilderCore &) = delete;
  TrackBuilderCore(TrackBuilderCore &&) noexcept;
  TrackBuilderCore & operator=(TrackBuilderCore &&) noexcept;

  // Replaces the cone map. A repeated ID moves its cone and keeps its place.
  // A bad side throws and leaves the map unchanged. A cone with a NaN or an
  // infinite coordinate is dropped and counted in dropped_cones() (#555).
  void cones(std::span<const ConeObservation> observations);
  void odom(double x, double y, double yaw);
  // The centerline to publish, empty when there is none. With odom_finite()
  // false, it is empty and the node publishes nothing. The path starts at the
  // car, so no path is right.
  std::vector<Point> tick();
  // False while the last pose has a NaN or an infinity (#565).
  bool odom_finite() const { return odom_finite_; }

  const std::vector<Cone> & left_cones() const { return sides_[0]; }
  const std::vector<Cone> & right_cones() const { return sides_[1]; }
  const std::vector<Cone> & unknown_cones() const { return sides_[2]; }
  // The non-finite cones that the last cones() call dropped.
  std::size_t dropped_cones() const { return dropped_cones_; }

  // The steps of tick(), public for the tests and the binding.
  // The midpoints of the Delaunay edges in the width filter, and their pairs.
  const BoundaryCandidates & boundary_candidates();
  // Orders all the candidates, and only then caps the path at max_points.
  std::vector<Point> chain_midpoints(std::vector<Point> midpoints, std::optional<Pairs> pairs);
  std::vector<Point> chain_path_from_vehicle(
    std::span<const Point> points, std::optional<Pairs> pairs);
  std::vector<Point> chain_path_without_vehicle(
    std::span<const Point> points, std::optional<Pairs> pairs);
  // Takes the lowest-cost step inside a sector that follows the path heading. With no heading,
  // the first sector follows initial_heading(). When the path is short, it tries the steps that
  // it did not take (#669).
  std::vector<Point> constrained_greedy(
    std::span<const Point> points, std::size_t start, std::optional<Pairs> pairs,
    std::optional<double> heading = std::nullopt);
  // Keeps the beam_width lowest-cost partial paths at each depth.
  std::vector<Point> fixed_width_beam_search(
    std::span<const Point> points, std::size_t start, std::optional<Pairs> pairs,
    std::optional<double> heading = std::nullopt);
  // Cuts a path where it comes back around to its own first point.
  std::vector<Point> end_before_loop(std::span<const Point> points) const;

private:
  using Edge = std::pair<std::size_t, std::size_t>;

  enum class Pairing : std::uint8_t
  {
    kNearest,
    kBoundary,
    kClassified,
    kBoundaryGraph
  };
  enum class Chaining : std::uint8_t
  {
    kGreedy,
    kConstrainedGreedy,
    kBeamSearch
  };

  struct Step
  {
    double score = 0.0;
    std::size_t index = 0;
    double heading = 0.0;
    // The middle of the lane beside each cone without a partner. The step goes through them.
    std::vector<Point> via;
  };
  struct Bridge
  {
    double score;
    double heading;
  };
  // A path that constrained_greedy extends step by step.
  struct Chain
  {
    std::vector<Point> path;
    std::vector<char> remaining;
    std::size_t current = 0;
    double heading = 0.0;
    double length = 0.0;
    double sharpest_turn = 0.0;
  };
  // One side of the lane, seen along a heading.
  struct Side
  {
    // -1 for the left side of the heading and 1 for the right side.
    double of_heading;
    // -1 when the heading is against the direction of travel, 1 along it.
    double travel;
  };
  // The cones of one side. cone is the index of the last one, and turn is the last turn.
  struct Line
  {
    std::vector<Point> cones;
    std::size_t cone;
    double heading;
    double turn = 0.0;
  };
  // A path beside the cones of one side.
  struct Way
  {
    std::vector<Point> path;
    double heading = 0.0;
    double length = 0.0;
    double score = 0.0;
  };
  // A step that a chain did not take.
  struct Option
  {
    Chain chain;
    Step step;
  };

  // Each left cone with the nearest unpaired right cone: a method to benchmark.
  std::vector<Point> pair_nearest();
  std::vector<Point> pair_classified();
  std::vector<Point> pair_boundary();
  std::vector<Point> pair_boundary_graph();
  static std::vector<Point> greedy_chain_path(std::span<const Point> points, std::size_t start);
  std::vector<Point> run_chaining(
    Chaining chaining, std::span<const Point> points, std::size_t start, std::optional<Pairs> pairs,
    std::optional<double> heading = std::nullopt);
  // The vehicle yaw, or without odometry the direction to a separated neighbor.
  std::optional<double> initial_heading(std::span<const Point> points, std::size_t start) const;
  // Fills steps_, fallbacks_ and redundant_ with the candidates around points[current].
  // A candidate closer than min_step_m is redundant. A pair that runs along the step, or
  // turns too far from the current pair, is never a step. A step longer than max_step_m,
  // or to a wide pair, is a fallback. It needs a known pair, and the chain uses it only
  // when no normal step qualifies.
  void sector_steps(
    std::span<const Point> points, std::optional<Pairs> pairs, std::span<const char> remaining,
    std::size_t current, double heading);
  // Fills fallbacks_ with steps to the next colored gate of a hairpin that turns further than
  // sector_steps allows. The chain uses them only when sector_steps finds nothing.
  void tight_turn_steps(
    std::span<const Point> points, std::optional<Pairs> pairs, std::span<const char> remaining,
    std::size_t current, double heading);
  // Fills fallbacks_ with steps past a cone that has no partner (#617). The chain uses them
  // only when the two functions above find nothing.
  void lone_cone_steps(
    std::span<const Point> points, std::optional<Pairs> pairs, std::span<const char> remaining,
    std::size_t current, double heading);
  // Fills adjacent_ with steps to a gate that shares one cone with the current gate, as the
  // gates between staggered cones and in a hairpin do (#669). The chain uses them only when the
  // three functions above find nothing.
  void adjacent_steps(
    std::span<const Point> points, std::optional<Pairs> pairs, std::span<const char> remaining,
    std::size_t current, double heading);
  // Fills fallbacks_ with steps past a hole in one side of the lane (#681): along the cones of the
  // other side, half a lane beside them, to the next gate with a cone of that side. The chain
  // uses them only when the four functions above find nothing.
  void side_steps(
    std::span<const Point> points, std::optional<Pairs> pairs, std::span<const char> remaining,
    std::size_t current, double heading);
  // Continues a path that ends at a hole with no gate in sight behind it.
  void extend_beside_a_side(
    std::span<const Point> points, std::optional<Pairs> pairs, Chain & chain);
  // The path of a car inside a hole, where no gate shows the lane. It starts beside the last cone
  // that the car passed on one side. Empty when no gate proves that this side is a boundary.
  std::vector<Point> path_beside_a_side(std::span<const Point> points, std::optional<Pairs> pairs);
  // The step from a cone along its side to the first gate on that side. With no gate to start
  // from, the step starts beside the cone.
  std::optional<Step> follow_side(
    std::span<const Point> points, std::optional<Pairs> pairs, std::span<const char> remaining,
    std::size_t cone, const Side & side, const Gate * from, double heading);
  // The step along the cones in line to the gate at end, which has the last cone of the line.
  // Its index is not set.
  std::optional<Step> side_step(
    const Line & side_line, const Side & side, const Gate * from, double heading, const Point & end,
    const ConePair & pair);
  // The points beside the cones of a side that leads to no gate. A gate behind the cone, on the
  // same side, must prove that the side is a boundary. length is the path up to here.
  std::vector<Point> open_side(
    std::span<const Point> points, std::optional<Pairs> pairs, std::size_t cone, double side,
    const Gate * from, double heading, double length);
  // The best next cone of a side, without the cones of the other color.
  std::optional<std::size_t> next_on_side(
    std::size_t cone, double heading, const Side & side, double reach, double max_turn_deg);
  // Adds the next cone of a side to the line. from is the gate at the start of the line.
  bool follow(Line & line, const Side & side, const Gate * from, double reach, double max_turn_deg);
  // Whether a gate stands on the outer side of the last cone, so that the cone can be a cone of
  // the lane next to this one.
  bool borders_other_lane(
    std::span<const Point> points, std::optional<Pairs> pairs, const Line & line,
    double side) const;
  // Adds a point if the step to it does not turn too far or come near a cone.
  bool add_point(Way & way, const Point & point);
  // The width of the lane from the line through two cones of a side to the partner of one of
  // them. Empty outside the width filter.
  std::optional<double> side_width(
    const Point & a, const Point & b, const Point & partner, double side) const;
  std::optional<std::size_t> cone_at(const Point & point);
  // The steps of the first of the five functions that finds some. A bridge longer than
  // max_bridge_m does not count.
  const std::vector<Step> & next_steps(
    std::span<const Point> points, std::optional<Pairs> pairs, Chain & chain, double max_bridge_m);
  static bool step_before(const Step & a, const Step & b);
  static void take(std::span<const Point> points, Chain & chain, const Step & step);
  // Adds the steps that next_steps() found, without the one taken. The best one is the last.
  void keep_others(
    std::span<const Point> points, const Chain & chain, std::size_t taken,
    std::vector<Option> & others);
  // Takes the best step until no step is left. A retry stops as soon as the path is long enough.
  void extend(
    std::span<const Point> points, std::optional<Pairs> pairs, Chain & chain, bool retry,
    std::vector<Option> * others);
  // The step from the gate at start to the gate at end, half a lane beside the best cone
  // between them. Its index is not set. It is empty when no cone is on either side of the
  // lane, when a cone is near the path, or when one half of the step is not a bridge.
  std::optional<Step> lone_cone_step(
    const Point & start, const ConePair & previous, double heading, const Point & end,
    const ConePair & pair);
  // A long step or a step to a wide pair, if it meets the pair squarely.
  std::optional<Bridge> bridge(
    const Point & from, const ConePair * previous, double heading, const Point & to,
    const ConePair & pair, double max_turn_deg) const;
  // Whether the line keeps half of the narrowest gate from every cone.
  bool lane_is_open(const Point & from, const Point & to);
  double step_score(double distance, double heading_error) const;
  static bool sectored(Chaining chaining);
  std::size_t loop_cut(std::span<const Point> points) const;
  const std::vector<Point> & cone_points();
  // Blue cones mark the left of travel (1) and yellow the right (-1). Unknown gives 0.
  int cone_color(std::size_t index) const;
  bool triangulate();
  const std::vector<Edge> & unique_edges();
  BoundaryCandidates collect_boundary_candidates();

  Pairing pairing_;
  Chaining chaining_;
  std::int64_t max_points_;
  double track_width_;
  double track_width_tolerance_;
  bool boundary_use_color_;
  double min_step_m_;
  double max_step_m_;
  double max_turn_rad_;
  double distance_weight_;
  double heading_weight_;
  std::int64_t beam_width_;
  std::int64_t beam_depth_;
  double planning_horizon_m_;
  double max_path_gap_m_;
  double min_turn_cos_;

  std::array<std::vector<Cone>, 3> sides_;
  std::size_t dropped_cones_ = 0;
  double vehicle_x_ = 0.0;
  double vehicle_y_ = 0.0;
  double vehicle_yaw_ = 0.0;
  bool have_odom_ = false;
  bool odom_finite_ = true;

  // These depend only on the cones and the config, so they last until the next cones().
  bool cone_points_stale_ = true;
  std::vector<Point> cone_points_;
  std::optional<bool> triangulated_;
  std::vector<std::array<std::size_t, 3>> triangles_;
  std::optional<BoundaryCandidates> candidates_;

  // Reused between calls.
  std::unique_ptr<Delaunay> delaunay_;
  std::vector<Edge> edges_;
  std::vector<std::pair<std::int32_t, std::size_t>> id_order_;
  std::vector<Step> steps_;
  std::vector<Step> fallbacks_;
  std::vector<Step> adjacent_;
  std::vector<std::size_t> redundant_;
};

}  // namespace lhr_track_builder
