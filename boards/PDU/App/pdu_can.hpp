#pragma once

#include <cstddef>
#include <cstdint>

#include "lhal/can.hpp"

// The PDU's CAN contract on the critical bus, until it moves into lib/spec.
//
// Hand-written in the shape of lib/codegen/cpp's generated structs (raw
// integer fields, scaled accessors, Pack/Unpack/ToFrame/FromFrame/Matches)
// so the migration is a type swap, not a rewrite. Everything is classic CAN,
// little-endian, byte-aligned — the lhre-2026 convention.
//
// Every ID the shared schema defines (apps/BEVO/schema/can_packets.csv, the
// authoritative copy of lhre-2026's CSV, which the dash and telemetry
// decode with) keeps that schema's layout byte for byte: the VCU, HVC and
// inverter messages the PDU reads, and the PDU's own 0x144, 0x183 and
// 0x1C8. What the schema has no message for yet (channel diagnosis,
// cooling decisions, the shutdown taps) goes out in the free part of the
// PDU's 0x18x block, 0x180 and 0x184-0x18A, ready to be added to it.
namespace pdu::can {

// Sentinels for "this hardware revision can't measure it".
inline constexpr uint8_t kNoReadingU8 = 0xFF;
inline constexpr int16_t kNoReadingI16 = 0x7FFF;

// Raw integer encoding helpers: round to nearest, saturate to the field.
namespace wire {
void PutU16(uint8_t* dst, uint16_t value);
uint16_t GetU16(const uint8_t* src);
int16_t GetI16(const uint8_t* src);
uint8_t ToU8(float physical, float scale);
uint16_t ToU16(float physical, float scale);
int16_t ToI16(float physical, float scale);
}  // namespace wire

// Frame plumbing shared by every message, in the generated API's spelling.
template <typename Derived, uint32_t Id, uint8_t Dlc>
struct Message {
  static constexpr uint32_t kFrameId = Id;
  static constexpr uint8_t kDlc = Dlc;

  static constexpr bool Matches(uint32_t frame_id) { return frame_id == Id; }

  lhal::CanFrame ToFrame() const {
    lhal::CanFrame frame;
    frame.id = Id;
    frame.len = Dlc;
    static_cast<const Derived*>(this)->Pack(frame.data);
    return frame;
  }

  // Doesn't check the frame: guard with Matches() and the length first.
  static Derived FromFrame(const lhal::CanFrame& frame) {
    Derived message;
    message.Unpack(frame.data);
    return message;
  }
};

// ---------------------------------------------------------------------------
// Received (critical bus)
// ---------------------------------------------------------------------------

// HVC → PDU, 10 Hz: "Indicators + Shutdown Status". Drives the TSSI.
struct HvcIndicators : Message<HvcIndicators, 0x134, 6> {
  bool bms_error{};
  bool imd_error{};
  bool shutdown_leg_1{};
  bool shutdown_leg_2{};
  bool shutdown_leg_3{};
  bool shutdown_leg_4{};

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// HVC → PDU, 10 Hz: "Battery Pack Status". Cell temps drive the battery fans.
struct HvcPackStatus : Message<HvcPackStatus, 0x132, 8> {
  uint16_t pack_voltage_raw{};      // phys = raw * 0.01 [V]
  uint16_t tractive_current_raw{};  // phys = raw * 0.01 [A]
  uint16_t soc_raw{};               // phys = raw * 0.01 [%]
  uint8_t cell_top_temp{};          // hottest cell [degC]
  uint8_t cell_bottom_temp{};       // coolest cell [degC]

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// VCU → *, 333 Hz: "Brake Pedal". The PDU uses the brake-light request: a
// brightness, brake_light_max_pct (0.30) while the VCU sees braking and
// brake_light_min_pct (0 by default) otherwise (lhre-2026 VCU BSE.c).
struct VcuBrakePedal : Message<VcuBrakePedal, 0x1C3, 5> {
  uint16_t travel_raw{};  // phys = raw * 0.0001 [fraction]
  uint8_t bpps_faults{};
  uint16_t brake_light_raw{};  // phys = raw * 0.001 [fraction, 0..1]

  float brake_light() const { return brake_light_raw * 0.001f; }
  void set_brake_light(float value) {
    brake_light_raw = wire::ToU16(value, 0.001f);
  }

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// VCU → *, 333 Hz: "VCU State". Drive/park gates cooling; byte 5 drives the
// line lock valve. The rev B VCU sends 8 bytes (byte 7 is its pre-gate
// line_lock_request, diagnostic only); 7 is the schema's length and all the
// PDU reads.
struct VcuState : Message<VcuState, 0x1C7, 7> {
  static constexpr uint8_t kPark = 0;
  static constexpr uint8_t kDrive = 1;

