// Unit and traffic-profile tests for VCU CAN RX acceptance predicates and
// switch-based Dispatch paired with CanInbox software filtering.

#include "can/vehicle_rx.hpp"

#include <gtest/gtest.h>

#include <array>
#include <cstddef>
#include <cstdint>

#include "lhal/host/can.hpp"
#include "longhorn/can_inbox.hpp"

namespace vcu {
namespace {

struct SpecMessage {
  uint32_t can_id;
  uint8_t quantity;
  uint32_t frequency_hz;
  bool subscribed;
};

// All non-VCU Critical bus messages from lib/spec/messages/*.textproto,
// sorted by CAN ID within each group.
constexpr std::array<SpecMessage, 25> kCriticalSubscribed = {{
    {0x010, 1, 0, true},    // FIRMWARE_UPDATE_COMMAND_PACKET
    {0x011, 1, 0, true},    // BUS_ENABLE_DISABLE
    {0x012, 1, 0, true},    // FIRMWARE_UPDATE_DATA_PACKET
    {0x013, 1, 0, true},    // DEVICE_FIRMWARE_UPDATE_RESPONSE_PACKET
    {0x025, 1, 0, true},    // VCU_ENTER_BOOTLOADER
    {0x029, 1, 0, true},    // VCU_MODE_COMMAND
    {0x0A0, 1, 10, true},   // INVERTER_TEMPS
    {0x0A2, 1, 10, true},   // INVERTER_TEMPS_2
    {0x0A5, 1, 100, true},  // INVERTER_STATUS
    {0x0A6, 1, 10, true},   // INVERTER_CURRENT
    {0x0A7, 1, 100, true},  // INVERTER_VOLTAGE
    {0x0AA, 1, 100, true},  // INVERTER_DETAILS
    {0x0AB, 1, 100, true},  // INVERTER_FAULTS
    {0x0AC, 1, 100, true},  // INVERTER_TSO
    {0x0B0, 1, 333, true},  // INVERTER_SPEED
    {0x0C2, 1, 0, true},    // INVERTER_PARAMETER_RESPONSE
    {0x120, 1, 10, true},   // DUI_R2_D_STATUS
    {0x122, 1, 10, true},   // DUI_DRIVER_INPUTS
    {0x130, 1, 10, true},   // WHEEL_SPEED_RIDE_HEIGHT
    {0x131, 1, 100, true},  // CONTACTOR_STATUS
    {0x134, 1, 10, true},   // INDICATORS_SHUTDOWN_STATUS
    {0x136, 1, 10, true},   // BATTERY_CELL_LIMITS
    {0x144, 1, 10, true},   // SWITCH_OUTPUTS
    {0x1C8, 1, 100, true},  // BSE_3
    {0x1D9, 1, 0, true},    // BENCH_ECHO_REQUEST_CRITICAL
}};

constexpr std::array<SpecMessage, 13> kCriticalUnsubscribed = {{
    {0x026, 1, 0, false},    // CSM_ENTER_BOOTLOADER
    {0x027, 1, 0, false},    // HVC_ENTER_BOOTLOADER
    {0x028, 1, 0, false},    // USM_ENTER_BOOTLOADER
    {0x030, 1, 0, false},    // HVC_BOUNDS_PARAMETERS
    {0x050, 1, 10, false},   // HVC_CHARGER_COMMAND
    {0x051, 1, 10, false},   // CHARGER_STATUS
    {0x0D0, 33, 1, false},   // CELL_VOLTAGES (0x0D0..0x0F0)
    {0x100, 23, 1, false},   // CELL_TEMPERATURES (0x100..0x116)
    {0x132, 1, 10, false},   // BATTERY_PACK_STATUS
    {0x133, 1, 10, false},   // BATTERY_TEMPERATURE_STATUS
    {0x181, 1, 10, false},   // BATTERY_COOLING
    {0x182, 1, 10, false},   // TEMPS
    {0x183, 1, 10, false},   // LV_BATTERY
}};

constexpr std::array<SpecMessage, 7> kDataAcqSubscribed = {{
    {0x1A0, 1, 10, true},   // COOLANT_LOOP_TEMPS
    {0x1D8, 1, 0, true},    // BENCH_TEST_COMMAND
    {0x1D9, 1, 0, true},    // BENCH_ECHO_REQUEST_DATA
    {0x402, 1, 333, true},  // ACCELERATION_VECTOR_UNSPRUNG_WHEEL_SPEED_FL
    {0x403, 1, 333, true},  // ACCELERATION_VECTOR_UNSPRUNG_WHEEL_SPEED_FR
    {0x404, 1, 333, true},  // ACCELERATION_VECTOR_UNSPRUNG_WHEEL_SPEED_RL
    {0x405, 1, 333, true},  // ACCELERATION_VECTOR_UNSPRUNG_WHEEL_SPEED_RR
}};

constexpr std::array<SpecMessage, 13> kDataAcqUnsubscribed = {{
    {0x1A2, 1, 10, false},   // FAN_FLOW_SPEEDS
    {0x500, 1, 100, false},  // FL_ACCEL_RIDE_HEIGHT
    {0x501, 1, 100, false},  // FL_STRAIN_GAUGE_SUS_POT
    {0x502, 1, 100, false},  // FR_ACCEL_RIDE_HEIGHT
    {0x503, 1, 100, false},  // FR_STRAIN_GAUGE_SUS_POT
    {0x504, 1, 100, false},  // RL_ACCEL_RIDE_HEIGHT
    {0x505, 1, 100, false},  // RL_STRAIN_GAUGE_SUS_POT
    {0x506, 1, 100, false},  // RR_ACCEL_RIDE_HEIGHT
    {0x507, 1, 100, false},  // RR_STRAIN_GAUGE_SUS_POT
    {0x508, 1, 100, false},  // FL_GYRO
    {0x509, 1, 100, false},  // FR_GYRO
    {0x50A, 1, 100, false},  // RL_GYRO
    {0x50B, 1, 100, false},  // RR_GYRO
}};

lhal::CanFrame MakeFrame(uint32_t id, uint8_t len) {
  lhal::CanFrame f;
  f.id = id;
  f.len = len;
  return f;
}

TEST(VehicleRxTest, AcceptsAll25CriticalSubscribedAndRejectsAll67Unsubscribed) {
  size_t accepted_ids = 0;
  for (const auto& m : kCriticalSubscribed) {
    for (uint8_t offset = 0; offset < m.quantity; ++offset) {
      const uint32_t id = m.can_id + offset;
      EXPECT_TRUE(VehicleRx::Accepts(id)) << "expected accept for 0x"
                                          << std::hex << id;
      ++accepted_ids;
    }
  }
  EXPECT_EQ(accepted_ids, 25u);

  size_t rejected_ids = 0;
  for (const auto& m : kCriticalUnsubscribed) {
    for (uint8_t offset = 0; offset < m.quantity; ++offset) {
      const uint32_t id = m.can_id + offset;
      EXPECT_FALSE(VehicleRx::Accepts(id)) << "expected reject for 0x"
                                           << std::hex << id;
      ++rejected_ids;
    }
  }
  EXPECT_EQ(rejected_ids, 67u);
}

TEST(VehicleRxTest, AcceptsAll7DataAcqSubscribedAndRejectsAll13Unsubscribed) {
  size_t accepted_ids = 0;
  for (const auto& m : kDataAcqSubscribed) {
    for (uint8_t offset = 0; offset < m.quantity; ++offset) {
      const uint32_t id = m.can_id + offset;
      EXPECT_TRUE(WheelRx::Accepts(id)) << "expected accept for 0x" << std::hex
                                        << id;
      ++accepted_ids;
    }
  }
  EXPECT_EQ(accepted_ids, 7u);

  size_t rejected_ids = 0;
  for (const auto& m : kDataAcqUnsubscribed) {
    for (uint8_t offset = 0; offset < m.quantity; ++offset) {
      const uint32_t id = m.can_id + offset;
      EXPECT_FALSE(WheelRx::Accepts(id)) << "expected reject for 0x" << std::hex
                                         << id;
      ++rejected_ids;
    }
  }
  EXPECT_EQ(rejected_ids, 13u);
}

TEST(VehicleRxTest, FilteredInboxAndSwitchDispatchCutChecksFrom35701To2465) {
  lhal::host::Can critical_bus;
  lhal::host::Can data_bus;
  longhorn::CanInbox critical_inbox;
  longhorn::CanInbox data_inbox;
  critical_inbox.Attach(&critical_bus, &VehicleRx::Accepts);
  data_inbox.Attach(&data_bus, &WheelRx::Accepts);

  VehicleRx vehicle_rx;
  WheelRx wheel_rx;

  // Baseline linear TryDecode checks for 1 second of spec bus traffic.
  uint32_t baseline_linear_checks = 0;
  uint32_t unsubscribed_frames_per_sec = 0;
  for (size_t i = 0; i < kCriticalSubscribed.size(); ++i) {
    baseline_linear_checks +=
        static_cast<uint32_t>(i + 1) * kCriticalSubscribed[i].frequency_hz;
  }
  for (const auto& m : kCriticalUnsubscribed) {
    const uint32_t frames = m.frequency_hz * m.quantity;
    unsubscribed_frames_per_sec += frames;
    baseline_linear_checks +=
        static_cast<uint32_t>(kCriticalSubscribed.size()) * frames;
  }
  for (size_t i = 0; i < kDataAcqSubscribed.size(); ++i) {
    baseline_linear_checks +=
        static_cast<uint32_t>(i + 1) * kDataAcqSubscribed[i].frequency_hz;
  }
  for (const auto& m : kDataAcqUnsubscribed) {
    const uint32_t frames = m.frequency_hz * m.quantity;
    unsubscribed_frames_per_sec += frames;
    baseline_linear_checks +=
        static_cast<uint32_t>(kDataAcqSubscribed.size()) * frames;
  }
  EXPECT_EQ(unsubscribed_frames_per_sec, 1336u);
  EXPECT_EQ(baseline_linear_checks, 35701u);

  // Drive the same 1-second traffic through the filtered inboxes and
  // switch-based Dispatch, draining after each frame batch so the 64-slot
  // ring buffer never fills during steady-state 1 s replay.
  uint32_t switch_try_decode_checks = 0;
  auto drain_critical = [&](uint32_t now_ms) {
    lhal::CanFrame frame;
    while (critical_inbox.Pop(&frame)) {
      EXPECT_TRUE(vehicle_rx.Dispatch(frame, now_ms));
      ++switch_try_decode_checks;
    }
  };
  auto drain_data = [&](uint32_t now_ms) {
    lhal::CanFrame frame;
    while (data_inbox.Pop(&frame)) {
      EXPECT_TRUE(wheel_rx.Dispatch(frame, now_ms));
      ++switch_try_decode_checks;
    }
  };

  for (const auto& m : kCriticalSubscribed) {
    for (uint32_t n = 0; n < m.frequency_hz; ++n) {
      critical_bus.Inject(MakeFrame(m.can_id, 8));
      drain_critical(n);
    }
  }
  for (const auto& m : kCriticalUnsubscribed) {
    for (uint32_t n = 0; n < m.frequency_hz; ++n) {
      for (uint8_t offset = 0; offset < m.quantity; ++offset) {
        critical_bus.Inject(MakeFrame(m.can_id + offset, 8));
      }
      drain_critical(n);
    }
  }
  for (const auto& m : kDataAcqSubscribed) {
    for (uint32_t n = 0; n < m.frequency_hz; ++n) {
      data_bus.Inject(MakeFrame(m.can_id, 8));
      drain_data(n);
    }
  }
  for (const auto& m : kDataAcqUnsubscribed) {
    for (uint32_t n = 0; n < m.frequency_hz; ++n) {
      for (uint8_t offset = 0; offset < m.quantity; ++offset) {
        data_bus.Inject(MakeFrame(m.can_id + offset, 8));
      }
      drain_data(n);
    }
  }

  EXPECT_EQ(switch_try_decode_checks, 2465u);
  EXPECT_EQ(critical_inbox.dropped(), 0u);
  EXPECT_EQ(data_inbox.dropped(), 0u);
}

TEST(VehicleRxTest, FilteredInboxPreventsDropsDuring56FrameHvcCellBurst) {
  lhal::host::Can filtered_bus;
  lhal::host::Can unfiltered_bus;
  longhorn::CanInbox filtered_inbox;
  longhorn::CanInbox unfiltered_inbox;
  filtered_inbox.Attach(&filtered_bus, &VehicleRx::Accepts);
  unfiltered_inbox.Attach(&unfiltered_bus);

  // Inject the 56-frame HVC cell telemetry burst (33 voltages + 23 temps).
  for (uint32_t id = 0x0D0; id < 0x0D0 + 33; ++id) {
    filtered_bus.Inject(MakeFrame(id, 8));
    unfiltered_bus.Inject(MakeFrame(id, 8));
  }
  for (uint32_t id = 0x100; id < 0x100 + 23; ++id) {
    filtered_bus.Inject(MakeFrame(id, 8));
    unfiltered_bus.Inject(MakeFrame(id, 8));
  }

  // Inject 20 subscribed Critical frames before the control loop drains.
  constexpr uint32_t kSubscribedFrames = 20;
  for (uint32_t i = 0; i < kSubscribedFrames; ++i) {
    lhal::CanFrame frame = MakeFrame(0x131, 4);  // CONTACTOR_STATUS
    filtered_bus.Inject(frame);
    unfiltered_bus.Inject(frame);
  }

  // Unfiltered inbox overflows (56 + 20 = 76 > 64 -> 12 dropped).
  EXPECT_EQ(unfiltered_inbox.dropped(), 12u);

  // Filtered inbox drops nothing and retains all 20 subscribed frames.
  EXPECT_EQ(filtered_inbox.dropped(), 0u);
  VehicleRx rx;
  lhal::CanFrame out;
  uint32_t decoded = 0;
  while (filtered_inbox.Pop(&out)) {
    ASSERT_TRUE(rx.Dispatch(out, 100));
    ++decoded;
  }
  EXPECT_EQ(decoded, kSubscribedFrames);
  EXPECT_EQ(rx.contactor_status.count, kSubscribedFrames);
}

}  // namespace
}  // namespace vcu
