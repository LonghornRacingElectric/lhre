// Host unit tests for the HVC application logic, using LHAL host fakes.
//
// Each App lives on the heap: it carries its own task stacks, which on the
// host port are tens of KiB each and overflow a 1 MiB test-thread stack.

#include <gtest/gtest.h>

#include <cstring>
#include <memory>
#include <string>
#include <vector>

#include "hvc_app.hpp"
#include "lhal/host/can.hpp"
#include "lhal/host/gpio.hpp"
#include "lhal/host/pwm.hpp"
#include "lhal/host/system.hpp"
#include "lhal/host/uart.hpp"

namespace {

TEST(HvcApp, AnimatesRainbow) {
  lhal::host::TestClock clock;
  lhal::host::Pwm red;
  lhal::host::Pwm green;
  lhal::host::Pwm blue;

  hvc::Peripherals p;
  p.clock = &clock;
  p.led_red = &red;
  p.led_green = &green;
  p.led_blue = &blue;
  auto app_owner = std::make_unique<hvc::App>(p);
  hvc::App& app = *app_owner;

  // Simulate half a second in 10 ms main-loop ticks.
  for (int i = 0; i < 50; ++i) {
    app.Step();
    clock.Advance(10);
  }
  app.Step();

  // 20 ms period over 0.5 s: updates at t=0, 20, ..., 500 — 26 steps,
  // 0.52 s of animation. The rainbow starts at red and reaches green after
  // a third of its cycle, so it's partway along the red -> green edge.
  EXPECT_EQ(app.led_updates(), 26u);
  const float phase = 0.52f * 3.0f / longhorn::RgbLed::kRainbowCycleS;
  ASSERT_LT(phase, 1.0f);  // still on the red -> green edge
  const float cap = 0.5f;  // RgbLed's rainbow brightness cap
  EXPECT_NEAR(red.duty(), (1.0f - phase) * cap, 0.01f);
  EXPECT_NEAR(green.duty(), phase * cap, 0.01f);
  EXPECT_FLOAT_EQ(blue.duty(), 0.0f);
}

TEST(HvcApp, RunsWithoutOptionalPeripherals) {
  lhal::host::TestClock clock;
  hvc::Peripherals p;
  p.clock = &clock;
  auto app_owner = std::make_unique<hvc::App>(p);
  hvc::App& app = *app_owner;

  for (int i = 0; i < 100; ++i) {
    app.Step();
    clock.Advance(10);
  }
  EXPECT_EQ(app.led_updates(), 0u);
}

// A fake ASM330LHB: a register file that answers WHO_AM_I.
class FakeImuBus final : public hvc::RegisterBus {
 public:
  FakeImuBus() {
    regs[hvc::Asm330lhb::kRegWhoAmI] = hvc::Asm330lhb::kWhoAmIValue;
  }
  bool Read(uint8_t reg, uint8_t* data, size_t len) override {
    for (size_t i = 0; i < len; ++i) {
      data[i] = regs[(reg + i) & 0x7F];
    }
    return true;
  }
  bool Write(uint8_t reg, uint8_t value) override {
    regs[reg & 0x7F] = value;
    return true;
  }
  uint8_t regs[128] = {};
};

// A fake BMB chain: answers RDSID with whatever `ids` holds, and cell
// reads with `cells` (every cell at 3.7 V until a test changes it).
class FakeBmsChain final : public hvc::BmsChain {
 public:
  size_t ReadSerialIds(hvc::BmbId* out, size_t max) override {
    ++reads;
    const size_t n = max < hvc::kNumBmbs ? max : hvc::kNumBmbs;
    for (size_t i = 0; i < n; ++i) {
      out[i] = ids[i];
    }
    return n;
  }
  void Configure() override { ++configures; }
  void ReadCells(hvc::CellFrame* out) override {
    ++cell_reads;
    *out = cells;
  }
  void SetAll(int32_t uv) {
    for (size_t b = 0; b < hvc::kNumBmbs; ++b) {
      cells.bmb_ok[b] = true;
      for (size_t c = 0; c < hvc::kCellsPerBmb; ++c) {
        SetCell(b, c, uv);
      }
    }
  }
  void SetCell(size_t b, size_t c, int32_t uv) {
    cells.codes[b][c] = static_cast<int16_t>(uv / 150 - 10000);
  }
  FakeBmsChain() { SetAll(kCellUv); }

