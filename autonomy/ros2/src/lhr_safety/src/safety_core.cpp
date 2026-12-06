#include "lhr_safety/safety_core.hpp"

namespace lhr_safety
{

SafetyCore::SafetyCore(const SafetyConfig & config, double now) : monitor_(config, now) {}

void SafetyCore::on_mission_status(double now, std::string_view state)
{
  mission_state_ = std::string(state);
  monitor_.on_mission(now, is_armed(state), state == "DRIVING");
}

Fault SafetyCore::on_reset(bool requested)
{
  if (!requested) {
    return Fault::NONE;
  }
  return latch_.reset();
}

Tick SafetyCore::tick(double now)
{
  const Fault fault = monitor_.check(now);
  const Decision decision = latch_.step(fault, mission_state_);
  if (decision.newly_armed) {
    monitor_.anchor_geofence();
  }
  return Tick{decision, fault, latch_.counter(), mission_state_};
}

StatusFields status_fields(const Tick & tick)
{
  const Fault shown = tick.decision.shown;
  return StatusFields{
    .level = shown == Fault::NONE ? "OK" : "ERROR",
    .message = std::string(fault_name(shown)),
    .values = {
      {"code", std::to_string(static_cast<int>(shown))},
      // Python's str(bool), which the Python node publishes.
      {"latched", tick.decision.emergency ? "True" : "False"},
      // While latched, message shows what tripped; this is what the checks
      // see now.
      {"live", std::string(fault_name(tick.live))},
      {"heartbeat", std::to_string(tick.counter)},
      {"mission_state", tick.mission_state},
    }};
}

}  // namespace lhr_safety
