#include "indicators.hpp"

#include "pdu_config.hpp"

namespace pdu {

const char* ToString(TssiState state) {
  switch (state) {
    case TssiState::kNoData:
      return "no data";
    case TssiState::kOk:
      return "ok";
    case TssiState::kFault:
      return "fault";
  }
  return "?";
}

TssiOutputs TssiController::Update(uint32_t now_ms, bool hvc_fresh,
                                   bool imd_fault, bool bms_fault) {
  TssiState next = TssiState::kNoData;
  if (hvc_fresh) {
    next = (imd_fault || bms_fault) ? TssiState::kFault : TssiState::kOk;
  }
  if (next == TssiState::kFault && state_ != TssiState::kFault) {
    // Start every fault on a lit half-period so it shows immediately.
    fault_since_ms_ = now_ms;
  }
  state_ = next;

  TssiOutputs out;
  out.state = state_;
  out.green = state_ == TssiState::kOk;
  if (state_ == TssiState::kFault) {
    const uint32_t half_periods =
        static_cast<uint32_t>(now_ms - fault_since_ms_) /
        cfg::kTssiFlashHalfPeriodMs;
    out.red = (half_periods % 2U) == 0U;
  }
  return out;
}

BrakeLightController::BrakeLightController()
    : pressure_(cfg::kBrakeLightOnPsi, cfg::kBrakeLightOffPsi) {}

bool BrakeLightController::Update(const BrakeLightInputs& in) {
  if (in.bse_valid) {
    local_ = pressure_.Update(in.bse_psi);
  } else {
    pressure_.Reset();
    local_ = false;
  }
  remote_ = in.vcu_fresh && in.vcu_brake_light >= cfg::kVcuBrakeLightOnLevel;
  return local_ || remote_;
}

}  // namespace pdu
