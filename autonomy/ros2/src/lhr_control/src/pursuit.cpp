#include "lhr_control/pursuit.hpp"

#include <algorithm>
#include <cfloat>
#include <cmath>
#include <numbers>
#include <stdexcept>
#include <string>

namespace lhr_control
{
namespace
{

// One step of the preview in corner_speed(). At 5 m/s and 20 Hz, the car also
// drives 0.25 m in one control period.
constexpr double kPreviewStepM = 0.25;
// The preview ends after 100 m, the braking distance from 20 m/s at 2 m/s^2.
// This limits the time of a tick.
constexpr int kPreviewSteps = 400;
// How far along the path the preview looks for its next closest point. In one
// step the car passes much less of the path.
constexpr double kPreviewSearchM = 2.0;
// The car follows a speed command late. In Gazebo with the FMU, the car had the
// speed of a falling command 0.2 s later (median), and 0.3 s later at the 90th
// percentile. The plan brakes this much earlier. The delay of Orion is not
// known (#617, item 8), so the three constants below use the measured speed to
// correct the rest.
constexpr double kSpeedDelayS = 0.3;
// If the car is faster than it can be here, the command goes below the plan by
// this part of the difference. The correction only slows the car, so it cannot
// make the speed swing around the plan.
constexpr double kExcessGain = 1.0;
// A difference up to this value has no effect. The noise and the scale error of
// a good speed estimate are smaller.
constexpr double kExcessMarginMps = 0.2;
// During the correction the command falls faster than max_decel by this factor.
// Without it, a car that starts to brake late cannot recover the distance.
constexpr double kExcessDecelFactor = 1.5;
// The command is ahead of the measured speed by at most what max_accel gives in
// this time. In Gazebo with the FMU, the car is 0.95 s behind a rising command.
constexpr double kMaxLeadS = 1.5;
// The steering can ask for a_lat_max times this factor. The planned speed keeps
// a normal corner at a_lat_max, so only a sudden change of the path gets there.
constexpr double kSteerLatFactor = 1.5;
// The steering limit uses the measured speed, but no more than rolling_speed_
// times this factor. Its square is less than kSteerLatFactor. So a wrong speed
// cannot take away the steering for a corner at the planned speed.
constexpr double kSteerSpeedFactor = 1.2;
static_assert(kSteerSpeedFactor * kSteerSpeedFactor < kSteerLatFactor);
// The car must stand still for the first 3 s of DRIVING (DD.3.2.3 of the 2027
// supplement). It is a constant and not a parameter, because it is a rule.
constexpr std::int64_t kStartHoldNs = 3'000'000'000;
// A mission state that is older than this comes from a dead mission manager. The
// state comes at 10 Hz, and safety_node stops the car after 0.5 s without one. This
// is a little longer, so safety_node is first.
constexpr std::int64_t kMissionTimeoutNs = 600'000'000;
// When the process stood still for longer than kMissionTimeoutNs, the first messages
// that it reads are old, but they arrive now. The car waits for this time after it.
constexpr std::int64_t kResumeStopNs = 300'000'000;

// Below this measured speed the car stands still. mission_manager has the same
// limit for a car that the brake holds.
constexpr double kStandingMps = 0.1;

// The modulo for a positive divisor that is never negative, as Python's %.
std::int64_t python_mod(std::int64_t value, std::int64_t divisor)
{
  const std::int64_t r = value % divisor;
  return r < 0 ? r + divisor : r;
}

struct DoubleLength
{
  double hi;
  double lo;
};

DoubleLength dl_mul(double x, double y)
{
  const double z = x * y;
  return {z, std::fma(x, y, -z)};
}

DoubleLength dl_fast_sum(double a, double b)
{
  const double x = a + b;
  return {x, (a - x) + b};
}

// CPython 3.12's vector_norm() for two absolute values, of which max is the
// larger, both finite.
double vector_norm(double a, double b, double max)
{
  if (max == 0.0) {
    return max;
  }
  int max_e = 0;
  std::frexp(max, &max_e);
  if (max_e < -1023) {
    return DBL_MIN * vector_norm(a / DBL_MIN, b / DBL_MIN, max / DBL_MIN);
  }
  const double scale = std::ldexp(1.0, -max_e);
  double csum = 1.0;
  double frac1 = 0.0;
  double frac2 = 0.0;
  for (const double value : {a, b}) {
    const double scaled = value * scale;
    const auto pr = dl_mul(scaled, scaled);
    const auto sm = dl_fast_sum(csum, pr.hi);
    csum = sm.hi;
    frac1 += pr.lo;
    frac2 += sm.lo;
  }
  double h = std::sqrt(csum - 1.0 + (frac1 + frac2));
  const auto pr = dl_mul(-h, h);
  const auto sm = dl_fast_sum(csum, pr.hi);
  csum = sm.hi;
  frac1 += pr.lo;
  frac2 += sm.lo;
  const double correction = csum - 1.0 + (frac1 + frac2);
  h += correction / (2.0 * h);
  return h / scale;
}

// CPython 3.12's sum() of floats: Neumaier's compensated summation.
class PythonSum
{
public:
  void add(double x)
  {
    const double t = total_ + x;
    if (std::fabs(total_) >= std::fabs(x)) {
      compensation_ += (total_ - t) + x;
    } else {
      compensation_ += (x - t) + total_;
    }
    total_ = t;
  }

