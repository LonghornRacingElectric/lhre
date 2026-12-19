#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <vector>

#include "lhr_skidpad_planner/skidpad_fit.hpp"

namespace lhr_skidpad_planner
{

struct PlannerConfig : FitConfig
{
  int64_t fit_stable_frames = 5;
  double fit_stable_m = 0.1;
  double fit_range_m = 20.0;
  double refit_max_step_m = 0.3;
  double refit_max_step_deg = 2.0;
  double refit_gain = 0.3;
  double route_ahead_m = 10.0;
  double exit_distance_m = 15.0;
  double max_cte_m = 1.0;
  double odom_timeout_s = 0.5;
  double nose_m = 0.0;
};

struct Tick
{
  std::vector<Point> path;
  bool emergency;
  std::string status_json;
  bool phase_changed;
  bool new_fault;
};

Point from_layout(Point point, const Pose & layout);

class SkidpadCore
{
public:
  explicit SkidpadCore(const PlannerConfig & config);
  void odom(const Pose & pose, double now);
  void colors(std::span<const Point> points, std::span<const int> colors);
  std::optional<Pose> cones(std::span<const Point> points);
  Tick tick(double now);
  std::optional<std::string> report() const;
  const std::string & fault() const { return fault_; }

private:
  std::optional<Pose> acquire(std::span<const Point> points, const Pose & prior);
  std::optional<Pose> refit(std::span<const Point> points, Pose previous);
  std::string status(std::string_view phase) const;

  PlannerConfig config_;
  Pose pose_{};
  double odom_time_ = 0.0;
  std::optional<Pose> prior_;
  std::optional<Pose> candidate_;
  int64_t stable_ = 0;
  std::optional<LayoutFit> fit_;
  std::vector<Point> color_points_;
  std::vector<int> colors_;
  std::array<int, 2> color_counts_{};
  std::optional<Pose> layout_;
  std::optional<SkidpadRoute> route_;
  std::string fault_;
  int64_t refits_ = 0;
  double correction_ = 0.0;
  std::string_view phase_;
  std::string why_;
};

}  // namespace lhr_skidpad_planner
