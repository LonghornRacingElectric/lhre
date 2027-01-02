#include "cooling.hpp"

#include <algorithm>

#include "filters.hpp"
#include "lhal/system.hpp"
#include "pdu_config.hpp"

namespace pdu {
namespace {

void Consider(const TempReading& reading, float lo, float hi, float* demand,
              bool* any) {
  if (reading.valid) {
    *any = true;
    *demand = std::max(*demand, Ramp(reading.c, lo, hi));
  }
}

}  // namespace

const char* ToString(CoolingState state) {
  switch (state) {
    case CoolingState::kOff:
      return "off";
    case CoolingState::kDrive:
      return "drive";
    case CoolingState::kAfterrun:
      return "afterrun";
    case CoolingState::kThermal:
      return "thermal";
  }
  return "?";
}

bool CoolingController::HoldOn::Update(uint32_t now_ms, bool want) {
  if (want) {
    on_ = true;
    idle_since_ms_ = now_ms;
  } else if (on_ &&
             lhal::ElapsedMs(now_ms, idle_since_ms_, cfg::kCoolingOffDelayMs)) {
    on_ = false;
  }
  return on_;
}

bool CoolingController::StallDetector::Update(uint32_t now_ms, bool running,
                                              float rpm) {
  if (!running) {
    timing_ = false;
    stalled_ = false;
    return stalled_;
  }
  if (!timing_) {
    timing_ = true;
    since_ms_ = now_ms;
  }
  if (rpm >= cfg::kFanStallRpm) {
    stalled_ = false;
  } else if (lhal::ElapsedMs(now_ms, since_ms_, cfg::kFanSpinUpMs)) {
    stalled_ = true;
  }
  return stalled_;
}

const CoolingOutputs& CoolingController::Update(uint32_t now_ms,
                                                const CoolingInputs& in) {
  // After-run starts when the car leaves drive (including the VCU going
  // quiet while in drive) and ends on its timer or on re-entering drive.
  if (in.vehicle_drive) {
    afterrun_ = false;
  } else if (was_drive_) {
    afterrun_ = true;
    afterrun_since_ms_ = now_ms;
  } else if (afterrun_ &&
             lhal::ElapsedMs(now_ms, afterrun_since_ms_, cfg::kAfterrunMs)) {
    afterrun_ = false;
  }
  was_drive_ = in.vehicle_drive;
  const bool active = in.vehicle_drive || afterrun_;

  float loop_demand = 0.0f;
  bool loop_sources = false;
  Consider(in.loop_coolant, cfg::kCoolantRampLowC, cfg::kCoolantRampHighC,
           &loop_demand, &loop_sources);
  Consider(in.inverter_coolant, cfg::kCoolantRampLowC, cfg::kCoolantRampHighC,
           &loop_demand, &loop_sources);
  Consider(in.inverter_module, cfg::kInverterModuleRampLowC,
           cfg::kInverterModuleRampHighC, &loop_demand, &loop_sources);
  Consider(in.motor_winding, cfg::kMotorWindingRampLowC,
           cfg::kMotorWindingRampHighC, &loop_demand, &loop_sources);
  // Blind while it matters: nothing to read, or our own sensor broke.
  out_.loop_blind = active && (!loop_sources || in.loop_coolant_fault);
  if (out_.loop_blind) {
    loop_demand = 1.0f;
  }

  float battery_demand = 0.0f;
  bool battery_sources = false;
  Consider(in.battery_cell_max, cfg::kBatteryCellRampLowC,
           cfg::kBatteryCellRampHighC, &battery_demand, &battery_sources);
  // The pack only heats up meaningfully while driving.
  out_.battery_blind = in.vehicle_drive && !battery_sources;
  if (out_.battery_blind) {
    battery_demand = 1.0f;
  }

  out_.loop_demand = loop_demand;
  out_.battery_demand = battery_demand;

  out_.pumps = pumps_.Update(now_ms, active || loop_demand > 0.0f);
  out_.rad_fans = rad_fans_.Update(now_ms, loop_demand > 0.0f);
  const bool batt_fans = batt_fans_.Update(now_ms, battery_demand > 0.0f);
  out_.batt_fans1 = batt_fans;
  out_.batt_fans2 = batt_fans;

  out_.rad_fan_speed =
      out_.rad_fans ? std::max(cfg::kMinFanSpeed, loop_demand) : 0.0f;
  out_.batt_fan_speed =
      batt_fans ? std::max(cfg::kMinFanSpeed, battery_demand) : 0.0f;

  if (in.vehicle_drive) {
    out_.state = CoolingState::kDrive;
  } else if (afterrun_) {
    out_.state = CoolingState::kAfterrun;
  } else if (out_.pumps || out_.rad_fans || batt_fans) {
    out_.state = CoolingState::kThermal;
  } else {
    out_.state = CoolingState::kOff;
  }

  // Only judge a fan that is powered and commanded fast enough to spin.
  out_.rad_fans_stalled = rad_stall_.Update(
      now_ms,
      in.rad_fans_powered && out_.rad_fan_speed >= cfg::kStallCheckMinSpeed,
      in.rad_fans_rpm);
  // Bank 1 always runs full when powered (no PWM pin).
  out_.batt_fans1_stalled = batt1_stall_.Update(
      now_ms, in.batt_fans1_powered && out_.batt_fans1, in.batt_fans1_rpm);
  out_.batt_fans2_stalled = batt2_stall_.Update(
      now_ms,
      in.batt_fans2_powered && out_.batt_fan_speed >= cfg::kStallCheckMinSpeed,
      in.batt_fans2_rpm);
  return out_;
}

}  // namespace pdu