  static constexpr int32_t kCellUv = 3'700'050;
  hvc::BmbId ids[hvc::kNumBmbs];
  hvc::CellFrame cells;
  int reads = 0;
  int configures = 0;
  int cell_reads = 0;
};

// A fake ADC2: every Poll returns a result, alternating TS and current,
// the way the board's one-at-a-time conversions do.
class FakeSenseAdc final : public hvc::SenseAdc {
 public:
  bool Poll(hvc::SenseChannel* channel, int32_t* code_x16) override {
    *channel = next;
    *code_x16 = next == hvc::SenseChannel::kTs ? ts_code : current_code;
    next = next == hvc::SenseChannel::kTs ? hvc::SenseChannel::kCurrent
                                          : hvc::SenseChannel::kTs;
    return true;
  }
  // Sets TS to `mv` (inverse of TsMillivolts).
  void SetTsMv(int32_t mv) {
    ts_code = static_cast<int32_t>(hvc::kTsZeroCode +
                                   mv * hvc::kTsMvDen / hvc::kTsMvNum);
  }
  hvc::SenseChannel next = hvc::SenseChannel::kTs;
  int32_t ts_code = hvc::kTsZeroCode;
  int32_t current_code = hvc::kCurrentZeroCode;
};

constexpr int32_t kPackMv =
    static_cast<int32_t>(FakeBmsChain::kCellUv * hvc::kNumCells / 1000);

// The bench pins and console, wired the way Board/main.cpp does.
struct Bench {
  lhal::host::TestClock clock;
  lhal::host::Uart console;
  lhal::host::Gpio leg2, leg3, leg4, leg5, leg15;
  lhal::host::Gpio air_plus, air_plus_closed, air_minus_closed;
  lhal::host::Gpio bms_error, imd_error, lamp_test;
  FakeImuBus imu;
  FakeBmsChain bms;
  FakeSenseAdc adc;
  lhal::host::Can can;

  hvc::Peripherals Peripherals() {
    hvc::Peripherals p;
    p.clock = &clock;
    p.console = &console;
    p.leg2 = &leg2;
    p.leg3 = &leg3;
    p.leg4 = &leg4;
    p.leg5 = &leg5;
    p.leg15 = &leg15;
    p.air_plus = &air_plus;
    p.air_plus_closed = &air_plus_closed;
    p.air_minus_closed = &air_minus_closed;
    p.bms_error = &bms_error;
    p.imd_error = &imd_error;
    p.lamp_test = &lamp_test;
    p.imu = &imu;
    p.bms = &bms;
    p.sense_adc = &adc;
    p.critical_can = &can;
    return p;
  }

  // Runs the app for `ms` in safety-loop steps; returns what it printed.
  std::string RunFor(hvc::App& app, uint32_t ms) {
    console.TakeTx();
    for (uint32_t t = 0; t < ms; t += hvc::App::kSafetyPeriodMs) {
      app.Step();
      clock.Advance(hvc::App::kSafetyPeriodMs);
    }
    app.Step();
    const std::vector<uint8_t> tx = console.TakeTx();
    return std::string(tx.begin(), tx.end());
  }

