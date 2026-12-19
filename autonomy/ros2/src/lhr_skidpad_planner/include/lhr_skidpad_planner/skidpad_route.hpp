#pragma once

#include <array>
#include <cstddef>
#include <span>
#include <string>
#include <string_view>
#include <vector>

#include "lhr_mission_manager/skidpad_laps.hpp"

namespace lhr_skidpad_planner
{

inline constexpr double kMidRadius =
  (lhr_mission_manager::kInnerRadius + lhr_mission_manager::kOuterRadius) / 2.0;
inline constexpr double kCenterSeparation = 2.0 * kMidRadius;

struct Point
{
  double x;
  double y;
};

// The timing line advances the segment because repeated laps share coordinates.
class SkidpadRoute
{
public:
  SkidpadRoute(double start_y, double end_y, double max_cte, double spacing = 0.2);

  void update(const lhr_mission_manager::Pose & pose);

  // The view remains valid until this route is moved or destroyed.
  std::span<const Point> window(double ahead, double behind = 0.5) const;
  std::string_view label() const { return kSegments[segment_]; }
  bool done() const;
  const lhr_mission_manager::SkidpadLaps & laps() const { return laps_; }
  double progress() const { return progress_; }
  double cte() const { return cte_; }
  const std::string & fault() const { return fault_; }

private:
  static constexpr std::array<std::string_view, 6> kSegments{"ENTRY",  "RIGHT_1", "RIGHT_2",
                                                             "LEFT_1", "LEFT_2",  "EXIT"};

  void append(Point point);

  std::vector<Point> points_;
  std::vector<double> arc_;
  std::array<double, kSegments.size()> ends_{};
  lhr_mission_manager::SkidpadLaps laps_;
  double max_cte_;
  std::size_t segment_ = 0;
  double progress_ = 0.0;
  double cte_ = 0.0;
  std::string fault_;
};

}  // namespace lhr_skidpad_planner
