#include "lhr_control/pursuit.hpp"

#include <algorithm>
#include <cfloat>
#include <cmath>
#include <stdexcept>
#include <string>

namespace lhr_control
{
namespace
{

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
  std::optional<Lookahead> last_forward;
  for (std::size_t j = 0; j < count; ++j) {
    const std::size_t k = closest + j;
    const std::size_t index = k < n ? k : k - n;
    const auto [px, py] = path[index];
    const double dx = px - x;
    const double dy = py - y;
    if (!closed && dx * cos_yaw + dy * sin_yaw <= 0.1) {
      continue;
    }
    last_forward = Lookahead{index, px, py};
    if (dx * dx + dy * dy >= ld_sq) {
      return last_forward;
    }
  }
  if (!closed) {
    return last_forward;
  }
  const std::size_t index = (closest + n / 2) % n;
  return Lookahead{index, path[index].x, path[index].y};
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

void PursuitCore::odom(double x, double y, double qx, double qy, double qz, double qw) noexcept
{
  x_ = x;
  y_ = y;
  yaw_ = yaw_from_quaternion(qx, qy, qz, qw);
  // Check the quaternion too: an infinite component can give a finite yaw.
  pose_finite_ = std::isfinite(x) && std::isfinite(y) && std::isfinite(qx) && std::isfinite(qy) &&
                 std::isfinite(qz) && std::isfinite(qw) && std::isfinite(yaw_);
  have_odom_ = true;
}

void PursuitCore::mission_status(std::string_view status) noexcept
{
  have_status_ = !status.empty();
  driving_ = status == "DRIVING";
}

void PursuitCore::mission_complete(bool complete) noexcept { complete_ = complete; }

PursuitCommand PursuitCore::stop() noexcept
{
  previous_speed_ = 0.0;
  // The car still rolls after a stop. In a corner, straight wheels would take
  // it over the outside cones (#606).
  return {0.0, last_steering_, std::nullopt};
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

std::optional<PursuitCommand> PursuitCore::tick(std::int64_t stamp_ns)
{
  const auto & c = config_;
  non_finite_input_ = {};
  if ((have_status_ || c.wait_for_mission) && !driving_) {
    return stop();
  }
  // The mission stays DRIVING past the finish, so completion is what brakes.
  const bool braking = complete_;

  if (path_.empty() || !have_odom_) {
    if (braking || !c.closed_path) {
      return stop();
    }
    return std::nullopt;
  }
  if (!c.closed_path) {
    const double age = static_cast<double>(stamp_ns - path_stamp_ns_) * 1e-9;
    // A path from the future says nothing about its age, so it counts as old.
    if (age > c.path_timeout_sec || age < 0.0) {
      return stop();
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

  // Shorten the lookahead on tight turns, to cut corners less.
  const std::size_t closest = closest_index(path_, x_, y_);
  const double kappa_near =
    std::fabs(estimate_curvature(path_, closest, c.curvature_window, c.closed_path));
  lookahead_ = std::max(
    c.lookahead_min,
    std::min(c.lookahead_dist, c.lookahead_dist - c.lookahead_curvature_gain * kappa_near));

  const auto goal = lookahead_from(path_, closest, x_, y_, yaw_, lookahead_, c.closed_path);
  if (!goal) {
    if (braking || !c.closed_path) {
      return stop();
    }
    return std::nullopt;
  }

  const double dx = goal->x - x_;
  const double dy = goal->y - y_;
  const double cos_yaw = std::cos(-yaw_);
  const double sin_yaw = std::sin(-yaw_);
  const double local_x = cos_yaw * dx - sin_yaw * dy;
  const double local_y = sin_yaw * dx + cos_yaw * dy;
  const double ld_sq = local_x * local_x + local_y * local_y;
  if (ld_sq < 1e-6) {
    if (braking) {
      return stop();
    }
    return std::nullopt;
  }
  const double curvature_pp = 2.0 * local_y / ld_sq;
  const double steer =
    std::max(-c.max_steer, std::min(c.max_steer, std::atan(curvature_pp * c.wheelbase)));

  const double kappa = estimate_curvature(path_, goal->index, c.curvature_window, c.closed_path);
  double v_cmd = 0.0;
  if (!braking) {
    double v_des = std::sqrt(c.a_lat_max / std::max(std::fabs(kappa), c.kappa_eps));
    v_des = std::max(c.v_min, std::min(c.v_max, v_des));
    if (!c.closed_path) {
      const double remaining = remaining_distance(path_, closest, x_, y_);
      v_des = std::min(v_des, std::sqrt(2.0 * c.max_decel * remaining));
    }
    const double dv =
      std::max(-c.max_decel * dt_, std::min(c.max_accel * dt_, v_des - previous_speed_));
    const double floor = c.closed_path ? c.v_min : 0.0;
    v_cmd = std::max(floor, std::min(c.v_max, previous_speed_ + dv));
  }
  previous_speed_ = v_cmd;
  last_steering_ = steer;
  return PursuitCommand{v_cmd, steer, PursuitTarget{goal->x, goal->y, kappa}};
}

}  // namespace lhr_control
