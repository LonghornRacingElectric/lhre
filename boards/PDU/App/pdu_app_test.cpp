// Whole-app tests: the PDU application on a simulated car (LHAL host fakes
// plus a plant model of the outputs, sensors and CAN traffic), driven
// scheduler-less through Step() with a TestClock for exact timing.

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <map>
#include <memory>
#include <string>
#include <vector>

#include "lhal/host/can.hpp"
#include "lhal/host/gpio.hpp"
#include "lhal/host/pwm.hpp"
#include "lhal/host/system.hpp"
#include "lhal/host/uart.hpp"
#include "longhorn/led.hpp"
#include "pdu_app.hpp"
#include "pdu_can.hpp"
#include "pdu_fakes.hpp"

namespace {

using namespace pdu;

constexpr uint32_t kTickMs = cfg::kTickPeriodMs;
constexpr size_t I(Channel c) { return Index(c); }

// The car around the PDU. Outputs follow EN through the fuse onto their
// supply; loads draw `load_a`; fans spin at the speed their (inverted) PWM
// line asks for; the VCU, HVC and inverter broadcast while online.
class Bench {
 public:
  explicit Bench(bool reset_by_watchdog = false) {
    for (lhal::host::Gpio& f : fault) {
      f.Write(true);  // FAULT pulled up: no fault
    }
    load_a[I(Channel::kBoards)] = 3.0f;
    load_a[I(Channel::kPumps)] = 4.0f;
    load_a[I(Channel::kRadFans)] = 2.5f;
    load_a[I(Channel::kBattFans1)] = 1.2f;
    load_a[I(Channel::kBattFans2)] = 1.2f;
    load_a[I(Channel::kLinelock)] = 1.5f;
    load_a[I(Channel::kTssiRed)] = 0.3f;
    load_a[I(Channel::kTssiGreen)] = 0.3f;
    load_a[I(Channel::kBrakeLight)] = 0.4f;

    Peripherals p;
    p.clock = &clock;
    for (size_t i = 0; i < kNumChannels; ++i) {
      p.channel_enable[i] = &en[i];
      p.channel_fault_n[i] = &fault[i];
    }
    p.analog = &analog;
    p.tach = &tach;
    p.rad_fans_pwm = &rad_pwm;
    p.batt_fans2_pwm = &batt2_pwm;
    p.status_led = &led;
    p.critical_can = &pdu_can;
    p.critical_can_health = &critical_health;
    p.emeter_can = &pdu_emeter;
    p.emeter_can_health = &emeter_health;
    p.console = &console;
    p.enter_bootloader = [](void* self) {
      ++static_cast<Bench*>(self)->bootloader_calls;
    };
    p.bootloader_context = this;
    p.feed_watchdog = [](void* self) {
      ++static_cast<Bench*>(self)->watchdog_feeds;
    };
    p.watchdog_context = this;
    p.reset_by_watchdog = reset_by_watchdog;

    UpdatePlant();
    app = std::make_unique<App>(p);
    console.TakeTx();  // boot banner
  }

  void Run(uint32_t ms) {
    for (uint32_t t = 0; t < ms; t += kTickMs) {
      if (clock.Millis() % 10 == 0) {
        SendTraffic();
      }
      UpdatePlant();
      app->Step();
      clock.Advance(kTickMs);
    }
  }

  // Frames the PDU sent since the last call, as the rest of the car saw them.
  std::vector<lhal::CanFrame> Received() {
    std::vector<lhal::CanFrame> frames;
    lhal::CanFrame f;
    while (car.Receive(&f)) {
      frames.push_back(f);
    }
    return frames;
  }

  template <typename Msg>
  bool Last(Msg* out) {
    bool found = false;
    for (const lhal::CanFrame& f : Received()) {
      if (Msg::Matches(f.id)) {
        *out = Msg::FromFrame(f);
        found = true;
      }
    }
    return found;
  }

  std::string Shell(const std::string& line) {
    console.TakeTx();
    const std::string cmd = line + "\r";
    console.InjectRx(reinterpret_cast<const uint8_t*>(cmd.data()), cmd.size());
    Run(10);
    const std::vector<uint8_t> tx = console.TakeTx();
    return std::string(tx.begin(), tx.end());
  }

