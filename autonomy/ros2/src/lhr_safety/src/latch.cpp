#include "lhr_safety/latch.hpp"

namespace lhr_safety
{

Decision SafetyLatch::step(Fault fault, std::string_view mission_state)
{
  const bool armed = is_armed(mission_state);
  const bool newly_armed = armed && !armed_;
  armed_ = armed;

  const bool newly_tripped = armed && fault != Fault::NONE && tripped_ == Fault::NONE;
  if (newly_tripped) {
    tripped_ = fault;
  }

  std::optional<std::uint64_t> heartbeat;
  if (tripped_ == Fault::NONE && fault == Fault::NONE) {
    // The heartbeat means "the software says it is safe to drive". A fault
    // stops it even when not armed, and a latched trip keeps it stopped
    // after the fault itself has gone.
    ++counter_;
    heartbeat = counter_;
  }

  return Decision{
    // Every tick while latched, not once: a single dropped message must not
    // leave the car driving.
    .emergency = tripped_ != Fault::NONE,
    .heartbeat = heartbeat,
    .shown = tripped_ != Fault::NONE ? tripped_ : fault,
    .newly_tripped = newly_tripped,
    .newly_armed = newly_armed,
  };
}

Fault SafetyLatch::reset()
{
  const Fault cleared = tripped_;
  tripped_ = Fault::NONE;
  return cleared;
}

}  // namespace lhr_safety
