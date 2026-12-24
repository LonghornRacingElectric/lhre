#include "lhr_mission_manager/autocross_lap.hpp"

#include <cmath>
#include <stdexcept>

namespace lhr_mission_manager
{

AutocrossLap::AutocrossLap(double finish_m) : finish_m_(finish_m)
{
  // No pose is ever past a NaN, so the car would not stop.
  if (std::isnan(finish_m) || finish_m < 0.0 || finish_m > kAutocrossFinishLimitM) {
    throw std::invalid_argument("autocross_finish_m must be from 0 to 30 m");
  }
}

std::optional<AutocrossLap::End> AutocrossLap::update(const Pose & pose)
{
  if (!start_) {
    start_ = pose;
    last_ = pose;
    return std::nullopt;
  }
  const double dx = pose.x - last_.x;
  const double dy = pose.y - last_.y;
  if (std::hypot(dx, dy) <= kMaxStepM) {
    travel_ += dx * std::cos(pose.yaw) + dy * std::sin(pose.yaw);
  }
  turn_ += wrap(pose.yaw - last_.yaw);
  const double last_ahead = place_.x;
  place_ = to_layout(pose, *start_);
  last_ = pose;
  if (end_) {
    return std::nullopt;
  }
  const bool past = past_finish();
  if (crossed_ && past) {
    end_ = End::FINISH;
  } else if (travel_ >= kMaxTravelM) {
    end_ = End::NO_FINISH;
  }
  crossed_ = past && last_ahead <= finish_m_ + kDepthM;
  return end_;
}

bool AutocrossLap::past_finish() const
{
  constexpr double kFullTurn = 2.0 * std::numbers::pi;
  return travel_ >= kMinTravelM && place_.x >= finish_m_ && std::abs(place_.y) <= kHalfWidthM &&
         std::abs(std::abs(turn_) - kFullTurn) <= kMaxTurnError;
}

}  // namespace lhr_mission_manager
