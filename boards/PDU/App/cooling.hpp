#pragma once

#include <cstdint>

namespace pdu {

struct TempReading {
  bool valid = false;
  float c = 0.0f;
};

// Everything the cooling decision looks at, gathered fresh each control tick.
struct CoolingInputs {
  bool vehicle_drive = false;

  // Motor/inverter coolant loop. Each source is optional; demand is the
  // worst of whatever is valid.
  TempReading loop_coolant;         // the PDU's own coolant sensor
  bool loop_coolant_fault = false;  // that sensor is fitted but reads garbage
  TempReading inverter_coolant;     // inverter-reported, over CAN
  TempReading inverter_module;      // hottest IGBT module, over CAN
  TempReading motor_winding;        // inverter-reported motor temperature

  // Accumulator (air-cooled by the battery fan banks).
  TempReading battery_cell_max;  // HVC-reported hottest cell

  // Fan feedback: tach RPM and whether the channel is actually delivering
  // power (switched on and not faulted).
  float rad_fans_rpm = 0.0f;
  float batt_fans1_rpm = 0.0f;
  float batt_fans2_rpm = 0.0f;
  bool rad_fans_powered = false;
  bool batt_fans1_powered = false;
  bool batt_fans2_powered = false;
};

// Values are on the wire (PDU_COOLING byte 0).
enum class CoolingState : uint8_t {
  kOff = 0,
  kDrive = 1,     // car in drive: pumps always run
  kAfterrun = 2,  // just left drive: keep circulating through the heat soak
  kThermal = 3,   // not driving, but something is still hot (charging, a
                  // long heat soak) and demands cooling
};

const char* ToString(CoolingState state);

struct CoolingOutputs {
  CoolingState state = CoolingState::kOff;
  bool pumps = false;
  bool rad_fans = false;
  bool batt_fans1 = false;
  bool batt_fans2 = false;
  // Commanded fan speed, 0..1 — what the fans should do, not the MCU duty.
  float rad_fan_speed = 0.0f;
  float batt_fan_speed = 0.0f;
  // 0..1 cooling demand per circuit.
  float loop_demand = 0.0f;
  float battery_demand = 0.0f;
  // No usable temperature while it matters, so cooling runs flat out.
  bool loop_blind = false;
  bool battery_blind = false;
  bool rad_fans_stalled = false;
  bool batt_fans1_stalled = false;
  bool batt_fans2_stalled = false;
};

// The PDU's cooling controller. Pumps run whenever the car is in drive,
// during the after-run that follows, and whenever the coolant loop demands
// it. Fans run on temperature demand (ramps in pdu_config.hpp), never
// slower than the minimum fan speed, and hold on for a delay after demand
// drops so a temperature sitting at a threshold doesn't cycle them. A
// circuit with no usable temperature while it matters runs at full.
//
// Battery fans: bank 2 is speed-controlled; bank 1 has no PWM pin on rev A
// (PE7 has no timer channel), so it runs full speed whenever battery
// cooling is on.
class CoolingController {
 public:
  const CoolingOutputs& Update(uint32_t now_ms, const CoolingInputs& in);
  const CoolingOutputs& outputs() const { return out_; }

 private:
  class HoldOn {
   public:
    bool Update(uint32_t now_ms, bool want);

   private:
    bool on_ = false;
    uint32_t idle_since_ms_ = 0;
  };

  class StallDetector {
   public:
    bool Update(uint32_t now_ms, bool running, float rpm);

   private:
    bool stalled_ = false;
    bool timing_ = false;
    uint32_t since_ms_ = 0;
  };

  bool was_drive_ = false;
  bool afterrun_ = false;
  uint32_t afterrun_since_ms_ = 0;
  HoldOn pumps_;
  HoldOn rad_fans_;
  HoldOn batt_fans_;
  StallDetector rad_stall_;
  StallDetector batt1_stall_;
  StallDetector batt2_stall_;
  CoolingOutputs out_;
};

}  // namespace pdu