  [[nodiscard]] double result() const
  {
    if (compensation_ != 0.0 && std::isfinite(compensation_)) {
      return total_ + compensation_;
    }
    return total_;
  }

private:
  double total_ = 0.0;
  double compensation_ = 0.0;
};

// The point between a and b that is radius away from (x, y). a is inside the
// circle, and b is on it or outside. With numbers too large to calculate, b.
Point on_circle(const Point & a, const Point & b, double x, double y, double radius)
{
  const double ax = a.x - x;
  const double ay = a.y - y;
  const double step_x = b.x - a.x;
  const double step_y = b.y - a.y;
  const double step_sq = step_x * step_x + step_y * step_y;
  const double half = ax * step_x + ay * step_y;
  const double inside = radius * radius - (ax * ax + ay * ay);
  const double part = (std::sqrt(half * half + step_sq * inside) - half) / step_sq;
  // Not (part >= 1.0): with NaN, that is false.
  return part > 0.0 && part < 1.0 ? Point{a.x + part * step_x, a.y + part * step_y} : b;
}

std::optional<Lookahead> lookahead_from(
  std::span<const Point> path, std::size_t closest, double x, double y, double yaw,
  double lookahead, bool closed)
{
  const std::size_t n = path.size();
  const double ld_sq = lookahead * lookahead;
  const double cos_yaw = std::cos(yaw);
  const double sin_yaw = std::sin(yaw);
  // A partial perception path ends. It cannot wrap to its start.
  const std::size_t count = closed ? n : n - closest;
  const auto ahead = [&](const Point & point) {
    return closed || (point.x - x) * cos_yaw + (point.y - y) * sin_yaw > 0.1;
  };
  std::optional<Lookahead> last_forward;
  std::optional<Point> inside;
  for (std::size_t j = 0; j < count; ++j) {
    const std::size_t k = closest + j;
    const std::size_t index = k < n ? k : k - n;
    const Point point = path[index];
    const double dx = point.x - x;
    const double dy = point.y - y;
    const bool far = dx * dx + dy * dy >= ld_sq;
    if (ahead(point)) {
      last_forward = Lookahead{index, point.x, point.y};
      if (far) {
        // Between two path points, so that the goal moves with the car. From
        // point to point, it would jump, and the steering with it.
        const Point goal = inside ? on_circle(*inside, point, x, y, lookahead) : point;
        return ahead(goal) ? Lookahead{index, goal.x, goal.y} : *last_forward;
      }
    }
    inside = far ? std::nullopt : std::optional<Point>{point};
  }
  if (!closed || n == 0) {
    return last_forward;
  }
  const std::size_t index = (closest + n / 2) % n;
  return Lookahead{index, path[index].x, path[index].y};
}

// The curvature of the arc from the car, along its heading, to the goal. None
// if the car stands on the goal.
std::optional<double> arc_curvature(const Lookahead & goal, double x, double y, double yaw)
{
  const double dx = goal.x - x;
  const double dy = goal.y - y;
  const double cos_yaw = std::cos(-yaw);
  const double sin_yaw = std::sin(-yaw);
  const double local_x = cos_yaw * dx - sin_yaw * dy;
  const double local_y = sin_yaw * dx + cos_yaw * dy;
  const double ld_sq = local_x * local_x + local_y * local_y;
  if (ld_sq < 1e-6) {
    return std::nullopt;
  }
  return 2.0 * local_y / ld_sq;
}

// The index of the point closest to (x, y) from path[from] on. The search ends
// at the first point more than kPreviewSearchM from there along the path. So
// it is short on a long path, and it does not jump to a different part of a
// path that comes back near the car.
std::size_t closest_ahead(
  std::span<const Point> path, std::size_t from, double x, double y, bool closed)
{
  const std::size_t n = path.size();
  const std::size_t count = closed ? n : n - from;
  std::size_t best = from;
  double best_d2 = std::numeric_limits<double>::infinity();
  double arc = 0.0;
  Point last = path[from];
  for (std::size_t j = 0; j < count && arc <= kPreviewSearchM; ++j) {
    const std::size_t k = from + j;
    const std::size_t index = k < n ? k : k - n;
    const Point point = path[index];
    arc +=
      std::sqrt((point.x - last.x) * (point.x - last.x) + (point.y - last.y) * (point.y - last.y));
    const double d2 = (point.x - x) * (point.x - x) + (point.y - y) * (point.y - y);
    if (d2 < best_d2) {
      best_d2 = d2;
      best = index;
    }
    last = point;
  }
  return best;
}

// The part of (dx, dy) in the direction from a to b, two different points.
double along(const Point & a, const Point & b, double dx, double dy)
{
  const double step_x = b.x - a.x;
  const double step_y = b.y - a.y;
  const double length = python_hypot(step_x, step_y);
  return dx * (step_x / length) + dy * (step_y / length);
}

bool all_finite(std::span<const Point> path) noexcept
{
  return std::all_of(path.begin(), path.end(), [](const Point & point) {
    return std::isfinite(point.x) && std::isfinite(point.y);
  });
}

void require_positive(double value, const char * name)
{
  if (!std::isfinite(value) || value <= 0.0) {
    throw std::invalid_argument(std::string("Set ") + name + " to a finite positive value.");
  }
}

void require_finite(double value, const char * name)
{
  if (!std::isfinite(value)) {
    throw std::invalid_argument(std::string("Set ") + name + " to a finite value.");
  }
}

// std::min and std::max hide a NaN: with a NaN a_lat_max, the target
// speed was always v_max (#562).
const PursuitConfig & validated(const PursuitConfig & config)
{
  // A division, a square root or a speed limit uses each of these.
  require_positive(config.wheelbase, "wheelbase");
  require_positive(config.max_steer, "max_steer");
  require_positive(config.control_hz, "control_hz");
  require_positive(config.a_lat_max, "a_lat_max");
  require_positive(config.kappa_eps, "kappa_eps");
  require_positive(config.max_accel, "max_accel");
  require_positive(config.max_decel, "max_decel");
  require_finite(config.lookahead_dist, "lookahead_dist");
  require_finite(config.lookahead_min, "lookahead_min");
  require_finite(config.lookahead_curvature_gain, "lookahead_curvature_gain");
  require_finite(config.path_timeout_sec, "path_timeout_sec");
  require_finite(config.v_min, "v_min");
  require_finite(config.v_max, "v_max");
  if (config.v_min < 0.0 || config.v_min > config.v_max) {
    throw std::invalid_argument("Require 0 <= v_min <= v_max.");
  }
  return config;
}

}  // namespace

double yaw_from_quaternion(double x, double y, double z, double w) noexcept
{
  return std::atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z));
}

