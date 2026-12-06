#include "battery.hpp"

namespace hvc {

const char* FaultCauseName(FaultCause c) {
  switch (c) {
    case FaultCause::kNone:
      return "NONE";
    case FaultCause::kCellUnder:
      return "CELL_UNDER";
    case FaultCause::kCellOver:
      return "CELL_OVER";
    case FaultCause::kCellInvalid:
      return "CELL_INVALID";
    case FaultCause::kBmbComm:
      return "BMB_COMM";
    case FaultCause::kTsSensor:
      return "TS_SENSOR";
  }
  return "?";
}

CellSummary Summarize(const CellFrame& frame) {
  CellSummary s;
  bool have_minmax = false;
  int64_t sum_uv = 0;
  FaultSource& limit = s.limit;
  for (size_t b = 0; b < kNumBmbs; ++b) {
    if (!frame.bmb_ok[b]) {
      if (s.comm.cause == FaultCause::kNone) {
        s.comm = {FaultCause::kBmbComm, static_cast<int8_t>(b), -1};
      }
      continue;
    }
    for (size_t c = 0; c < kCellsPerBmb; ++c) {
      const int32_t uv = CellMicrovolts(frame.codes[b][c]);
      const auto here = [&](FaultCause cause) {
        return FaultSource{cause, static_cast<int8_t>(b),
                           static_cast<int8_t>(c)};
      };
      if (uv < kCellPlausibleMinUv || uv > kCellPlausibleMaxUv) {
        ++s.cells_skipped;
        if (s.skipped.cause == FaultCause::kNone) {
          s.skipped = here(FaultCause::kCellInvalid);
        }
        continue;
      }
      ++s.cells_valid;
      sum_uv += uv;
      const size_t index = b * kCellsPerBmb + c;
      if (!have_minmax || uv < s.min_uv) {
        s.min_uv = uv;
        s.min_index = index;
      }
      if (!have_minmax || uv > s.max_uv) {
        s.max_uv = uv;
        s.max_index = index;
      }
      have_minmax = true;
      if (limit.cause == FaultCause::kNone) {
        if (uv < kCellMinUv) {
          limit = here(FaultCause::kCellUnder);
        } else if (uv > kCellMaxUv) {
          limit = here(FaultCause::kCellOver);
        }
      }
    }
  }
  s.all_valid = s.cells_valid == kNumCells;
  s.all_ok = s.all_valid && limit.cause == FaultCause::kNone;
  // A missing reading is reported ahead of a limit, since it can hide one.
  s.first_bad = s.comm.cause != FaultCause::kNone      ? s.comm
                : s.skipped.cause != FaultCause::kNone ? s.skipped
                                                       : limit;
  s.pack_mv = static_cast<int32_t>(sum_uv / 1000);
  return s;
}

void FaultHold::Update(uint32_t now_ms, const FaultSource& bad) {
  if (bad.cause == FaultCause::kNone) {
    timing_ = false;
    active_ = false;
    pending_ = {};
    return;
  }
  if (!timing_) {
    timing_ = true;
    start_ms_ = now_ms;
    pending_ = bad;
  }
  if (!active_ && now_ms - start_ms_ >= kFaultHoldMs) {
    active_ = true;
    last_ = pending_;
  }
}

const char* BatteryStateName(BatteryState s) {
  switch (s) {
    case BatteryState::kNotEnergized:
      return "NOT_ENERGIZED";
    case BatteryState::kPrecharging:
      return "PRECHARGING";
    case BatteryState::kEnergized:
      return "ENERGIZED";
    case BatteryState::kDischarging:
      return "DISCHARGING";
  }
  return "?";
}

const char* EnergizedMode(int32_t current_ma) {
  // Sign convention not confirmed on the car yet: positive = out of the
  // pack (driving).
  if (current_ma > kCurrentIdleMa) {
    return "DRIVING";
  }
  if (current_ma < -kCurrentIdleMa) {
    return "CHARGING";
  }
  return "IDLE";
}

int32_t PrechargePermille(const BatteryInputs& in) {
  if (!in.ts_valid || !in.pack_valid || in.pack_mv <= 0) {
    return -1;
  }
  return static_cast<int32_t>(static_cast<int64_t>(in.ts_mv) * 1000 /
                              in.pack_mv);
}

void BatteryStateMachine::Enter(BatteryState next, const BatteryInputs& in) {
  state_ = next;
  entered_ms_ = in.now_ms;
  done_samples_ = 0;
  if (next == BatteryState::kPrecharging) {
    precharge_start_pack_mv_ = in.pack_valid ? in.pack_mv : 0;
  }
}

bool BatteryStateMachine::Step(const BatteryInputs& in) {
  const BatteryState before = state_;

  if (!in.sd15) {
    // Unknown TS counts as unsafe once the system has been live: stay in
    // Discharging until it reads low. From Not energized (e.g. at boot,
    // before the ADC average fills) it stays put.
    const bool safe = in.ts_valid ? in.ts_mv < kTsSafeMv
                                  : state_ == BatteryState::kNotEnergized;
    const BatteryState target =
        safe ? BatteryState::kNotEnergized : BatteryState::kDischarging;
    if (state_ != target) {
      Enter(target, in);
    }
    return state_ != before;
  }

  switch (state_) {
    case BatteryState::kNotEnergized:
      Enter(BatteryState::kPrecharging, in);
      break;
    case BatteryState::kPrecharging: {
      const int32_t permille = PrechargePermille(in);
      if (permille >= kPrechargeDonePct * 10) {
        ++done_samples_;
      } else {
        done_samples_ = 0;
      }
      if (done_samples_ >= kPrechargeDoneSamples) {
        Enter(BatteryState::kEnergized, in);
      }
      break;
    }
    case BatteryState::kEnergized:
    case BatteryState::kDischarging:
      break;
  }
  return state_ != before;
}

void CodeAverage::Push(uint32_t now_ms, int32_t code_x16) {
  sum_ -= ring_[next_];
  ring_[next_] = code_x16;
  sum_ += code_x16;
  next_ = (next_ + 1) % kN;
  if (count_ < kN) {
    ++count_;
  }
  last_ms_ = now_ms;
}

}  // namespace hvc
