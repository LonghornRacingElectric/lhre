#pragma once

#include <cstddef>
#include <cstdint>

#include "bms_chain.hpp"

namespace hvc {

/** md
# HVC battery logic

Pure logic for the HVC safety loop: cell validation, the fault hold
timer, and the battery state machine. No peripherals, no RTOS, so every
rule is unit-tested on the host (`battery_test.cpp`). `App` feeds it one
sample per safety pass and acts on what it returns.

The firmware never shuts the tractive system down by itself. A held
fault drives the BMS error line, the hardware latch opens the shutdown
circuit, SD15 drops, and the state machine *follows* SD15. The one
output the firmware switches is AIR+ (AIR- is always closed; precharge
and discharge relays are hardware).
**/

// ---- Limits ------------------------------------------------------------

inline constexpr size_t kNumCells = kNumBmbs * kCellsPerBmb;

inline constexpr int32_t kCellMinUv = 3'000'000;  // under-voltage below this
inline constexpr int32_t kCellMaxUv = 4'200'000;  // over-voltage above this
// Below 2.5 V or above 4.5 V a reading is treated as not a real cell: a
// dead channel, an open sense wire, a register still at its reset value
// (0x8000), or garbage. It counts as invalid, so it's skipped in the pack
// sum and min/max.
inline constexpr int32_t kCellPlausibleMinUv = 2'500'000;
inline constexpr int32_t kCellPlausibleMaxUv = 4'500'000;

// A bad condition must hold this long, uninterrupted, before it's a fault.
inline constexpr uint32_t kFaultHoldMs = 5000;
// No fault timing this long after boot, while the BMBs and isoSPI power
// up. Placeholder until measured.
inline constexpr uint32_t kStartupGraceMs = 2000;

// Precharge is done when TS >= this % of the pack (cell sum) ...
inline constexpr int32_t kPrechargeDonePct = 85;
// ... on this many safety passes in a row.
inline constexpr uint32_t kPrechargeDoneSamples = 3;
// Below this the tractive system counts as safe (discharged).
inline constexpr int32_t kTsSafeMv = 60'000;
// |current| below this reports as idle rather than charging/driving.
inline constexpr int32_t kCurrentIdleMa = 1000;

// ADBMS6830 cell code -> microvolts: (code + 10000) * 150 uV.
constexpr int32_t CellMicrovolts(int16_t code) {
  return (static_cast<int32_t>(code) + 10000) * 150;
}

// ---- Faults ------------------------------------------------------------

enum class FaultCause : uint8_t {
  kNone,
  kCellUnder,    // cell below kCellMinUv
  kCellOver,     // cell above kCellMaxUv
  kCellInvalid,  // reading below 2.5 V or above 4.5 V
  kBmbComm,      // BMB didn't answer, PEC failed, or read failed
  kTsSensor,     // TS voltage ADC has no fresh reading
};
const char* FaultCauseName(FaultCause c);

// What caused a fault: a cell (bmb + cell, 0-based), a whole BMB (cell =
// -1), or a sensor (bmb = -1).
struct FaultSource {
  FaultCause cause = FaultCause::kNone;
  int8_t bmb = -1;
  int8_t cell = -1;
};

// ---- Cells -------------------------------------------------------------

// One safety pass's view of the whole chain.
struct CellSummary {
  bool all_valid = false;  // every cell read, PEC OK, plausible
  bool all_ok = false;     // all_valid and every cell within limits
  FaultSource first_bad;   // first problem in chain order, if !all_ok
  // The same problems split by kind (cause kNone if there are none):
  FaultSource comm;     // first BMB that didn't answer / failed PEC
  FaultSource skipped;  // first cell outside 2.5-4.5 V
  FaultSource limit;    // first counted cell outside 3.0-4.2 V
  size_t cells_skipped = 0;
  size_t cells_valid = 0;
  int32_t min_uv = 0;
  int32_t max_uv = 0;
  size_t min_index = 0;  // 0-based cell index, bmb * kCellsPerBmb + cell
  size_t max_index = 0;
  int32_t pack_mv = 0;  // sum of the counted (valid) cells
};

CellSummary Summarize(const CellFrame& frame);

// ---- Fault hold --------------------------------------------------------

// The 5 s hold rule. The first bad pass starts the timer; any fully good
// pass resets it; the fault fires only if the bad condition held the
// whole time. Once active it stays active until a good pass. The most
// recent fault's source is kept in last() even after it clears, so the
// cause survives the latch being reset.
class FaultHold {
 public:
  // `bad.cause == kNone` means this pass was fully good.
  void Update(uint32_t now_ms, const FaultSource& bad);