  // Types a command line and returns everything the shell printed back.
  std::string Run(hvc::App& app, const std::string& line) {
    console.TakeTx();
    const std::string input = line + "\r";
    console.InjectRx(reinterpret_cast<const uint8_t*>(input.data()),
                     input.size());
    app.Step();
    const std::vector<uint8_t> tx = console.TakeTx();
    return std::string(tx.begin(), tx.end());
  }
};

TEST(HvcBench, BootsWithAirOpenAndImuConfigured) {
  Bench b;
  b.air_plus.Write(true);
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  EXPECT_FALSE(b.air_plus.Read());
  EXPECT_EQ(b.imu.regs[hvc::Asm330lhb::kRegCtrl1Xl], hvc::Asm330lhb::kCtrl1Xl);
}

TEST(HvcBench, LampTestOnForThreeSecondsAtBoot) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  EXPECT_TRUE(b.lamp_test.Read());
  b.clock.Advance(hvc::App::kLampTestMs - 10);
  app.Step();
  EXPECT_TRUE(b.lamp_test.Read());
  b.clock.Advance(20);
  app.Step();
  EXPECT_FALSE(b.lamp_test.Read());
  // Stays off from then on.
  b.clock.Advance(10000);
  app.Step();
  EXPECT_FALSE(b.lamp_test.Read());
}

TEST(HvcBench, LegsReportsWhereTheChainIsOpen) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.leg2.Write(true);
  b.leg3.Write(true);
  b.leg4.Write(true);
  const std::string out = b.Run(app, "/legs");
  EXPECT_NE(out.find("leg2=1 leg3=1 leg4=1 leg5=0 leg15=0"), std::string::npos);
  EXPECT_NE(out.find("interlock"), std::string::npos);
}

TEST(HvcBench, AirAndBmsErrCommandsOnlyReport) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.air_plus_closed.Write(true);
  EXPECT_NE(b.Run(app, "/air on").find("AIR+ cmd=0  AIR+ fb=1  AIR- fb=0"),
            std::string::npos);
  EXPECT_FALSE(b.air_plus.Read());
  EXPECT_NE(b.Run(app, "/bmserr on").find("bms_error=0"), std::string::npos);
  EXPECT_FALSE(b.bms_error.Read());
}

TEST(HvcBench, ImuCommandReportsIdAndReading) {
  Bench b;
  b.imu.regs[0x28] = 0x09;  // accel x = 0x4009 = 16393 -> 999 mg
  b.imu.regs[0x29] = 0x40;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  const std::string out = b.Run(app, "/imu");
  // All of gravity on +x: pitched -90°, not rotating.
  EXPECT_NE(out.find("ID=0x6B | roll=0.0 pitch=-90.0 deg | "
                     "gyro x=0.0 y=0.0 z=0.0 deg/s | "
                     "accel x=999 y=0 z=0 mg | T=25.00 C"),
            std::string::npos)
      << out;
}

TEST(HvcBench, ImuPrintsLowPassFilteredData) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  // Accel z jumps between ~1100 and ~900 mg on alternate samples (noise
  // around 1 g); after a full filter window the printout shows the mean.
  auto set_accel_z = [&b](size_t i) {
    const int16_t raw = (i % 2 == 0) ? 18033 : 14755;  // 1100 / 900 mg
    b.imu.regs[0x2C] = static_cast<uint8_t>(raw & 0xFF);
    b.imu.regs[0x2D] = static_cast<uint8_t>((raw >> 8) & 0xFF);
  };
  size_t i = 0;
  for (; i < 2 * hvc::ImuFilter::kTaps; ++i) {
    set_accel_z(i);
    app.Step();
    b.clock.Advance(hvc::App::kImuPeriodMs);
  }
  set_accel_z(i);  // the step that runs /imu takes one more sample
  const std::string out = b.Run(app, "/imu");
  EXPECT_NE(out.find("z=1000 mg"), std::string::npos) << out;
}