  const Snapshot& state() const { return app->state(); }
  ChannelState StateOf(Channel c) const { return state().channels[I(c)].state; }
  bool On(Channel c) { return en[I(c)].Read(); }

  // --- The car ---
  lhal::host::TestClock clock;
  lhal::host::Gpio en[kNumChannels];
  lhal::host::Gpio fault[kNumChannels];
  fakes::Analog analog;
  fakes::Tach tach;
  lhal::host::Pwm rad_pwm;
  lhal::host::Pwm batt2_pwm;
  lhal::host::Pwm led_r;
  lhal::host::Pwm led_g;
  lhal::host::Pwm led_b;
  longhorn::RgbLed led{&led_r, &led_g, &led_b};
  lhal::host::CanNetwork bus;
  lhal::host::Can pdu_can{&bus};
  lhal::host::Can car{&bus};
  lhal::host::CanNetwork emeter_bus;
  lhal::host::Can pdu_emeter{&emeter_bus};
  lhal::host::Can meter{&emeter_bus};
  lhal::host::Uart console;
  fakes::CanHealthFake critical_health;
  fakes::CanHealthFake emeter_health;
  int bootloader_calls = 0;
  int watchdog_feeds = 0;

  float lv_v = 24.0f;
  float load_a[kNumChannels] = {};
  bool fuse_blown[kNumChannels] = {};
  bool forced_on[kNumChannels] = {};  // force-on solder jumper fitted
  bool shutdown_energized[3] = {true, true, true};
  float bse_psi = 0.0f;
  bool bse_unplugged = false;
  float fan_max_rpm = 3000.0f;
  bool fan_dead[kNumTach] = {};

  bool vcu_online = false;
  bool vcu_drive = false;
  bool vcu_linelock = false;
  float vcu_brake_light = 0.0f;
  bool hvc_online = false;
  bool imd_fault = false;
  bool bms_fault = false;
  uint8_t cell_max_c = 25;
  bool inverter_online = false;
  float inverter_coolant_c = 25.0f;
  float inverter_module_c = 30.0f;
  float motor_c = 30.0f;

  std::unique_ptr<App> app;

 private:
  void SendTraffic() {
    if (vcu_online) {
      can::VcuState s;
      s.prndl_state = vcu_drive ? can::VcuState::kDrive : can::VcuState::kPark;
      s.line_lock_enabled = vcu_linelock;
      car.Send(s.ToFrame());
      can::VcuBrakePedal b;
      b.set_brake_light(vcu_brake_light);
      car.Send(b.ToFrame());
    }
    if (hvc_online) {
      can::HvcIndicators ind;
      ind.imd_error = imd_fault;
      ind.bms_error = bms_fault;
      car.Send(ind.ToFrame());
      can::HvcPackStatus pack;
      pack.cell_top_temp = cell_max_c;
      car.Send(pack.ToFrame());
    }
    if (inverter_online) {
      can::InverterTemps1 t1;
      t1.module_a_raw = can::wire::ToI16(inverter_module_c, 0.1f);
      car.Send(t1.ToFrame());
      can::InverterTemps3 t3;
      t3.coolant_raw = can::wire::ToI16(inverter_coolant_c, 0.1f);
      t3.motor_raw = can::wire::ToI16(motor_c, 0.1f);
      car.Send(t3.ToFrame());
    }
  }

