#include <gtest/gtest.h>

#include "config/params.hpp"
#include "control/battery.hpp"

namespace {

const vcu::Params& P() { return vcu::ParamsFor(vcu::kDefaultEventMode); }

TEST(Battery, SoeTracksRestedCellVoltage) {
  vcu::BatteryEstimator est;
  vcu::BatteryInputs in;
  in.min_cell_v = 3.78f;  // 46% on the table
  in.max_cell_v = 3.80f;
  in.dt_ms = 3;
  vcu::BatteryOutputs out;
  for (int i = 0; i < 300; ++i) out = est.Update(in, P().battery);
  EXPECT_EQ(out.soe_pct, 0.0f);  // < 1 s rest
  for (int i = 0; i < 3000; ++i) out = est.Update(in, P().battery);
  EXPECT_NEAR(out.soe_pct, 46.0f, 1.0f);
  // Under load the estimate holds.
  in.dc_bus_current = 100.0f;
  in.min_cell_v = 3.5f;
  for (int i = 0; i < 1000; ++i) out = est.Update(in, P().battery);
  EXPECT_NEAR(out.soe_pct, 46.0f, 1.0f);
}

TEST(Battery, EnergyMetering) {
  vcu::BatteryEstimator est;
  vcu::BatteryInputs in;
  in.dc_bus_voltage = 500.0f;
  in.dc_bus_current = 100.0f;  // 50 kW
  in.dt_ms = 1000;
  vcu::BatteryOutputs out = est.Update(in, P().battery);
  EXPECT_NEAR(out.net_energy_wh, 50000.0 / 3600.0, 1e-6);
  in.dc_bus_current = -20.0f;  // regen 10 kW
  out = est.Update(in, P().battery);
  EXPECT_NEAR(out.regen_energy_wh, 10000.0 / 3600.0, 1e-6);
}

TEST(Battery, CellVoltageCountsOnlyAfterRestBelowFiveAmps) {
  for (float amps : {4.9f, -4.9f, 5.0f, -5.0f}) {
    vcu::BatteryEstimator est;
    vcu::BatteryInputs in;
    in.min_cell_v = 3.7f;
    in.max_cell_v = 3.9f;
    in.dc_bus_current = amps;
    in.dt_ms = 100;
    vcu::BatteryOutputs out;
    for (int i = 0; i < 3000; ++i) out = est.Update(in, P().battery);
    const bool rests = amps > -5.0f && amps < 5.0f;
    EXPECT_NEAR(out.ocv_min_cell_v, rests ? 3.7f : 0.0f, 0.01f) << amps;
    EXPECT_NEAR(out.ocv_max_cell_v, rests ? 3.9f : 0.0f, 0.01f) << amps;
  }
}

TEST(Battery, NoCellReportReadsAsALowPackAndNotAnEmptyOne) {
  vcu::BatteryEstimator est;
  vcu::BatteryInputs in;  // the HVC has sent nothing
  in.dt_ms = 100;
  vcu::BatteryOutputs out;
  for (int i = 0; i < 3000; ++i) out = est.Update(in, P().battery);
  EXPECT_NEAR(out.ocv_min_cell_v, 3.2f, 0.01f);
  EXPECT_NEAR(out.ocv_max_cell_v, 3.2f, 0.01f);
}

TEST(Battery, NetEnergyNeverGoesBelowZero) {
  vcu::BatteryEstimator est;
  vcu::BatteryInputs in;
  in.dc_bus_voltage = 500.0f;
  in.dc_bus_current = -20.0f;
  in.dt_ms = 3600;  // 10 Wh back into a full pack
  const auto out = est.Update(in, P().battery);
  EXPECT_NEAR(out.regen_energy_wh, 10.0, 1e-6);
  EXPECT_EQ(out.net_energy_wh, 0.0);
}

}  // namespace
