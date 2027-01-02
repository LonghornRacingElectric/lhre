#include "pdu_can.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

namespace pdu::can {
namespace wire {

void PutU16(uint8_t* dst, uint16_t value) {
  dst[0] = static_cast<uint8_t>(value & 0xFFu);
  dst[1] = static_cast<uint8_t>(value >> 8);
}

uint16_t GetU16(const uint8_t* src) {
  return static_cast<uint16_t>(src[0] | (src[1] << 8));
}

int16_t GetI16(const uint8_t* src) { return static_cast<int16_t>(GetU16(src)); }

uint8_t ToU8(float physical, float scale) {
  const float raw = std::round(physical / scale);
  return static_cast<uint8_t>(std::clamp(raw, 0.0f, 255.0f));
}

uint16_t ToU16(float physical, float scale) {
  const float raw = std::round(physical / scale);
  return static_cast<uint16_t>(std::clamp(raw, 0.0f, 65535.0f));
}

int16_t ToI16(float physical, float scale) {
  // INT16_MAX is the "no reading" sentinel, so real values stop one short.
  const float raw = std::round(physical / scale);
  return static_cast<int16_t>(std::clamp(raw, -32768.0f, 32766.0f));
}

}  // namespace wire

namespace {

void PutI16(uint8_t* dst, int16_t value) {
  wire::PutU16(dst, static_cast<uint16_t>(value));
}

}  // namespace

void HvcIndicators::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  dst[0] = bms_error ? 1 : 0;
  dst[1] = imd_error ? 1 : 0;
  dst[2] = shutdown_leg_1 ? 1 : 0;
  dst[3] = shutdown_leg_2 ? 1 : 0;
  dst[4] = shutdown_leg_3 ? 1 : 0;
  dst[5] = shutdown_leg_4 ? 1 : 0;
}

void HvcIndicators::Unpack(const uint8_t* src) {
  bms_error = src[0] != 0;
  imd_error = src[1] != 0;
  shutdown_leg_1 = src[2] != 0;
  shutdown_leg_2 = src[3] != 0;
  shutdown_leg_3 = src[4] != 0;
  shutdown_leg_4 = src[5] != 0;
}

void HvcPackStatus::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  wire::PutU16(dst + 0, pack_voltage_raw);
  wire::PutU16(dst + 2, tractive_current_raw);
  wire::PutU16(dst + 4, soc_raw);
  dst[6] = cell_top_temp;
  dst[7] = cell_bottom_temp;
}

void HvcPackStatus::Unpack(const uint8_t* src) {
  pack_voltage_raw = wire::GetU16(src + 0);
  tractive_current_raw = wire::GetU16(src + 2);
  soc_raw = wire::GetU16(src + 4);
  cell_top_temp = src[6];
  cell_bottom_temp = src[7];
}

void VcuBrakePedal::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  wire::PutU16(dst + 0, travel_raw);
  dst[2] = bpps_faults;
  wire::PutU16(dst + 3, brake_light_raw);
}

void VcuBrakePedal::Unpack(const uint8_t* src) {
  travel_raw = wire::GetU16(src + 0);
  bpps_faults = src[2];
  brake_light_raw = wire::GetU16(src + 3);
}

void VcuState::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  dst[0] = prndl_state;
  dst[1] = stomp_fault ? 1 : 0;
  dst[2] = r2d_buzzer ? 1 : 0;
  wire::PutU16(dst + 3, soc_estimate_raw);
  dst[5] = line_lock_enabled ? 1 : 0;
  dst[6] = event_mode;
}

void VcuState::Unpack(const uint8_t* src) {
  prndl_state = src[0];
  stomp_fault = src[1] != 0;
  r2d_buzzer = src[2] != 0;
  soc_estimate_raw = wire::GetU16(src + 3);
  line_lock_enabled = src[5] != 0;
  event_mode = src[6];
}

float InverterTemps1::hottest_module() const {
  return std::max({module_a_raw, module_b_raw, module_c_raw}) * 0.1f;
}

void InverterTemps1::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  PutI16(dst + 0, module_a_raw);
  PutI16(dst + 2, module_b_raw);
  PutI16(dst + 4, module_c_raw);
  PutI16(dst + 6, gate_driver_raw);
}

void InverterTemps1::Unpack(const uint8_t* src) {
  module_a_raw = wire::GetI16(src + 0);
  module_b_raw = wire::GetI16(src + 2);
  module_c_raw = wire::GetI16(src + 4);
  gate_driver_raw = wire::GetI16(src + 6);
}

void InverterTemps3::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  PutI16(dst + 0, coolant_raw);
  PutI16(dst + 2, hot_spot_raw);
  PutI16(dst + 4, motor_raw);
  PutI16(dst + 6, torque_shudder_raw);
}

void InverterTemps3::Unpack(const uint8_t* src) {
  coolant_raw = wire::GetI16(src + 0);
  hot_spot_raw = wire::GetI16(src + 2);
  motor_raw = wire::GetI16(src + 4);
  torque_shudder_raw = wire::GetI16(src + 6);
}

void PduBse3::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  wire::PutU16(dst, brake_pressure_raw);
}

void PduBse3::Unpack(const uint8_t* src) {
  brake_pressure_raw = wire::GetU16(src);
}

