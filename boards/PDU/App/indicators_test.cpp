// TSSI and brake light decisions.

#include <gtest/gtest.h>

#include "indicators.hpp"
#include "pdu_config.hpp"

namespace {

using namespace pdu;

TEST(Tssi, DarkWithoutHvcData) {
  TssiController tssi;
  const TssiOutputs out = tssi.Update(0, false, false, false);
  EXPECT_EQ(out.state, TssiState::kNoData);
  EXPECT_FALSE(out.red);
  EXPECT_FALSE(out.green);
  // Stale data never shows green, even if the last frame said "no fault".
  EXPECT_FALSE(tssi.Update(10, false, false, false).green);
}

TEST(Tssi, GreenWithoutFaults) {
  TssiController tssi;
  const TssiOutputs out = tssi.Update(0, true, false, false);
  EXPECT_EQ(out.state, TssiState::kOk);
  EXPECT_TRUE(out.green);
  EXPECT_FALSE(out.red);
}

TEST(Tssi, RedFlashesAtTwoAndAHalfHertzOnImdOrAmsFault) {
  for (const bool imd : {true, false}) {
    TssiController tssi;
    uint32_t on_ms = 0;
    uint32_t edges = 0;
    bool last = false;
    for (uint32_t t = 1000; t < 3000; t += 10) {
      const TssiOutputs out = tssi.Update(t, true, imd, !imd);
      EXPECT_EQ(out.state, TssiState::kFault);
      EXPECT_FALSE(out.green);
      if (t == 1000) {
        EXPECT_TRUE(out.red);  // lit the moment the fault appears
      }
      on_ms += out.red ? 10 : 0;
      edges += (out.red != last) ? 1 : 0;
      last = out.red;
    }
    // 2 s at 200 ms on / 200 ms off: 50 % duty, 10 transitions.
    EXPECT_EQ(on_ms, 1000u);
    EXPECT_EQ(edges, 10u);
  }
}

TEST(BrakeLight, PressureWithHysteresis) {
  BrakeLightController brake;
  BrakeLightInputs in;
  in.bse_valid = true;
  in.bse_psi = 10.0f;
  EXPECT_FALSE(brake.Update(in));
  in.bse_psi = cfg::kBrakeLightOnPsi;
  EXPECT_TRUE(brake.Update(in));
  in.bse_psi = 25.0f;  // between off and on thresholds: stays on
  EXPECT_TRUE(brake.Update(in));
  in.bse_psi = 15.0f;
  EXPECT_FALSE(brake.Update(in));
  in.bse_psi = 25.0f;  // and stays off until the on threshold
  EXPECT_FALSE(brake.Update(in));
}

TEST(BrakeLight, VcuRequestWorksWithoutTheLocalSensor) {
  BrakeLightController brake;
  BrakeLightInputs in;
  in.bse_valid = false;  // BSE 3 broken
  in.vcu_fresh = true;
  in.vcu_brake_light = 0.3f;  // lhre-2026 VCU's "on" level
  EXPECT_TRUE(brake.Update(in));
  EXPECT_TRUE(brake.remote());
  EXPECT_FALSE(brake.local());
  in.vcu_brake_light = 0.0f;
  EXPECT_FALSE(brake.Update(in));
  // A dim "not braking" level (brake_light_min_pct, if the VCU sets one)
  // isn't a brake request.
  in.vcu_brake_light = 0.05f;
  EXPECT_FALSE(brake.Update(in));
  // A stale request is ignored.
  in.vcu_brake_light = 0.3f;
  in.vcu_fresh = false;
  EXPECT_FALSE(brake.Update(in));
}

TEST(BrakeLight, InvalidSensorResetsTheLatch) {
  BrakeLightController brake;
  BrakeLightInputs in;
  in.bse_valid = true;
  in.bse_psi = 100.0f;
  ASSERT_TRUE(brake.Update(in));
  in.bse_valid = false;  // sensor unplugged mid-press
  EXPECT_FALSE(brake.Update(in));
  in.bse_valid = true;
  in.bse_psi = 25.0f;  // must re-cross the on threshold
  EXPECT_FALSE(brake.Update(in));
}

}  // namespace
