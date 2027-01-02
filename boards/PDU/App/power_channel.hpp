#pragma once

#include <cstdint>

#include "lhal/gpio.hpp"
#include "pdu_config.hpp"

namespace pdu {

// What a switched output is doing, as far as the firmware can tell. Values
// are on the wire (PDU_CHANNEL_DIAG nibbles): append, never renumber.
enum class ChannelState : uint8_t {
  kOff = 0,           // commanded off, output dead
  kOn = 1,            // commanded on, output and current where expected
  kOnUnverified = 2,  // on, nothing to check it against yet (inrush window,
                      // or a channel with no sensing on this hardware)
  kOpenLoad = 3,      // on: powered but drawing less than the load should.
                      // off: the switch's off-state open-load detector fired
  kOvercurrent = 4,   // on, drawing more than expected, below the hard limit
  kSwitchFault = 5,   // FAULT asserted: current limit, thermal shutdown, or
                      // overvoltage — the switch is protecting itself
  kNoOutput = 6,      // on, no FAULT, output dead: fuse open (fuses sit
                      // upstream of each switch) or the switch isn't driving
  kNoSupply = 7,      // on, but the channel's supply rail is down
  kRetryWait = 8,     // firmware switched it off after a fault, retrying
  kLatchedOff = 9,    // firmware gave up after repeated faults
  kOnWhileOff = 10,   // commanded off but the output is live: force-on
                      // jumper fitted, shorted switch, or backfeed
};

const char* ToString(ChannelState state);
// States that set the channel's CAN fault bit and turn the status LED red.
bool IsFault(ChannelState state);
// Worth reporting, not worth alarming on.
bool IsWarning(ChannelState state);

// What the control tick measured for one channel. Unsensed quantities have
// their has_* flag cleared.
struct ChannelMeasurements {
  bool fault_asserted = false;
  bool has_current = false;
  float current_a = 0.0f;
  bool has_vout = false;
  float vout_v = 0.0f;
  bool supply_ok = true;
};

// One TPS1HTC30-Q1 high-side switch: owns its EN pin, reads its FAULT pin,
// and turns a request plus measurements into a drive decision and a
// diagnosis. The switch limits current and auto-retries after thermal
// shutdown on its own (LATCH is grounded); firmware adds the slower layer —
// switch a persistently faulted channel off, retry with back-off, latch
// off after `max_retries`.
class PowerChannel {
 public:
  PowerChannel(const ChannelConfig& config, lhal::Gpio* enable,
               lhal::Gpio* fault_n);

  // FAULT is open drain, active low, pulled up to 3.3 V.
  bool ReadFault() const;

  // One control tick. `m` was measured this tick, under the EN state the
  // previous tick left in place.
  void Update(uint32_t now_ms, bool requested, const ChannelMeasurements& m);

  // Re-arms a latched-off channel (the shell's /clear). Requests going away
  // also re-arm it, so the next request starts with a full set of retries.
  void ClearLatch();

  const ChannelConfig& config() const { return *config_; }
  bool enabled() const { return enabled_; }
  ChannelState state() const { return state_; }
  uint8_t retries() const { return retries_; }
  const ChannelMeasurements& measurements() const { return measurements_; }

 private:
  void SetEnable(uint32_t now_ms, bool on);
  ChannelState Diagnose(uint32_t now_ms, const ChannelMeasurements& m) const;

  const ChannelConfig* config_;
  lhal::Gpio* enable_;
  lhal::Gpio* fault_n_;

  bool enabled_ = false;
  uint32_t edge_ms_ = 0;  // last EN transition

  bool fault_pending_ = false;
  uint32_t fault_since_ms_ = 0;
  uint8_t retries_ = 0;
  bool retry_wait_ = false;
  uint32_t retry_since_ms_ = 0;
  uint32_t retry_delay_ms_ = 0;
  bool latched_ = false;

  ChannelState state_ = ChannelState::kOff;
  ChannelState pending_state_ = ChannelState::kOff;
  uint32_t pending_since_ms_ = 0;
  ChannelMeasurements measurements_;
};

}  // namespace pdu
