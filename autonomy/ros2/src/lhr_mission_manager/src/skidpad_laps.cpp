#include "lhr_mission_manager/skidpad_laps.hpp"

#include <algorithm>
#include <cmath>
#include <string>

namespace lhr_mission_manager
{

double wrap(double angle) { return std::atan2(std::sin(angle), std::cos(angle)); }

Pose to_layout(const Pose & pose, const Pose & layout)
{
  const double c = std::cos(layout.yaw);
  const double s = std::sin(layout.yaw);
  const double dx = pose.x - layout.x;
  const double dy = pose.y - layout.y;
  return Pose{c * dx + s * dy, -s * dx + c * dy, wrap(pose.yaw - layout.yaw)};
}

SkidpadLaps::SkidpadLaps(double gate_half_width, double max_heading_error)
: gate_half_width_(gate_half_width), max_heading_error_(max_heading_error)
{
}

bool SkidpadLaps::complete() const
{
  return failed_.empty() && std::ranges::equal(laps_, kLapSequence);
}

std::optional<std::string_view> SkidpadLaps::update(double x, double y, double yaw)
{
  if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(yaw)) {
    return std::nullopt;
  }
  std::optional<std::string_view> event;
  if (last_) {
    const Pose last = *last_;
    turn_ += wrap(yaw - last.yaw);
    if (last.y < 0.0 && 0.0 <= y) {
      const double cx = last.x + (x - last.x) * -last.y / (y - last.y);
      if (
        std::abs(cx) <= gate_half_width_ &&
        std::abs(wrap(yaw - std::numbers::pi / 2.0)) <= max_heading_error_) {
        event = cross();
      }
    }
  }
  last_ = Pose{x, y, yaw};
  return event;
}

std::optional<std::string_view> SkidpadLaps::cross()
{
  if (!started_) {
    started_ = true;
    turn_ = 0.0;
    return kStart;
  }
  if (std::abs(turn_) < 1.5 * std::numbers::pi || !failed_.empty() || complete()) {
    return std::nullopt;
  }
  const std::string_view lap = turn_ < 0.0 ? kRight : kLeft;
  turn_ = 0.0;
  // Never past the end: four laps in order are complete, any other four
  // have failed, and both return above.
  const std::string_view expected = kLapSequence.at(laps_.size());
  laps_.push_back(lap);
  if (lap != expected) {
    failed_ = "lap " + std::to_string(laps_.size()) + " went " + std::string(lap) +
              ", the sequence needs " + std::string(expected);
  }
  return lap;
}

}  // namespace lhr_mission_manager
