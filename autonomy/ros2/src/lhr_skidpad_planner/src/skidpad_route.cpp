#include "lhr_skidpad_planner/skidpad_route.hpp"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <limits>
#include <locale>
#include <numbers>
#include <sstream>
#include <stdexcept>

namespace lhr_skidpad_planner
{
namespace
{

// How far past the end of a segment the search may look before the timing line has
// moved the car to the next segment.
constexpr double kLookPastM = 1.5;
// How far past that end the car may get without the crossing before it counts as lost.
constexpr double kMissedLineM = 1.0;

int intervals(double length, double spacing)
{
  const double count = std::max(1.0, std::ceil(length / spacing));
  if (count > std::numeric_limits<int>::max()) {
    throw std::length_error("Too many points in the skidpad route.");
  }
  return static_cast<int>(count);
}

}  // namespace

SkidpadRoute::SkidpadRoute(double start_y, double end_y, double max_cte, double spacing)
: max_cte_(max_cte)
{
  if (
    !std::isfinite(start_y) || !std::isfinite(end_y) || !std::isfinite(spacing) || start_y >= 0.0 ||
    end_y <= 0.0 || spacing <= 0.0 || spacing > 1.0) {
    throw std::invalid_argument("route needs start_y < 0 < end_y and a spacing in (0, 1] m");
  }

  const auto straight = [this, spacing](double y0, double y1) {
    const int count = intervals(y1 - y0, spacing);
    for (int i = 0; i < count; ++i) {
      append({0.0, y0 + (y1 - y0) * (i + 1) / count});
    }
  };

  append({0.0, start_y});
  straight(start_y, 0.0);
  ends_.front() = arc_.back();

  const int count = intervals(2.0 * std::numbers::pi * kMidRadius, spacing);
  const double angle_step = 2.0 * std::numbers::pi / count;
  for (std::size_t lap = 0; lap < lhr_mission_manager::kLapSequence.size(); ++lap) {
    const bool right = lhr_mission_manager::kLapSequence[lap] == lhr_mission_manager::kRight;
    const double cx = right ? kCenterSeparation / 2.0 : -kCenterSeparation / 2.0;
    for (int i = 0; i < count; ++i) {
      const double angle = right ? std::numbers::pi - angle_step * (i + 1) : angle_step * (i + 1);
      append({cx + kMidRadius * std::cos(angle), kMidRadius * std::sin(angle)});
    }
    ends_[lap + 1] = arc_.back();
  }

  straight(0.0, end_y);
  ends_.back() = arc_.back();
}

void SkidpadRoute::append(Point point)
{
  arc_.push_back(
    points_.empty()
      ? 0.0
      : arc_.back() + std::hypot(point.x - points_.back().x, point.y - points_.back().y));
  points_.push_back(point);
}

bool SkidpadRoute::done() const
{
  return segment_ == kSegments.size() - 1 && progress_ >= arc_.back() - 0.3;
}

void SkidpadRoute::update(const lhr_mission_manager::Pose & pose)
{
  if (!fault_.empty()) {
    return;
  }
  if (laps_.update(pose.x, pose.y, pose.yaw) && segment_ < kSegments.size() - 1) {
    progress_ = std::max(progress_, ends_[segment_]);
    ++segment_;
  }
  if (!laps_.failed().empty()) {
    fault_ = laps_.failed();
    return;
  }

  const double low = progress_ - 1.0;
  const double high = std::min(progress_ + 3.0, ends_[segment_] + kLookPastM);
  const auto first = std::lower_bound(arc_.begin() + 1, arc_.end(), low) - arc_.begin() - 1;
  const auto last = std::upper_bound(arc_.begin(), arc_.end() - 1, high) - arc_.begin();
  if (first >= last) {
    fault_ = "no route segment near the car";
    return;
  }

  const double heading_x = std::cos(pose.yaw);
  const double heading_y = std::sin(pose.yaw);
  double best_distance = std::numeric_limits<double>::infinity();
  double best_progress = progress_;
  for (auto i = static_cast<std::size_t>(first); i < static_cast<std::size_t>(last); ++i) {
    const Point a = points_[i];
    const double dx = points_[i + 1].x - a.x;
    const double dy = points_[i + 1].y - a.y;
    if (dx * heading_x + dy * heading_y <= 0.0) {
      // The car is never on a piece of the route that points against it.
      continue;
    }
    const double fraction =
      std::clamp(((pose.x - a.x) * dx + (pose.y - a.y) * dy) / (dx * dx + dy * dy), 0.0, 1.0);
    const double distance = std::hypot(a.x + fraction * dx - pose.x, a.y + fraction * dy - pose.y);
    if (distance < best_distance) {
      best_distance = distance;
      best_progress = arc_[i] + fraction * (arc_[i + 1] - arc_[i]);
    }
  }

  cte_ = best_distance;
  if (!std::isfinite(cte_) || cte_ > max_cte_) {
    std::ostringstream message;
    message.imbue(std::locale::classic());
    message << std::fixed << std::setprecision(2) << cte_ << " m off the route on " << label();
    fault_ = message.str();
    return;
  }

  progress_ = std::max(progress_, best_progress);
  if (segment_ < kSegments.size() - 1 && progress_ > ends_[segment_] + kMissedLineM) {
    fault_ = "passed the timing line on " + std::string(label()) + " without a lap";
  }
}

std::span<const Point> SkidpadRoute::window(double ahead, double behind) const
{
  const auto first = std::lower_bound(arc_.begin(), arc_.end(), progress_ - behind);
  const auto last = std::upper_bound(first, arc_.end(), progress_ + ahead);
  return std::span(points_).subspan(
    static_cast<std::size_t>(first - arc_.begin()), static_cast<std::size_t>(last - first));
}

}  // namespace lhr_skidpad_planner
