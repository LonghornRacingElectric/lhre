// What the safety node does with a fault: arm, latch, heartbeat, reset. Free
// of ROS like monitors.hpp, so the shell only publishes what step() decides.
#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <string_view>

#include "lhr_safety/monitors.hpp"

namespace lhr_safety
{

// A fault only trips the car in these states. Before READY the stack is
// still coming up; after FINISHED or EMERGENCY it is already stopped.
inline constexpr std::array<std::string_view, 2> kArmedStates = {"READY", "DRIVING"};

constexpr bool is_armed(std::string_view mission_state)
{
  return mission_state == kArmedStates[0] || mission_state == kArmedStates[1];
}

// One tick's outputs.
struct Decision
{
  bool emergency = false;
  // The heartbeat count to publish this tick, if any.
  std::optional<std::uint64_t> heartbeat;
  Fault shown = Fault::NONE;
  bool newly_tripped = false;
  bool newly_armed = false;
};

// Arms on the mission state and latches the first fault until reset.
class SafetyLatch
{
public:
  // Decide this tick's emergency, heartbeat and status.
  Decision step(Fault fault, std::string_view mission_state);
  // Clear the latch; return what was latched (NONE if nothing).
  Fault reset();

  Fault tripped() const { return tripped_; }
  std::uint64_t counter() const { return counter_; }

private:
  Fault tripped_ = Fault::NONE;
  std::uint64_t counter_ = 0;
  bool armed_ = false;
};

}  // namespace lhr_safety