double python_hypot(double x, double y) noexcept
{
  x = std::fabs(x);
  y = std::fabs(y);
  // CPython takes the maximum this way, so a NaN never becomes it.
  double max = 0.0;
  for (const double value : {x, y}) {
    if (value > max) {
      max = value;
    }
  }
  if (std::isinf(max)) {
    return max;
  }
  if (std::isnan(x) || std::isnan(y)) {
    return std::numeric_limits<double>::quiet_NaN();
  }
  return vector_norm(x, y, max);
}

std::size_t closest_index(std::span<const Point> path, double x, double y) noexcept
{
  std::size_t best_index = 0;
  double best_d2 = std::numeric_limits<double>::infinity();
  for (std::size_t i = 0; i < path.size(); ++i) {
    const double dx = path[i].x - x;
    const double dy = path[i].y - y;
    const double d2 = dx * dx + dy * dy;
    if (d2 < best_d2) {
      best_d2 = d2;
      best_index = i;
    }
  }
  return best_index;
}

double estimate_curvature(
  std::span<const Point> path, std::size_t index, std::int64_t window, bool closed)
{
  const auto n = static_cast<std::int64_t>(path.size());
  if (n < 3) {
    return 0.0;
  }
  const auto i = static_cast<std::int64_t>(index);
  std::int64_t a = 0;
  std::int64_t b = 0;
  std::int64_t c = 0;
  if (closed) {
    if (i >= n) {
      throw std::out_of_range("The curvature index is past the end of the path.");
    }
    // Reduce the window first, so a huge parameter cannot overflow.
    const std::int64_t w = python_mod(window, n);
    a = python_mod(i - w, n);
    b = i;
    c = python_mod(i + w, n);
  } else {
    // Past +-n every index clamps the same, and the clamp avoids overflow.
    const std::int64_t w = std::clamp(window, -n, n);
    a = std::max<std::int64_t>(0, std::min(i - w, n - 3));
    c = std::min(n - 1, std::max(i + w, a + 2));
    b = std::max(a + 1, std::min(i, c - 1));
  }
  const auto [ax, ay] = path[static_cast<std::size_t>(a)];
  const auto [bx, by] = path[static_cast<std::size_t>(b)];
  const auto [cx, cy] = path[static_cast<std::size_t>(c)];

  const double ab = python_hypot(bx - ax, by - ay);
  const double bc = python_hypot(cx - bx, cy - by);
  const double ca = python_hypot(ax - cx, ay - cy);
  // Twice the signed area of the triangle.
  const double cross = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
  const double denom = ab * bc * ca;
  if (denom < 1e-12) {
    return 0.0;
  }
  return 2.0 * cross / denom;
}

