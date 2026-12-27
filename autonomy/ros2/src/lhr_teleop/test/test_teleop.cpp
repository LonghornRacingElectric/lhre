// The limits of teleop_bridge at their edges, and when the car may move at all.
#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <limits>
#include <ostream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_teleop/teleop.hpp"

namespace lhr_teleop
{

void PrintTo(TeleopState state, std::ostream * os) { *os << state_name(state); }

namespace
{

constexpr std::int64_t kMs = 1'000'000;
constexpr std::int64_t kPeriod = 50 * kMs;
// Any times. The two clocks have different zeros.
constexpr std::int64_t kStart = 100'000 * kMs;
constexpr std::int64_t kOperatorZero = 1'700'000'000'000 * kMs;
constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
constexpr double kInf = std::numeric_limits<double>::infinity();

TeleopConfig vehicle()
{
  TeleopConfig config;
  config.max_steer = 0.55;
  return config;
}

// A car, its mission and an operator, in steps of one period.
class Teleop : public ::testing::Test
{
protected:
  explicit Teleop(const TeleopConfig & config = vehicle()) : core(config)
  {
    core.mission_selected("teleop");
  }

  // One command that the operator sent delay_ns ago.
  void command(double speed, double steering, std::int64_t delay_ns = 0)
  {
    core.operator_command(speed, steering, kOperatorZero + now - delay_ns, now);
  }

  // One period: the mission's state, the operator's command and the timer.
  TeleopTick step(double speed, double steering = 0.0)
  {
    now += kPeriod;
    core.mission_status(state, now);
    command(speed, steering);
    return last = core.tick(now);
  }

  // One period without a command.
  TeleopTick silent()
  {
    now += kPeriod;
    core.mission_status(state, now);
    return last = core.tick(now);
  }

  void drive()
  {
    state = "READY";
    ASSERT_TRUE(step(0.0).ready);
    state = "DRIVING";
    ASSERT_EQ(step(0.0).state, TeleopState::DRIVING);
  }

  // Drives until the speed command does not change.
  void drive_at(double speed, double steering = 0.0)
  {
    drive();
    for (int i = 0; i < 60; ++i) {
      step(speed, steering);
    }
  }