TEST(HvcBench, ImuReportsWrongDeviceId) {
  Bench b;
  b.imu.regs[hvc::Asm330lhb::kRegWhoAmI] = 0xFF;  // floating MISO
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  const std::string out = b.Run(app, "/imu");
  EXPECT_NE(out.find("device ID=0xFF (expect 0x6B) WRONG, no data"),
            std::string::npos);
}

TEST(HvcBench, BmsReportsEachBmbAndHowManyResponded) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.bms.ids[0].pec_ok = true;
  b.bms.ids[0].command_counter = 3;
  const uint8_t sid[6] = {0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC};
  std::memcpy(b.bms.ids[0].sid, sid, sizeof(sid));
  app.Step();  // the safety loop's boot-time configure
  const int configures = b.bms.configures;
  const std::string out = b.Run(app, "/bms");
  EXPECT_EQ(b.bms.reads, 1);
  EXPECT_EQ(b.bms.configures, configures + 1);
  EXPECT_NE(out.find("BMB  1: SID=123456789ABC  cmd_cnt=3  PEC OK"),
            std::string::npos)
      << out;
  // Every other BMB in the chain (if kNumBmbs > 1) failed its PEC.
  const std::string summary =
      "1/" + std::to_string(hvc::kNumBmbs) + " BMBs responded";
  EXPECT_NE(out.find(summary), std::string::npos) << out;
  if (hvc::kNumBmbs > 1) {
    EXPECT_NE(out.find("cmd_cnt=0  PEC FAIL"), std::string::npos);
  }
}

TEST(HvcBench, ImdReadsInput) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.imd_error.Write(true);
  EXPECT_NE(b.Run(app, "/imd").find("imd_error=1"), std::string::npos);
}

// ---- Battery state machine, end to end ----

TEST(HvcBattery, BootsNotEnergizedAndReportsAtTenHertz) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  const std::string out = b.RunFor(app, 1000);
  EXPECT_NE(out.find("NOT_ENERGIZED for"), std::string::npos) << out;
  EXPECT_NE(out.find("Cells    : 140/140 valid"), std::string::npos) << out;
  EXPECT_NE(out.find("min 3.700 V @ B1C1"), std::string::npos) << out;
  EXPECT_NE(out.find("pack 518.0 V"), std::string::npos) << out;
  EXPECT_NE(out.find("HV       : TS 0.0 V"), std::string::npos) << out;
  EXPECT_NE(out.find("I 0.00 A"), std::string::npos) << out;
  EXPECT_NE(out.find("Fault    : none"), std::string::npos) << out;
  // 1 s at 10 Hz: 11 blocks (t = 0 ... 1000).
  size_t blocks = 0;
  for (size_t at = out.find("==== t="); at != std::string::npos;
       at = out.find("==== t=", at + 1)) {
    ++blocks;
  }
  EXPECT_EQ(blocks, 11u) << out;
  EXPECT_EQ(b.bms.configures, 1);  // once at boot
  EXPECT_FALSE(b.air_plus.Read());
  EXPECT_FALSE(b.bms_error.Read());
}

TEST(HvcBattery, PrechargesThenClosesAirMinus) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.RunFor(app, 500);  // ADC averages fill
  b.leg15.Write(true);
  std::string out = b.RunFor(app, 200);
  EXPECT_NE(out.find("PRECHARGING for"), std::string::npos) << out;
  EXPECT_NE(out.find("precharge 0.0% of pack"), std::string::npos) << out;
  EXPECT_FALSE(b.air_plus.Read());

  b.adc.SetTsMv(kPackMv * 95 / 100);
  out = b.RunFor(app, 500);
  EXPECT_NE(out.find("ENERGIZED for"), std::string::npos) << out;
  EXPECT_NE(out.find("(IDLE) ===="), std::string::npos) << out;
  EXPECT_TRUE(b.air_plus.Read());

  // Shutdown circuit opens: AIR+ opens at once, and the machine waits in
  // Discharging until TS is under 60 V.
  b.leg15.Write(false);
  out = b.RunFor(app, 100);
  EXPECT_NE(out.find("DISCHARGING for"), std::string::npos) << out;
  EXPECT_FALSE(b.air_plus.Read());
  b.adc.SetTsMv(10'000);
  out = b.RunFor(app, 500);
  EXPECT_NE(out.find("NOT_ENERGIZED for"), std::string::npos) << out;
}