  void UpdatePlant() {
    for (size_t i = 0; i < kNumChannels; ++i) {
      const ChannelConfig& c = kChannelConfigs[i];
      const float supply = c.supply == ChannelSupply::kShutdown15
                               ? (shutdown_energized[2] ? 10.0f : 0.0f)
                               : lv_v;
      const bool live =
          (en[i].Read() || forced_on[i]) && !fuse_blown[i] && supply > 0.0f;
      if (c.output_sense != AnalogId::kNone) {
        analog.SetTap(c.output_sense, live ? supply : 0.0f);
      }
      if (c.current_sense != AnalogId::kNone) {
        analog.SetCurrent(c.current_sense, live ? load_a[i] : 0.0f);
      }
    }
    analog.SetTap(AnalogId::kShutdown1, shutdown_energized[0] ? lv_v : 0.0f);
    analog.SetTap(AnalogId::kShutdown14, shutdown_energized[1] ? lv_v : 0.0f);
    analog.SetTap(AnalogId::kShutdown15, shutdown_energized[2] ? lv_v : 0.0f);
    if (bse_unplugged) {
      analog.SetBseSensor(0.0f);
    } else {
      analog.SetBsePsi(bse_psi);
    }

    // The fan PWM line idles high (full speed); the MCU pulls it low.
    Spin(TachId::kRadFans, Channel::kRadFans, 1.0f - rad_pwm.duty());
    Spin(TachId::kBattFans1, Channel::kBattFans1, 1.0f);  // no PWM pin
    Spin(TachId::kBattFans2, Channel::kBattFans2, 1.0f - batt2_pwm.duty());
  }

  void Spin(TachId tach_id, Channel channel, float speed) {
    const size_t t = Index(tach_id);
    const bool powered = en[I(channel)].Read() && !fuse_blown[I(channel)];
    if (!powered || fan_dead[t]) {
      return;
    }
    // 2 pulses per revolution.
    pulse_accum_[t] += fan_max_rpm * speed * 2.0f / 60000.0f * kTickMs;
    while (pulse_accum_[t] >= 1.0f) {
      pulse_accum_[t] -= 1.0f;
      tach.AddPulses(tach_id, 1);
    }
  }