void PduStatus::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  dst[0] = pdu_state;
  dst[1] = flags;
  wire::PutU16(dst + 2, enabled_bits);
  wire::PutU16(dst + 4, fault_bits);
  dst[6] =
      static_cast<uint8_t>((vehicle_mode & 0x3u) | ((tssi_state & 0x3u) << 2) |
                           ((cooling_state & 0x3u) << 4));
  dst[7] = counter;
}

void PduStatus::Unpack(const uint8_t* src) {
  pdu_state = src[0];
  flags = src[1];
  enabled_bits = wire::GetU16(src + 2);
  fault_bits = wire::GetU16(src + 4);
  vehicle_mode = src[6] & 0x3u;
  tssi_state = (src[6] >> 2) & 0x3u;
  cooling_state = (src[6] >> 4) & 0x3u;
  counter = src[7];
}

void PduCooling::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  dst[0] = state;
  wire::PutU16(dst + 1, flags);
  dst[3] = rad_fan_speed_pct;
  dst[4] = batt_fan_speed_pct;
  dst[5] = loop_demand_pct;
  dst[6] = battery_demand_pct;
}

void PduCooling::Unpack(const uint8_t* src) {
  state = src[0];
  flags = wire::GetU16(src + 1);
  rad_fan_speed_pct = src[3];
  batt_fan_speed_pct = src[4];
  loop_demand_pct = src[5];
  battery_demand_pct = src[6];
}

void PduTemps::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  PutI16(dst + 0, loop_coolant_raw);
  PutI16(dst + 2, ambient_raw);
  PutI16(dst + 4, mcu_raw);
  PutI16(dst + 6, radiator_raw);
}

void PduTemps::Unpack(const uint8_t* src) {
  loop_coolant_raw = wire::GetI16(src + 0);
  ambient_raw = wire::GetI16(src + 2);
  mcu_raw = wire::GetI16(src + 4);
  radiator_raw = wire::GetI16(src + 6);
}

void PduSwitchOutputs::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  wire::PutU16(dst, enabled_bits);
}

void PduSwitchOutputs::Unpack(const uint8_t* src) {
  enabled_bits = wire::GetU16(src);
}

void PduLvBattery::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  wire::PutU16(dst + 0, voltage_raw);
  PutI16(dst + 2, current_raw);
  PutI16(dst + 4, temperature_raw);
}

void PduLvBattery::Unpack(const uint8_t* src) {
  voltage_raw = wire::GetU16(src + 0);
  current_raw = wire::GetI16(src + 2);
  temperature_raw = wire::GetI16(src + 4);
}

void PduChannelDiag::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  for (size_t i = 0; i < 10; ++i) {
    const uint8_t nibble = state[i] & 0x0Fu;
    dst[i / 2] |= (i % 2 == 0) ? nibble : static_cast<uint8_t>(nibble << 4);
  }
}

void PduChannelDiag::Unpack(const uint8_t* src) {
  for (size_t i = 0; i < 10; ++i) {
    state[i] = (i % 2 == 0) ? (src[i / 2] & 0x0Fu) : (src[i / 2] >> 4);
  }
}

void PduChannelCurrents::Pack(uint8_t* dst) const {
  std::memcpy(dst, current_raw, kDlc);
}

void PduChannelCurrents::Unpack(const uint8_t* src) {
  std::memcpy(current_raw, src, kDlc);
}

void PduChannelVoltages::Pack(uint8_t* dst) const {
  std::memcpy(dst, vout_raw, kDlc);
}

void PduChannelVoltages::Unpack(const uint8_t* src) {
  std::memcpy(vout_raw, src, kDlc);
}

void PduChannelsHiShutdown::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  dst[0] = current_raw[0];
  dst[1] = current_raw[1];
  dst[2] = vout_raw[0];
  dst[3] = vout_raw[1];
  dst[4] = shutdown_raw[0];
  dst[5] = shutdown_raw[1];
  dst[6] = shutdown_raw[2];
  dst[7] = static_cast<uint8_t>((shutdown_energized & 0x7u) |
                                ((shutdown_segment & 0x7u) << 3));
}

void PduChannelsHiShutdown::Unpack(const uint8_t* src) {
  current_raw[0] = src[0];
  current_raw[1] = src[1];
  vout_raw[0] = src[2];
  vout_raw[1] = src[3];
  shutdown_raw[0] = src[4];
  shutdown_raw[1] = src[5];
  shutdown_raw[2] = src[6];
  shutdown_energized = src[7] & 0x7u;
  shutdown_segment = (src[7] >> 3) & 0x7u;
}

void PduFanSpeeds::Pack(uint8_t* dst) const {
  std::memset(dst, 0, kDlc);
  wire::PutU16(dst + 0, rad_fans_rpm);
  wire::PutU16(dst + 2, batt_fans1_rpm);
  wire::PutU16(dst + 4, batt_fans2_rpm);
}

void PduFanSpeeds::Unpack(const uint8_t* src) {
  rad_fans_rpm = wire::GetU16(src + 0);
  batt_fans1_rpm = wire::GetU16(src + 2);
  batt_fans2_rpm = wire::GetU16(src + 4);
}

}  // namespace pdu::can
