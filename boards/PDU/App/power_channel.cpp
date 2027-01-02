#include "power_channel.hpp"

#include "lhal/system.hpp"

namespace pdu {

const char* ToString(ChannelState state) {
  switch (state) {
    case ChannelState::kOff:
      return "off";
    case ChannelState::kOn:
      return "on";
    case ChannelState::kOnUnverified:
      return "on (unverified)";
    case ChannelState::kOpenLoad:
      return "open load";
    case ChannelState::kOvercurrent:
      return "overcurrent";
    case ChannelState::kSwitchFault:
      return "switch fault";
    case ChannelState::kNoOutput:
      return "no output (fuse?)";
    case ChannelState::kNoSupply:
      return "no supply";
    case ChannelState::kRetryWait:
      return "retry wait";
    case ChannelState::kLatchedOff:
      return "latched off";
    case ChannelState::kOnWhileOff:
      return "on while off";
  }
  return "?";
}

bool IsFault(ChannelState state) {
  switch (state) {
    case ChannelState::kSwitchFault:
    case ChannelState::kNoOutput:
    case ChannelState::kRetryWait:
    case ChannelState::kLatchedOff:
    case ChannelState::kOnWhileOff:
      return true;
    default:
      return false;
  }
}

bool IsWarning(ChannelState state) {
  switch (state) {
    case ChannelState::kOpenLoad:
    case ChannelState::kOvercurrent:
    case ChannelState::kNoSupply:
      return true;
    default:
      return false;
  }
}

PowerChannel::PowerChannel(const ChannelConfig& config, lhal::Gpio* enable,
                           lhal::Gpio* fault_n)
    : config_(&config), enable_(enable), fault_n_(fault_n) {
  // The CubeMX init already drove EN to its reset level; read it back so a
  // channel that boots on (the control boards) isn't treated as an edge.
  enabled_ = enable_ != nullptr && enable_->Read();
}

bool PowerChannel::ReadFault() const {
  return fault_n_ != nullptr && !fault_n_->Read();
}

void PowerChannel::ClearLatch() {
  latched_ = false;
  retry_wait_ = false;
  retries_ = 0;
}

void PowerChannel::SetEnable(uint32_t now_ms, bool on) {
  enabled_ = on;
  edge_ms_ = now_ms;
  fault_pending_ = false;
  if (enable_ != nullptr) {
    enable_->Write(on);
  }
}

void PowerChannel::Update(uint32_t now_ms, bool requested,
                          const ChannelMeasurements& m) {
  measurements_ = m;

  if (latched_ && !requested) {
    ClearLatch();
  }
  if (retry_wait_ &&
      lhal::ElapsedMs(now_ms, retry_since_ms_, retry_delay_ms_)) {
    retry_wait_ = false;
  }

  // Fault supervision runs on the EN state the measurements were taken
  // under. Inrush is allowed to trip the limit briefly.
  const bool judging =
      enabled_ && lhal::ElapsedMs(now_ms, edge_ms_, config_->inrush_blank_ms);
  if (judging && m.fault_asserted) {
    if (!fault_pending_) {
      fault_pending_ = true;
      fault_since_ms_ = now_ms;
    } else if (config_->max_retries > 0 &&
               lhal::ElapsedMs(now_ms, fault_since_ms_, cfg::kFaultConfirmMs)) {
      fault_pending_ = false;
      ++retries_;
      if (retries_ > config_->max_retries) {
        latched_ = true;
      } else {
        retry_wait_ = true;
        retry_since_ms_ = now_ms;
        retry_delay_ms_ = cfg::kRetryBaseDelayMs * retries_;
      }
    }
  } else {
    fault_pending_ = false;
    // A clean stretch on means earlier faults were transient.
    if (judging && retries_ > 0 &&
        lhal::ElapsedMs(now_ms, edge_ms_, cfg::kRetryForgiveMs)) {
      retries_ = 0;
    }
  }

  const bool want = requested && !latched_ && !retry_wait_;
  const bool edge = want != enabled_;
  if (edge) {
    SetEnable(now_ms, want);
  }

  const ChannelState candidate = Diagnose(now_ms, m);
  if (edge || candidate == state_) {
    // A commanded change shows up at once; only measured changes settle.
    state_ = candidate;
    pending_state_ = candidate;
    pending_since_ms_ = now_ms;
  } else if (candidate != pending_state_) {
    pending_state_ = candidate;
    pending_since_ms_ = now_ms;
  } else if (lhal::ElapsedMs(now_ms, pending_since_ms_, cfg::kDiagConfirmMs)) {
    state_ = candidate;
  }
}

ChannelState PowerChannel::Diagnose(uint32_t now_ms,
                                    const ChannelMeasurements& m) const {
  if (latched_) {
    return ChannelState::kLatchedOff;
  }
  if (retry_wait_) {
    return ChannelState::kRetryWait;
  }
  if (enabled_) {
    if (!lhal::ElapsedMs(now_ms, edge_ms_, config_->inrush_blank_ms)) {
      return ChannelState::kOnUnverified;
    }
    if (m.fault_asserted) {
      return ChannelState::kSwitchFault;
    }
    if (!m.supply_ok) {
      return ChannelState::kNoSupply;
    }
    if (m.has_vout && m.vout_v < cfg::kOutputPresentV) {
      return ChannelState::kNoOutput;
    }
    if (m.has_current) {
      if (config_->min_on_current_a > 0.0f &&
          m.current_a < config_->min_on_current_a) {
        return ChannelState::kOpenLoad;
      }
      if (m.current_a > config_->max_on_current_a) {
        return ChannelState::kOvercurrent;
      }
    }
    return (m.has_vout || m.has_current) ? ChannelState::kOn
                                         : ChannelState::kOnUnverified;
  }

  // Off: give the output time to discharge before believing the tap.
  if (!lhal::ElapsedMs(now_ms, edge_ms_, cfg::kOffSettleMs)) {
    return ChannelState::kOff;
  }
  if (m.has_vout && m.vout_v >= cfg::kOutputPresentV) {
    return ChannelState::kOnWhileOff;
  }
  if (m.fault_asserted) {
    // With DIAG_EN high an off switch pulls its output up internally and
    // flags FAULT if nothing pulls it back down. Output-tapped channels
    // never see this (the 11.3 kΩ tap is a load); untapped ones do when
    // the load is unplugged — or shorted to the battery.
    return ChannelState::kOpenLoad;
  }
  return ChannelState::kOff;
}

}  // namespace pdu
