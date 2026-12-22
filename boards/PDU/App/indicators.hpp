#pragma once

#include <cstdint>

#include "filters.hpp"

namespace pdu {

// Values are on the wire (PDU_STATUS byte 6, bits 2-3).
enum class TssiState : uint8_t {
  kNoData = 0,  // HVC status never seen or stale: both lamps dark
  kOk = 1,      // no IMD/AMS fault: green
  kFault = 2,   // IMD or AMS (BMS) fault: red flashing, green off
};

const char* ToString(TssiState state);

struct TssiOutputs {
  TssiState state = TssiState::kNoData;
  bool red = false;
  bool green = false;
};

// Tractive System Status Indicator, driven from the HVC's fault flags
// (lhre-2026 Indicators + Shutdown Status). Rules: green with no IMD/AMS
// fault, red flashing at 2–5 Hz and 50 % duty with one. Without fresh HVC
// data the PDU can't claim either, so both lamps go dark — which is also
// what an observer sees from a dead GLV system, never a false green.
class TssiController {
 public:
  TssiOutputs Update(uint32_t now_ms, bool hvc_fresh, bool imd_fault,
                     bool bms_fault);

 private:
  TssiState state_ = TssiState::kNoData;
  uint32_t fault_since_ms_ = 0;
};

struct BrakeLightInputs {
  bool bse_valid = false;
  float bse_psi = 0.0f;
  bool vcu_fresh = false;
  float vcu_brake_light = 0.0f;  // VCU's requested brightness, 0..1
};

// Brake light: on when the PDU's own pressure sensor (BSE 3) reads braking,
// or when the VCU asks for it (its own BSEs, regen). Deciding locally keeps
// the light working with the VCU silent; listening to the VCU keeps it
// working with BSE 3 broken.
class BrakeLightController {
 public:
  BrakeLightController();

  bool Update(const BrakeLightInputs& in);
  bool local() const { return local_; }
  bool remote() const { return remote_; }

 private:
  Hysteresis pressure_;
  bool local_ = false;
  bool remote_ = false;
};

}  // namespace pdu
