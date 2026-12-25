#include "lhr_teleop/teleop.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <stdexcept>
#include <string>
#include <utility>

namespace lhr_teleop
{
namespace
{

TeleopConfig validated(const TeleopConfig & config)
{
  const std::array<std::pair<const char *, double>, 7> values{
    {{"max_speed", config.max_speed},
     {"max_accel", config.max_accel},
     {"max_steer", config.max_steer},
     {"max_steer_rate", config.max_steer_rate},
     {"command_timeout_s", config.command_timeout_s},
     {"max_extra_delay_s", config.max_extra_delay_s},
     {"control_hz", config.control_hz}}};
  for (const auto & [name, value] : values) {
    if (!std::isfinite(value) || value <= 0.0) {
      throw std::invalid_argument(std::string(name) + " must be finite and positive");
    }
  }
  // safety_node trips after 0.25 s without a command. Above 1 kHz, a timer
  // fires back to back.
  constexpr double kMinHz = 10.0;
  constexpr double kMaxHz = 1000.0;
  if (config.control_hz < kMinHz || config.control_hz > kMaxHz) {
    throw std::invalid_argument("control_hz must be from 10 Hz to 1 kHz");
  }
  return config;
}

std::int64_t nanoseconds(double seconds) { return std::llround(seconds * 1e9); }

// Whether a thing from then_ns is at most limit_ns old. A clock that goes back
// says nothing about the age, so then it is too old.
bool fresh(const std::optional<std::int64_t> & then_ns, std::int64_t now_ns, std::int64_t limit_ns)
{
  return then_ns && now_ns >= *then_ns && now_ns - *then_ns <= limit_ns;
}

}  // namespace

std::string_view state_name(TeleopState state)
{
  constexpr std::array<std::string_view, 6> kNames = {"IDLE",          "NO_COMMAND", "LATE_COMMAND",
                                                      "RELEASE_PEDAL", "WAITING",    "DRIVING"};
  return kNames.at(static_cast<std::size_t>(state));
}

TeleopCore::TeleopCore(const TeleopConfig & config) : config_(validated(config)) {}

void TeleopCore::mission_selected(std::string_view mission)
{
  const bool selected = mission == kMission;
  if (selected && !selected_) {
    // pure_pursuit held the wheels straight until now.
    sent_ = {};
    forget_operator();
  }
  selected_ = selected;
}

void TeleopCore::mission_status(std::string_view state, std::int64_t now_ns)
{
  driving_ = state == "DRIVING";
  status_ns_ = now_ns;
  if (state == "OFF") {
    // The clocks of the car and the operator drift apart, so each run finds
    // its fastest command again.
    newest_stamp_ns_.reset();
    least_delay_ns_.reset();
  }
}

void TeleopCore::operator_command(
  double speed, double steering_angle, std::int64_t stamp_ns, std::int64_t now_ns)
{
  if (!std::isfinite(speed) || !std::isfinite(steering_angle)) {
    return;
  }
  // The link has no order. Only a newer command counts.
  if (newest_stamp_ns_ && stamp_ns <= *newest_stamp_ns_) {
    return;
  }
  newest_stamp_ns_ = stamp_ns;
  // A network that is too full gives each command late, and they still arrive
  // at the full rate. Only the stamps show that.
  const std::int64_t delay_ns = now_ns - stamp_ns;
  least_delay_ns_ = std::min(least_delay_ns_.value_or(delay_ns), delay_ns);
  if (delay_ns - *least_delay_ns_ > nanoseconds(config_.max_extra_delay_s)) {
    late_ns_ = now_ns;
    return;
  }
  wanted_ = {speed, steering_angle};
  wanted_ns_ = now_ns;
  released_ = released_ || speed <= kReleasedMps;
}

TeleopTick TeleopCore::tick(std::int64_t now_ns)
{
  if (!selected_) {
    return {};
  }
  const std::int64_t timeout_ns = nanoseconds(config_.command_timeout_s);
  // After a pause of the process, the messages that waited look new.
  const bool paused = last_tick_ns_ && !fresh(last_tick_ns_, now_ns, timeout_ns);
  last_tick_ns_ = now_ns;
  const bool heard = !paused && fresh(wanted_ns_, now_ns, timeout_ns);
  const bool driving = driving_ && fresh(status_ns_, now_ns, kMissionTimeoutNs);
  if (!heard || !driving) {
    // After the go and after a gap, the car must not move by itself because
    // the operator still holds the pedal.
    released_ = false;
  }

  double speed = 0.0;
  if (heard && driving) {
    const double step = config_.max_steer_rate / config_.control_hz;
    const double angle = std::clamp(wanted_.steering_angle, -config_.max_steer, config_.max_steer);
    sent_.steering_angle += std::clamp(angle - sent_.steering_angle, -step, step);
    if (released_) {
      // No reverse: a negative speed is a stop.
      speed = std::min(
        std::clamp(wanted_.speed, 0.0, config_.max_speed),
        sent_.speed + config_.max_accel / config_.control_hz);
    }
  }
  // Without a good command, the wheels keep their angle: the car still rolls.
  sent_.speed = speed;

  const bool ready = heard && wanted_.speed <= kReleasedMps;
  TeleopState state =
    fresh(late_ns_, now_ns, timeout_ns) ? TeleopState::LATE_COMMAND : TeleopState::NO_COMMAND;
  if (heard) {
    const bool pedal_ok = driving ? released_ : ready;
    state = !pedal_ok ? TeleopState::RELEASE_PEDAL
            : driving ? TeleopState::DRIVING
                      : TeleopState::WAITING;
  }
  return {sent_, ready, state};
}

void TeleopCore::forget_operator()
{
  wanted_ns_.reset();
  late_ns_.reset();
  newest_stamp_ns_.reset();
  least_delay_ns_.reset();
  last_tick_ns_.reset();
  released_ = false;
}

}  // namespace lhr_teleop