std::optional<Lookahead> find_lookahead(
  std::span<const Point> path, double x, double y, double yaw, double lookahead, bool closed)
{
  if (path.empty()) {
    return std::nullopt;
  }
  return lookahead_from(path, closest_index(path, x, y), x, y, yaw, lookahead, closed);
}

double remaining_distance(std::span<const Point> path, std::size_t closest, double x, double y)
{
  if (closest >= path.size()) {
    throw std::out_of_range("The closest index is past the end of the path.");
  }
  const Point & here = path[closest];
  const double dx = here.x - x;
  const double dy = here.y - y;
  // A repeated point gives no direction, so look for one that is different.
  const auto differs = [&here](const Point & p) { return p.x != here.x || p.y != here.y; };
  const auto head = path.first(closest);
  const auto tail = path.subspan(closest + 1);
  const auto before = std::find_if(head.rbegin(), head.rend(), differs);
  const auto after = std::find_if(tail.begin(), tail.end(), differs);
  const bool has_before = before != head.rend();
  const bool has_after = after != tail.end();
  if (!has_before && !has_after) {
    return python_hypot(dx, dy);
  }
  // How far the car is before the point on the step to it, and past the
  // point on the step from it. The larger one is on the nearer step. Outside
  // a corner, neither is positive.
  const double to_go = has_before ? along(*before, here, dx, dy) : along(here, *after, dx, dy);
  const double past = has_after ? -along(here, *after, dx, dy) : -along(*before, here, dx, dy);
  const double gap = to_go > past ? std::max(0.0, to_go) : -std::max(0.0, past);
  PythonSum steps;
  for (std::size_t i = closest; i + 1 < path.size(); ++i) {
    steps.add(python_hypot(path[i].x - path[i + 1].x, path[i].y - path[i + 1].y));
  }
  return std::max(0.0, gap + steps.result());
}

PursuitCore::PursuitCore(const PursuitConfig & config)
: config_(validated(config)), dt_(1.0 / config_.control_hz), lookahead_(config_.lookahead_dist)
{
}

void PursuitCore::centerline(std::span<const Point> points, std::int64_t stamp_ns)
{
  path_.assign(points.begin(), points.end());
  path_finite_ = all_finite(path_);
  path_stamp_ns_ = stamp_ns;
}

void PursuitCore::swap_centerline(std::vector<Point> & points, std::int64_t stamp_ns) noexcept
{
  path_.swap(points);
  path_finite_ = all_finite(path_);
  path_stamp_ns_ = stamp_ns;
}