  bool active() const { return active_; }
  bool timing() const { return timing_; }
  // The source being timed, or the active fault's source.
  const FaultSource& pending() const { return pending_; }
  const FaultSource& last() const { return last_; }
  // How long the current bad condition has held; 0 when not timing.
  uint32_t held_ms(uint32_t now_ms) const {
    return timing_ ? now_ms - start_ms_ : 0;
  }

 private:
  bool timing_ = false;
  bool active_ = false;
  uint32_t start_ms_ = 0;
  FaultSource pending_;
  FaultSource last_;
};

// ---- State machine -----------------------------------------------------

enum class BatteryState : uint8_t {
  kNotEnergized,
  kPrecharging,
  kEnergized,
  kDischarging,
};
const char* BatteryStateName(BatteryState s);

// Reporting-only label for Energized, from the sign of the current.
const char* EnergizedMode(int32_t current_ma);

struct BatteryInputs {
  uint32_t now_ms = 0;
  bool sd15 = false;  // shutdown circuit complete
  bool ts_valid = false;
  int32_t ts_mv = 0;
  bool pack_valid = false;  // all cells valid, so the sum means something
  int32_t pack_mv = 0;
};

// Transitions (SD15 is checked first, from any state):
//   SD15 lost, TS < 60 V (valid)        -> Not energized
//   SD15 lost, TS >= 60 V or unknown    -> Discharging
//   Not energized, SD15 present         -> Precharging (the hardware has
//                                          closed the precharge relay)
//   Precharging, TS >= 85% of pack for 3 passes in a row -> Energized
//   Energized / Discharging, SD15 present -> stay
// There is no precharge timeout: Precharging waits as long as it takes.
// Discharging never goes back to Precharging while SD15 stays present.
// AIR+ is commanded closed only in Energized.
class BatteryStateMachine {
 public:
  // Returns true if the state changed this pass.
  bool Step(const BatteryInputs& in);

  BatteryState state() const { return state_; }
  uint32_t state_ms(uint32_t now_ms) const { return now_ms - entered_ms_; }
  bool air_plus_command() const { return state_ == BatteryState::kEnergized; }
  // Pack voltage when precharge started.
  int32_t precharge_start_pack_mv() const { return precharge_start_pack_mv_; }

 private:
  void Enter(BatteryState next, const BatteryInputs& in);

  BatteryState state_ = BatteryState::kNotEnergized;
  uint32_t entered_ms_ = 0;
  uint32_t done_samples_ = 0;
  int32_t precharge_start_pack_mv_ = 0;
};

// TS as a fraction of pack in tenths of a percent (900 = 90.0%), or -1
// when either is unknown.
int32_t PrechargePermille(const BatteryInputs& in);

// ---- ADC smoothing -----------------------------------------------------

// Running average of the last kN oversampled ADC results, with a
// staleness check: valid() is false until kN results have arrived and
// again if none arrives for kStaleMs (ADC stopped answering).
class CodeAverage {
 public:
  static constexpr size_t kN = 8;
  static constexpr uint32_t kStaleMs = 500;

  void Push(uint32_t now_ms, int32_t code_x16);
  bool valid(uint32_t now_ms) const {
    return count_ >= kN && now_ms - last_ms_ < kStaleMs;
  }
  int32_t value() const { return static_cast<int32_t>(sum_ / kN); }

 private:
  int32_t ring_[kN] = {};
  size_t next_ = 0;
  size_t count_ = 0;
  int64_t sum_ = 0;
  uint32_t last_ms_ = 0;
};

}  // namespace hvc
