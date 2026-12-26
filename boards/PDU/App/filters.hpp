#pragma once

#include <cstdint>

#include "lhal/system.hpp"

// Small signal-conditioning building blocks shared by the PDU's decision
// logic. Header-only and allocation-free.
namespace pdu {

constexpr float Clamp(float x, float lo, float hi) {
  return x < lo ? lo : (x > hi ? hi : x);
}

// 0 at or below `lo`, 1 at or above `hi`, linear in between: the shape of
// every temperature-to-cooling-demand curve.
constexpr float Ramp(float x, float lo, float hi) {
  return x <= lo ? 0.0f : (x >= hi ? 1.0f : (x - lo) / (hi - lo));
}

// First-order low-pass, y += alpha * (x - y). The first sample seeds it so a
// freshly booted board doesn't ramp up from zero.
class Ema {
 public:
  explicit Ema(float alpha = 1.0f) : alpha_(alpha) {}

  void set_alpha(float alpha) { alpha_ = alpha; }

  float Update(float x) {
    if (!seeded_) {
      y_ = x;
      seeded_ = true;
    } else {
      y_ += alpha_ * (x - y_);
    }
    return y_;
  }

  float value() const { return y_; }

 private:
  float alpha_;
  float y_ = 0.0f;
  bool seeded_ = false;
};

// Switches on at or above `on`, off below `off` (on > off).
class Hysteresis {
 public:
  Hysteresis(float on, float off) : on_(on), off_(off) {}

  bool Update(float x) {
    if (state_) {
      if (x < off_) {
        state_ = false;
      }
    } else if (x >= on_) {
      state_ = true;
    }
    return state_;
  }

  void Reset() { state_ = false; }
  bool state() const { return state_; }

 private:
  float on_;
  float off_;
  bool state_ = false;
};

// A boolean that must hold a new value for `hold_ms` before the output
// follows it. Glitches shorter than that never show up.
class Debounce {
 public:
  explicit Debounce(uint32_t hold_ms) : hold_ms_(hold_ms) {}

  bool Update(uint32_t now_ms, bool raw) {
    if (raw == value_) {
      pending_ = false;
    } else if (!pending_) {
      pending_ = true;
      since_ms_ = now_ms;
    }
    if (pending_ && lhal::ElapsedMs(now_ms, since_ms_, hold_ms_)) {
      value_ = raw;
      pending_ = false;
    }
    return value_;
  }

  bool value() const { return value_; }

 private:
  uint32_t hold_ms_;
  bool value_ = false;
  bool pending_ = false;
  uint32_t since_ms_ = 0;
};

}  // namespace pdu