TEST(HvcBattery, HeldCellFaultDrivesBmsErrorThenClears) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.RunFor(app, hvc::kStartupGraceMs);
  b.bms.SetCell(2, 4, 2'800'050);  // B3C5 under-voltage
  std::string out = b.RunFor(app, hvc::kFaultHoldMs - 200);
  EXPECT_FALSE(b.bms_error.Read());
  EXPECT_NE(out.find("Fault    : CELL_UNDER @ B3C5, held"), std::string::npos)
      << out;
  out = b.RunFor(app, 400);
  EXPECT_TRUE(b.bms_error.Read());
  EXPECT_NE(out.find("ACTIVE CELL_UNDER @ B3C5 (BMS error driven)"),
            std::string::npos)
      << out;

  // Cell back in range: the line drops (the hardware latch stays open
  // until reset), and the cause is kept.
  b.bms.SetCell(2, 4, FakeBmsChain::kCellUv);
  out = b.RunFor(app, 100);
  EXPECT_FALSE(b.bms_error.Read());
  EXPECT_NE(out.find("Fault    : none | last: CELL_UNDER @ B3C5"),
            std::string::npos)
      << out;
}

TEST(HvcBattery, BmbCommLossIsAFaultAndReconfiguresOnReturn) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.RunFor(app, hvc::kStartupGraceMs);
  b.bms.cells.bmb_ok[5] = false;
  std::string out = b.RunFor(app, hvc::kFaultHoldMs + 100);
  EXPECT_TRUE(b.bms_error.Read());
  EXPECT_NE(out.find("BMB_COMM @ B6"), std::string::npos) << out;
  EXPECT_NE(out.find("126/140 valid"), std::string::npos) << out;
  EXPECT_NE(out.find("pack --"), std::string::npos) << out;
  const int configures = b.bms.configures;
  b.bms.cells.bmb_ok[5] = true;
  b.RunFor(app, 100);
  EXPECT_EQ(b.bms.configures, configures + 1);
  EXPECT_FALSE(b.bms_error.Read());
}

TEST(HvcBattery, CellsOutsideTwoPointFiveToFourPointFiveAreIgnored) {
  if (!hvc::App::kIgnoreImplausibleCells) {
    GTEST_SKIP() << "kIgnoreImplausibleCells is off";
  }
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.bms.SetCell(0, 3, 0);          // dead channel
  b.bms.SetCell(4, 9, 4'600'050);  // above 4.5 V
  const std::string out =
      b.RunFor(app, hvc::kStartupGraceMs + hvc::kFaultHoldMs + 500);
  EXPECT_FALSE(b.bms_error.Read());
  EXPECT_NE(out.find("Fault    : none"), std::string::npos) << out;
  EXPECT_NE(out.find("ignoring 2 outside 2.5-4.5 V (first B1C4)"),
            std::string::npos)
      << out;
  EXPECT_NE(out.find("pack 510.6 V (sum of 138)"), std::string::npos) << out;
}

TEST(HvcBattery, IgnoringCellsStillFaultsOnTheRest) {
  if (!hvc::App::kIgnoreImplausibleCells) {
    GTEST_SKIP() << "kIgnoreImplausibleCells is off";
  }
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.bms.SetCell(0, 3, 0);          // ignored
  b.bms.SetCell(2, 4, 2'500'050);  // counted, under 3.0 V: a fault
  const std::string out =
      b.RunFor(app, hvc::kStartupGraceMs + hvc::kFaultHoldMs + 100);
  EXPECT_TRUE(b.bms_error.Read());
  EXPECT_NE(out.find("ACTIVE CELL_UNDER @ B3C5"), std::string::npos) << out;
}