  float pulse_accum_[kNumTach] = {};
};

TEST(PduApp, BootsBoardsAndStaysSafeWithoutTheCar) {
  Bench b;
  b.Run(1500);
  EXPECT_TRUE(b.On(Channel::kBoards));
  for (Channel c :
       {Channel::kPumps, Channel::kRadFans, Channel::kBattFans1,
        Channel::kBattFans2, Channel::kLinelock, Channel::kTssiRed,
        Channel::kTssiGreen, Channel::kBrakeLight, Channel::kSpare}) {
    EXPECT_FALSE(b.On(c)) << kChannelConfigs[I(c)].name;
  }
  EXPECT_EQ(b.StateOf(Channel::kBoards), ChannelState::kOn);
  EXPECT_EQ(b.state().vehicle_mode, VehicleMode::kUnknown);
  EXPECT_EQ(b.state().tssi.state, TssiState::kNoData);
  EXPECT_EQ(b.state().cooling.state, CoolingState::kOff);
  EXPECT_EQ(b.state().pdu_state, PduState::kRun);

  // No channel fault: the status LED fades through the rainbow, one small
  // step per control tick (never a visible jump), reaching every colour
  // within a cycle.
  lhal::host::Pwm* const leds[] = {&b.led_r, &b.led_g, &b.led_b};
  float prev[3];
  float peak[3] = {};
  float max_step = 0.0f;
  for (size_t c = 0; c < 3; ++c) {
    prev[c] = leds[c]->duty();
  }
  const int steps = static_cast<int>(longhorn::RgbLed::kRainbowCycleS * 1000) /
                    static_cast<int>(cfg::kControlPeriodMs);
  for (int i = 0; i < steps; ++i) {
    b.Run(cfg::kControlPeriodMs);
    for (size_t c = 0; c < 3; ++c) {
      const float duty = leds[c]->duty();
      max_step = std::max(max_step, std::fabs(duty - prev[c]));
      peak[c] = std::max(peak[c], duty);
      prev[c] = duty;
    }
  }
  EXPECT_LT(max_step, 0.01f);
  for (size_t c = 0; c < 3; ++c) {
    EXPECT_GT(peak[c], 0.4f) << "colour " << c;
  }
}

TEST(PduApp, BroadcastsAtTheDocumentedRates) {
  Bench b;
  b.Run(500);
  b.Received();
  b.Run(1000);
  std::map<uint32_t, int> counts;
  for (const lhal::CanFrame& f : b.Received()) {
    ++counts[f.id];
  }
  EXPECT_NEAR(counts[can::PduBse3::kFrameId], 100, 1);
  EXPECT_NEAR(counts[can::PduStatus::kFrameId], 20, 1);
  for (const uint32_t id : can::kSentIds) {
    if (id != can::PduBse3::kFrameId && id != can::PduStatus::kFrameId) {
      EXPECT_NEAR(counts[id], 10, 1) << std::hex << id;
    }
  }
  // Nothing else goes out (in particular not the schema's 0x181/0x182).
  EXPECT_EQ(counts.size(), std::size(can::kSentIds));
}

TEST(PduApp, DriveRunsPumpsThenAfterrun) {
  Bench b;
  b.vcu_online = b.hvc_online = b.inverter_online = true;
  b.vcu_drive = true;
  b.Run(2000);
  EXPECT_EQ(b.state().vehicle_mode, VehicleMode::kDrive);
  EXPECT_EQ(b.state().cooling.state, CoolingState::kDrive);
  EXPECT_TRUE(b.On(Channel::kPumps));
  EXPECT_EQ(b.StateOf(Channel::kPumps), ChannelState::kOn);
  EXPECT_FALSE(b.On(Channel::kRadFans));  // everything cool
  EXPECT_FALSE(b.On(Channel::kBattFans1));

  b.vcu_drive = false;  // parked
  b.Run(5000);
  EXPECT_EQ(b.state().cooling.state, CoolingState::kAfterrun);
  EXPECT_TRUE(b.On(Channel::kPumps));

  b.Run(cfg::kAfterrunMs + cfg::kCoolingOffDelayMs);
  EXPECT_FALSE(b.On(Channel::kPumps));
  EXPECT_EQ(b.state().cooling.state, CoolingState::kOff);
}

TEST(PduApp, HotInverterRunsRadiatorFansThroughInvertedPwm) {
  Bench b;
  b.vcu_online = b.hvc_online = b.inverter_online = true;
  b.vcu_drive = true;
  b.inverter_coolant_c = 45.0f;  // half demand
  b.Run(3000);
  EXPECT_TRUE(b.On(Channel::kRadFans));
  // Fan speed 0.5 → the MCU pulls the line low half the time.
  EXPECT_NEAR(b.rad_pwm.duty(), 0.5f, 0.02f);

  b.inverter_coolant_c = 60.0f;  // full demand: line released
  b.Run(1000 + cfg::kFanSoftStartMs);
  EXPECT_NEAR(b.rad_pwm.duty(), 0.0f, 0.02f);
  b.Run(1000);
  EXPECT_NEAR(b.state().fan_rpm[Index(TachId::kRadFans)], 3000.0f, 150.0f);
  EXPECT_FALSE(b.state().cooling.rad_fans_stalled);

  can::PduFanSpeeds fans;
  ASSERT_TRUE(b.Last(&fans));
  EXPECT_NEAR(fans.rad_fans_rpm, 3000, 150);

  // A fan that's powered but not spinning gets flagged.
  b.fan_dead[Index(TachId::kRadFans)] = true;
  b.Run(cfg::kFanSpinUpMs + 1000);
  EXPECT_TRUE(b.state().cooling.rad_fans_stalled);
  can::PduCooling cooling;
  ASSERT_TRUE(b.Last(&cooling));
  EXPECT_TRUE(cooling.flags & can::PduCooling::kRadFansStalled);
}

TEST(PduApp, FansSoftStartFromStopped) {
  Bench b;
  b.Run(1500);
  ASSERT_FALSE(b.On(Channel::kRadFans));
  b.Shell("/ch rad_fans on");  // an override runs the fans flat out...
  ASSERT_TRUE(b.On(Channel::kRadFans));

  // ...but gets there by ramping up from stopped over the soft-start time, a
  // small step per control tick. The fan sees 1 - (MCU duty).
  const float max_rise = static_cast<float>(cfg::kControlPeriodMs) /
                         static_cast<float>(cfg::kFanSoftStartMs);
  float prev = 1.0f - b.rad_pwm.duty();
  EXPECT_LE(prev, max_rise + 1e-4f);
  float max_step = 0.0f;
  for (uint32_t t = 0; t < cfg::kFanSoftStartMs; t += cfg::kControlPeriodMs) {
    b.Run(cfg::kControlPeriodMs);
    const float speed = 1.0f - b.rad_pwm.duty();
    EXPECT_GE(speed, prev - 1e-6f);
    max_step = std::max(max_step, speed - prev);
    prev = speed;
  }
  EXPECT_LE(max_step, max_rise + 1e-4f);
  EXPECT_NEAR(prev, 1.0f, 1e-4f);

  // Switched off and on again, it starts over from stopped.
  b.Shell("/ch rad_fans off");
  EXPECT_FALSE(b.On(Channel::kRadFans));
  b.Shell("/ch rad_fans on");
  b.Run(cfg::kFanSoftStartMs / 2 - cfg::kControlPeriodMs);
  EXPECT_NEAR(1.0f - b.rad_pwm.duty(), 0.5f, 0.02f);
}

TEST(PduApp, BatteryFansFollowTheHottestCell) {
  Bench b;
  b.vcu_online = b.hvc_online = b.inverter_online = true;
  b.cell_max_c = 40;  // charging in the pits: not driving, warm pack
  b.Run(2000);
  EXPECT_EQ(b.state().cooling.state, CoolingState::kThermal);
  EXPECT_TRUE(b.On(Channel::kBattFans1));
  EXPECT_TRUE(b.On(Channel::kBattFans2));
  EXPECT_FALSE(b.On(Channel::kPumps));
  EXPECT_NEAR(b.batt2_pwm.duty(), 1.0f - 2.0f / 3.0f, 0.02f);
}

TEST(PduApp, TssiTracksHvcFaults) {
  Bench b;
  b.hvc_online = true;
  b.Run(500);
  EXPECT_TRUE(b.On(Channel::kTssiGreen));
  EXPECT_FALSE(b.On(Channel::kTssiRed));
  EXPECT_EQ(b.StateOf(Channel::kTssiGreen), ChannelState::kOn);

  b.imd_fault = true;
  b.Run(50);
  EXPECT_FALSE(b.On(Channel::kTssiGreen));
  EXPECT_TRUE(b.On(Channel::kTssiRed));

  int edges = 0;
  bool last = b.On(Channel::kTssiRed);
  for (int i = 0; i < 1000; ++i) {  // 2 s
    b.Run(kTickMs);
    if (b.On(Channel::kTssiRed) != last) {
      ++edges;
      last = !last;
    }
  }
  EXPECT_NEAR(edges, 10, 1);  // 2.5 Hz

  b.hvc_online = false;  // HVC goes quiet
  b.Run(cfg::kHvcIndicatorsTimeoutMs + 100);
  EXPECT_FALSE(b.On(Channel::kTssiGreen));
  EXPECT_FALSE(b.On(Channel::kTssiRed));
  EXPECT_EQ(b.state().tssi.state, TssiState::kNoData);
}

TEST(PduApp, BrakeLightFromOwnSensorOrVcu) {
  Bench b;
  b.bse_psi = 100.0f;
  b.Run(300);
  EXPECT_TRUE(b.On(Channel::kBrakeLight));
  EXPECT_TRUE(b.state().brake_light_local);
  can::PduBse3 bse;
  ASSERT_TRUE(b.Last(&bse));
  EXPECT_NEAR(bse.brake_pressure(), 100.0f, 0.5f);

  b.bse_psi = 0.0f;
  b.Run(300);
  EXPECT_FALSE(b.On(Channel::kBrakeLight));

  // BSE 3 unplugged: the VCU's request still lights it.
  b.bse_unplugged = true;
  b.vcu_online = true;
  b.vcu_brake_light = 0.3f;
  b.Run(300);
  EXPECT_FALSE(b.state().bse_valid);
  EXPECT_TRUE(b.On(Channel::kBrakeLight));
  can::PduStatus status;
  ASSERT_TRUE(b.Last(&status));
  EXPECT_TRUE(status.flags & can::PduStatus::kBseFault);
  EXPECT_TRUE(status.flags & can::PduStatus::kBrakeLightOn);
}

TEST(PduApp, LinelockFollowsTheVcuAndDropsWhenItGoesQuiet) {
  Bench b;
  b.vcu_online = true;
  b.vcu_linelock = true;
  b.Run(300);
  EXPECT_TRUE(b.On(Channel::kLinelock));
  // No sensing on rev A: on, but unverifiable.
  EXPECT_EQ(b.StateOf(Channel::kLinelock), ChannelState::kOnUnverified);

  // The valve drops on its own short timeout, while the drive/park decision
  // still trusts the last VCU State.
  b.vcu_online = false;
  b.Run(cfg::kLinelockVcuTimeoutMs + 20);
  EXPECT_FALSE(b.On(Channel::kLinelock));
  EXPECT_TRUE(b.state().vcu_fresh);
}

TEST(PduApp, LinelockAcceptsTheEightByteVcuState) {
  // The rev B VCU appends its pre-gate request as byte 7.
  Bench b;
  b.Run(100);
  can::VcuState s;
  s.line_lock_enabled = true;
  lhal::CanFrame frame = s.ToFrame();
  frame.len = 8;
  frame.data[7] = 1;
  for (int i = 0; i < 30; ++i) {
    b.car.Send(frame);
    b.Run(10);
  }
  EXPECT_TRUE(b.On(Channel::kLinelock));
}

TEST(PduApp, LinelockNeedsTheShutdownLoop) {
  // Its 10 V supply only runs with shutdown leg 15 energized.
  Bench b;
  b.vcu_online = true;
  b.vcu_linelock = true;
  b.shutdown_energized[2] = false;
  b.Run(500);
  EXPECT_EQ(b.state().shutdown.segment, ShutdownSegment::kOpenLeg14To15);
  EXPECT_EQ(b.StateOf(Channel::kLinelock), ChannelState::kNoSupply);
  can::PduChannelsHiShutdown sd;
  ASSERT_TRUE(b.Last(&sd));
  EXPECT_EQ(sd.shutdown_segment,
            static_cast<uint8_t>(ShutdownSegment::kOpenLeg14To15));
  EXPECT_EQ(sd.shutdown_energized, 0x3);
}

TEST(PduApp, BlownFuseIsDiagnosedAndBroadcast) {
  Bench b;
  b.hvc_online = true;
  b.fuse_blown[I(Channel::kTssiGreen)] = true;
  b.Run(1500);
  EXPECT_TRUE(b.On(Channel::kTssiGreen));  // commanded on...
  EXPECT_EQ(b.StateOf(Channel::kTssiGreen), ChannelState::kNoOutput);

  can::PduStatus status;
  ASSERT_TRUE(b.Last(&status));
  EXPECT_TRUE(status.fault_bits & (1u << I(Channel::kTssiGreen)));
  EXPECT_TRUE(status.enabled_bits & (1u << I(Channel::kTssiGreen)));
  b.Run(100);
  can::PduChannelDiag diag;
  ASSERT_TRUE(b.Last(&diag));
  EXPECT_EQ(diag.state[I(Channel::kTssiGreen)],
            static_cast<uint8_t>(ChannelState::kNoOutput));
  // The rainbow gives way to red.
  EXPECT_GT(b.led_r.duty(), 0.0f);
  EXPECT_FLOAT_EQ(b.led_g.duty(), 0.0f);
  EXPECT_FLOAT_EQ(b.led_b.duty(), 0.0f);
}

TEST(PduApp, SwitchFaultRetriesLatchesAndClears) {
  Bench b;
  b.vcu_online = b.hvc_online = b.inverter_online = true;
  b.vcu_drive = true;
  b.Run(2000);
  ASSERT_TRUE(b.On(Channel::kPumps));

  b.fault[I(Channel::kPumps)].Write(false);  // shorted pump
  b.Run(500);
  EXPECT_FALSE(b.On(Channel::kPumps));
  EXPECT_EQ(b.StateOf(Channel::kPumps), ChannelState::kRetryWait);

  b.Run(30000);
  EXPECT_EQ(b.StateOf(Channel::kPumps), ChannelState::kLatchedOff);
  EXPECT_EQ(b.state().pdu_state, PduState::kDegraded);

  b.fault[I(Channel::kPumps)].Write(true);  // repaired
  const std::string out = b.Shell("/clear");
  EXPECT_NE(out.find("re-armed"), std::string::npos) << out;
  b.Run(100);
  EXPECT_TRUE(b.On(Channel::kPumps));
  b.Run(1500);
  EXPECT_EQ(b.StateOf(Channel::kPumps), ChannelState::kOn);
  EXPECT_EQ(b.state().pdu_state, PduState::kRun);
}

TEST(PduApp, ForceOnJumperIsFlagged) {
  Bench b;
  b.forced_on[I(Channel::kSpare)] = true;
  b.Run(1000);
  EXPECT_FALSE(b.On(Channel::kSpare));
  EXPECT_EQ(b.StateOf(Channel::kSpare), ChannelState::kOnWhileOff);
}

TEST(PduApp, ShellOverridesAndReports) {
  Bench b;
  b.Run(1100);
  std::string out = b.Shell("/ch spare on");
  EXPECT_NE(out.find("spare -> on"), std::string::npos) << out;
  b.Run(50);
  EXPECT_TRUE(b.On(Channel::kSpare));

  out = b.Shell("/ch boards off");
  EXPECT_NE(out.find("can't be overridden"), std::string::npos) << out;
  b.Run(50);
  EXPECT_TRUE(b.On(Channel::kBoards));

  out = b.Shell("/status");
  EXPECT_NE(out.find("pdu run"), std::string::npos) << out;
  EXPECT_NE(out.find("shutdown closed"), std::string::npos) << out;

  out = b.Shell("/channels");
  EXPECT_NE(out.find("spare"), std::string::npos) << out;
  EXPECT_NE(out.find("override"), std::string::npos) << out;

  b.Shell("/ch spare auto");
  b.Run(50);
  EXPECT_FALSE(b.On(Channel::kSpare));

  out = b.Shell("/ch nope on");
  EXPECT_NE(out.find("no output named"), std::string::npos) << out;
}

TEST(PduApp, ShellOverridesAllOutputsAtOnce) {
  Bench b;
  b.Run(1100);
  std::string out = b.Shell("/ch all on");
  EXPECT_NE(out.find("all -> on (9 outputs)"), std::string::npos) << out;
  EXPECT_NE(out.find("boards can't be overridden"), std::string::npos) << out;
  b.Run(50);
  for (size_t i = 0; i < kNumChannels; ++i) {
    EXPECT_TRUE(b.On(static_cast<Channel>(i))) << kChannelConfigs[i].name;
  }

  out = b.Shell("/ch all off");
  EXPECT_NE(out.find("all -> off"), std::string::npos) << out;
  b.Run(50);
  for (size_t i = 0; i < kNumChannels; ++i) {
    // boards ignores the shell: the rest of the car runs off it.
    const Channel c = static_cast<Channel>(i);
    EXPECT_EQ(b.On(c), c == Channel::kBoards) << kChannelConfigs[i].name;
  }

  b.Shell("/ch all auto");
  b.Run(50);
  EXPECT_TRUE(b.On(Channel::kBoards));
  EXPECT_FALSE(b.On(Channel::kSpare));  // nothing requests the spare
}

TEST(PduApp, UpdateCommandRebootsIntoDfu) {
  Bench b;
  b.Run(100);
  const std::string cmd = "update.\n";
  b.console.InjectRx(reinterpret_cast<const uint8_t*>(cmd.data()), cmd.size());
  b.Run(10);
  EXPECT_EQ(b.bootloader_calls, 1);
  b.Run(100);
  EXPECT_EQ(b.bootloader_calls, 1);  // once
}

TEST(PduApp, WatchdogIsFedOnlyWhileTheControlStepRuns) {
  Bench b;
  b.Run(1000);
  EXPECT_EQ(b.watchdog_feeds, static_cast<int>(1000 / kTickMs));

  // A stalled clock: the task keeps ticking but control never comes due
  // again (the first frozen step still finds it due), so the feeding stops
  // and the hardware would reset the MCU.
  b.app->Step();
  const int before = b.watchdog_feeds;
  for (int i = 0; i < 200; ++i) {
    b.app->Step();
  }
  EXPECT_EQ(b.watchdog_feeds - before,
            static_cast<int>(cfg::kWatchdogMaxTicksWithoutControl));
  static_assert(cfg::kWatchdogTimeoutMs >
                cfg::kWatchdogMaxTicksWithoutControl * cfg::kTickPeriodMs);
}

TEST(PduApp, WatchdogTestCommandStopsTheFeeding) {
  Bench b;
  b.Run(100);
  const std::string out = b.Shell("/wdtest");
  EXPECT_NE(out.find("expect a reset"), std::string::npos) << out;
  const int before = b.watchdog_feeds;
  b.Run(500);
  EXPECT_EQ(b.watchdog_feeds, before);
  EXPECT_TRUE(b.On(Channel::kBoards));  // only the feeding stops
}

TEST(PduApp, AWatchdogResetIsReported) {
  Bench normal;
  normal.Run(200);
  EXPECT_FALSE(normal.state().reset_by_watchdog);

  Bench b(/*reset_by_watchdog=*/true);
  b.Run(200);
  EXPECT_TRUE(b.state().reset_by_watchdog);
  can::PduStatus status;
  ASSERT_TRUE(b.Last(&status));
  EXPECT_TRUE(status.flags & can::PduStatus::kWatchdogReset);
  const std::string out = b.Shell("/status");
  EXPECT_NE(out.find("LAST RESET: WATCHDOG"), std::string::npos) << out;
}

TEST(PduApp, BusOffIsRestarted) {
  Bench b;
  b.Run(1100);
  b.critical_health.set_bus_off(true);
  b.Run(200);
  EXPECT_EQ(b.critical_health.restarts(), 1u);
  EXPECT_EQ(b.state().critical_bus_offs, 1u);
  EXPECT_EQ(b.state().pdu_state, PduState::kDegraded);
}

TEST(PduApp, ReportsLvBusAndEnergyMeterTraffic) {
  Bench b;
  b.Run(500);
  lhal::CanFrame em;
  em.id = 0x100;
  em.len = 8;
  b.meter.Send(em);
  b.Run(100);
  EXPECT_TRUE(b.state().emeter_traffic);
  can::PduStatus status;
  ASSERT_TRUE(b.Last(&status));
  EXPECT_TRUE(status.flags & can::PduStatus::kEmeterTraffic);
  EXPECT_TRUE(status.flags & can::PduStatus::kLvBusPresent);

  // The schema's LV Battery frame, which the dash shows. Rev A can't sense
  // the boards channel's 3 A, so the current is what the sensed channels
  // draw: here the spare, forced on into a 2 A load.
  b.load_a[I(Channel::kSpare)] = 2.0f;
  b.Shell("/ch spare on");
  b.Run(200);
  can::PduLvBattery lv;
  ASSERT_TRUE(b.Last(&lv));
  EXPECT_NEAR(lv.voltage_raw * 0.01f, 24.0f, 0.2f);
  EXPECT_NEAR(lv.current_raw * 0.01f, 2.0f, 0.05f);
  EXPECT_EQ(lv.temperature_raw, can::kNoReadingI16);

  // Switch Outputs carries the channel enable bits.
  b.Run(100);
  can::PduSwitchOutputs outputs;
  ASSERT_TRUE(b.Last(&outputs));
  EXPECT_EQ(outputs.enabled_bits,
            (1u << I(Channel::kBoards)) | (1u << I(Channel::kSpare)));
}

TEST(PduApp, UsbOnlyBenchPowerIsNotBlamedOnFuses) {
  // Powered from USB without 24 V: every output reads dead.
  Bench b;
  b.lv_v = 0.0f;
  b.shutdown_energized[0] = b.shutdown_energized[1] = b.shutdown_energized[2] =
      false;
  b.Run(1500);
  EXPECT_FALSE(b.state().lv_bus_present);
  EXPECT_EQ(b.StateOf(Channel::kBoards), ChannelState::kNoSupply);
}

}  // namespace
