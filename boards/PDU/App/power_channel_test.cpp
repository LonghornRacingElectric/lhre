// One high-side switch channel: drive decisions, retry/latch policy, and
// diagnosis, against LHAL host GPIO fakes.

#include <gtest/gtest.h>

#include "lhal/host/gpio.hpp"
#include "pdu_config.hpp"
#include "power_channel.hpp"

namespace {

using namespace pdu;

constexpr uint32_t kTickMs = 10;  // the control period

// One channel plus the pins and the clock it runs against.
struct Rig {
  explicit Rig(Channel c) : channel(kChannelConfigs[Index(c)], &en, &fault_n) {
    fault_n.Write(true);  // FAULT is pulled up: deasserted
  }

  // Runs `ms` of control ticks with the given request and readings; the
  // FAULT pin level is taken from the fake pin.
  void Run(uint32_t ms, bool request, ChannelMeasurements m) {
    for (uint32_t t = 0; t < ms; t += kTickMs) {
      m.fault_asserted = channel.ReadFault();
      channel.Update(now, request, m);
      now += kTickMs;
    }
  }

  lhal::host::Gpio en;
  lhal::host::Gpio fault_n;
  PowerChannel channel;
  uint32_t now = 0;
};

ChannelMeasurements Healthy(float amps, float volts = 24.0f) {
  ChannelMeasurements m;
  m.has_current = true;
  m.current_a = amps;
  m.has_vout = true;
  m.vout_v = volts;
  return m;
}

TEST(PowerChannel, TurnsOnAndVerifiesAfterInrush) {
  Rig rig(Channel::kRadFans);  // 1.5 s inrush window
  rig.Run(kTickMs, true, Healthy(0.0f, 0.0f));
  EXPECT_TRUE(rig.en.Read());
  EXPECT_EQ(rig.channel.state(), ChannelState::kOnUnverified);

  // Inside the window nothing is judged, even a dead output.
  rig.Run(1000, true, Healthy(0.0f, 0.0f));
  EXPECT_EQ(rig.channel.state(), ChannelState::kOnUnverified);

  rig.Run(1000, true, Healthy(2.5f));
  EXPECT_EQ(rig.channel.state(), ChannelState::kOn);
}

TEST(PowerChannel, DeadOutputMeansFuseOrSwitch) {
  Rig rig(Channel::kTssiGreen);
  rig.Run(500, true, Healthy(0.0f, 0.0f));
  EXPECT_TRUE(rig.en.Read());
  EXPECT_EQ(rig.channel.state(), ChannelState::kNoOutput);
  EXPECT_TRUE(IsFault(rig.channel.state()));
}

TEST(PowerChannel, NoSupplyIsNotBlamedOnTheFuse) {
  Rig rig(Channel::kTssiGreen);
  ChannelMeasurements m = Healthy(0.0f, 0.0f);
  m.supply_ok = false;
  rig.Run(500, true, m);
  EXPECT_EQ(rig.channel.state(), ChannelState::kNoSupply);
  EXPECT_FALSE(IsFault(rig.channel.state()));
  EXPECT_TRUE(IsWarning(rig.channel.state()));
}

TEST(PowerChannel, OpenLoadAndOvercurrent) {
  Rig rig(Channel::kBrakeLight);  // min 0.03 A, max 1.9 A
  rig.Run(500, true, Healthy(0.0f));
  EXPECT_EQ(rig.channel.state(), ChannelState::kOpenLoad);
  rig.Run(200, true, Healthy(0.4f));
  EXPECT_EQ(rig.channel.state(), ChannelState::kOn);
  rig.Run(200, true, Healthy(2.0f));
  EXPECT_EQ(rig.channel.state(), ChannelState::kOvercurrent);
}

TEST(PowerChannel, BriefGlitchDoesNotChangeTheReport) {
  Rig rig(Channel::kBrakeLight);
  rig.Run(500, true, Healthy(0.4f));
  ASSERT_EQ(rig.channel.state(), ChannelState::kOn);
  rig.Run(2 * kTickMs, true, Healthy(0.0f));  // 20 ms < 50 ms confirm
  EXPECT_EQ(rig.channel.state(), ChannelState::kOn);
  rig.Run(200, true, Healthy(0.4f));
  EXPECT_EQ(rig.channel.state(), ChannelState::kOn);
}

TEST(PowerChannel, PersistentFaultRetriesThenLatches) {
  Rig rig(Channel::kPumps);  // 5 retries, 1 s inrush window
  rig.fault_n.Write(false);  // switch reports a fault from the start
  ChannelMeasurements m;
  m.has_current = true;

  // Inrush: tolerated.
  rig.Run(1000, true, m);
  EXPECT_TRUE(rig.en.Read());

  // 100 ms past the window the fault counts: off, waiting to retry.
  rig.Run(200, true, m);
  EXPECT_FALSE(rig.en.Read());
  EXPECT_EQ(rig.channel.state(), ChannelState::kRetryWait);
  EXPECT_EQ(rig.channel.retries(), 1u);

  // First retry after 1 s.
  rig.Run(1000, true, m);
  EXPECT_TRUE(rig.en.Read());

  // Back-off grows 1, 2, 3, 4, 5 s; after the fifth retry fails it latches.
  rig.Run(30000, true, m);
  EXPECT_FALSE(rig.en.Read());
  EXPECT_EQ(rig.channel.state(), ChannelState::kLatchedOff);

  // Latched stays latched while still requested, even once healthy.
  rig.fault_n.Write(true);
  rig.Run(5000, true, m);
  EXPECT_EQ(rig.channel.state(), ChannelState::kLatchedOff);

  // Dropping the request re-arms it; the next request starts fresh.
  rig.Run(kTickMs, false, m);
  EXPECT_EQ(rig.channel.retries(), 0u);
  rig.Run(kTickMs, true, m);
  EXPECT_TRUE(rig.en.Read());
}

TEST(PowerChannel, ShellClearRearmsALatch) {
  Rig rig(Channel::kSpare);
  rig.fault_n.Write(false);
  rig.Run(60000, true, ChannelMeasurements{});
  ASSERT_EQ(rig.channel.state(), ChannelState::kLatchedOff);
  rig.fault_n.Write(true);
  rig.channel.ClearLatch();
  rig.Run(kTickMs, true, ChannelMeasurements{});
  EXPECT_TRUE(rig.en.Read());
}

TEST(PowerChannel, BoardsAreNeverSwitchedOffByFirmware) {
  Rig rig(Channel::kBoards);  // max_retries = 0
  rig.Run(500, true, Healthy(0.0f));
  rig.fault_n.Write(false);
  rig.Run(60000, true, ChannelMeasurements{});
  EXPECT_TRUE(rig.en.Read());
  EXPECT_EQ(rig.channel.state(), ChannelState::kSwitchFault);
}

TEST(PowerChannel, TransientFaultsAreForgiven) {
  Rig rig(Channel::kPumps);
  ChannelMeasurements m;
  m.has_current = true;
  m.current_a = 4.0f;
  rig.Run(1000, true, m);
  rig.fault_n.Write(false);
  rig.Run(200, true, m);
  ASSERT_EQ(rig.channel.retries(), 1u);
  rig.fault_n.Write(true);
  // Retry after 1 s, then a clean 10 s on resets the count.
  rig.Run(12000, true, m);
  EXPECT_TRUE(rig.en.Read());
  EXPECT_EQ(rig.channel.retries(), 0u);
  EXPECT_EQ(rig.channel.state(), ChannelState::kOn);
}

TEST(PowerChannel, LiveOutputWhileOffIsReported) {
  // e.g. the force-on solder jumper fitted, or a shorted switch.
  Rig rig(Channel::kSpare);
  rig.Run(1000, false, Healthy(0.0f, 24.0f));
  EXPECT_FALSE(rig.en.Read());
  EXPECT_EQ(rig.channel.state(), ChannelState::kOnWhileOff);
}

TEST(PowerChannel, OffChannelGetsTimeToDischarge) {
  Rig rig(Channel::kBoards);
  rig.Run(500, true, Healthy(0.0f));
  // Commanded off: the boards' bulk capacitance holds the tap up briefly.
  rig.Run(300, false, Healthy(0.0f, 20.0f));
  EXPECT_EQ(rig.channel.state(), ChannelState::kOff);
  rig.Run(300, false, Healthy(0.0f, 0.0f));
  EXPECT_EQ(rig.channel.state(), ChannelState::kOff);
}

TEST(PowerChannel, OffStateOpenLoadOnAnUntappedChannel) {
  // Pumps have no output tap on rev A, so nothing loads the switch's
  // off-state pull-up when the pumps are unplugged: FAULT asserts while off.
  Rig rig(Channel::kPumps);
  rig.fault_n.Write(false);
  ChannelMeasurements m;
  m.has_current = true;
  rig.Run(1000, false, m);
  EXPECT_FALSE(rig.en.Read());
  EXPECT_EQ(rig.channel.state(), ChannelState::kOpenLoad);
}

}  // namespace