void PursuitCore::odom(
  double x, double y, double qx, double qy, double qz, double qw,
  std::optional<double> speed) noexcept
{
  x_ = x;
  y_ = y;
  yaw_ = yaw_from_quaternion(qx, qy, qz, qw);
  speed_ = speed;
  // Check the quaternion too: an infinite component can give a finite yaw.
  pose_finite_ = std::isfinite(x) && std::isfinite(y) && std::isfinite(qx) && std::isfinite(qy) &&
                 std::isfinite(qz) && std::isfinite(qw) && std::isfinite(yaw_) &&
                 std::isfinite(speed.value_or(0.0));
  have_odom_ = true;
}

void PursuitCore::mission_status(
  std::string_view status, std::optional<std::int64_t> stamp_ns) noexcept
{
  have_status_ = !status.empty();
  status_stamp_ns_ = have_status_ ? stamp_ns : std::nullopt;
  driving_ = status == "DRIVING";
  off_ = status == "OFF";
  if (!driving_) {
    driving_since_ns_.reset();
    hold_over_ = false;
  }
}

void PursuitCore::mission_selected(std::string_view mission) noexcept
{
  teleop_ = mission == "teleop";
  inspection_ = mission == "inspection";
}

void PursuitCore::mission_complete(bool complete) noexcept { complete_ = complete; }

bool PursuitCore::start_hold(std::int64_t stamp_ns) noexcept
{
  // The end of the hold is stored. If the clock jumps back later, the moving
  // car does not stop for a second hold.
  if (!driving_ || hold_over_) {
    return false;
  }
  // If the clock jumps back in the hold, the 3 s start again.
  if (!driving_since_ns_ || stamp_ns < *driving_since_ns_) {
    driving_since_ns_ = stamp_ns;
  }
  hold_over_ = stamp_ns - *driving_since_ns_ >= kStartHoldNs;
  return !hold_over_;
}

PursuitCommand PursuitCore::stop() noexcept
{
  set_command(0.0);
  // The car still rolls after a stop. In a corner, straight wheels would take
  // it over the outside cones (#606).
  if (off_ && speed_ && std::abs(*speed_) < kStandingMps) {
    // Here it stands, and the crew stages it with straight wheels (DD.3.1.2).
    // With the angle of the last run, safety_node would report STEER_TRACKING,
    // and the next run would start with that angle.
    last_steering_ = 0.0;
  }
  return {0.0, last_steering_, std::nullopt};
}

PursuitCommand PursuitCore::stop_in_gap() noexcept
{
  // Count from the last command of a plan and not from rolling_speed_. While
  // the car brakes with more than max_decel, rolling_speed_ is above the command.
  const double resume = std::max(previous_speed_, resume_speed_) - config_.max_decel * dt_;
  const auto command = stop();
  resume_speed_ = resume;
  return command;
}

PursuitCommand PursuitCore::inspect(std::int64_t driving_ns) noexcept
{
  const double moving_s = static_cast<double>(driving_ns - kStartHoldNs) * 1e-9;
  set_command(std::min(kInspectionMps, previous_speed_ + config_.max_accel * dt_));
  last_steering_ =
    kInspectionSteerRad * std::sin(2.0 * std::numbers::pi * moving_s / kInspectionPeriodS);
  return {previous_speed_, last_steering_, std::nullopt};
}

void PursuitCore::set_command(double speed) noexcept
{
  previous_speed_ = speed;
  resume_speed_ = 0.0;
  rolling_speed_ = std::max(speed, rolling_speed_ - config_.max_decel * dt_);
}

std::string_view PursuitCore::first_non_finite_input() const noexcept
{
  if (!pose_finite_) {
    return "odom";
  }
  if (!path_finite_) {
    return "centerline";
  }
  if (!std::isfinite(previous_speed_)) {
    return "previous_speed";
  }
  return {};
}

double PursuitCore::lookahead_at(std::size_t closest) const
{
  // Shorten the lookahead on tight turns, to cut corners less.
  const auto & c = config_;
  const double kappa =
    std::fabs(estimate_curvature(path_, closest, c.curvature_window, c.closed_path));
  return std::max(
    c.lookahead_min,
    std::min(c.lookahead_dist, c.lookahead_dist - c.lookahead_curvature_gain * kappa));
}

double PursuitCore::steering_angle(double curvature) const noexcept
{
  const auto & c = config_;
  return std::max(-c.max_steer, std::min(c.max_steer, std::atan(curvature * c.wheelbase)));
}

