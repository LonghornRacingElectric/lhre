// What the safety node decides between its messages and its topics: the checks
// (monitors.hpp), the latch (latch.hpp), the mission state they act on and the
// status text. The shell is only ROS around this, so the parity harness
// compares everything the node decides.
#pragma once

#include <cstdint>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "lhr_safety/latch.hpp"
#include "lhr_safety/monitors.hpp"

namespace lhr_safety
{

// One timer tick: what the node publishes and logs.
struct Tick
{
  Decision decision;
  // What the checks see now. While latched, decision.shown is what tripped.
  Fault live;
  // Heartbeats so far, for the status message.
  std::uint64_t counter;
  std::string mission_state;
};

// The checks, the latch and the mission state, fed by the shell.
class SafetyCore
{
public:
  SafetyCore(const SafetyConfig & config, double now);

  // The checks, for the sensor and command inputs.
  SafetyMonitor & monitor() { return monitor_; }
  const SafetyLatch & latch() const { return latch_; }
  const std::string & mission_state() const { return mission_state_; }

  // One /lhr/mission/status.
  void on_mission_status(double now, std::string_view state);
  // One /lhr/mission/reset; returns what it cleared (NONE if nothing).
  Fault on_reset(bool requested);
  // Run the checks and the latch once, as the shell's timer does. stamp is the
  // time on the clock that stamps the messages (SafetyMonitor::on_clock).
  Tick tick(double now, double stamp);
  // The same where one clock does both, as in sim time.
  Tick tick(double now) { return tick(now, now); }

private:
  SafetyMonitor monitor_;
  SafetyLatch latch_;
  std::string mission_state_;
};

// The status message's text. "latched" reads "True" or "False", as the bags
// and tools from before the C++ port have it.
struct StatusFields
{
  // "OK" or "ERROR".
  std::string level;
  std::string message;
  std::vector<std::pair<std::string, std::string>> values;
};

StatusFields status_fields(const Tick & tick);

}  // namespace lhr_safety
