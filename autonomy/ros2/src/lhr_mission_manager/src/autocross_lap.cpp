#include "lhr_mission_manager/autocross_lap.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace lhr_mission_manager
{

namespace
{

constexpr double kFullTurn = 2.0 * std::numbers::pi;
// One place on the way for each meter gives the drift to some centimeters.
constexpr double kWayStepM = 1.0;

std::vector<StartCones::Point> in_frame(
  const std::vector<StartCones::Point> & points, const Pose & frame)
{
  std::vector<StartCones::Point> result;
  result.reserve(points.size());
  for (const auto & point : points) {
    const Pose local = to_layout({point[0], point[1], frame.yaw}, frame);
    result.push_back({local.x, local.y});
  }
  return result;
}

// Where the start pose is, if the car is at a pose and has this place in the
// frame of the start.
Pose start_from(const Pose & pose, const Pose & place)
{
  const double yaw = wrap(pose.yaw - place.yaw);
  const double c = std::cos(yaw);
  const double s = std::sin(yaw);
  return {pose.x - c * place.x + s * place.y, pose.y - s * place.x - c * place.y, yaw};
}

double distance(const Pose & a, const Pose & b) { return std::hypot(a.x - b.x, a.y - b.y); }

}  // namespace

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
    way_.push_back({});
    return std::nullopt;
  }
  const double dx = pose.x - last_.x;
  const double dy = pose.y - last_.y;
  if (std::hypot(dx, dy) <= kMaxStepM) {
    travel_ += dx * std::cos(pose.yaw) + dy * std::sin(pose.yaw);
  }
  turn_ += wrap(pose.yaw - last_.yaw);
  const double last_ahead = place_.x;
  place_ = to_layout(pose, found_start_.value_or(*start_));
  last_ = pose;
  if (end_) {
    return std::nullopt;
  }
  ++time_;
  const Pose here = to_layout(pose, *start_);
  if (std::hypot(here.x - way_.back().x, here.y - way_.back().y) >= kWayStepM) {
    way_.push_back({time_, here.x, here.y});
  }
  const bool past = past_finish();
  if (crossed_ && past && !due_at_) {
    due_at_ = travel_;
  }
  // Never search past the last line that the car can stop after.
  const double search =
    can_find_start() ? std::min(kSearchM, kAutocrossFinishLimitM - finish_m_) : 0.0;
  if (due_at_ && travel_ >= *due_at_ + search) {
    end_ = End::FINISH;
  } else if (travel_ >= kMaxTravelM) {
    end_ = End::NO_FINISH;
  }
  // The cones can find the start when the car is already past the finish.
  crossed_ = past && (found_start_ || last_ahead <= finish_m_ + kDepthM);
  return end_;
}

void AutocrossLap::see(const std::vector<StartCones::Point> & cones)
{
  if (!start_ || end_) {
    return;
  }
  if (travel_ < kLearnM) {
    start_cones_.learn(in_frame(cones, *start_));
    return;
  }
  if (travel_ < kMinTravelM || !can_find_start()) {
    return;
  }
  const auto place = start_cones_.find(in_frame(cones, last_));
  if (!place) {
    return;
  }
  if (!explained(*start_, *place)) {
    ++look_alikes_;
    return;
  }
  const Pose start = start_from(last_, *place);
  seen_in_a_row_ =
    seen_start_ && distance(start, *seen_start_) <= kSameStartM ? seen_in_a_row_ + 1 : 1;
  seen_start_ = start;
  if (seen_in_a_row_ >= kFoundInARow) {
    found_start_ = start;
    place_ = to_layout(last_, start);
    // The line moved, so the car crosses it again.
    due_at_.reset();
    crossed_ = false;
  }
}

std::optional<double> AutocrossLap::correction() const
{
  if (!start_ || !found_start_) {
    return std::nullopt;
  }
  return distance(*found_start_, *start_);
}

bool AutocrossLap::can_find_start() const
{
  return !found_start_ && start_cones_.known() && look_alikes_ < kMaxLookAlikes;
}

bool AutocrossLap::explained(const Pose & start, const Pose & place) const
{
  return std::abs(drift(place.yaw)) <= kMaxDriftPerM * travel_ &&
         distance(place, without_drift(start, place.yaw)) <= kMaxRestM &&
         distance(start_from(last_, place), start) <= kMaxCorrectionM;
}

double AutocrossLap::drift(double heading) const
{
  return turn_ - std::copysign(kFullTurn, turn_) - heading;
}

Pose AutocrossLap::without_drift(const Pose & start, double heading) const
{
  const double rate = drift(heading) / std::max(1.0, time_);
  Pose place{0.0, 0.0, heading};
  const auto add = [&place, rate](const Step & from, const Step & to) {
    const double turned = -rate * (from.time + to.time) / 2.0;
    const double dx = to.x - from.x;
    const double dy = to.y - from.y;
    place.x += dx * std::cos(turned) - dy * std::sin(turned);
    place.y += dx * std::sin(turned) + dy * std::cos(turned);
  };
  for (std::size_t i = 1; i < way_.size(); ++i) {
    add(way_[i - 1], way_[i]);
  }
  const Pose here = to_layout(last_, start);
  add(way_.back(), {time_, here.x, here.y});
  return place;
}

bool AutocrossLap::past_finish() const
{
  // The cones say that this is the start, so the turn has nothing to add.
  return travel_ >= kMinTravelM && place_.x >= finish_m_ && std::abs(place_.y) <= kHalfWidthM &&
         (found_start_ || std::abs(std::abs(turn_) - kFullTurn) <= kMaxTurnError);
}

}  // namespace lhr_mission_manager
