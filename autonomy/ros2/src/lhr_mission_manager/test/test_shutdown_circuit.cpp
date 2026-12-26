// The mission follows the shutdown circuit and the emergency brake that the car
// measures (#649): what READY needs, what ends a run, and the check of the brake.
#include <gtest/gtest.h>

#include <algorithm>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

#include "lhr_mission_manager/mission_core.hpp"

namespace lhr_mission_manager
{
namespace
{

constexpr std::int64_t kS = 1'000'000'000;
constexpr std::int64_t kTick = kS / 10;

// A car whose brake is on while its circuit is open or the stack asks for it.
class ShutdownCircuit : public ::testing::Test
{
protected:
  ShutdownCircuit() { restart(true); }

  void restart(bool require)
  {
    MissionConfig config;
    config.mission = "acceleration";
    config.ready_hold_sec = 0.0;
    config.require_shutdown_circuit = require;
    core = MissionCore(config);
    core.on_centerline(10);
  }

  // What the car reports now.
  void report()
  {
    const bool stack_opens = core.hold_brake() || core.state() == State::EMERGENCY;
    if (closed) {
      core.on_shutdown_closed(*closed, now);
    }
    if (brake_reports) {
      core.on_brake_applied(brake.value_or(!closed.value_or(false) || stack_opens), now);
    }
  }

  State step()
  {
    now += kTick;
    report();
    core.on_odom(x, 0.0, 0.0, 0.0, 0.0, 1.0, speed, 0.0);
    const Tick tick = core.tick(now);
    for (const auto & note : tick.notes) {
      notes.push_back(note.text);
    }
    return tick.state;
  }

  State steps(int count)
  {
    for (int i = 1; i < count; ++i) {
      step();
    }
    return step();
  }

  bool logged(const std::string & text) const
  {
    return std::ranges::any_of(
      notes, [&text](const std::string & note) { return note.find(text) != std::string::npos; });
  }

  // As the crew does: the circuit is open at power on, and a person closes it.
  void power_on()
  {
    closed = false;
    ASSERT_EQ(steps(3), State::OFF);
    closed = true;
    ASSERT_EQ(step(), State::READY);
  }

  void drive()
  {
    power_on();
    core.on_go(true);
    ASSERT_EQ(step(), State::DRIVING);
    speed = 5.0;
    ASSERT_EQ(steps(10), State::DRIVING);
  }

  void finish()
  {
    drive();
    x = kAccelFinishM + 1.0;
    step();
    speed = 0.0;
    ASSERT_TRUE(core.complete());
  }