PursuitCore::SpeedLimit PursuitCore::corner_speed(std::size_t closest) const
{
  const auto & c = config_;
  // The highest speed that this tick can command.
  const double v_next = std::clamp(previous_speed_ + c.max_accel * dt_, c.v_min, c.v_max);
  // The car brakes only after the command: it holds a command for one period and
  // follows it late. A corner can start anywhere in a step, so count from the
  // start of the step.
  const double late = v_next * (dt_ + kSpeedDelayS) + kPreviewStepM;
  double plan_sq = c.v_max * c.v_max;
  double car_sq = plan_sq;
  double x = x_;
  double y = y_;
  double yaw = yaw_;
  for (int step = 0; step < kPreviewSteps; ++step) {
    const double ahead = step * kPreviewStepM;
    const double braking_sq = 2.0 * c.max_decel * std::max(0.0, ahead - late);
    if (braking_sq >= std::min(plan_sq, v_next * v_next)) {
      return {std::sqrt(plan_sq), std::sqrt(car_sq)};
    }
    const auto goal =
      lookahead_from(path_, closest, x, y, yaw, lookahead_at(closest), c.closed_path);
    const auto curvature = goal ? arc_curvature(*goal, x, y, yaw) : std::nullopt;
    if (!goal || !curvature) {
      if (!c.closed_path) {
        // The end of the path. end_speed() makes the car stop there.
        return {std::sqrt(plan_sq), std::sqrt(car_sq)};
      }
      return {
        std::sqrt(std::min(plan_sq, braking_sq)),
        std::sqrt(std::min(car_sq, 2.0 * c.max_decel * ahead))};
    }
    const double driven = std::tan(steering_angle(*curvature)) / c.wheelbase;
    // For a corner tighter than max_steer, take the speed of that corner. But
    // the last point of an open path can be very near, and there a small
    // offset is a large curvature, so take what the car can drive.
    const bool at_end = !c.closed_path && goal->x == path_.back().x && goal->y == path_.back().y;
    const double kappa = std::fabs(at_end ? driven : *curvature);
    const double corner_sq = c.a_lat_max / std::max(kappa, c.kappa_eps);
    plan_sq = std::min(plan_sq, corner_sq + braking_sq);
    car_sq = std::min(car_sq, corner_sq + 2.0 * c.max_decel * ahead);
    const double turn = kPreviewStepM * driven;
    // The chord of the arc: sin(turn / 2) / (turn / 2) of its length.
    const double chord = kPreviewStepM * (1.0 - turn * turn / 24.0);
    x += chord * std::cos(yaw + turn / 2.0);
    y += chord * std::sin(yaw + turn / 2.0);
    yaw += turn;
    closest = closest_ahead(path_, closest, x, y, c.closed_path);
  }
  // The preview did not see the rest of the path, so the car must be able to
  // stop there.
  constexpr double kPreviewM = kPreviewSteps * kPreviewStepM;
  return {
    std::sqrt(std::min(plan_sq, 2.0 * c.max_decel * (kPreviewM - late))),
    std::sqrt(std::min(car_sq, 2.0 * c.max_decel * kPreviewM))};
}

PursuitCore::SpeedLimit PursuitCore::end_speed(std::size_t closest) const
{
  // With no delay, the car can stop in v^2 / (2 * max_decel). A car that starts
  // to brake late needs v * delay more. Solve that for v.
  const double braking = 2.0 * config_.max_decel * remaining_distance(path_, closest, x_, y_);
  const double lost = config_.max_decel * (dt_ + kSpeedDelayS);
  return {std::sqrt(lost * lost + braking) - lost, std::sqrt(braking)};
}

double PursuitCore::next_speed(std::size_t closest) const
{
  const auto & c = config_;
  auto limit = corner_speed(closest);
  limit = {std::max(c.v_min, limit.plan), std::max(c.v_min, limit.car)};
  if (!c.closed_path) {
    const auto end = end_speed(closest);
    limit = {std::min(limit.plan, end.plan), std::min(limit.car, end.car)};
  }
  double target = limit.plan;
  double decel = c.max_decel;
  if (speed_) {
    const double excess = *speed_ - limit.car - kExcessMarginMps;
    if (excess > 0.0) {
      target -= kExcessGain * excess;
      decel *= kExcessDecelFactor;
    }
    target = std::min(target, *speed_ + c.max_accel * kMaxLeadS);
  }
  const double dv = std::max(-decel * dt_, std::min(c.max_accel * dt_, target - previous_speed_));
  const double floor = c.closed_path ? c.v_min : 0.0;
  return std::max(floor, std::min(c.v_max, previous_speed_ + dv));
}

