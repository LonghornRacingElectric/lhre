#include "battery.hpp"

#include <gtest/gtest.h>

namespace hvc {
namespace {

// Cell code for a voltage in microvolts (inverse of CellMicrovolts).
int16_t Code(int32_t uv) { return static_cast<int16_t>(uv / 150 - 10000); }

CellFrame AllCells(int32_t uv) {
  CellFrame f;
  for (size_t b = 0; b < kNumBmbs; ++b) {
    f.bmb_ok[b] = true;
    for (size_t c = 0; c < kCellsPerBmb; ++c) {
      f.codes[b][c] = Code(uv);
    }
  }
  return f;
}

// ---- Summarize ----

TEST(Summarize, AllGoodCells) {
  const CellSummary s = Summarize(AllCells(3'700'050));
  EXPECT_TRUE(s.all_valid);
  EXPECT_TRUE(s.all_ok);
  EXPECT_EQ(s.cells_valid, kNumCells);
  EXPECT_EQ(s.first_bad.cause, FaultCause::kNone);
  EXPECT_EQ(s.pack_mv, static_cast<int32_t>(3'700'050LL * kNumCells / 1000));
}

TEST(Summarize, FindsMinAndMax) {
  CellFrame f = AllCells(3'700'050);
  f.codes[2][5] = Code(3'500'100);
  f.codes[7][13] = Code(4'000'050);
  const CellSummary s = Summarize(f);
  EXPECT_EQ(s.min_index, 2 * kCellsPerBmb + 5);
  EXPECT_EQ(s.max_index, 7 * kCellsPerBmb + 13);
  EXPECT_EQ(s.min_uv, 3'500'100);
  EXPECT_EQ(s.max_uv, 4'000'050);
  EXPECT_TRUE(s.all_ok);
}

TEST(Summarize, UnderAndOverVoltage) {
  CellFrame f = AllCells(3'700'050);
  f.codes[4][8] = Code(2'999'850);
  CellSummary s = Summarize(f);
  EXPECT_TRUE(s.all_valid);
  EXPECT_FALSE(s.all_ok);
  EXPECT_EQ(s.first_bad.cause, FaultCause::kCellUnder);
  EXPECT_EQ(s.first_bad.bmb, 4);
  EXPECT_EQ(s.first_bad.cell, 8);

  f = AllCells(3'700'050);
  f.codes[0][0] = Code(4'200'150);
  s = Summarize(f);
  EXPECT_EQ(s.first_bad.cause, FaultCause::kCellOver);
}

TEST(Summarize, LimitsAreInclusive) {
  CellFrame f = AllCells(3'000'000);
  f.codes[1][1] = Code(4'200'000);
  EXPECT_TRUE(Summarize(f).all_ok);
}

TEST(Summarize, ZeroOrImplausibleIsInvalid) {
  CellFrame f = AllCells(3'700'050);
  f.codes[3][2] = Code(0);
  CellSummary s = Summarize(f);
  EXPECT_FALSE(s.all_valid);
  EXPECT_EQ(s.cells_valid, kNumCells - 1);
  EXPECT_EQ(s.first_bad.cause, FaultCause::kCellInvalid);

  f = AllCells(3'700'050);
  f.codes[3][2] = static_cast<int16_t>(0x8000);  // register reset value
  EXPECT_EQ(Summarize(f).first_bad.cause, FaultCause::kCellInvalid);
}

TEST(Summarize, OutsideTwoPointFiveToFourPointFiveVoltsIsSkipped) {
  CellFrame f = AllCells(3'700'050);
  f.codes[0][0] = Code(2'499'900);  // just under 2.5 V
  f.codes[0][1] = Code(4'500'150);  // just over 4.5 V
  f.codes[0][2] = Code(2'500'050);  // 2.5 V: still counted (and under)
  const CellSummary s = Summarize(f);
  EXPECT_EQ(s.cells_valid, kNumCells - 2);
  EXPECT_EQ(s.first_bad.cause, FaultCause::kCellInvalid);
  EXPECT_EQ(s.first_bad.cell, 0);
  EXPECT_EQ(s.min_uv, 2'500'050);
  EXPECT_EQ(s.pack_mv, static_cast<int32_t>(
                           (3'700'050LL * (kNumCells - 3) + 2'500'050) / 1000));
}

TEST(Summarize, MissingBmbIsCommFaultAndLosesItsCells) {
  CellFrame f = AllCells(3'700'050);
  f.bmb_ok[6] = false;
  const CellSummary s = Summarize(f);
  EXPECT_FALSE(s.all_valid);
  EXPECT_EQ(s.cells_valid, kNumCells - kCellsPerBmb);
  EXPECT_EQ(s.first_bad.cause, FaultCause::kBmbComm);
  EXPECT_EQ(s.first_bad.bmb, 6);
  EXPECT_EQ(s.first_bad.cell, -1);
}

TEST(Summarize, NothingReadIsInvalid) {
  const CellSummary s = Summarize(CellFrame{});
  EXPECT_FALSE(s.all_valid);
  EXPECT_EQ(s.cells_valid, 0u);
  EXPECT_EQ(s.first_bad.cause, FaultCause::kBmbComm);
}

TEST(Summarize, MissingReadingReportedAheadOfLimit) {
  CellFrame f = AllCells(3'700'050);
  f.codes[0][0] = Code(2'500'050);  // under, earlier in the chain
  f.bmb_ok[9] = false;              // comm, later in the chain
  EXPECT_EQ(Summarize(f).first_bad.cause, FaultCause::kBmbComm);
}

// ---- FaultHold ----

const FaultSource kUnder{FaultCause::kCellUnder, 1, 2};

TEST(FaultHold, FiresAfterFiveSecondsOfContinuousBad) {
  FaultHold h;
  h.Update(1000, kUnder);
  EXPECT_TRUE(h.timing());
  EXPECT_FALSE(h.active());
  h.Update(1000 + kFaultHoldMs - 1, kUnder);
  EXPECT_FALSE(h.active());
  EXPECT_EQ(h.held_ms(1000 + kFaultHoldMs - 1), kFaultHoldMs - 1);
  h.Update(1000 + kFaultHoldMs, kUnder);
  EXPECT_TRUE(h.active());
  EXPECT_EQ(h.pending().cause, FaultCause::kCellUnder);
  EXPECT_EQ(h.last().bmb, 1);
  EXPECT_EQ(h.last().cell, 2);
}

TEST(FaultHold, AnyGoodSampleResetsTheTimer) {
  FaultHold h;
  h.Update(0, kUnder);
  h.Update(4000, kUnder);
  h.Update(4020, {});  // one good pass
  EXPECT_FALSE(h.timing());
  h.Update(4040, kUnder);
  h.Update(8000, kUnder);
  EXPECT_FALSE(h.active());  // only ~4 s since the restart
  h.Update(4040 + kFaultHoldMs, kUnder);
  EXPECT_TRUE(h.active());
}

TEST(FaultHold, ChangingCauseKeepsTimingAndFirstSource) {
  FaultHold h;
  h.Update(0, kUnder);
  h.Update(3000, {FaultCause::kBmbComm, 4, -1});
  h.Update(kFaultHoldMs, {FaultCause::kBmbComm, 4, -1});
  EXPECT_TRUE(h.active());
  EXPECT_EQ(h.last().cause, FaultCause::kCellUnder);
}

TEST(FaultHold, ClearsOnGoodButRemembersLast) {
  FaultHold h;
  h.Update(0, kUnder);
  h.Update(kFaultHoldMs, kUnder);
  ASSERT_TRUE(h.active());
  h.Update(kFaultHoldMs + 20, {});
  EXPECT_FALSE(h.active());
  EXPECT_EQ(h.pending().cause, FaultCause::kNone);
  EXPECT_EQ(h.last().cause, FaultCause::kCellUnder);
}

// ---- State machine ----

struct Sm {
  BatteryStateMachine sm;
  BatteryInputs in;
  Sm() {
    in.ts_valid = true;
    in.pack_valid = true;
    in.pack_mv = 500'000;
  }
  BatteryState Step(uint32_t dt = 20) {
    in.now_ms += dt;
    sm.Step(in);
    return sm.state();
  }
};

TEST(BatteryStateMachine, StartsNotEnergizedWithAirOpen) {
  Sm m;
  EXPECT_EQ(m.Step(), BatteryState::kNotEnergized);
  EXPECT_FALSE(m.sm.air_plus_command());
}

TEST(BatteryStateMachine, Sd15StartsPrecharge) {
  Sm m;
  m.in.sd15 = true;
  EXPECT_EQ(m.Step(), BatteryState::kPrecharging);
  EXPECT_FALSE(m.sm.air_plus_command());
  EXPECT_EQ(m.sm.precharge_start_pack_mv(), 500'000);
}

TEST(BatteryStateMachine, EnergizesAfterThreePassesAtEightyFivePercent) {
  Sm m;
  m.in.sd15 = true;
  m.Step();
  m.in.ts_mv = 424'000;  // 84.8%
  EXPECT_EQ(m.Step(), BatteryState::kPrecharging);
  m.in.ts_mv = 425'000;  // 85.0%
  EXPECT_EQ(m.Step(), BatteryState::kPrecharging);
  EXPECT_EQ(m.Step(), BatteryState::kPrecharging);
  EXPECT_EQ(m.Step(), BatteryState::kEnergized);
  EXPECT_TRUE(m.sm.air_plus_command());
}

TEST(BatteryStateMachine, PrechargeCountRestartsOnDip) {
  Sm m;
  m.in.sd15 = true;
  m.Step();
  m.in.ts_mv = 460'000;
  m.Step();
  m.Step();
  m.in.ts_mv = 420'000;  // 84%: below the threshold
  m.Step();
  m.in.ts_mv = 460'000;
  m.Step();
  EXPECT_EQ(m.Step(), BatteryState::kPrecharging);
  EXPECT_EQ(m.Step(), BatteryState::kEnergized);
}

TEST(BatteryStateMachine, NoEnergizeWithoutValidPackOrTs) {
  Sm m;
  m.in.sd15 = true;
  m.Step();
  m.in.ts_mv = 480'000;
  m.in.pack_valid = false;
  for (int i = 0; i < 10; ++i) {
    EXPECT_EQ(m.Step(), BatteryState::kPrecharging);
  }
  m.in.pack_valid = true;
  m.in.ts_valid = false;
  for (int i = 0; i < 10; ++i) {
    EXPECT_EQ(m.Step(), BatteryState::kPrecharging);
  }
}

TEST(BatteryStateMachine, PrechargeHasNoTimeout) {
  Sm m;
  m.in.sd15 = true;
  m.Step();
  m.in.ts_mv = 100'000;
  EXPECT_EQ(m.Step(60'000), BatteryState::kPrecharging);  // a minute in
  m.in.ts_mv = 480'000;
  m.Step();
  m.Step();
  EXPECT_EQ(m.Step(), BatteryState::kEnergized);
}

TEST(BatteryStateMachine, LosingSd15WhileLiveDischarges) {
  Sm m;
  m.in.sd15 = true;
  m.Step();
  m.in.ts_mv = 495'000;
  m.Step();
  m.Step();
  ASSERT_EQ(m.Step(), BatteryState::kEnergized);
  m.in.sd15 = false;
  EXPECT_EQ(m.Step(), BatteryState::kDischarging);
  EXPECT_FALSE(m.sm.air_plus_command());
  m.in.ts_mv = 60'000;  // not yet below 60 V
  EXPECT_EQ(m.Step(), BatteryState::kDischarging);
  m.in.ts_mv = 59'999;
  EXPECT_EQ(m.Step(), BatteryState::kNotEnergized);
}

TEST(BatteryStateMachine, Sd15BackDuringDischargeStaysDischarging) {
  Sm m;
  m.in.sd15 = true;
  m.Step();
  m.in.sd15 = false;
  m.in.ts_mv = 300'000;
  ASSERT_EQ(m.Step(), BatteryState::kDischarging);
  m.in.sd15 = true;
  EXPECT_EQ(m.Step(), BatteryState::kDischarging);
}

TEST(BatteryStateMachine, LosingSd15WhenAlreadySafeGoesStraightHome) {
  Sm m;
  m.in.sd15 = true;
  m.Step();
  m.in.sd15 = false;
  m.in.ts_mv = 20'000;
  EXPECT_EQ(m.Step(), BatteryState::kNotEnergized);
}

TEST(BatteryStateMachine, UnknownTsCountsAsUnsafeOnceLive) {
  Sm m;
  m.in.ts_valid = false;
  EXPECT_EQ(m.Step(), BatteryState::kNotEnergized);  // boot: stays home
  m.in.sd15 = true;
  ASSERT_EQ(m.Step(), BatteryState::kPrecharging);
  m.in.sd15 = false;
  EXPECT_EQ(m.Step(), BatteryState::kDischarging);
  m.in.ts_valid = true;
  m.in.ts_mv = 0;
  EXPECT_EQ(m.Step(), BatteryState::kNotEnergized);
}

TEST(BatteryStateMachine, StepReportsChanges) {
  BatteryStateMachine sm;
  BatteryInputs in;
  in.ts_valid = true;
  EXPECT_FALSE(sm.Step(in));
  in.sd15 = true;
  EXPECT_TRUE(sm.Step(in));
  EXPECT_FALSE(sm.Step(in));
}

TEST(BatteryStateMachine, PrechargePermille) {
  BatteryInputs in;
  in.ts_valid = true;
  in.pack_valid = true;
  in.ts_mv = 450'000;
  in.pack_mv = 500'000;
  EXPECT_EQ(PrechargePermille(in), 900);
  in.pack_valid = false;
  EXPECT_EQ(PrechargePermille(in), -1);
}

TEST(EnergizedMode, FromCurrentSign) {
  EXPECT_STREQ(EnergizedMode(50'000), "DRIVING");
  EXPECT_STREQ(EnergizedMode(-50'000), "CHARGING");
  EXPECT_STREQ(EnergizedMode(500), "IDLE");
}

// ---- CodeAverage ----

TEST(CodeAverage, ValidAfterFullWindowThenGoesStale) {
  CodeAverage a;
  for (size_t i = 0; i + 1 < CodeAverage::kN; ++i) {
    a.Push(i * 40, 1000);
    EXPECT_FALSE(a.valid(i * 40));
  }
  a.Push(400, 1000);
  EXPECT_TRUE(a.valid(400));
  EXPECT_EQ(a.value(), 1000);
  EXPECT_FALSE(a.valid(400 + CodeAverage::kStaleMs));
}

TEST(CodeAverage, AveragesTheLastN) {
  CodeAverage a;
  for (size_t i = 0; i < CodeAverage::kN; ++i) {
    a.Push(0, 0);
  }
  for (size_t i = 0; i < CodeAverage::kN / 2; ++i) {
    a.Push(0, 800);
  }
  EXPECT_EQ(a.value(), 400);
}

}  // namespace
}  // namespace hvc
