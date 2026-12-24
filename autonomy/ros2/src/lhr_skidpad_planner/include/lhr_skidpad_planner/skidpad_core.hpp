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

// The node's parameters. Its README says what each one does.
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
  // Not a parameter: the car's foremost point ahead of base_link, from the vehicle files.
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

// Fit the rules layout from staging, then drive its ordered route.
//
// The layout comes from geometry, not from color. The car's first pose and the DD.4.3
// staging distance give a prior, and the fit moves it onto the cones that the LiDAR
// sees while the car is parked. The path stays empty until the fit is steady, so the
// mission manager stays OFF and the car does not move. After that the core gives the
// layout pose, which the mission manager counts the laps on, and the part of the route
// ahead of the car.
//
// Driving needs no cones. While they keep coming, the core refits the layout in small
// steps, so that a drift in the map shows. A fault is latched and gives an emergency.
class SkidpadCore
{
public:
  explicit SkidpadCore(const PlannerConfig & config);
  void odom(const Pose & pose, double now);
  void colors(std::span<const Point> points, std::span<const int> colors);
  // Take one cone map. Returns the layout if this map set or moved it.
  std::optional<Pose> cones(std::span<const Point> points);
  Tick tick(double now);
  // What the acquisition still waits for, or nullopt if it does not wait.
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
