#include "shutdown_monitor.hpp"

#include "pdu_config.hpp"

namespace pdu {

const char* ToString(ShutdownSegment segment) {
  switch (segment) {
    case ShutdownSegment::kClosed:
      return "closed";
    case ShutdownSegment::kOpenBeforeLeg1:
      return "open before leg 1";
    case ShutdownSegment::kOpenLeg1To14:
      return "open between legs 1 and 14";
    case ShutdownSegment::kOpenLeg14To15:
      return "open between legs 14 and 15";
    case ShutdownSegment::kInconsistent:
      return "inconsistent";
  }
  return "?";
}

ShutdownMonitor::ShutdownMonitor()
    : legs_{Hysteresis(cfg::kShutdownOnV, cfg::kShutdownOffV),
            Hysteresis(cfg::kShutdownOnV, cfg::kShutdownOffV),
            Hysteresis(cfg::kShutdownOnV, cfg::kShutdownOffV)} {}

const ShutdownMonitor::Status& ShutdownMonitor::Update(float leg1_v,
                                                       float leg14_v,
                                                       float leg15_v) {
  const float volts[kNumLegs] = {leg1_v, leg14_v, leg15_v};
  for (size_t i = 0; i < kNumLegs; ++i) {
    status_.leg_v[i] = volts[i];
    status_.energized[i] = legs_[i].Update(volts[i]);
  }

  const bool leg1 = status_.energized[0];
  const bool leg14 = status_.energized[1];
  const bool leg15 = status_.energized[2];
  if (leg1 && leg14 && leg15) {
    status_.segment = ShutdownSegment::kClosed;
  } else if (!leg1 && !leg14 && !leg15) {
    status_.segment = ShutdownSegment::kOpenBeforeLeg1;
  } else if (leg1 && !leg14 && !leg15) {
    status_.segment = ShutdownSegment::kOpenLeg1To14;
  } else if (leg1 && leg14 && !leg15) {
    status_.segment = ShutdownSegment::kOpenLeg14To15;
  } else {
    status_.segment = ShutdownSegment::kInconsistent;
  }
  return status_;
}

}  // namespace pdu