TEST(HvcBattery, PrechargesAgainstTheCellsThatRead) {
  if (!hvc::App::kIgnoreImplausibleCells) {
    GTEST_SKIP() << "kIgnoreImplausibleCells is off";
  }
  Bench b;
  for (size_t c = 0; c < hvc::kCellsPerBmb; ++c) {
    b.bms.SetCell(9, c, 0);  // 14 dead channels: pack = 126 cells
  }
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.RunFor(app, 500);
  const int32_t partial_mv =
      static_cast<int32_t>(FakeBmsChain::kCellUv * 126LL / 1000);
  b.leg15.Write(true);
  std::string out = b.RunFor(app, 200);
  EXPECT_NE(out.find("pack 466.2 V (sum of 126)"), std::string::npos) << out;
  b.adc.SetTsMv(partial_mv * 95 / 100);
  out = b.RunFor(app, 500);
  EXPECT_NE(out.find("ENERGIZED for"), std::string::npos) << out;
  EXPECT_TRUE(b.air_plus.Read());
}

// ---- CAN to the VCU ----

// The last frame sent with `id`, or nullptr.
const lhal::CanFrame* LastFrame(const lhal::host::Can& can, uint32_t id) {
  const lhal::CanFrame* last = nullptr;
  for (const lhal::CanFrame& f : can.sent()) {
    if (f.id == id) {
      last = &f;
    }
  }
  return last;
}

size_t CountFrames(const lhal::host::Can& can, uint32_t id) {
  size_t n = 0;
  for (const lhal::CanFrame& f : can.sent()) {
    n += f.id == id ? 1 : 0;
  }
  return n;
}

TEST(HvcCan, SendsAtTheRatesAndLengthsTheVcuExpects) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  // 1 s in 10 ms steps: t = 0 ... 1000.
  for (int i = 0; i <= 100; ++i) {
    app.Step();
    b.clock.Advance(10);
  }
  EXPECT_EQ(CountFrames(b.can, 0x131), 101u);  // 100 Hz
  EXPECT_EQ(CountFrames(b.can, 0x134), 11u);   // 10 Hz
  EXPECT_EQ(CountFrames(b.can, 0x136), 11u);   // 10 Hz
  for (const lhal::CanFrame& f : b.can.sent()) {
    EXPECT_FALSE(f.extended_id);
    EXPECT_FALSE(f.fd);
    if (f.id == 0x131) {
      EXPECT_EQ(f.len, 4) << "the VCU ignores CONTACTOR_STATUS under 4 bytes";
    } else if (f.id == 0x134) {
      EXPECT_EQ(f.len, 6);
    } else if (f.id == 0x136) {
      EXPECT_EQ(f.len, 4);
    }
  }
}

TEST(HvcCan, ContactorStatusFollowsTheStateMachine) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.RunFor(app, 500);
  const lhal::CanFrame* f = LastFrame(b.can, 0x131);
  ASSERT_NE(f, nullptr);
  EXPECT_EQ(f->data[0], 0);  // not energized
  EXPECT_EQ(f->data[1], 0);
  EXPECT_EQ(f->data[2], 0);
  EXPECT_EQ(f->data[3], 0);

  b.leg15.Write(true);
  b.RunFor(app, 100);
  f = LastFrame(b.can, 0x131);
  EXPECT_EQ(f->data[0], 1);  // precharging
  EXPECT_EQ(f->data[1], 0);  // AIR+ open
  EXPECT_EQ(f->data[2], 1);  // AIR- closed with SD15
  EXPECT_EQ(f->data[3], 1);  // precharge relay closed with SD15

  b.adc.SetTsMv(kPackMv * 95 / 100);
  b.RunFor(app, 500);
  f = LastFrame(b.can, 0x131);
  // What the VCU needs for TS_ACTIVE: state 2, both contactors closed.
  EXPECT_EQ(f->data[0], 2);
  EXPECT_EQ(f->data[1], 1);
  EXPECT_EQ(f->data[2], 1);

  b.leg15.Write(false);  // shutdown opens; TS still high: Discharging
  b.RunFor(app, 100);
  f = LastFrame(b.can, 0x131);
  EXPECT_EQ(f->data[0], 0);  // discharging goes out as not energized
  EXPECT_EQ(f->data[1], 0);
  EXPECT_EQ(f->data[2], 0);
}

