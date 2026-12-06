#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <span>

#include "lhr_skidpad_planner/skidpad_route.hpp"

namespace lhr_skidpad_planner
{

using Pose = lhr_mission_manager::Pose;

inline constexpr double kInnerConeRadius = lhr_mission_manager::kInnerRadius - 0.228 / 2.0;
inline constexpr double kOuterConeRadius = lhr_mission_manager::kOuterRadius + 0.228 / 2.0;
inline constexpr std::array<int, 4> kRingColors{0, 1, 1, 0};

struct FitConfig
{
  double fit_inlier_distance = 0.3;
  double fit_rms_limit = 0.15;
  std::int64_t fit_min_cones_per_circle = 6;
  double fit_min_arc_deg = 60.0;
  double fit_max_offset_m = 1.5;
  double fit_max_heading_deg = 10.0;
};

struct LayoutFit
{
  Pose pose;
  double rms;
  std::array<int, 2> support;
  std::array<int, 4> rings;
};

struct RadialResidual
{
  double residual;
  std::array<double, 3> jacobian;
};

struct RingMatch
{
  double residual;
  std::size_t ring;
};

RadialResidual layout_residual(const Pose & pose, Point point, std::size_t ring);
RingMatch nearest_ring(const Pose & pose, Point point);

std::optional<LayoutFit> fit_layout(
  std::span<const Point> points, const Pose & prior, const FitConfig & limits,
  std::optional<Pose> start = std::nullopt);

std::array<int, 2> color_check(
  const Pose & pose, std::span<const Point> points, std::span<const int> colors,
  double inlier_distance);

}  // namespace lhr_skidpad_planner