  uint8_t prndl_state{};
  bool stomp_fault{};
  bool r2d_buzzer{};
  uint16_t soc_estimate_raw{};  // phys = raw * 0.1 [%]
  // The valve command itself: the VCU's line lock request after its
  // hard-brake gate (Linelock_Ctrl AND NOT hard braking). The PDU switches
  // the valve straight from it. The dash labels it "regen enabled"; it's the
  // same bit.
  bool line_lock_enabled{};
  uint8_t event_mode{};

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// Inverter → *, 10 Hz: Cascadia "Temperatures #1" (power module temps).
struct InverterTemps1 : Message<InverterTemps1, 0x0A0, 8> {
  int16_t module_a_raw{};  // phys = raw * 0.1 [degC]
  int16_t module_b_raw{};
  int16_t module_c_raw{};
  int16_t gate_driver_raw{};

  float hottest_module() const;
  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// Inverter → *, 10 Hz: Cascadia "Temperatures #3" (coolant, motor).
struct InverterTemps3 : Message<InverterTemps3, 0x0A2, 8> {
  int16_t coolant_raw{};         // phys = raw * 0.1 [degC]
  int16_t hot_spot_raw{};        // phys = raw * 0.1 [degC]
  int16_t motor_raw{};           // phys = raw * 0.1 [degC]
  int16_t torque_shudder_raw{};  // phys = raw * 0.1 [Nm]

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// The only IDs the critical-bus hardware filter lets through.
inline constexpr uint32_t kCriticalRxIds[] = {
    InverterTemps1::kFrameId, InverterTemps3::kFrameId, HvcPackStatus::kFrameId,
    HvcIndicators::kFrameId,  VcuBrakePedal::kFrameId,  VcuState::kFrameId,
};
inline constexpr size_t kNumCriticalRxIds =
    sizeof(kCriticalRxIds) / sizeof(kCriticalRxIds[0]);

// ---------------------------------------------------------------------------
// Sent (critical bus): the shared schema's PDU messages
// ---------------------------------------------------------------------------
//
// The schema's other two PDU messages aren't sent. 0x181 "Battery Cooling"
// describes a battery coolant loop this car doesn't have. 0x182 "Temps" has
// nothing rev A measures as configured, and its Motor field decodes into the
// same motor_temp the dash shows from the inverter's 0x0A2, so any 0x182
// frame would make that reading jump. The PDU's temperatures are in PduTemps.

// PDU → VCU, 100 Hz: "BSE 3", unchanged from lhre-2026.
struct PduBse3 : Message<PduBse3, 0x1C8, 2> {
  uint16_t brake_pressure_raw{};  // phys = raw * 0.05 [psi]

  float brake_pressure() const { return brake_pressure_raw * 0.05f; }
  void set_brake_pressure(float psi) {
    brake_pressure_raw = wire::ToU16(psi, 0.05f);
  }

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// PDU → VCU, 10 Hz: "Switch Outputs". The schema's bitfield is still a
// two-bit placeholder; its 16 bits carry bit i = channel i switched on.
struct PduSwitchOutputs : Message<PduSwitchOutputs, 0x144, 2> {
  uint16_t enabled_bits{};

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// PDU → Pi, 10 Hz: "LV Battery"; the dash shows the voltage and current.
// The PDU has no tap on the 24 V node and no battery thermistor: voltage is
// the highest live output or shutdown tap, current is the sum of the
// channels with a current sense (rev A can't sense boards, linelock or
// tssi_red), and the temperature is always "no reading".
struct PduLvBattery : Message<PduLvBattery, 0x183, 6> {
  uint16_t voltage_raw{};                   // phys = raw * 0.01 [V]
  int16_t current_raw{};                    // phys = raw * 0.01 [A]
  int16_t temperature_raw = kNoReadingI16;  // phys = raw * 0.01 [degC]

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// ---------------------------------------------------------------------------
// Sent (critical bus): the PDU's own block, not in the schema yet
// ---------------------------------------------------------------------------

// PDU → *, 20 Hz: the summary a VCU or dash needs.
struct PduStatus : Message<PduStatus, 0x180, 8> {
  enum Flag : uint8_t {
    kVcuFresh = 1u << 0,
    kHvcFresh = 1u << 1,
    kInverterFresh = 1u << 2,
    kEmeterTraffic = 1u << 3,
    kBrakeLightOn = 1u << 4,
    kBseFault = 1u << 5,
    kLvBusPresent = 1u << 6,
    kWatchdogReset = 1u << 7,  // the last MCU reset was the watchdog
  };