TEST(HvcCan, ShutdownStatusAndCellLimits) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.leg2.Write(true);
  b.leg4.Write(true);
  b.leg5.Write(true);  // not on the wire
  b.imd_error.Write(true);
  b.bms.SetCell(3, 2, 3'500'100);
  b.bms.SetCell(8, 11, 4'100'100);
  b.RunFor(app, 300);

  const lhal::CanFrame* f = LastFrame(b.can, 0x134);
  ASSERT_NE(f, nullptr);
  EXPECT_EQ(f->data[0], 0);  // BMS error
  EXPECT_EQ(f->data[1], 1);  // IMD error
  EXPECT_EQ(f->data[2], 1);  // SD2
  EXPECT_EQ(f->data[3], 0);  // SD3
  EXPECT_EQ(f->data[4], 1);  // SD4
  EXPECT_EQ(f->data[5], 0);  // SD15

  f = LastFrame(b.can, 0x136);
  ASSERT_NE(f, nullptr);
  const uint16_t min_raw = static_cast<uint16_t>(f->data[0] | f->data[1] << 8);
  const uint16_t max_raw = static_cast<uint16_t>(f->data[2] | f->data[3] << 8);
  EXPECT_EQ(min_raw, 35001);  // 3.5001 V
  EXPECT_EQ(max_raw, 41001);  // 4.1001 V
}

TEST(HvcBattery, NoFaultTimingDuringStartupGrace) {
  Bench b;
  b.bms.cells.bmb_ok[0] = false;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  const std::string out = b.RunFor(app, hvc::kStartupGraceMs - 100);
  EXPECT_NE(out.find("Fault    : none"), std::string::npos);
  EXPECT_EQ(out.find("Fault    : BMB_COMM"), std::string::npos) << out;
}

TEST(HvcBattery, MissingTsReadingIsAFault) {
  Bench b;
  hvc::Peripherals p = b.Peripherals();
  p.sense_adc = nullptr;
  auto app_owner = std::make_unique<hvc::App>(p);
  hvc::App& app = *app_owner;
  const std::string out =
      b.RunFor(app, hvc::kStartupGraceMs + hvc::kFaultHoldMs + 100);
  EXPECT_TRUE(b.bms_error.Read());
  EXPECT_NE(out.find("TS_SENSOR @ TS"), std::string::npos) << out;
  EXPECT_NE(out.find("TS --"), std::string::npos) << out;
}

TEST(HvcBattery, CellsPrintsEveryBmb) {
  Bench b;
  b.bms.cells.bmb_ok[1] = false;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  app.Step();
  const std::string out = b.Run(app, "/cells");
  EXPECT_NE(out.find("B1: 3.700 3.700"), std::string::npos) << out;
  EXPECT_NE(out.find("B2: no answer / PEC fail"), std::string::npos) << out;
  EXPECT_NE(out.find("126/140 valid"), std::string::npos) << out;
}

TEST(HvcBattery, StreamOffStopsTheReport) {
  Bench b;
  auto app_owner = std::make_unique<hvc::App>(b.Peripherals());
  hvc::App& app = *app_owner;
  b.Run(app, "/stream off");
  const std::string out = b.RunFor(app, 500);
  EXPECT_EQ(out.find("==== t="), std::string::npos) << out;
}

}  // namespace
