#include "can/critical_frames.hpp"

#include <gtest/gtest.h>

#include <functional>

#include "can/field_ranges.hpp"
#include "lhre_can_vcu.hpp"
#include "safety/faults.hpp"

namespace {

// The generated setters cast to the raw integer without saturating, so a
// value past the field's range would wrap on the bus.
TEST(CriticalFrames, TorqueRequestSaturatesAtTheFieldRange) {
  vcu::ControlSnapshot s;
  const vcu::InverterParams p;

  s.torque_command = 5000.0f;
  EXPECT_NEAR(vcu::TorqueCommandFrame(s, p).torque_request(), vcu::kS16Nm,
              0.05f);
  s.torque_command = -5000.0f;
  EXPECT_NEAR(vcu::TorqueCommandFrame(s, p).torque_request(), -vcu::kS16Nm,
              0.05f);
  s.torque_command = -33.5f;
  EXPECT_NEAR(vcu::TorqueCommandFrame(s, p).torque_request(), -33.5f, 0.05f);
}

TEST(CriticalFrames, BrakeBiasSaturatesAtZeroAndOne) {
  vcu::ControlSnapshot s;

  s.brake_bias = 3.0f;
  EXPECT_NEAR(vcu::BrakesFrame(s).brake_bias(), 1.0f, 0.005f);
  s.brake_bias = -0.5f;
  EXPECT_NEAR(vcu::BrakesFrame(s).brake_bias(), 0.0f, 0.005f);
  s.brake_bias = 0.62f;
  EXPECT_NEAR(vcu::BrakesFrame(s).brake_bias(), 0.62f, 0.005f);
}

TEST(CriticalFrames, TorqueCommandCarriesTheLimitAndNeverASpeedRequest) {
  vcu::ControlSnapshot s;
  vcu::InverterParams p;
  p.torque_limit_nm = 180.0f;
  for (const bool enable : {false, true}) {
    s.inverter_enable = enable;
    const auto cmd = vcu::TorqueCommandFrame(s, p);
    EXPECT_EQ(cmd.enable, enable);
    EXPECT_TRUE(cmd.direction);  // forward
    EXPECT_EQ(cmd.rpm_request, 0);
    EXPECT_NEAR(cmd.torque_limit(), 180.0f, 0.05f);
  }

  p.torque_limit_nm = 5000.0f;
  EXPECT_NEAR(vcu::TorqueCommandFrame(s, p).torque_limit(), vcu::kS16Nm, 0.05f);
  p.torque_limit_nm = -10.0f;
  EXPECT_EQ(vcu::TorqueCommandFrame(s, p).torque_limit_raw, 0);
}

// Each value below is different, so a frame that takes the value of another
// field fails.
TEST(CriticalFrames, PedalFramesKeepTheTwoSensorsApart) {
  vcu::ControlSnapshot s;
  s.analog.apps1.source_v = 1.1f;
  s.analog.apps2.source_v = 2.2f;
  s.pedals.apps1_travel = 0.31f;
  s.pedals.apps2_travel = 0.42f;
  s.pedals.pedal_travel = 0.53f;
  const auto volts = vcu::AppsVoltagesFrame(s);
  EXPECT_NEAR(volts.apps1_voltage(), 1.1f, 1e-3f);
  EXPECT_NEAR(volts.apps2_voltage(), 2.2f, 1e-3f);
  EXPECT_NEAR(volts.apps1_travel(), 0.31f, 1e-3f);
  EXPECT_NEAR(volts.apps2_travel(), 0.42f, 1e-3f);
  EXPECT_NEAR(vcu::AccelPedalFrame(s).accelerator_pedal_travel(), 0.53f, 1e-3f);

  // The accessors above scale both ways, so a wrong scale cancels out. The
  // bus carries travel in steps of 0.0001.
  const lhal::CanFrame frame = volts.ToFrame();
  EXPECT_NEAR(frame.data[4] | frame.data[5] << 8, 3100, 1);
  EXPECT_NEAR(frame.data[6] | frame.data[7] << 8, 4200, 1);

  s.analog.apps1.source_v = s.analog.apps2.source_v = 9.0f;
  s.pedals.pedal_travel = 9.0f;
  EXPECT_NEAR(vcu::AppsVoltagesFrame(s).apps1_voltage(), vcu::kU16Volts, 1e-3f);
  EXPECT_NEAR(vcu::AppsVoltagesFrame(s).apps2_voltage(), vcu::kU16Volts, 1e-3f);
  EXPECT_NEAR(vcu::AccelPedalFrame(s).accelerator_pedal_travel(),
              vcu::kU16Fraction, 1e-3f);
  s.analog.apps1.source_v = s.analog.apps2.source_v = -1.0f;
  s.pedals.pedal_travel = -1.0f;
  EXPECT_EQ(vcu::AppsVoltagesFrame(s).apps1_voltage_raw, 0);
  EXPECT_EQ(vcu::AppsVoltagesFrame(s).apps2_voltage_raw, 0);
  EXPECT_EQ(vcu::AccelPedalFrame(s).accelerator_pedal_travel_raw, 0);
}

TEST(CriticalFrames, BrakeFramesKeepFrontRearAndPostLockApart) {
  vcu::ControlSnapshot s;
  s.analog.bse1.source_v = 1.5f;
  s.analog.bse2.source_v = 2.5f;
  s.pedals.bse1_psi = 410.0f;
  s.pedals.bse2_psi = 320.0f;
  s.bse3_psi = 230.0f;
  s.pedals.brake_light = 0.75f;
  const auto volts = vcu::BseVoltagesFrame(s);
  EXPECT_NEAR(volts.bse_front_voltage(), 1.5f, 1e-3f);
  EXPECT_NEAR(volts.bse_rear_voltage(), 2.5f, 1e-3f);
  const auto brakes = vcu::BrakesFrame(s);
  EXPECT_NEAR(brakes.brake_pressure_front(), 410.0f, 0.1f);
  EXPECT_NEAR(brakes.brake_pressure_rear_pre_lock(), 320.0f, 0.1f);
  EXPECT_NEAR(brakes.brake_pressure_rear_post_lock(), 230.0f, 0.1f);
  EXPECT_NEAR(vcu::BrakePedalFrame(s).brake_light_percent(), 0.75f, 0.01f);

  s.analog.bse1.source_v = s.analog.bse2.source_v = 9.0f;
  s.pedals.bse1_psi = s.pedals.bse2_psi = s.bse3_psi = 9000.0f;
  EXPECT_NEAR(vcu::BseVoltagesFrame(s).bse_front_voltage(), vcu::kU16Volts,
              1e-3f);
  EXPECT_NEAR(vcu::BseVoltagesFrame(s).bse_rear_voltage(), vcu::kU16Volts,
              1e-3f);
  EXPECT_NEAR(vcu::BrakesFrame(s).brake_pressure_front(), vcu::kU16Psi, 0.1f);
  EXPECT_NEAR(vcu::BrakesFrame(s).brake_pressure_rear_pre_lock(), vcu::kU16Psi,
              0.1f);
  EXPECT_NEAR(vcu::BrakesFrame(s).brake_pressure_rear_post_lock(), vcu::kU16Psi,
              0.1f);
  s.analog.bse1.source_v = s.analog.bse2.source_v = -1.0f;
  s.pedals.bse1_psi = s.pedals.bse2_psi = s.bse3_psi = -5.0f;
  EXPECT_EQ(vcu::BseVoltagesFrame(s).bse_front_voltage_raw, 0);
  EXPECT_EQ(vcu::BseVoltagesFrame(s).bse_rear_voltage_raw, 0);
  EXPECT_EQ(vcu::BrakesFrame(s).brake_pressure_front_raw, 0);
  EXPECT_EQ(vcu::BrakesFrame(s).brake_pressure_rear_pre_lock_raw, 0);
  EXPECT_EQ(vcu::BrakesFrame(s).brake_pressure_rear_post_lock_raw, 0);
}

struct FlagCase {
  const char* name;
  bool vcu::PedalOutputs::* set;
  std::function<bool(const vcu::ControlSnapshot&)> sent;
};

TEST(CriticalFrames, EachPedalFaultSetsItsOwnFlagAndNoOther) {
  using S = vcu::ControlSnapshot;
  using P = vcu::PedalOutputs;
  const FlagCase cases[] = {
      {"apps1 disconnect", &P::apps1_disconnect,
       [](const S& s) {
         return vcu::AccelPedalFrame(s).apps_faults_apps1_disconnect;
       }},
      {"apps2 disconnect", &P::apps2_disconnect,
       [](const S& s) {
         return vcu::AccelPedalFrame(s).apps_faults_apps2_disconnect;
       }},
      {"apps1 out of range", &P::apps1_out_of_range,
       [](const S& s) {
         return vcu::AccelPedalFrame(s).apps_faults_apps1_out_range;
       }},
      {"apps2 out of range", &P::apps2_out_of_range,
       [](const S& s) {
         return vcu::AccelPedalFrame(s).apps_faults_apps2_out_range;
       }},
      {"apps mismatch", &P::apps_mismatch,
       [](const S& s) {
         return vcu::AccelPedalFrame(s).apps_faults_apps_mismatch;
       }},
      {"apps implausible", &P::apps_implausible,
       [](const S& s) {
         return vcu::AccelPedalFrame(s).apps_faults_apps_implause;
       }},
      {"bse1 disconnect", &P::bse1_disconnect,
       [](const S& s) {
         return vcu::BrakesFrame(s).bse_faults_bse1_disconnect;
       }},
      {"bse2 disconnect", &P::bse2_disconnect,
       [](const S& s) {
         return vcu::BrakesFrame(s).bse_faults_bse2_disconnect;
       }},
      {"bse1 out of range", &P::bse1_out_of_range,
       [](const S& s) {
         return vcu::BrakesFrame(s).bse_faults_bse1_out_range;
       }},
      {"bse2 out of range", &P::bse2_out_of_range,
       [](const S& s) {
         return vcu::BrakesFrame(s).bse_faults_bse2_out_range;
       }},
      {"brake over throttle", &P::brake_over_throttle,
       [](const S& s) { return vcu::DriveStateFrame(s).stomp_fault; }},
  };
  for (const FlagCase& set : cases) {
    S s;
    s.pedals.*set.set = true;
    for (const FlagCase& sent : cases) {
      EXPECT_EQ(sent.sent(s), &set == &sent)
          << set.name << " is set, flag of " << sent.name;
    }
  }
}

TEST(CriticalFrames, SteeringAngleKeepsItsSignAndSaturates) {
  vcu::ControlSnapshot s;
  s.steering.angle_deg = -42.0f;
  EXPECT_NEAR(vcu::SteeringFrame(s).steering_column_angle(), -42.0f, 0.01f);
  s.steering.angle_deg = 500.0f;
  EXPECT_NEAR(vcu::SteeringFrame(s).steering_column_angle(), vcu::kS16Deg,
              0.01f);
  s.steering.angle_deg = -500.0f;
  EXPECT_NEAR(vcu::SteeringFrame(s).steering_column_angle(), -vcu::kS16Deg,
              0.01f);
}

TEST(CriticalFrames, DriveStateReportsDriveOnlyInDrive) {
  vcu::ControlSnapshot s;
  for (const auto state :
       {vcu::VcuState::kInit, vcu::VcuState::kIdle, vcu::VcuState::kPrecharge,
        vcu::VcuState::kTsActive, vcu::VcuState::kRtdWait,
        vcu::VcuState::kDrive, vcu::VcuState::kFault,
        vcu::VcuState::kBspdTripped}) {
    s.state = state;
    EXPECT_EQ(vcu::DriveStateFrame(s).prndl_state,
              state == vcu::VcuState::kDrive ? 1 : 0)
        << lhre::can::ToString(state);
  }
}

TEST(CriticalFrames, DriveStateKeepsItsFlagsApart) {
  vcu::ControlSnapshot s;
  s.event_mode = lhre::can::EventMode::kAcceleration;
  s.battery.soe_pct = 63.0f;
  auto ds = vcu::DriveStateFrame(s);
  EXPECT_EQ(ds.event_mode, static_cast<uint8_t>(s.event_mode));
  EXPECT_NEAR(ds.state_of_charge_estimate(), 63.0f, 0.1f);
  EXPECT_FALSE(ds.ready_to_drive_buzzer || ds.line_lock_enabled ||
               ds.line_lock_request);

  s.buzzer = true;
  ds = vcu::DriveStateFrame(s);
  EXPECT_TRUE(ds.ready_to_drive_buzzer);
  EXPECT_FALSE(ds.line_lock_enabled || ds.line_lock_request);
  s.buzzer = false;

  // The request is the firmware's, "enabled" is the readback of the gate.
  s.linelock_request = true;
  ds = vcu::DriveStateFrame(s);
  EXPECT_TRUE(ds.line_lock_request);
  EXPECT_FALSE(ds.line_lock_enabled || ds.ready_to_drive_buzzer);
  s.linelock_request = false;
  s.inputs.linelock_out = true;
  ds = vcu::DriveStateFrame(s);
  EXPECT_TRUE(ds.line_lock_enabled);
  EXPECT_FALSE(ds.line_lock_request || ds.ready_to_drive_buzzer);

  s.battery.soe_pct = 140.0f;
  EXPECT_NEAR(vcu::DriveStateFrame(s).state_of_charge_estimate(), 100.0f, 0.1f);
  s.battery.soe_pct = -5.0f;
  EXPECT_NEAR(vcu::DriveStateFrame(s).state_of_charge_estimate(), 0.0f, 0.1f);
}

// The spec says that bit i of the fault word is VcuFaultBits entry i, which
// is also bit i of the firmware's fault mask. The dash and the logs decode
// the word, so check the bytes on the bus and not the generated field names.
TEST(CriticalFrames, FaultWordOnTheBusIsTheFirmwareFaultMask) {
  constexpr uint32_t kLast = vcu::kFaultCoolantOvertemp;
  for (uint32_t bit = 1; bit <= kLast; bit <<= 1) {
    vcu::ControlSnapshot s;
    s.faults = bit;
    const lhal::CanFrame frame = vcu::FaultsFrame(s).ToFrame();
    const uint32_t word = frame.data[0] | frame.data[1] << 8 |
                          frame.data[2] << 16 |
                          static_cast<uint32_t>(frame.data[3]) << 24;
    EXPECT_EQ(word, bit);
  }
}

TEST(CriticalFrames, FaultFrameCarriesTheStateAndTheLatch) {
  vcu::ControlSnapshot s;
  EXPECT_FALSE(vcu::FaultsFrame(s).brake_flags_latched);
  s.primary_fault = lhre::can::VcuFaultCode::kHvcTimeout;
  s.state = vcu::VcuState::kFault;
  s.brake_flags_latched = true;
  s.fault_resets = 7;
  const auto vf = vcu::FaultsFrame(s);
  EXPECT_EQ(vf.primary_fault, lhre::can::VcuFaultCode::kHvcTimeout);
  EXPECT_EQ(vf.state, vcu::VcuState::kFault);
  EXPECT_TRUE(vf.brake_flags_latched);
  EXPECT_EQ(vf.fault_resets, 7);
}

TEST(CriticalFrames, EnergyFrameKeepsNetAndRegenApart) {
  vcu::ControlSnapshot s;
  s.battery.net_energy_wh = 5200.0;
  s.battery.regen_energy_wh = 310.0;
  EXPECT_NEAR(vcu::EnergyFrame(s).net_energy(), 5200.0f, 0.01f);
  EXPECT_NEAR(vcu::EnergyFrame(s).regen_energy(), 310.0f, 0.01f);
  s.battery.net_energy_wh = s.battery.regen_energy_wh = -1.0;
  EXPECT_EQ(vcu::EnergyFrame(s).net_energy_raw, 0u);
  EXPECT_EQ(vcu::EnergyFrame(s).regen_energy_raw, 0u);
}

TEST(CriticalFrames, TorquePathReportsEachStage) {
  vcu::ControlSnapshot s;
  s.torque.lookup = 200.0f;
  s.torque.derated = 190.0f;
  s.torque.power_limited = 150.0f;
  s.torque.traction = 120.0f;
  const auto tp = vcu::TorquePathFrame(s);
  EXPECT_NEAR(tp.torque_lookup(), 200.0f, 0.1f);
  EXPECT_NEAR(tp.torque_derated(), 190.0f, 0.1f);
  EXPECT_NEAR(tp.torque_power_limited(), 150.0f, 0.1f);
  EXPECT_NEAR(tp.torque_traction_controlled(), 120.0f, 0.1f);

  s.torque.lookup = s.torque.derated = -1.0f;
  s.torque.power_limited = s.torque.traction = -1.0f;
  EXPECT_EQ(vcu::TorquePathFrame(s).torque_lookup_raw, 0);
  EXPECT_EQ(vcu::TorquePathFrame(s).torque_derated_raw, 0);
  EXPECT_EQ(vcu::TorquePathFrame(s).torque_power_limited_raw, 0);
  EXPECT_EQ(vcu::TorquePathFrame(s).torque_traction_controlled_raw, 0);
}

TEST(CriticalFrames, FaultClearWritesZeroToTheClearAddress) {
  vcu::InverterParams p;
  p.fault_clear_address = 33;  // not the default
  const auto clear = vcu::FaultClearFrame(p);
  EXPECT_EQ(clear.parameter_address, 33);
  EXPECT_TRUE(clear.r_w);  // write
  EXPECT_EQ(clear.data_to_be_written, 0);
}

}  // namespace