  MissionCore core{MissionConfig{}};
  std::int64_t now = kS;
  double x = 0.0;
  double speed = 0.0;
  std::optional<bool> closed = true;  // none: the car is silent
  std::optional<bool> brake;          // none: a brake that works
  bool brake_reports = true;
  std::vector<std::string> notes;
};

TEST_F(ShutdownCircuit, IsOffByDefault)
{
  EXPECT_FALSE(MissionConfig{}.require_shutdown_circuit);
  restart(false);
  closed = false;
  EXPECT_EQ(step(), State::READY);
  core.on_go(true);
  EXPECT_EQ(steps(10), State::DRIVING);
}

TEST_F(ShutdownCircuit, ReadyNeedsAClosedCircuit)
{
  closed = false;
  EXPECT_EQ(steps(50), State::OFF);
  EXPECT_TRUE(logged("Waiting for the shutdown circuit to close"));
  EXPECT_EQ(notes.size(), 1U);
  closed = true;
  EXPECT_EQ(step(), State::READY);
}

TEST_F(ShutdownCircuit, ReadyNeedsABrakeThatWasSeenToWork)
{
  // The stack started with the circuit closed, so nobody has seen the brake.
  EXPECT_EQ(steps(50), State::OFF);
  EXPECT_FALSE(core.brake_works());
  EXPECT_TRUE(logged("Waiting for a brake check"));
  power_on();
  EXPECT_TRUE(core.brake_works());
}

TEST_F(ShutdownCircuit, ABrakeThatNeverComesOnFailsTheCheck)
{
  brake = false;
  closed = false;
  EXPECT_EQ(steps(50), State::OFF);
  closed = true;
  EXPECT_EQ(steps(50), State::OFF);
  EXPECT_FALSE(core.brake_works());
}

TEST_F(ShutdownCircuit, ABrakeThatComesOnLateFailsTheCheckUntilTheNextOpening)
{
  brake = false;
  closed = false;
  steps(11);
  brake.reset();
  EXPECT_EQ(steps(50), State::OFF);
  closed = true;
  EXPECT_EQ(steps(50), State::OFF);
  EXPECT_TRUE(logged("Waiting for a brake check"));
  power_on();
}

TEST_F(ShutdownCircuit, ABrakeThatReleasesWhenTheCircuitClosesPassesTheCheck)
{
  closed = false;
  ASSERT_EQ(steps(20), State::OFF);
  // The circuit closes and the brake releases between two ticks. The next tick still
  // counts the circuit as open.
  report();
  closed = true;
  EXPECT_EQ(step(), State::OFF);
  EXPECT_EQ(step(), State::READY);
  // The message of the brake can also come first, a tick before that of the circuit.
  core.on_shutdown_closed(false, now);
  ASSERT_EQ(step(), State::EMERGENCY);
  closed = false;
  steps(20);
  brake = false;
  step();
  EXPECT_TRUE(core.brake_works());
  EXPECT_FALSE(logged("the brake is not on"));
}

TEST_F(ShutdownCircuit, ABrakeThatHoldsTheCarInReadyIsAllowed)
{
  // DO.1.1.1 and DO.2.3.1.b.
  brake = true;
  closed = false;
  steps(3);
  closed = true;
  EXPECT_EQ(steps(50), State::READY);
}

TEST_F(ShutdownCircuit, ASilentCarGivesNoReady)
{
  power_on();
  core = MissionCore(core.config());
  core.on_centerline(10);
  closed.reset();
  EXPECT_EQ(steps(20), State::OFF);
  EXPECT_TRUE(logged("Waiting for the state of the shutdown circuit"));
  power_on();
  // The brake alone goes silent.
  brake_reports = false;
  EXPECT_EQ(steps(4), State::OFF);
  EXPECT_TRUE(logged("READY ends, waiting for the state of the brake"));
}

TEST_F(ShutdownCircuit, AnOpenCircuitInReadyIsAnEmergency)
{
  power_on();
  closed = false;
  EXPECT_EQ(step(), State::EMERGENCY);
  closed = true;
  EXPECT_EQ(steps(50), State::EMERGENCY);
}

TEST_F(ShutdownCircuit, ASilentCarInReadyNeedsNoReset)
{
  power_on();
  closed.reset();
  brake_reports = false;
  // The last message is 0.2 s old, then 0.3 s.
  EXPECT_EQ(steps(2), State::READY);
  EXPECT_EQ(step(), State::OFF);
  closed = true;
  brake_reports = true;
  EXPECT_EQ(step(), State::READY);
}

TEST_F(ShutdownCircuit, AnOpenCircuitEndsTheDriveUntilAResetASelectionAndAGo)
{
  drive();
  closed = false;
  EXPECT_EQ(step(), State::EMERGENCY);
  EXPECT_TRUE(logged("The shutdown circuit opened in DRIVING"));
  // The phone gets its signal back.
  closed = true;
  speed = 0.0;
  core.on_go(true);
  EXPECT_EQ(steps(50), State::EMERGENCY);
  core.on_reset(true);
  EXPECT_EQ(steps(50), State::OFF);
  core.on_select("acceleration", now);
  core.on_centerline(10);
  steps(11);
  core.on_centerline(10);
  // The old go does not count.
  EXPECT_EQ(steps(50), State::READY);
  core.on_go(true);
  EXPECT_EQ(step(), State::DRIVING);
}

TEST_F(ShutdownCircuit, AContactThatOpensBetweenTwoTicksCounts)
{
  drive();
  core.on_shutdown_closed(false, now + kTick / 4);
  EXPECT_EQ(step(), State::EMERGENCY);
}

TEST_F(ShutdownCircuit, ASilentCarEndsTheDrive)
{
  drive();
  const std::int64_t last = now;
  // 0.25 s, the limit of the heartbeat.
  EXPECT_EQ(core.tick(last + kS / 4).state, State::DRIVING);
  EXPECT_EQ(core.tick(last + kS / 4 + 1).state, State::EMERGENCY);
}

TEST_F(ShutdownCircuit, ACircuitThatNobodyMeasuresEndsTheDriveToo)
{
  drive();
  brake = false;
  closed.reset();
  EXPECT_EQ(steps(2), State::DRIVING);
  EXPECT_EQ(step(), State::EMERGENCY);
}

TEST_F(ShutdownCircuit, ASilentBrakeSensorEndsTheDriveToo)
{
  drive();
  brake_reports = false;
  EXPECT_EQ(steps(2), State::DRIVING);
  EXPECT_EQ(step(), State::EMERGENCY);
  EXPECT_TRUE(logged("No news of the shutdown circuit or the brake in DRIVING"));
}

TEST_F(ShutdownCircuit, AMessageFromTheFutureIsUnknown)
{
  drive();
  EXPECT_EQ(core.tick(now - 1).state, State::EMERGENCY);
}

TEST_F(ShutdownCircuit, FinishedNeedsTheBrakeThatHolds)
{
  finish();
  brake = false;
  steps(100);
  EXPECT_TRUE(core.hold_brake());
  EXPECT_EQ(core.state(), State::DRIVING);
  // The stack asked for the brake, and the brake did not come on.
  EXPECT_FALSE(core.brake_works());
  brake.reset();
  EXPECT_EQ(steps(7), State::FINISHED);
}

TEST_F(ShutdownCircuit, ABrakeThatNeverHoldsTheFinishedCarIsAnEmergency)
{
  finish();
  brake = false;
  EXPECT_EQ(steps(400), State::EMERGENCY);
  EXPECT_TRUE(logged("The emergency brake did not hold the car for 30 s"));
}

TEST_F(ShutdownCircuit, ARemoteStopInFinishedIsAnEmergencyAndASilentCarIsNot)
{
  finish();
  ASSERT_EQ(steps(40), State::FINISHED);
  closed.reset();
  EXPECT_EQ(steps(50), State::FINISHED);
  closed = true;
  EXPECT_EQ(steps(50), State::FINISHED);
  // The reset comes too early: it does not count for this emergency.
  core.on_reset(true);
  closed = false;
  EXPECT_EQ(steps(5), State::EMERGENCY);
}

TEST_F(ShutdownCircuit, EachStopChecksTheBrakeAgain)
{
  drive();
  brake = false;
  closed = false;
  // The brake has 1 s to come on.
  EXPECT_EQ(steps(10), State::EMERGENCY);
  EXPECT_TRUE(core.brake_works());
  EXPECT_FALSE(logged("the brake is not on"));
  step();
  EXPECT_FALSE(core.brake_works());
  EXPECT_TRUE(logged("The shutdown circuit is open, but the brake is not on"));
  // The circuit closes, but there is no READY before the brake works again.
  closed = true;
  core.on_reset(true);
  steps(2);
  core.on_select("acceleration", now);
  steps(15);
  core.on_centerline(10);
  EXPECT_EQ(steps(10), State::OFF);
  brake.reset();
  closed = false;
  steps(2);
  closed = true;
  EXPECT_EQ(step(), State::READY);
}

TEST_F(ShutdownCircuit, ABrakeThatTheStackAsksForPassesTheCheckToo)
{
  drive();
  core.on_emergency(true);
  EXPECT_EQ(step(), State::EMERGENCY);
  EXPECT_EQ(steps(30), State::EMERGENCY);
  EXPECT_TRUE(core.brake_works());
}

TEST_F(ShutdownCircuit, ABrakeThatDoesNotComeOnInAnEmergencyOfTheStackFailsTheCheck)
{
  drive();
  brake = false;
  core.on_emergency(true);
  EXPECT_EQ(steps(30), State::EMERGENCY);
  EXPECT_FALSE(core.brake_works());
}

}  // namespace
}  // namespace lhr_mission_manager
