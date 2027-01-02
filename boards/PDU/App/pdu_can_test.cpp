// CAN contract: byte layouts against lhre-2026's generated packers
// (drivers/longhorn-lib/can_ids.c) and this year's shared schema
// (apps/BEVO/schema/can_packets.csv), and round trips for the PDU's own
// frames.

#include <gtest/gtest.h>

#include <algorithm>
#include <iterator>
#include <set>

#include "pdu_can.hpp"

namespace {

using namespace pdu::can;

TEST(PduCan, VcuStateLayoutMatchesLhre2026) {
  // unpack_vcu_state: [0] prndl, [1] stomp, [2] r2d, [3..4] soc*10,
  // [5] line lock, [6] event mode.
  lhal::CanFrame f;
  f.id = 0x1C7;
  f.len = 7;
  const uint8_t bytes[] = {1, 0, 1, 0xE8, 0x03, 1, 4};
  std::copy(std::begin(bytes), std::end(bytes), f.data);
  ASSERT_TRUE(VcuState::Matches(f.id));
  const VcuState s = VcuState::FromFrame(f);
  EXPECT_EQ(s.prndl_state, VcuState::kDrive);
  EXPECT_FALSE(s.stomp_fault);
  EXPECT_TRUE(s.r2d_buzzer);
  EXPECT_EQ(s.soc_estimate_raw, 1000);  // 100.0 %
  EXPECT_TRUE(s.line_lock_enabled);
  EXPECT_EQ(s.event_mode, 4);
}

TEST(PduCan, BrakePedalLightRequestIsAFraction) {
  // lhre-2026 VCU sends brake_light_pct = 0.30 → raw 300 at bytes 3..4.
  VcuBrakePedal p;
  p.set_brake_light(0.30f);
  const lhal::CanFrame f = p.ToFrame();
  EXPECT_EQ(f.id, 0x1C3u);
  EXPECT_EQ(f.len, 5);
  EXPECT_EQ(f.data[3], 300 & 0xFF);
  EXPECT_EQ(f.data[4], 300 >> 8);
  EXPECT_NEAR(VcuBrakePedal::FromFrame(f).brake_light(), 0.30f, 1e-6f);
}

TEST(PduCan, HvcFramesDecode) {
  HvcIndicators ind;
  ind.imd_error = true;
  const lhal::CanFrame fi = ind.ToFrame();
  EXPECT_EQ(fi.id, 0x134u);
  EXPECT_EQ(fi.data[0], 0);  // bms first
  EXPECT_EQ(fi.data[1], 1);  // then imd
  EXPECT_TRUE(HvcIndicators::FromFrame(fi).imd_error);

  HvcPackStatus pack;
  pack.cell_top_temp = 47;
  pack.cell_bottom_temp = 31;
  const lhal::CanFrame fp = pack.ToFrame();
  EXPECT_EQ(fp.data[6], 47);
  EXPECT_EQ(fp.data[7], 31);
}

TEST(PduCan, InverterTemperaturesAreSignedTenths) {
  InverterTemps3 t3;
  t3.coolant_raw = 452;  // 45.2 °C
  t3.motor_raw = -15;    // -1.5 °C
  const InverterTemps3 back = InverterTemps3::FromFrame(t3.ToFrame());
  EXPECT_EQ(back.coolant_raw, 452);
  EXPECT_EQ(back.motor_raw, -15);

  InverterTemps1 t1;
  t1.module_a_raw = 400;
  t1.module_b_raw = 655;
  t1.module_c_raw = 512;
  EXPECT_NEAR(InverterTemps1::FromFrame(t1.ToFrame()).hottest_module(), 65.5f,
              1e-4f);
}

TEST(PduCan, Bse3IsByteIdenticalToLhre2026) {
  // pack_bse_3: raw = psi / 0.05, little-endian, DLC 2.
  PduBse3 b;
  b.set_brake_pressure(1500.0f);
  const lhal::CanFrame f = b.ToFrame();
  EXPECT_EQ(f.id, 0x1C8u);
  EXPECT_EQ(f.len, 2);
  EXPECT_EQ(f.data[0], 0x30);  // 30000 = 0x7530
  EXPECT_EQ(f.data[1], 0x75);
}

TEST(PduCan, SwitchOutputsIsTheSchemasTwoByteBitfield) {
  // 0x144 "Switch Outputs", DLC 2: bit i = channel i.
  PduSwitchOutputs s;
  s.enabled_bits = 0x0281;  // boards, tssi_green, spare
  const lhal::CanFrame f = s.ToFrame();
  EXPECT_EQ(f.id, 0x144u);
  EXPECT_EQ(f.len, 2);
  EXPECT_EQ(f.data[0], 0x81);
  EXPECT_EQ(f.data[1], 0x02);
  EXPECT_EQ(PduSwitchOutputs::FromFrame(f).enabled_bits, 0x0281);
}

TEST(PduCan, LvBatteryMatchesTheSchema) {
  // 0x183 "LV Battery", DLC 6: voltage uint16 0.01 V, current int16
  // 0.01 A, temperature int16 0.01 °C.
  PduLvBattery lv;
  lv.voltage_raw = 2410;  // 24.10 V
  lv.current_raw = -150;  // -1.50 A
  const lhal::CanFrame f = lv.ToFrame();
  EXPECT_EQ(f.id, 0x183u);
  EXPECT_EQ(f.len, 6);
  EXPECT_EQ(f.data[0], 2410 & 0xFF);
  EXPECT_EQ(f.data[1], 2410 >> 8);
  EXPECT_EQ(f.data[2], 0x6A);  // -150 = 0xFF6A
  EXPECT_EQ(f.data[3], 0xFF);
  EXPECT_EQ(f.data[4], 0xFF);  // no battery thermistor: 0x7FFF
  EXPECT_EQ(f.data[5], 0x7F);
  const PduLvBattery back = PduLvBattery::FromFrame(f);
  EXPECT_EQ(back.voltage_raw, 2410);
  EXPECT_EQ(back.current_raw, -150);
  EXPECT_EQ(back.temperature_raw, kNoReadingI16);
}

TEST(PduCan, SentIdsAreUniqueAndStayOffTheSchemasOtherIds) {
  const std::set<uint32_t> ids(std::begin(kSentIds), std::end(kSentIds));
  EXPECT_EQ(ids.size(), std::size(kSentIds));
  // The schema's 0x181 and 0x182 have other layouts; dash and telemetry
  // decode anything there with them.
  EXPECT_EQ(ids.count(0x181), 0u);
  EXPECT_EQ(ids.count(0x182), 0u);
  for (const uint32_t rx : kCriticalRxIds) {
    EXPECT_EQ(ids.count(rx), 0u) << std::hex << rx;
  }
}

TEST(PduCan, StatusPacksModesIntoOneByte) {
  PduStatus s;
  s.pdu_state = 1;
  s.flags = PduStatus::kVcuFresh | PduStatus::kBrakeLightOn;
  s.enabled_bits = 0x0201;  // boards + spare
  s.fault_bits = 0x0080;    // tssi_green
  s.vehicle_mode = 2;
  s.tssi_state = 2;
  s.cooling_state = 3;
  s.counter = 9;
  const lhal::CanFrame f = s.ToFrame();
  EXPECT_EQ(f.data[6], 2 | (2 << 2) | (3 << 4));
  const PduStatus back = PduStatus::FromFrame(f);
  EXPECT_EQ(back.flags, s.flags);
  EXPECT_EQ(back.enabled_bits, 0x0201);
  EXPECT_EQ(back.fault_bits, 0x0080);
  EXPECT_EQ(back.vehicle_mode, 2);
  EXPECT_EQ(back.tssi_state, 2);
  EXPECT_EQ(back.cooling_state, 3);
  EXPECT_EQ(back.counter, 9);
}

TEST(PduCan, ChannelDiagNibbles) {
  PduChannelDiag d;
  for (uint8_t i = 0; i < 10; ++i) {
    d.state[i] = i;
  }
  const lhal::CanFrame f = d.ToFrame();
  EXPECT_EQ(f.len, 5);
  EXPECT_EQ(f.data[0], 0x10);  // channel 0 low nibble, channel 1 high
  EXPECT_EQ(f.data[4], 0x98);
  const PduChannelDiag back = PduChannelDiag::FromFrame(f);
  for (uint8_t i = 0; i < 10; ++i) {
    EXPECT_EQ(back.state[i], i);
  }
}

TEST(PduCan, ShutdownByteRoundTrips) {
  PduChannelsHiShutdown m;
  m.shutdown_energized = 0x3;  // legs 1 and 14
  m.shutdown_segment = 3;      // open between 14 and 15
  m.shutdown_raw[0] = 120;
  const PduChannelsHiShutdown back =
      PduChannelsHiShutdown::FromFrame(m.ToFrame());
  EXPECT_EQ(back.shutdown_energized, 0x3);
  EXPECT_EQ(back.shutdown_segment, 3);
  EXPECT_EQ(back.shutdown_raw[0], 120);
}

TEST(PduCan, RemainingFramesRoundTrip) {
  PduCooling c;
  c.state = 2;
  c.flags = PduCooling::kPumps | PduCooling::kBattFans2Stalled;
  c.rad_fan_speed_pct = 55;
  const PduCooling cb = PduCooling::FromFrame(c.ToFrame());
  EXPECT_EQ(cb.flags, c.flags);
  EXPECT_EQ(cb.rad_fan_speed_pct, 55);

  PduTemps t;
  t.mcu_raw = 3120;  // 31.20 °C
  const PduTemps tb = PduTemps::FromFrame(t.ToFrame());
  EXPECT_EQ(tb.mcu_raw, 3120);
  EXPECT_EQ(tb.loop_coolant_raw, kNoReadingI16);

  PduFanSpeeds fs;
  fs.batt_fans2_rpm = 4321;
  EXPECT_EQ(PduFanSpeeds::FromFrame(fs.ToFrame()).batt_fans2_rpm, 4321);
}

TEST(PduCan, EncodersRoundAndSaturate) {
  EXPECT_EQ(wire::ToU16(-5.0f, 1.0f), 0);
  EXPECT_EQ(wire::ToU16(1e9f, 1.0f), 65535);
  EXPECT_EQ(wire::ToU8(0.249f, 0.05f), 5);  // rounds to nearest
  EXPECT_EQ(wire::ToI16(-12.34f, 0.1f), -123);
  // INT16_MAX means "no reading", so real values stop one short.
  EXPECT_EQ(wire::ToI16(1e6f, 0.1f), 32766);
}

}  // namespace
