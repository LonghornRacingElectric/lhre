#pragma once

#include <cstddef>
#include <cstdint>

#include "filters.hpp"

namespace pdu {

// Where the shutdown circuit is open, from the PDU's three taps on it
// (legs 1, 14 and 15, in loop order). The PDU only observes the loop; it
// never opens it.
enum class ShutdownSegment : uint8_t {
  kClosed = 0,          // all three taps energized
  kOpenBeforeLeg1 = 1,  // nothing energized: open upstream, or LV is off
  kOpenLeg1To14 = 2,    // leg 1 live, 14 dead
  kOpenLeg14To15 = 3,   // legs 1 and 14 live, 15 dead
  kInconsistent = 4,    // a downstream tap live while an upstream one is
                        // dead: backfeed or a sensing fault
};

const char* ToString(ShutdownSegment segment);

class ShutdownMonitor {
 public:
  static constexpr size_t kNumLegs = 3;  // taps 1, 14, 15

  struct Status {
    float leg_v[kNumLegs] = {};
    bool energized[kNumLegs] = {};
    ShutdownSegment segment = ShutdownSegment::kOpenBeforeLeg1;
  };

  ShutdownMonitor();

  // Tap voltages (at the loop, not the pin), in loop order.
  const Status& Update(float leg1_v, float leg14_v, float leg15_v);
  const Status& status() const { return status_; }

 private:
  Hysteresis legs_[kNumLegs];
  Status status_;
};

}  // namespace pdu
