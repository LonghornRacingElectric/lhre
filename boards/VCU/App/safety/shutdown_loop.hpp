#pragma once

#include <cstdint>

#include "config/params.hpp"
#include "lhre_can_types.hpp"
#include "longhorn/debounce.hpp"

namespace vcu {

// Shutdown loop state from three taps. Loop order from the 24 V supply:
//
//   24 V -> dash e-stop -> [mid] -> inertia switch -> [in] -> BSPD relay K2
//        -> [out] -> loop out
//
// Shutdown_Mid_S is a sense-only tap (not in series with the loop, no effect
// on the relay). Shutdown_in_S is upstream of K2, Shutdown_out_S downstream.
//
//   mid in  out  state
//    x   H   H   CLOSED           upstream live, K2 closed
//    x   H   L   BSPD_RELAY_OPEN  K2 open (BSPD latched, coil supply lost) or
//                                 downstream shorted
//    H   L   L   INERTIA_OPEN     mid live but in dead: inertia switch open
//                                 (or the wire between them)
//    L   L   L   UPSTREAM_OPEN    nothing at mid: dash e-stop open, or the
//                                 24 V loop supply lost (or LV off)
//    x   L   H   IMPLAUSIBLE      back-feed or sense fault; treated as open
//
// Each tap gets hysteresis (high/low pin thresholds) then a debounce.
//
// `closed()` depends only on in and out, so mid can refine the diagnosis but
// never changes whether the car may drive. That keeps a Rev A board, which
// has nothing on PB0, behaving exactly as before: the mid input is noise
// there and only chooses between two "loop open" names.
//
// mid low while in or out is high cannot happen on a healthy loop (current
// reaches `in` through `mid`). `mid_implausible()` reports it for the
// displays; it is not a fault and not part of the state, because a floating
// PB0 would trip it on every Rev A board.
class ShutdownLoop {
 public:
  lhre::can::ShutdownLoopState Update(float in_pin_v, float out_pin_v,
                                      float mid_pin_v, uint32_t now_ms,
                                      const ShutdownParams& p);

  // Debounced level of the mid tap.
  bool mid_high() const { return mid_; }
  // Mid dead while in or out is live: impossible on a healthy loop.
  bool mid_implausible() const { return mid_implausible_; }

  lhre::can::ShutdownLoopState state() const { return state_; }
  bool closed() const {
    return state_ == lhre::can::ShutdownLoopState::kClosed;
  }

 private:
  static bool Hysteresis(bool last, float v, const ShutdownParams& p) {
    if (v >= p.high_pin_v) {
      return true;
    }
    if (v < p.low_pin_v) {
      return false;
    }
    return last;
  }

  bool in_high_ = false;
  bool out_high_ = false;
  longhorn::Debouncer in_debounce_;
  longhorn::Debouncer out_debounce_;
  bool mid_high_ = false;
  bool mid_ = false;
  bool mid_implausible_ = false;
  longhorn::Debouncer mid_debounce_;
  bool sampled_ = false;
  uint32_t first_ms_ = 0;
  lhre::can::ShutdownLoopState state_ = lhre::can::ShutdownLoopState::kUnknown;
};

}  // namespace vcu