double PursuitCore::lateral_limit(double steer) const noexcept
{
  const auto & c = config_;
  const double v_cmd = previous_speed_;
  const double v = speed_ ? std::clamp(*speed_, v_cmd, rolling_speed_ * kSteerSpeedFactor) : v_cmd;
  // Multiply and do not divide, so that a car that stands still has no limit.
  const double lateral = kSteerLatFactor * c.a_lat_max;
  if (v * v * std::fabs(std::tan(steer)) <= lateral * c.wheelbase) {
    return steer;
  }
  return std::copysign(std::atan(lateral * c.wheelbase / (v * v)), steer);
}

std::optional<PursuitCommand> PursuitCore::tick(std::int64_t stamp_ns)
{
  const auto & c = config_;
  non_finite_input_ = {};
  if (teleop_) {
    // teleop_bridge commands the car (#438). Two controllers must never do it.
    return std::nullopt;
  }
  if (last_tick_ns_ && stamp_ns - *last_tick_ns_ > kMissionTimeoutNs) {
    resumed_ns_ = stamp_ns;
  }
  last_tick_ns_ = stamp_ns;
  if ((have_status_ || c.wait_for_mission) && !driving_) {
    return stop();
  }
  if (start_hold(stamp_ns)) {
    return stop();
  }
  if (status_stamp_ns_) {
    // If the clock jumps back, the time limit starts again.
    status_stamp_ns_ = std::min(*status_stamp_ns_, stamp_ns);
    if (stamp_ns - *status_stamp_ns_ > kMissionTimeoutNs) {
      return stop_in_gap();
    }
    if (resumed_ns_) {
      resumed_ns_ = std::min(*resumed_ns_, stamp_ns);
      if (stamp_ns - *resumed_ns_ < kResumeStopNs) {
        return stop_in_gap();
      }
      resumed_ns_.reset();
    }
  }
  if (inspection_) {
    // Never a path, also with cones in view: the car stands on supports.
    if (complete_ || !driving_since_ns_) {
      return stop();
    }
    return inspect(stamp_ns - *driving_since_ns_);
  }
  // The mission stays DRIVING past the finish, so completion is what brakes.
  const bool braking = complete_;

  if (path_.empty() || !have_odom_) {
    if (braking || !c.closed_path) {
      return stop_in_gap();
    }
    return std::nullopt;
  }
  if (!c.closed_path) {
    const double age = static_cast<double>(stamp_ns - path_stamp_ns_) * 1e-9;
    // A path from the future says nothing about its age, so it counts as old.
    if (age > c.path_timeout_sec || age < 0.0) {
      return stop_in_gap();
    }
  }
  // The stops above do not read the pose, the path points or the speed. From
  // here every step does, and std::min and std::max turn a NaN steering angle
  // into full left lock. With a bad value, send nothing, not a stop, so that
  // the command timeout in safety_node stops the car.
  non_finite_input_ = first_non_finite_input();
  if (!non_finite_input_.empty()) {
    return std::nullopt;
  }

  const std::size_t closest = closest_index(path_, x_, y_);
  lookahead_ = lookahead_at(closest);
  const auto goal = lookahead_from(path_, closest, x_, y_, yaw_, lookahead_, c.closed_path);
  if (!goal) {
    if (braking || !c.closed_path) {
      return stop_in_gap();
    }
    return std::nullopt;
  }

  const auto curvature_pp = arc_curvature(*goal, x_, y_, yaw_);
  if (!curvature_pp) {
    if (braking) {
      return stop();
    }
    return std::nullopt;
  }
  if (speed_) {
    // After a gap in the path, the last command is 0, but the car still rolls.
    // From 0, one missing path would brake it almost to a stop (#617).
    previous_speed_ = std::max(previous_speed_, std::min(resume_speed_, *speed_));
  }
  set_command(braking ? 0.0 : next_speed(closest));
  last_steering_ = lateral_limit(steering_angle(*curvature_pp));
  const double kappa = estimate_curvature(path_, goal->index, c.curvature_window, c.closed_path);
  return PursuitCommand{previous_speed_, last_steering_, PursuitTarget{goal->x, goal->y, kappa}};
}

}  // namespace lhr_control