  TeleopCore core;
  std::string state = "OFF";
  std::int64_t now = kStart;
  TeleopTick last;
};

TEST_F(Teleop, IsSilentInEachOtherMission)
{
  drive_at(1.0);
  for (const char * mission : {"autocross", "skidpad", "manual", "", "Teleop"}) {
    core.mission_selected(mission);
    const auto tick = step(0.0);
    EXPECT_FALSE(tick.command) << mission;
    EXPECT_FALSE(tick.ready) << mission;
    EXPECT_EQ(tick.state, TeleopState::IDLE) << mission;
  }
}

TEST_F(Teleop, IsSilentBeforeASelection)
{
  TeleopCore fresh(vehicle());
  fresh.mission_status("DRIVING", now);
  fresh.operator_command(0.0, 0.0, now, now);
  EXPECT_FALSE(fresh.tick(now).command);
}

TEST_F(Teleop, FollowsTheOperatorOnlyInDriving)
{
  for (const char * other : {"OFF", "READY", "FINISHED", "EMERGENCY", ""}) {
    state = other;
    step(0.0);
    const auto tick = step(1.0, 0.3);
    ASSERT_TRUE(tick.command) << other;
    EXPECT_EQ(tick.command->speed, 0.0) << other;
    EXPECT_EQ(tick.command->steering_angle, 0.0) << other;
  }
  drive_at(1.0, 0.3);
  EXPECT_DOUBLE_EQ(last.command->speed, 1.0);
  EXPECT_DOUBLE_EQ(last.command->steering_angle, 0.3);
}

TEST_F(Teleop, IsReadyWithAFreshCommandAndTheReleasedPedal)
{
  EXPECT_FALSE(silent().ready);
  EXPECT_EQ(last.state, TeleopState::NO_COMMAND);
  EXPECT_TRUE(step(0.0).ready);
  EXPECT_EQ(last.state, TeleopState::WAITING);
  // The pedal is never exactly at 0.
  EXPECT_TRUE(step(kReleasedMps).ready);
  EXPECT_FALSE(step(std::nextafter(kReleasedMps, 1.0)).ready);
  EXPECT_EQ(last.state, TeleopState::RELEASE_PEDAL);
}

TEST_F(Teleop, APedalThatIsDownAtTheGoDoesNotMoveTheCar)
{
  state = "READY";
  step(0.0);
  state = "DRIVING";
  for (int i = 0; i < 20; ++i) {
    EXPECT_EQ(step(1.0).command->speed, 0.0);
    EXPECT_EQ(last.state, TeleopState::RELEASE_PEDAL);
  }
  step(std::nextafter(kReleasedMps, 1.0));
  EXPECT_EQ(step(1.0).command->speed, 0.0);
  step(kReleasedMps);
  EXPECT_GT(step(1.0).command->speed, 0.0);
  EXPECT_EQ(last.state, TeleopState::DRIVING);
}

TEST_F(Teleop, KeepsTheSpeedCap)
{
  const double cap = core.config().max_speed;
  drive_at(cap);
  EXPECT_EQ(last.command->speed, cap);
  EXPECT_EQ(step(std::nextafter(cap, 2.0)).command->speed, cap);
  EXPECT_EQ(step(30.0).command->speed, cap);
  EXPECT_EQ(step(std::nextafter(cap, 0.0)).command->speed, std::nextafter(cap, 0.0));
}

TEST_F(Teleop, ReverseIsAStop)
{
  drive_at(1.0);
  EXPECT_EQ(step(-1.0).command->speed, 0.0);
}

TEST_F(Teleop, LimitsOnlyAHigherSpeed)
{
  drive();
  // 1 m/s^2 in periods of 50 ms.
  EXPECT_DOUBLE_EQ(step(1.0).command->speed, 0.05);
  EXPECT_DOUBLE_EQ(step(1.0).command->speed, 0.10);
  EXPECT_DOUBLE_EQ(step(0.12).command->speed, 0.12);
  drive_at(1.0);
  EXPECT_EQ(step(0.2).command->speed, 0.2);
}

TEST_F(Teleop, LimitsTheSteeringRateAndTheAngle)
{
  drive();
  // 0.5 rad/s in periods of 50 ms.
  EXPECT_DOUBLE_EQ(step(0.0, 0.5).command->steering_angle, 0.025);
  EXPECT_DOUBLE_EQ(step(0.0, -0.5).command->steering_angle, 0.0);
  EXPECT_DOUBLE_EQ(step(0.0, -0.5).command->steering_angle, -0.025);
  // A step of exactly the limit is not cut.
  EXPECT_DOUBLE_EQ(step(0.0, 0.0).command->steering_angle, 0.0);
  for (const double side : {1.0, -1.0}) {
    for (int i = 0; i < 100; ++i) {
      step(0.0, side * 3.0);
    }
    EXPECT_DOUBLE_EQ(last.command->steering_angle, side * 0.55);
  }
}

TEST_F(Teleop, StopsWhenTheLastCommandIsTooOld)
{
  drive_at(1.0, 0.3);
  const std::int64_t heard = now;
  const std::int64_t limit = 250 * kMs;
  for (const std::int64_t age : {50 * kMs, 100 * kMs, 150 * kMs, 200 * kMs, limit}) {
    core.mission_status("DRIVING", heard + age);
    EXPECT_EQ(core.tick(heard + age).command->speed, 1.0) << age;
  }
  core.mission_status("DRIVING", heard + limit);
  const auto tick = core.tick(heard + limit + kMs);
  EXPECT_EQ(tick.command->speed, 0.0);
  EXPECT_EQ(tick.state, TeleopState::NO_COMMAND);
  EXPECT_FALSE(tick.ready);
  // The car still rolls, so the wheels stay where they are.
  EXPECT_DOUBLE_EQ(tick.command->steering_angle, 0.3);
}

TEST_F(Teleop, AfterAGapTheOperatorMustReleaseThePedal)
{
  drive_at(1.0);
  for (int i = 0; i < 6; ++i) {
    silent();
  }
  ASSERT_EQ(last.command->speed, 0.0);
  for (int i = 0; i < 10; ++i) {
    EXPECT_EQ(step(1.0).command->speed, 0.0);
    EXPECT_EQ(last.state, TeleopState::RELEASE_PEDAL);
  }
  step(0.0);
  EXPECT_GT(step(1.0).command->speed, 0.0);
}

TEST_F(Teleop, ACommandThatIsNotANumberIsNoCommand)
{
  drive_at(1.0);
  for (const auto & [speed, steering] : std::vector<std::pair<double, double>>{
         {kNan, 0.0}, {kInf, 0.0}, {-kInf, 0.0}, {1.0, kNan}, {1.0, kInf}, {kNan, kNan}}) {
    step(speed, steering);
    ASSERT_TRUE(std::isfinite(last.command->speed) && std::isfinite(last.command->steering_angle));
  }
  EXPECT_EQ(last.command->speed, 0.0);
  EXPECT_EQ(last.state, TeleopState::NO_COMMAND);
}

TEST_F(Teleop, OnlyANewerCommandCounts)
{
  drive_at(1.0);
  // The link gives a command from before the last one, and the last one again.
  command(0.3, 0.0, kPeriod);
  command(0.3, 0.0);
  EXPECT_EQ(core.tick(now).command->speed, 1.0);
}

TEST_F(Teleop, ACommandWithoutAStampDoesNotKeepTheCarMoving)
{
  // Such as from "ros2 topic pub". Nothing shows how late it is.
  state = "READY";
  now += kPeriod;
  core.mission_status(state, now);
  core.operator_command(0.0, 0.0, 0, now);
  EXPECT_TRUE(core.tick(now).ready);
  for (int i = 0; i < 6; ++i) {
    now += kPeriod;
    core.mission_status(state, now);
    core.operator_command(0.0, 0.0, 0, now);
    last = core.tick(now);
  }
  EXPECT_FALSE(last.ready);
}

TEST_F(Teleop, LateCommandsStopTheCarAlthoughTheyArriveAtTheFullRate)
{
  drive_at(1.0);
  const auto late_step = [this](std::int64_t delay) {
    now += kPeriod;
    core.mission_status(state, now);
    command(1.0, 0.0, delay);
    return core.tick(now);
  };
  // The fastest command of this run had no delay.
  for (int i = 0; i < 20; ++i) {
    EXPECT_EQ(late_step(250 * kMs).command->speed, 1.0) << i;
  }
  TeleopTick tick;
  for (int i = 0; i < 6; ++i) {
    tick = late_step(251 * kMs);
  }
  EXPECT_EQ(tick.command->speed, 0.0);
  EXPECT_EQ(tick.state, TeleopState::LATE_COMMAND);
}

TEST_F(Teleop, AConstantDelayAndAnotherClockAreNoLateCommands)
{
  // Only a delay that grows shows in the stamps. The page measures the rest.
  now += kPeriod;
  state = "READY";
  core.mission_status(state, now);
  for (int i = 0; i < 40; ++i) {
    now += kPeriod;
    core.mission_status(state, now);
    command(0.0, 0.0, 5'000 * kMs);
    last = core.tick(now);
  }
  EXPECT_TRUE(last.ready);
}

TEST_F(Teleop, EachRunMeasuresTheDelayAgain)
{
  drive_at(1.0);
  // The operator's clock went back by 1 s. In the run, no command is newer.
  const std::int64_t back = 1'000 * kMs;
  const auto after = [this, back]() {
    now += kPeriod;
    core.mission_status(state, now);
    command(0.0, 0.0, back);
    return core.tick(now);
  };
  for (int i = 0; i < 6; ++i) {
    last = after();
  }
  EXPECT_FALSE(last.ready);
  state = "OFF";
  after();
  EXPECT_TRUE(after().ready);
}

TEST_F(Teleop, ANewSelectionMeasuresTheDelayAgain)
{
  drive_at(1.0);
  core.mission_selected("autocross");
  core.mission_selected("teleop");
  // The next operator has a clock that is 1 s behind. The stamps look 1 s late.
  state = "READY";
  for (int i = 0; i < 2; ++i) {
    now += kPeriod;
    core.mission_status(state, now);
    command(0.0, 0.0, 1'000 * kMs);
    last = core.tick(now);
  }
  EXPECT_TRUE(last.ready);
}

TEST_F(Teleop, ADeadMissionManagerStopsTheCar)
{
  drive_at(1.0);
  const std::int64_t heard = now;
  while (now < heard + kMissionTimeoutNs) {
    now += kPeriod;
    command(1.0, 0.0);
    EXPECT_EQ(core.tick(now).command->speed, 1.0);
  }
  now += kMs;
  command(1.0, 0.0);
  EXPECT_EQ(core.tick(now).command->speed, 0.0);
  // The state comes back, and the operator still holds the pedal.
  EXPECT_EQ(step(1.0).command->speed, 0.0);
  EXPECT_EQ(last.state, TeleopState::RELEASE_PEDAL);
}

TEST_F(Teleop, APauseOfTheProcessStopsTheCar)
{
  drive_at(1.0);
  now += 3'000 * kMs;
  // The message that waited gets here before the timer, and it looks new.
  core.mission_status("DRIVING", now);
  command(1.0, 0.0);
  EXPECT_EQ(core.tick(now).command->speed, 0.0);
  EXPECT_EQ(step(1.0).command->speed, 0.0);
}

TEST_F(Teleop, AClockThatGoesBackStopsTheCar)
{
  drive_at(1.0);
  now -= 10'000 * kMs;
  EXPECT_EQ(core.tick(now).command->speed, 0.0);
}

TEST_F(Teleop, AnEmergencyStopsTheCarAndHoldsTheWheels)
{
  drive_at(1.0, 0.3);
  state = "EMERGENCY";
  const auto tick = step(1.0, -0.3);
  EXPECT_EQ(tick.command->speed, 0.0);
  EXPECT_DOUBLE_EQ(tick.command->steering_angle, 0.3);
}

TEST_F(Teleop, ANewRunStartsWithStraightWheelsAndNoOldCommand)
{
  drive_at(1.0, 0.3);
  core.mission_selected("");
  core.tick(now += kPeriod);
  core.mission_selected("teleop");
  const auto tick = core.tick(now += kPeriod);
  EXPECT_FALSE(tick.ready);
  EXPECT_EQ(tick.command->speed, 0.0);
  EXPECT_EQ(tick.command->steering_angle, 0.0);
  // The name comes 10 times each second. Only a change starts again.
  drive_at(1.0, 0.3);
  core.mission_selected("teleop");
  EXPECT_DOUBLE_EQ(step(1.0, 0.3).command->steering_angle, 0.3);
}

TEST(TeleopConfigTest, RefusesALimitThatIsNoLimit)
{
  const std::vector<std::pair<std::string, double TeleopConfig::*>> fields = {
    {"max_speed", &TeleopConfig::max_speed},
    {"max_accel", &TeleopConfig::max_accel},
    {"max_steer", &TeleopConfig::max_steer},
    {"max_steer_rate", &TeleopConfig::max_steer_rate},
    {"command_timeout_s", &TeleopConfig::command_timeout_s},
    {"max_extra_delay_s", &TeleopConfig::max_extra_delay_s},
    {"control_hz", &TeleopConfig::control_hz}};
  EXPECT_NO_THROW(TeleopCore{vehicle()});
  for (const auto & [name, field] : fields) {
    for (const double value : {0.0, -1.0, kNan, kInf}) {
      TeleopConfig config = vehicle();
      config.*field = value;
      try {
        TeleopCore core(config);
        ADD_FAILURE() << name << " took " << value;
      } catch (const std::invalid_argument & error) {
        EXPECT_EQ(std::string(error.what()).rfind(name, 0), 0U) << error.what();
      }
    }
  }
  for (const double hz : {9.9, 1000.1}) {
    TeleopConfig config = vehicle();
    config.control_hz = hz;
    EXPECT_THROW(TeleopCore{config}, std::invalid_argument) << hz;
  }
}

}  // namespace
}  // namespace lhr_teleop