  uint8_t pdu_state{};      // 0 boot, 1 run, 2 degraded
  uint8_t flags{};          // Flag bits
  uint16_t enabled_bits{};  // bit i: channel i switched on
  uint16_t fault_bits{};    // bit i: channel i in a fault state
  uint8_t vehicle_mode{};   // 0 unknown, 1 park, 2 drive
  uint8_t tssi_state{};     // TssiState
  uint8_t cooling_state{};  // CoolingState
  uint8_t counter{};        // rolling, +1 per frame

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// PDU → *, 10 Hz: one ChannelState nibble per channel (channel i in the
// low nibble of byte i/2 when i is even, high nibble when odd).
struct PduChannelDiag : Message<PduChannelDiag, 0x184, 5> {
  uint8_t state[10]{};

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// PDU → *, 10 Hz: channels 0–7 load current, raw * 0.05 A.
struct PduChannelCurrents : Message<PduChannelCurrents, 0x185, 8> {
  uint8_t current_raw[8]{};

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// PDU → *, 10 Hz: channels 0–7 output voltage, raw * 0.2 V.
struct PduChannelVoltages : Message<PduChannelVoltages, 0x186, 8> {
  uint8_t vout_raw[8]{};

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// PDU → *, 10 Hz: channels 8–9 plus the shutdown loop taps.
struct PduChannelsHiShutdown : Message<PduChannelsHiShutdown, 0x187, 8> {
  uint8_t current_raw[2]{};      // channels 8, 9; raw * 0.05 A
  uint8_t vout_raw[2]{};         // channels 8, 9; raw * 0.2 V
  uint8_t shutdown_raw[3]{};     // legs 1, 14, 15; raw * 0.2 V
  uint8_t shutdown_energized{};  // bits 0-2: legs 1, 14, 15
  uint8_t shutdown_segment{};    // ShutdownSegment

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// PDU → *, 10 Hz: fan tach speeds.
struct PduFanSpeeds : Message<PduFanSpeeds, 0x188, 6> {
  uint16_t rad_fans_rpm{};
  uint16_t batt_fans1_rpm{};
  uint16_t batt_fans2_rpm{};

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// PDU → *, 10 Hz: cooling decisions and fan health.
struct PduCooling : Message<PduCooling, 0x189, 8> {
  enum Flag : uint16_t {
    kPumps = 1u << 0,
    kRadFans = 1u << 1,
    kBattFans1 = 1u << 2,
    kBattFans2 = 1u << 3,
    kLoopBlind = 1u << 4,
    kBatteryBlind = 1u << 5,
    kRadFansStalled = 1u << 6,
    kBattFans1Stalled = 1u << 7,
    kBattFans2Stalled = 1u << 8,
  };

  uint8_t state{};  // CoolingState
  uint16_t flags{};
  uint8_t rad_fan_speed_pct{};
  uint8_t batt_fan_speed_pct{};
  uint8_t loop_demand_pct{};
  uint8_t battery_demand_pct{};

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// PDU → *, 10 Hz: temperatures the PDU itself measures, at the schema's
// 0.01 °C (kNoReadingI16 when not fitted or not readable on this hardware).
struct PduTemps : Message<PduTemps, 0x18A, 8> {
  int16_t loop_coolant_raw = kNoReadingI16;  // phys = raw * 0.01 [degC]
  int16_t ambient_raw = kNoReadingI16;
  int16_t mcu_raw = kNoReadingI16;
  int16_t radiator_raw = kNoReadingI16;  // rev A: no ADC on the input

  void Pack(uint8_t* dst) const;
  void Unpack(const uint8_t* src);
};

// Every frame the PDU sends, for tests and anyone checking for collisions.
inline constexpr uint32_t kSentIds[] = {
    PduBse3::kFrameId,
    PduSwitchOutputs::kFrameId,
    PduLvBattery::kFrameId,
    PduStatus::kFrameId,
    PduChannelDiag::kFrameId,
    PduChannelCurrents::kFrameId,
    PduChannelVoltages::kFrameId,
    PduChannelsHiShutdown::kFrameId,
    PduFanSpeeds::kFrameId,
    PduCooling::kFrameId,
    PduTemps::kFrameId,
};

}  // namespace pdu::can
