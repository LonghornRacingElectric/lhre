// Cooling state machine: drive / after-run / thermal, demand curves, blind
// fallbacks, and fan stall detection.

#include <gtest/gtest.h>

#include "cooling.hpp"
#include "pdu_config.hpp"

namespace {

using namespace pdu;

constexpr uint32_t kTickMs = 10;

struct Rig {
  const CoolingOutputs& Run(uint32_t ms, const CoolingInputs& in) {
    for (uint32_t t = 0; t < ms; t += kTickMs) {
      controller.Update(now, in);
      now += kTickMs;
    }
    return controller.outputs();
  }

  CoolingController controller;
  uint32_t now = 0;
};

CoolingInputs CoolCar(bool drive) {
  CoolingInputs in;
  in.vehicle_drive = drive;
  in.inverter_coolant = {true, 25.0f};
  in.inverter_module = {true, 30.0f};
  in.motor_winding = {true, 30.0f};
  in.battery_cell_max = {true, 25.0f};
  return in;
}

TEST(Cooling, IdleCarIsOff) {
  Rig rig;
  const CoolingOutputs& out = rig.Run(1000, CoolingInputs{});
  EXPECT_EQ(out.state, CoolingState::kOff);
  EXPECT_FALSE(out.pumps || out.rad_fans || out.batt_fans1 || out.batt_fans2);
  // Not driving: missing temperatures don't matter yet.
  EXPECT_FALSE(out.loop_blind);
  EXPECT_FALSE(out.battery_blind);
}

TEST(Cooling, DriveRunsPumpsFansOnlyOnDemand) {
  Rig rig;
  const CoolingOutputs& out = rig.Run(1000, CoolCar(true));
  EXPECT_EQ(out.state, CoolingState::kDrive);
  EXPECT_TRUE(out.pumps);
  EXPECT_FALSE(out.rad_fans);
  EXPECT_FALSE(out.batt_fans1);
  EXPECT_FLOAT_EQ(out.loop_demand, 0.0f);
}

TEST(Cooling, DrivingBlindRunsEverythingFlatOut) {
  Rig rig;
  CoolingInputs in;
  in.vehicle_drive = true;  // no inverter, no HVC, no sensor
  const CoolingOutputs& out = rig.Run(100, in);
  EXPECT_TRUE(out.loop_blind);
  EXPECT_TRUE(out.battery_blind);
  EXPECT_TRUE(out.pumps);
  EXPECT_TRUE(out.rad_fans);
  EXPECT_FLOAT_EQ(out.rad_fan_speed, 1.0f);
  EXPECT_TRUE(out.batt_fans1);
  EXPECT_TRUE(out.batt_fans2);
  EXPECT_FLOAT_EQ(out.batt_fan_speed, 1.0f);
}

TEST(Cooling, DemandFollowsTheHottestSource) {
  Rig rig;
  CoolingInputs in = CoolCar(true);
  in.inverter_coolant = {true, 45.0f};  // halfway up the 35–55 °C ramp
  EXPECT_NEAR(rig.Run(100, in).rad_fan_speed, 0.5f, 1e-4f);

  in.motor_winding = {true, 90.0f};  // 75 % up the 60–100 °C ramp
  EXPECT_NEAR(rig.Run(100, in).rad_fan_speed, 0.75f, 1e-4f);

  // Just over a threshold: fans run, but never below the minimum speed.
  in = CoolCar(true);
  in.inverter_module = {true, 46.0f};
  const CoolingOutputs& out = rig.Run(100, in);
  EXPECT_TRUE(out.rad_fans);
  EXPECT_FLOAT_EQ(out.rad_fan_speed, cfg::kMinFanSpeed);
}

TEST(Cooling, AfterrunKeepsPumpsThroughHeatSoak) {
  Rig rig;
  rig.Run(1000, CoolCar(true));
  const CoolingOutputs& out = rig.Run(1000, CoolCar(false));
  EXPECT_EQ(out.state, CoolingState::kAfterrun);
  EXPECT_TRUE(out.pumps);

  rig.Run(cfg::kAfterrunMs - 2000, CoolCar(false));
  EXPECT_TRUE(rig.controller.outputs().pumps);

  // Afterrun over: pumps hold through the off delay, then stop.
  rig.Run(cfg::kCoolingOffDelayMs / 2, CoolCar(false));
  EXPECT_TRUE(rig.controller.outputs().pumps);
  rig.Run(cfg::kCoolingOffDelayMs, CoolCar(false));
  EXPECT_FALSE(rig.controller.outputs().pumps);
  EXPECT_EQ(rig.controller.outputs().state, CoolingState::kOff);
}

TEST(Cooling, HotPackCoolsWhileParked) {
  // e.g. charging: not driving, HVC reporting a warm pack.
  Rig rig;
  CoolingInputs in = CoolCar(false);
  in.battery_cell_max = {true, 40.0f};  // 2/3 up the 30–45 °C ramp
  const CoolingOutputs& out = rig.Run(500, in);
  EXPECT_EQ(out.state, CoolingState::kThermal);
  EXPECT_FALSE(out.pumps);
  EXPECT_TRUE(out.batt_fans1);
  EXPECT_TRUE(out.batt_fans2);
  EXPECT_NEAR(out.batt_fan_speed, 2.0f / 3.0f, 1e-4f);
}

TEST(Cooling, FansHoldOnThroughTheOffDelay) {
  Rig rig;
  CoolingInputs in = CoolCar(true);
  in.inverter_coolant = {true, 50.0f};
  rig.Run(500, in);
  in.inverter_coolant = {true, 30.0f};  // demand drops to zero
  rig.Run(cfg::kCoolingOffDelayMs - 500, in);
  EXPECT_TRUE(rig.controller.outputs().rad_fans);
  EXPECT_FLOAT_EQ(rig.controller.outputs().rad_fan_speed, cfg::kMinFanSpeed);
  rig.Run(1000, in);
  EXPECT_FALSE(rig.controller.outputs().rad_fans);
}

TEST(Cooling, PoweredFanWithoutTachPulsesIsStalled) {
  Rig rig;
  CoolingInputs in = CoolCar(true);
  in.inverter_coolant = {true, 55.0f};
  in.rad_fans_powered = true;
  in.rad_fans_rpm = 0.0f;
  rig.Run(cfg::kFanSpinUpMs - 100, in);
  EXPECT_FALSE(rig.controller.outputs().rad_fans_stalled);
  rig.Run(200, in);
  EXPECT_TRUE(rig.controller.outputs().rad_fans_stalled);

  in.rad_fans_rpm = 2500.0f;
  rig.Run(kTickMs, in);
  EXPECT_FALSE(rig.controller.outputs().rad_fans_stalled);
}

TEST(Cooling, BrokenLocalSensorWhileDrivingIsBlind) {
  Rig rig;
  CoolingInputs in = CoolCar(true);
  in.loop_coolant_fault = true;  // fitted, but open or shorted
  EXPECT_TRUE(rig.Run(100, in).loop_blind);
  EXPECT_FLOAT_EQ(rig.controller.outputs().rad_fan_speed, 1.0f);
}

}  // namespace
