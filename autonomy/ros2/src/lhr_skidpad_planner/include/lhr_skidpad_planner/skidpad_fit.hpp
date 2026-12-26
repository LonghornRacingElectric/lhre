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

// The cone bases stand on the lane lines, outside the path, so a cone center is half
// of its 0.228 m base off the line.
inline constexpr double kInnerConeRadius = lhr_mission_manager::kInnerRadius - 0.228 / 2.0;
inline constexpr double kOuterConeRadius = lhr_mission_manager::kOuterRadius + 0.228 / 2.0;
// A ring index is 2 * circle + ring. Circle 0 is the left one and 1 the right one.
// Ring 0 is the inner one and 1 the outer one.
// This is the cone color of each ring: 0 is blue and 1 is yellow.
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
  std::array<int, 2> support;  // cones on each circle
  std::array<int, 4> rings;    // cones on each ring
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

// The distance from a cone to one ring, and its analytic derivative by x, y and yaw.
RadialResidual layout_residual(const Pose & pose, Point point, std::size_t ring);
// The signed distance to the nearest ring, and the index of that ring.
RingMatch nearest_ring(const Pose & pose, Point point);

// Fit the rules layout to cone positions, from a layout that is almost correct. The fit gives
// each cone to the nearest of the four rings, solves for the rigid layout pose, drops the
// cones that do not fit and solves again until the assignment is steady.
//
// Color has no part in the fit. A LiDAR side label means nothing on a circle, and from
// staging the camera sees too few cones for its colors to be a condition. The camera
// colors are a separate check, color_check().
//
// The result stays within fit_max_offset_m and fit_max_heading_deg of `prior`.
std::optional<LayoutFit> fit_layout(
  std::span<const Point> points, const Pose & prior, const FitConfig & limits);

// Find the rules layout in front of a parked car. The car stages at a known spot (DD.4.3), so
// the layout is `ahead` meters in front of it, to within how well the car was staged.
//
// The layout is far from the car, so a small error of the car's heading moves the expected
// layout far to the side: 0.3 m for each degree. One fit from there can stop at a wrong
// layout or at none. So this function fits from many headings, up to twice
// fit_max_heading_deg to each side, and takes the layout that holds the most cones.
//
// It does not compare the result with the limits of the staging. The caller does that at the
// car, where a heading error moves nothing.
std::optional<LayoutFit> find_layout(
  std::span<const Point> points, const Pose & car, double ahead, const FitConfig & limits);

// Count the camera colors that agree and disagree with the fitted rings. Only a cone
// within inlier_distance of a ring counts, because an orange lane cone has no ring color.
std::array<int, 2> color_check(
  const Pose & pose, std::span<const Point> points, std::span<const int> colors,
  double inlier_distance);

}  // namespace lhr_skidpad_planner
