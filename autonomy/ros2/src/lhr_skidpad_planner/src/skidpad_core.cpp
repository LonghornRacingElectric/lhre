#include "lhr_skidpad_planner/skidpad_core.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <iomanip>
#include <iterator>
#include <locale>
#include <numbers>
#include <sstream>
#include <stdexcept>
#include <utility>

namespace lhr_skidpad_planner
{
namespace
{

constexpr double kRadiansPerDegree = std::numbers::pi / 180.0;
constexpr double kStagingM = 15.0;  // DD.4.3: the foremost part stages 15 m before the line
// Camera colors reject a fit only on clear evidence against it.
constexpr int kColorRejectMin = 3;
// The states of the mission manager that change what this core does.
constexpr std::string_view kOff = "OFF";
constexpr std::string_view kReady = "READY";

double distance(const Pose & a, const Pose & b) { return std::hypot(a.x - b.x, a.y - b.y); }

}  // namespace

Point from_layout(Point point, const Pose & layout)
{
  const double c = std::cos(layout.yaw);
  const double s = std::sin(layout.yaw);
  return {layout.x + c * point.x - s * point.y, layout.y + s * point.x + c * point.y};
}

SkidpadCore::SkidpadCore(const PlannerConfig & config) : config_(config)
{
  const std::array limits{
    config.fit_inlier_distance, config.fit_rms_limit,       config.fit_min_arc_deg,
    config.fit_max_offset_m,    config.fit_max_heading_deg, config.fit_stable_m,
    config.fit_range_m,         config.refit_max_step_m,    config.refit_max_step_deg,
    config.refit_gain,          config.route_ahead_m,       config.exit_distance_m,
    config.max_cte_m,           config.odom_timeout_s};
  if (
    config.fit_stable_frames <= 0 || config.fit_min_cones_per_circle <= 0 ||
    std::ranges::any_of(limits, [](double v) { return !std::isfinite(v) || v <= 0.0; })) {
    throw std::invalid_argument("skidpad planner limits must be positive and finite");
  }
  if (config.refit_gain > 1.0 || config.fit_min_cones_per_circle < 3) {
    throw std::invalid_argument(
      "refit_gain must be at most 1, fit_min_cones_per_circle at least 3");
  }
}

void SkidpadCore::odom(const Pose & pose, double now)
{
  if (!std::isfinite(pose.x) || !std::isfinite(pose.y) || !std::isfinite(pose.yaw)) {
    return;
  }
  pose_ = pose;
  odom_time_ = now;
}

void SkidpadCore::mission(std::string_view state)
{
  // The mission manager starts its lap count again on a reset, and a new mission manager has
  // no count. Both give this step, so the route and the count always start together.
  if (state == kOff && mission_ != kOff) {
    start_again();
  }
  mission_ = state;
}

void SkidpadCore::start_again()
{
  SkidpadCore fresh(config_);
  fresh.pose_ = pose_;
  fresh.odom_time_ = odom_time_;
  fresh.color_points_ = std::move(color_points_);
  fresh.colors_ = std::move(colors_);
  fresh.mission_ = std::move(mission_);
  *this = std::move(fresh);
}

void SkidpadCore::colors(std::span<const Point> points, std::span<const int> colors)
{
  if (points.size() != colors.size()) {
    throw std::invalid_argument("Each skidpad color needs a point.");
  }
  color_points_.assign(points.begin(), points.end());
  colors_.assign(colors.begin(), colors.end());
}

std::optional<Pose> SkidpadCore::cones(std::span<const Point> points)
{
  if (!pose_ || !fault_.empty()) {
    return std::nullopt;
  }
  std::vector<Point> near;
  near.reserve(points.size());
  std::ranges::copy_if(points, std::back_inserter(near), [this](Point p) {
    return std::hypot(p.x - pose_->x, p.y - pose_->y) <= config_.fit_range_m;
  });
  if (layout_ && mission_ != kOff) {
    return refit(near, *layout_);
  }
  if (!mission_.empty() && mission_ != kOff && mission_ != kReady) {
    // A layout that comes after the go would start the car when nobody expects it.
    why_ = "no layout before " + mission_;
    return std::nullopt;
  }
  return acquire(near, *pose_);
}

std::optional<Pose> SkidpadCore::acquire(std::span<const Point> points, const Pose & car)
{
  // In OFF the crew can still push the car, so each cone map must prove the layout again.
  layout_.reset();
  route_.reset();
  const double ahead = kStagingM + config_.nose_m;
  const auto fit = find_layout(points, car, ahead, config_);
  if (!fit) {
    stable_ = 0;
    candidate_.reset();
    why_ = "no fit from " + std::to_string(points.size()) + " cones in range";
    return std::nullopt;
  }
  const Pose place = lhr_mission_manager::to_layout(car, fit->pose);
  if (auto error = staging_error(place); !error.empty()) {
    stable_ = 0;
    candidate_.reset();
    why_ = std::move(error);
    return std::nullopt;
  }
  const bool steady =
    candidate_ && distance(fit->pose, *candidate_) <= config_.fit_stable_m &&
    std::abs(lhr_mission_manager::wrap(fit->pose.yaw - candidate_->yaw)) <= kRadiansPerDegree &&
    distance(car, staged_) <= config_.fit_stable_m;
  if (!steady) {
    stable_ = 0;
    staged_ = car;
  }
  ++stable_;
  candidate_ = fit->pose;
  fit_ = fit;
  color_counts_ = color_check(fit->pose, color_points_, colors_, config_.fit_inlier_distance);
  const auto [agree, disagree] = color_counts_;
  if (disagree >= kColorRejectMin && disagree > agree) {
    stable_ = 0;
    why_ = "camera colors disagree with the fit (" + std::to_string(agree) + " agree, " +
           std::to_string(disagree) + " not)";
    return std::nullopt;
  }
  if (stable_ < config_.fit_stable_frames) {
    why_ = "fit steady for " + std::to_string(stable_) + " frames";
    return std::nullopt;
  }
  try {
    route_.emplace(place.y - 1.0, config_.exit_distance_m, config_.max_cte_m);
  } catch (const std::logic_error & error) {
    // Only limits far above the defaults get here.
    why_ = error.what();
    return std::nullopt;
  }
  layout_ = fit->pose;
  return layout_;
}

std::string SkidpadCore::staging_error(const Pose & car) const
{
  // The rule is for the foremost point of the car. A car that points out of the lane has its
  // nose nearer to the cones than its base_link.
  const double turn = lhr_mission_manager::wrap(car.yaw - std::numbers::pi / 2.0);
  const double right = car.x - config_.nose_m * std::sin(turn);
  const double front = car.y + config_.nose_m * std::cos(turn) + kStagingM;
  const double turn_deg = turn / kRadiansPerDegree;
  if (
    std::hypot(right, front) <= config_.fit_max_offset_m &&
    std::max(std::abs(right), std::abs(car.x)) <= config_.max_cte_m &&
    std::abs(turn_deg) <= config_.fit_max_heading_deg) {
    return {};
  }
  std::ostringstream out;
  out.imbue(std::locale::classic());
  out << std::fixed << std::setprecision(1) << "the car is not at the staging spot: turned "
      << std::abs(turn_deg) << " degrees to the " << (turn > 0.0 ? "left" : "right")
      << ", its nose is " << std::abs(right) << " m too far " << (right > 0.0 ? "right" : "left")
      << " and " << std::abs(front) << " m too far " << (front > 0.0 ? "forward" : "back");
  return out.str();
}

std::optional<Pose> SkidpadCore::refit(std::span<const Point> points, Pose previous)
{
  auto limits = static_cast<const FitConfig &>(config_);
  limits.fit_max_offset_m = config_.refit_max_step_m;
  limits.fit_max_heading_deg = config_.refit_max_step_deg;
  const auto fit = fit_layout(points, previous, limits);
  if (!fit) {
    return std::nullopt;
  }
  const double gain = config_.refit_gain;
  layout_ = Pose{
    previous.x + gain * (fit->pose.x - previous.x), previous.y + gain * (fit->pose.y - previous.y),
    previous.yaw + gain * lhr_mission_manager::wrap(fit->pose.yaw - previous.yaw)};
  fit_ = fit;
  ++refits_;
  correction_ = distance(fit->pose, previous);
  return layout_;
}

Tick SkidpadCore::tick(double now)
{
  std::vector<Point> path;
  // Odometry from the future says nothing about its age, so it counts as old.
  const double odom_age = now - odom_time_;
  const bool fresh = pose_ && odom_age >= 0.0 && odom_age <= config_.odom_timeout_s;
  bool new_fault = false;
  if (route_ && layout_ && fresh && fault_.empty()) {
    const Pose layout = *layout_;
    route_->update(lhr_mission_manager::to_layout(*pose_, layout));
    std::string problem = route_->fault();
    if (problem.empty() && mission_ == kReady && route_->laps().started()) {
      // The mission manager counts from the go, so its count would be one lap behind the route.
      problem = "the car crossed the timing line before the go";
    }
    if (!problem.empty() && mission_ == kOff) {
      // The crew moved the car. That is no fault, and in OFF no reset would clear one.
      start_again();
      why_ = "the car moved after the fit";
    } else if (!problem.empty()) {
      fault_ = std::move(problem);
      new_fault = true;
    } else {
      const auto window = route_->window(config_.route_ahead_m);
      path.reserve(window.size());
      for (const Point point : window) {
        path.push_back(from_layout(point, layout));
      }
    }
  }
  std::string_view phase = "WAIT";
  if (!fault_.empty()) {
    phase = "FAULT";
  } else if (route_) {
    phase = route_->done() ? "DONE" : route_->label();
  } else if (pose_) {
    phase = "ACQUIRE";
  }
  const bool phase_changed = phase != phase_;
  phase_ = phase;
  return {std::move(path), !fault_.empty(), status(phase), phase_changed, new_fault};
}

std::string SkidpadCore::status(std::string_view phase) const
{
  std::ostringstream out;
  out.imbue(std::locale::classic());
  out << std::fixed << std::setprecision(4);
  out << "{\"phase\": " << std::quoted(phase) << ", \"stable_frames\": " << stable_
      << ", \"colors_agree\": " << color_counts_[0] << ", \"colors_disagree\": " << color_counts_[1]
      << ", \"refits\": " << refits_ << ", \"last_correction_m\": " << correction_;
  if (!fault_.empty()) {
    out << ", \"fault\": " << std::quoted(fault_);
  } else if (!route_) {
    out << ", \"waiting\": " << std::quoted(why_);
  }
  if (fit_) {
    const auto [left, right] = fit_->support;
    const auto [a, b, c, d] = fit_->rings;
    out << ", \"rms_m\": " << fit_->rms << ", \"support\": [" << left << ", " << right
        << "], \"rings\": [" << a << ", " << b << ", " << c << ", " << d << "]";
  }
  if (layout_) {
    out << ", \"layout\": [" << layout_->x << ", " << layout_->y << ", " << layout_->yaw << "]";
  }
  if (route_) {
    out << ", \"segment\": " << std::quoted(route_->label()) << ", \"laps\": [";
    std::string_view separator;
    for (const auto lap : route_->laps().laps()) {
      out << separator << std::quoted(lap);
      separator = ", ";
    }
    out << "], \"progress_m\": " << std::setprecision(2) << route_->progress() << ", \"cte_m\": ";
    if (std::isinf(route_->cte())) {
      out << "Infinity";
    } else {
      out << std::setprecision(3) << route_->cte();
    }
  }
  out << '}';
  return out.str();
}

std::optional<std::string> SkidpadCore::report() const
{
  if (!route_ && fault_.empty() && pose_) {
    return why_;
  }
  return std::nullopt;
}

}  // namespace lhr_skidpad_planner
