// Analog front-end conversions against values worked out from the schematic.

#include <gtest/gtest.h>

#include <cmath>

#include "pdu_config.hpp"
#include "sensors.hpp"

namespace {

using namespace pdu;
using namespace pdu::sensors;

TEST(Sensors, SwitchCurrentSense) {
  // 1300 A/A into 400 Ω: 3.25 A per volt, 10.7 A at the 3.3 V full scale.
  EXPECT_FLOAT_EQ(SenseAmps(1.0f), 3.25f);
  EXPECT_NEAR(SenseAmps(3.3f), 10.725f, 1e-3f);
  EXPECT_FLOAT_EQ(SenseAmps(-0.01f), 0.0f);
}

TEST(Sensors, OutputTapDivider) {
  // Schematic note: 24 V * 1.3k / 11.3k = 2.76 V at the pin.
  EXPECT_NEAR(TapVolts(2.761f), 24.0f, 0.01f);
  EXPECT_NEAR(TapVolts(3.3f), 28.68f, 0.01f);
}

TEST(Sensors, BrakePressureTransfer) {
  // 5.1k over 10k: a 5 V sensor reads 3.311 V at the pin.
  EXPECT_NEAR(BseSensorVolts(3.311f), 5.0f, 0.001f);
  EXPECT_FLOAT_EQ(BsePsi(0.5f), 0.0f);
  EXPECT_FLOAT_EQ(BsePsi(2.5f), 1500.0f);
  EXPECT_FLOAT_EQ(BsePsi(4.5f), 3000.0f);
  EXPECT_FLOAT_EQ(BsePsi(0.4f), 0.0f);     // clamped
  EXPECT_FLOAT_EQ(BsePsi(4.7f), 3000.0f);  // clamped
  EXPECT_FALSE(BseSensorValid(0.1f));      // open / unpowered
  EXPECT_TRUE(BseSensorValid(0.5f));
  EXPECT_TRUE(BseSensorValid(4.5f));
  EXPECT_FALSE(BseSensorValid(4.95f));  // shorted to 5 V
}

TEST(Sensors, TemperatureInputDivider) {
  EXPECT_FLOAT_EQ(TempInputVolts(1.0f), 3.0f);
}

TEST(Sensors, NtcNotFittedIsNeverTrusted) {
  float c = 123.0f;
  EXPECT_FALSE(NtcFitted(cfg::kMotorLoopTempSensor));  // rev A: no pull-up
  EXPECT_FALSE(NtcTempC(cfg::kMotorLoopTempSensor, 2.0f, &c));
  EXPECT_FLOAT_EQ(c, 123.0f);  // untouched
}

// A 10k/β3977 NTC's resistance, worked out independently of the code under
// test.
float NtcOhmsAt(float temp_c) {
  return 10000.0f *
         std::exp(3977.0f * (1.0f / (temp_c + 273.15f) - 1.0f / 298.15f));
}

// Connector voltage with the NTC to GND, a 10k pull-up to 5 V, and the
// 30 kΩ input network in parallel with the NTC.
float ToGroundVoltsAt(float temp_c) {
  const float r_ntc = NtcOhmsAt(temp_c);
  const float r_par = r_ntc * 30000.0f / (r_ntc + 30000.0f);
  return 5.0f * r_par / (10000.0f + r_par);
}

// Connector voltage with the NTC from 5 V to the input and the 30 kΩ input
// network as the bottom of the divider.
float FromSupplyVoltsAt(float temp_c) {
  return 5.0f * 30000.0f / (NtcOhmsAt(temp_c) + 30000.0f);
}

constexpr NtcSensor kToGround = {NtcWiring::kToGround, 5.0f, 10000.0f, 10000.0f,
                                 3977.0f};
constexpr NtcSensor kFromSupply = {NtcWiring::kFromSupply, 5.0f, 0.0f, 10000.0f,
                                   3977.0f};

TEST(Sensors, NtcToGroundWithPullupRecoversTemperature) {
  ASSERT_TRUE(NtcFitted(kToGround));
  for (float t : {-20.0f, 0.0f, 25.0f, 60.0f, 80.0f, 110.0f}) {
    float c = 0.0f;
    ASSERT_TRUE(NtcTempC(kToGround, ToGroundVoltsAt(t), &c)) << t;
    EXPECT_NEAR(c, t, 0.05f) << t;
  }
  // 25 °C: 10k || 30k = 7.5k → 5 V * 7.5 / 17.5.
  EXPECT_NEAR(ToGroundVoltsAt(25.0f), 2.1429f, 1e-3f);
  // A pull-up of 0 Ω means it isn't fitted yet.
  constexpr NtcSensor kNoPullup = {NtcWiring::kToGround, 5.0f, 0.0f, 10000.0f,
                                   3977.0f};
  EXPECT_FALSE(NtcFitted(kNoPullup));
}

TEST(Sensors, NtcFromSupplyRecoversTemperature) {
  ASSERT_TRUE(NtcFitted(kFromSupply));
  for (float t : {-20.0f, 0.0f, 25.0f, 60.0f, 80.0f, 110.0f}) {
    float c = 0.0f;
    ASSERT_TRUE(NtcTempC(kFromSupply, FromSupplyVoltsAt(t), &c)) << t;
    EXPECT_NEAR(c, t, 0.05f) << t;
  }
  // 25 °C: 5 V * 30k / (10k + 30k).
  EXPECT_NEAR(FromSupplyVoltsAt(25.0f), 3.75f, 1e-4f);
}

TEST(Sensors, NtcOpenOrShortedIsRejected) {
  float c = 0.0f;
  // To GND, open NTC: only the input network loads the pull-up, 3.75 V.
  EXPECT_FALSE(NtcTempC(kToGround, 3.75f, &c));
  EXPECT_FALSE(NtcTempC(kToGround, 4.9f, &c));
  EXPECT_FALSE(NtcTempC(kToGround, 0.0f, &c));    // shorted to GND
  EXPECT_FALSE(NtcTempC(kToGround, 0.005f, &c));  // implausibly hot
  // From the supply, open NTC reads 0 V and a short reads the supply.
  EXPECT_FALSE(NtcTempC(kFromSupply, 0.0f, &c));
  EXPECT_FALSE(NtcTempC(kFromSupply, 5.0f, &c));
  EXPECT_FALSE(NtcTempC(kFromSupply, 0.05f, &c));  // implausibly cold
}

}  // namespace
