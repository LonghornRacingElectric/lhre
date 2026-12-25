// MissionCore: the cases of test_state_machine.py, test_mission_complete.py,
// test_safety_settle.py and test_skidpad_completion.py in C++, so they also
// run under the sanitizers, plus the edges.
#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <numbers>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_mission_manager/mission_core.hpp"

namespace lhr_mission_manager
{
namespace
{

constexpr double kPi = std::numbers::pi;
constexpr std::int64_t kS = 1'000'000'000;
constexpr std::int64_t kTick = kS / 10;
const std::int64_t kStill = std::llround(kFinishStillS * kS);
const std::int64_t kHeld = std::llround(kHeldS * kS);
const std::int64_t kStand = std::llround(kStandstillS * kS);
const std::int64_t kPlannerChange = std::llround(kPlannerChangeS * kS);

MissionCore make(std::string mission = "autocross", double ready_hold_sec = 0.0)
{
  MissionConfig config;
  config.mission = std::move(mission);
  config.auto_go = true;
  config.ready_hold_sec = ready_hold_sec;
  return MissionCore(config);
}

std::vector<Note> odom(MissionCore & core, double x, double y, double yaw = 0.0, double speed = 0.0)
{
  return core.on_odom(x, y, 0.0, 0.0, std::sin(yaw / 2.0), std::cos(yaw / 2.0), speed, 0.0);
}

// OFF -> READY -> DRIVING, with no hold in READY.
void drive(MissionCore & core)
{
  core.on_centerline(1);
  core.tick(0);
  ASSERT_EQ(core.state(), State::READY);
  core.tick(0);
  ASSERT_EQ(core.state(), State::DRIVING);
}

// One autocross lap on a circle of 15 m radius that starts at the origin, up
// to just past the finish. from and to are the turned angle in rad.
constexpr double kLapEnd = 2.0 * kPi + 0.8;
std::vector<Note> autocross(
  MissionCore & core, double speed = 5.0, double from = 0.0, double to = kLapEnd)
{
  constexpr double kRadius = 15.0;
  std::vector<Note> notes;
  for (double a = from; a <= to; a += 0.02) {
    for (auto & note : odom(core, kRadius * std::sin(a), kRadius * (1.0 - std::cos(a)), a, speed)) {
      notes.push_back(std::move(note));
    }
  }
  return notes;
}

// Ticks at 10 Hz with no new odometry until DRIVING ends. Returns the time.
std::int64_t wait_for_the_end(MissionCore & core, std::int64_t now_ns = 0)
{
  while (core.tick(now_ns).state == State::DRIVING && now_ns < 100 * kS) {
    now_ns += kTick;
  }
  return now_ns;
}

// A person turns the selector away and back, as each new run needs. It is long enough before
// now_ns that a path counts at once.
void select_again(
  MissionCore & core, const std::string & mission = "autocross", std::int64_t now_ns = 0)
{
  core.on_select("", now_ns - kPlannerChange);
  core.on_select(mission, now_ns - kPlannerChange);
}

using Texts = std::vector<std::pair<Note::Level, std::string>>;

Texts texts(const std::vector<Note> & notes)
{
  Texts out;
  for (const auto & note : notes) {
    out.emplace_back(note.level, note.text);
  }
  return out;
}

// ----- test_state_machine.py -----

TEST(StateMachine, EmergencyInDriving)
{
  MissionCore mm = make();
  drive(mm);
  mm.on_emergency(true);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::EMERGENCY);
}

TEST(StateMachine, RunAfterResetIsNotStoppedByTheOldEmergency)
{
  // safety_node repeats the emergency every tick until it is reset too, so
  // some of those land after the mission has already gone to OFF.
  MissionCore mm = make();
  drive(mm);
  mm.on_emergency(true);
  mm.tick(0);
  mm.on_emergency(true);
  mm.on_reset(true);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::OFF);
  mm.on_emergency(true);
  select_again(mm);
  drive(mm);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::DRIVING);
}

TEST(StateMachine, EmergencyInReadySkipsDriving)
{
  MissionCore mm = make();
  mm.on_centerline(1);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::READY);
  mm.on_emergency(true);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::EMERGENCY);
}

TEST(StateMachine, SupervisorStillTrippedAfterResetTripsReadyAgain)
{
  MissionCore mm = make();
  drive(mm);
  mm.on_emergency(true);
  mm.tick(0);
  mm.on_reset(true);
  mm.tick(0);
  select_again(mm);
  mm.on_centerline(1);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::READY);
  mm.on_emergency(true);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::EMERGENCY);
}

TEST(StateMachine, AResetInDrivingIsIgnored)
{
  MissionCore mm = make();
  drive(mm);
  mm.on_reset(true);
  mm.tick(0);
  mm.on_emergency(true);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::EMERGENCY);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::EMERGENCY);
}

TEST(StateMachine, FalseMessagesChangeNothing)
{
  MissionCore mm = make();
  mm.on_go(false);
  mm.on_emergency(false);
  mm.on_centerline(0);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::OFF);
  drive(mm);
  mm.on_emergency(false);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::DRIVING);
}

TEST(StateMachine, AnEmptyCenterlineTakesThePathAwayAgain)
{
  MissionCore mm = make();
  mm.on_centerline(3);
  EXPECT_TRUE(mm.path_available());
  mm.on_centerline(0);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::OFF);
}

TEST(StateMachine, ReadyWaitsForGoWithoutAutoGo)
{
  MissionConfig config;
  config.auto_go = false;
  config.ready_hold_sec = 0.0;
  MissionCore mm(config);
  mm.on_centerline(1);
  mm.tick(0);
  for (std::int64_t t = 1; t < 50; ++t) {
    mm.tick(t * 100'000'000);
  }
  EXPECT_EQ(mm.state(), State::READY);
  mm.on_go(true);
  mm.tick(5 * kS);
  EXPECT_EQ(mm.state(), State::DRIVING);
}

// OFF -> READY, then the car waits there for a go.
void wait_for_go(MissionCore & mm)
{
  mm.on_centerline(1);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::READY);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::READY);
}

MissionCore make_manual_go(double ready_hold_sec = 0.0)
{
  MissionConfig config;
  config.auto_go = false;
  config.ready_hold_sec = ready_hold_sec;
  return MissionCore(config);
}

TEST(StateMachine, AGoBeforeReadyDoesNotStartTheCar)
{
  MissionCore mm = make_manual_go();
  mm.on_go(true);
  wait_for_go(mm);
  // The operator sends it again, now that the car is ready.
  mm.on_go(true);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::DRIVING);
}

TEST(StateMachine, ASecondGoDoesNotStartTheCarAfterAReset)
{
  MissionCore mm = make_manual_go();
  wait_for_go(mm);
  mm.on_go(true);
  mm.tick(0);
  mm.on_go(true);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::DRIVING);
  mm.on_emergency(true);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::EMERGENCY);
  mm.on_go(true);
  mm.on_reset(true);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::OFF);
  select_again(mm);
  wait_for_go(mm);
}

TEST(StateMachine, AGoThatMeetsAnEmergencyDoesNotStartTheCarAfterAReset)
{
  MissionCore mm = make_manual_go();
  wait_for_go(mm);
  mm.on_go(true);
  mm.on_emergency(true);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::EMERGENCY);
  mm.on_reset(true);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::OFF);
  select_again(mm);
  wait_for_go(mm);
}

TEST(StateMachine, AGoDoesNotShortenTheHold)
{
  // The rules want 5 s in READY before the go (DD.3.2.2). An early go is
  // dropped, not kept: it does not start the car when the hold ends.
  MissionCore mm = make_manual_go(5.0);
  mm.on_centerline(1);
  mm.tick(1 * kS);
  for (const std::int64_t now : {1 * kS, 3 * kS, 6 * kS - 1}) {
    mm.on_go(true);
    const Tick tick = mm.tick(now);
    EXPECT_EQ(tick.state, State::READY) << now;
    EXPECT_EQ(
      texts(tick.notes), (std::vector<std::pair<Note::Level, std::string>>{
                           {Note::Level::INFO, "Ignored a go: the READY hold is not over"}}));
  }
  const Tick tick = mm.tick(6 * kS);
  EXPECT_EQ(tick.state, State::READY);
  EXPECT_TRUE(tick.notes.empty());
  mm.on_go(true);
  EXPECT_EQ(mm.tick(6 * kS).state, State::DRIVING);
}

TEST(StateMachine, AnEarlyGoDoesNotStopTheAutomaticStart)
{
  MissionCore mm = make("autocross", 5.0);
  mm.on_centerline(1);
  mm.tick(0);
  mm.on_go(true);
  EXPECT_EQ(mm.tick(5 * kS - 1).state, State::READY);
  EXPECT_EQ(mm.tick(5 * kS).state, State::DRIVING);
}

TEST(StateMachine, ANewProcessWaitsForAGo)
{
  // A manager that restarts after an emergency has forgotten it. With the
  // default parameters, only a person's go starts the car.
  MissionCore mm{MissionConfig{}};
  EXPECT_FALSE(mm.config().auto_go);
  EXPECT_EQ(mm.config().ready_hold_sec, 5.0);
  mm.on_centerline(1);
  for (std::int64_t t = 0; t < 1000; ++t) {
    mm.tick(t * kS / 10);
  }
  EXPECT_EQ(mm.state(), State::READY);
  mm.on_go(true);
  EXPECT_EQ(mm.tick(100 * kS).state, State::DRIVING);
}

TEST(StateMachine, AutoGoHoldsReadyForTheHoldTime)
{
  MissionCore mm = make("autocross", 5.0);
  mm.on_centerline(1);
  mm.tick(1 * kS);
  ASSERT_EQ(mm.state(), State::READY);
  mm.tick(6 * kS - 1);
  EXPECT_EQ(mm.state(), State::READY);
  mm.tick(6 * kS);
  EXPECT_EQ(mm.state(), State::DRIVING);
}

TEST(StateMachine, ANewPathDuringTheHoldDoesNotRestartIt)
{
  // The track builder sends a path several times each second.
  MissionCore mm = make("autocross", 5.0);
  mm.on_centerline(1);
  ASSERT_EQ(mm.tick(1 * kS).state, State::READY);
  for (const std::int64_t now : {2 * kS, 4 * kS, 6 * kS - 1}) {
    mm.on_centerline(2);
    EXPECT_EQ(mm.tick(now).state, State::READY) << now;
  }
  mm.on_centerline(2);
  EXPECT_EQ(mm.tick(6 * kS).state, State::DRIVING);
}

TEST(StateMachine, AFalseMessageDoesNotUndoATrueOne)
{
  // Two messages can arrive between two ticks.
  MissionCore mm = make_manual_go();
  mm.on_centerline(1);
  mm.tick(0);
  mm.on_go(true);
  mm.on_go(false);
  EXPECT_EQ(mm.tick(0).state, State::DRIVING);
  // The finish comes from the odometry. A pose short of it does not undo it.
  autocross(mm);
  odom(mm, 0.0, 0.0, 0.0, 5.0);
  EXPECT_TRUE(mm.tick(0).complete);
  mm.on_emergency(true);
  mm.on_emergency(false);
  EXPECT_EQ(mm.tick(0).state, State::EMERGENCY);
}

TEST(StateMachine, ARestartNeedsItsOwnHoldAndReset)
{
  MissionCore mm = make("autocross", 5.0);
  mm.on_centerline(1);
  mm.tick(0);
  mm.on_go(true);
  ASSERT_EQ(mm.tick(5 * kS).state, State::DRIVING);
  mm.on_emergency(true);
  mm.tick(10 * kS);
  mm.on_reset(true);
  ASSERT_EQ(mm.tick(11 * kS).state, State::OFF);
  select_again(mm, "autocross", 12 * kS);
  // The first start used its go. The new hold starts at 12 s.
  mm.on_centerline(1);
  mm.tick(12 * kS);
  EXPECT_EQ(mm.tick(17 * kS - 1).state, State::READY);
  EXPECT_EQ(mm.tick(17 * kS).state, State::DRIVING);
  // The first emergency used its reset.
  mm.on_emergency(true);
  mm.tick(18 * kS);
  EXPECT_EQ(mm.tick(19 * kS).state, State::EMERGENCY);
}

TEST(StateMachine, AnEmergencyWinsOverAGoOrAFinishInTheSameTick)
{
  MissionCore ready = make_manual_go();
  ready.on_centerline(1);
  ready.tick(0);
  ready.on_go(true);
  ready.on_emergency(true);
  EXPECT_EQ(ready.tick(0).state, State::EMERGENCY);
  // On the tick that asks for the brake, and on the tick that would give FINISHED.
  for (const std::int64_t due : {kStill, kStill + kHeld}) {
    MissionCore stopped = make();
    drive(stopped);
    autocross(stopped, 0.0);
    stopped.tick(0);
    if (due > kStill) {
      ASSERT_TRUE(stopped.tick(kStill).hold_brake);
    }
    stopped.on_emergency(true);
    const Tick tick = stopped.tick(due);
    EXPECT_EQ(tick.state, State::EMERGENCY) << due;
    EXPECT_EQ(tick.hold_brake, due > kStill) << due;
  }
}

TEST(StateMachine, AClockThatGoesBackHoldsReady)
{
  // Sim time restarting reads as a negative wait, never as the hold passed.
  MissionCore mm = make("autocross", 5.0);
  mm.on_centerline(1);
  mm.tick(100 * kS);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::READY);
}

TEST(StateMachine, TicksReportStateCompletionAndNotes)
{
  MissionCore mm = make();
  Tick tick = mm.tick(0);
  EXPECT_EQ(tick.state, State::OFF);
  EXPECT_FALSE(tick.complete);
  EXPECT_EQ(tick.state_num, 0.0);
  EXPECT_TRUE(tick.notes.empty());
  mm.on_centerline(1);
  tick = mm.tick(0);
  EXPECT_EQ(tick.state, State::READY);
  EXPECT_EQ(tick.state_num, 1.0);
  EXPECT_EQ(
    texts(tick.notes),
    (std::vector<std::pair<Note::Level, std::string>>{{Note::Level::INFO, "State: OFF -> READY"}}));
  mm.on_emergency(true);
  tick = mm.tick(0);
  EXPECT_EQ(tick.state, State::EMERGENCY);
  EXPECT_EQ(tick.state_num, 4.0);
}

TEST(StateMachine, StatesHaveTheirPublishedNamesAndNumbers)
{
  const std::vector<std::pair<State, std::pair<std::string, double>>> expected = {
    {State::OFF, {"OFF", 0.0}},
    {State::READY, {"READY", 1.0}},
    {State::DRIVING, {"DRIVING", 2.0}},
    {State::FINISHED, {"FINISHED", 3.0}},
    {State::EMERGENCY, {"EMERGENCY", 4.0}},
  };
  for (const auto & [state, name_number] : expected) {
    EXPECT_EQ(state_name(state), name_number.first);
    EXPECT_EQ(state_number(state), name_number.second);
  }
}

TEST(StateMachine, UnknownMissionNeverDrives)
{
  // The nodes refuse the name at startup. The core alone stays in OFF.
  MissionCore mm = make("rally");
  EXPECT_FALSE(mm.known_mission());
  EXPECT_FALSE(mm.driven_mission());
  EXPECT_TRUE(make("skidpad").known_mission());
  mm.on_centerline(1);
  mm.on_go(true);
  autocross(mm);
  odom(mm, 0.0, 0.0);
  for (std::int64_t t = 0; t < 10; ++t) {
    mm.tick(t * 100'000'000);
    EXPECT_EQ(mm.state(), State::OFF);
    EXPECT_FALSE(mm.complete());
  }
}

// ----- test_mission_complete.py -----

TEST(MissionComplete, AccelerationBrakesAtTheFinishThenFinishesStopped)
{
  MissionCore mm = make("acceleration");
  odom(mm, -2.0, 0.0);
  drive(mm);
  odom(mm, -2.0 + kAccelFinishM - 0.1, 0.3, 0.0, 20.0);
  mm.tick(0);
  EXPECT_FALSE(mm.complete());
  odom(mm, -2.0 + kAccelFinishM + 0.1, -0.3, 0.0, 20.0);
  const Tick tick = mm.tick(0);
  EXPECT_TRUE(mm.complete());
  EXPECT_EQ(mm.state(), State::DRIVING);  // still moving, so not FINISHED yet
  EXPECT_EQ(
    texts(tick.notes), (std::vector<std::pair<Note::Level, std::string>>{
                         {Note::Level::INFO, "Mission complete, braking"}}));
  odom(mm, -2.0 + kAccelFinishM + 30.0, 0.0, 0.0, 0.05);
  EXPECT_EQ(wait_for_the_end(mm), kStill + kHeld);
  EXPECT_EQ(mm.state(), State::FINISHED);
}

TEST(MissionComplete, AccelerationDistanceIsAlongTheStartHeading)
{
  MissionCore mm = make("acceleration");
  odom(mm, 10.0, 5.0, kPi / 2);
  drive(mm);
  odom(mm, 10.0 + kAccelFinishM, 5.0, kPi / 2, 20.0);
  mm.tick(0);
  EXPECT_FALSE(mm.complete());  // sideways is not down the course
  odom(mm, 10.0, 5.0 + kAccelFinishM, kPi / 2, 20.0);
  mm.tick(0);
  EXPECT_TRUE(mm.complete());
}

TEST(MissionComplete, AccelerationWithOdometryAfterTheGo)
{
  MissionCore mm = make("acceleration");
  drive(mm);
  EXPECT_EQ(mm.distance_driven(), 0.0);  // no pose yet
  odom(mm, 3.0, 0.0);
  mm.tick(0);
  odom(mm, 3.0 + kAccelFinishM, 0.0, 0.0, 20.0);
  mm.tick(0);
  EXPECT_TRUE(mm.complete());
}

TEST(MissionComplete, AccelerationBackwardsIsNegativeDistance)
{
  MissionCore mm = make("acceleration");
  odom(mm, 0.0, 0.0);
  drive(mm);
  odom(mm, -kAccelFinishM * 2.0, 0.0, 0.0, 5.0);
  mm.tick(0);
  EXPECT_LT(mm.distance_driven(), 0.0);
  EXPECT_FALSE(mm.complete());
}

TEST(MissionComplete, AutocrossLapBrakesBeforeFinished)
{
  MissionCore mm = make("autocross");
  drive(mm);
  autocross(mm);
  mm.tick(0);
  EXPECT_TRUE(mm.complete());
  EXPECT_EQ(mm.state(), State::DRIVING);
  odom(mm, 1.0, 0.0);
  EXPECT_EQ(wait_for_the_end(mm), kStill + kHeld);
  EXPECT_EQ(mm.state(), State::FINISHED);
}

TEST(MissionComplete, AccelerationAfterATripHasItsFinishFromTheNewStart)
{
  MissionCore mm = make("acceleration");
  odom(mm, -2.0, 0.0);
  drive(mm);
  odom(mm, 40.0, 0.0, 0.0, 10.0);
  mm.on_emergency(true);
  mm.tick(0);
  mm.on_reset(true);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::OFF);
  // The crew takes the car back to the start. The odometry drifts on the way.
  odom(mm, 1.0, 0.5);
  select_again(mm, "acceleration");
  drive(mm);
  odom(mm, 1.0 + kAccelFinishM - 0.1, 0.5, 0.0, 10.0);
  mm.tick(0);
  EXPECT_FALSE(mm.complete());
  odom(mm, 1.0 + kAccelFinishM + 0.1, 0.5, 0.0, 10.0);
  mm.tick(0);
  EXPECT_TRUE(mm.complete());
}

TEST(MissionComplete, ResetClearsCompletion)
{
  MissionCore mm = make("autocross");
  drive(mm);
  autocross(mm);
  mm.tick(0);
  ASSERT_TRUE(mm.complete());
  mm.on_emergency(true);
  mm.tick(0);
  mm.on_reset(true);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::OFF);
  EXPECT_FALSE(mm.complete());
  EXPECT_FALSE(mm.path_available());
}

TEST(MissionComplete, EbsTestManualAndInspectionNeverDriveOrComplete)
{
  for (const char * mission : {"ebs_test", "manual", "inspection"}) {
    MissionCore mm = make(mission);
    mm.on_centerline(1);
    mm.tick(0);
    mm.on_go(true);
    autocross(mm);
    odom(mm, kAccelFinishM + 1.0, 0.0);
    mm.tick(100 * kS);
    EXPECT_FALSE(mm.complete()) << mission;
    EXPECT_EQ(mm.state(), State::OFF) << mission;
  }
}

TEST(MissionComplete, FinishedWaitsForAnEmergencyOrAReset)
{
  MissionCore mm = make("autocross");
  drive(mm);
  autocross(mm, 0.0);
  const std::int64_t end = wait_for_the_end(mm);
  ASSERT_EQ(mm.state(), State::FINISHED);
  // Ten minutes, in which the crew pushes the car, the path goes and somebody
  // presses the wrong buttons.
  for (std::int64_t t = end; t <= end + 600 * kS; t += kTick) {
    mm.on_emergency(false);
    mm.on_reset(false);
    mm.on_go(true);
    mm.on_select(t / kTick % 2 == 0 ? "skidpad" : "autocross", t);
    mm.on_centerline(t / kTick % 2 == 0 ? 0 : 1);
    odom(mm, 14.0, 9.0, 1.2, t / kTick % 3 == 0 ? std::nan("") : 1.0);
    const Tick tick = mm.tick(t);
    ASSERT_EQ(tick.state, State::FINISHED) << t;
    ASSERT_TRUE(tick.complete) << t;
    ASSERT_TRUE(tick.hold_brake) << t;
    ASSERT_EQ(tick.state_num, 3.0);
    ASSERT_TRUE(tick.notes.empty());
  }
}

// ----- The cones of the start -----

// The same lap with a cone map at each fifth pose. The estimate jumps back by
// 2.7 m in the lap, so the finish of the odometry is 2.7 m late.
std::vector<Note> autocross_with_cones(MissionCore & core)
{
  std::vector<StartCones::Point> world{{4.0, -3.0}, {6.0, -3.0}, {4.0, 4.0}, {6.0, 4.0}};
  for (double a = 0.1; a < 2.0 * kPi; a += 0.25) {
    for (const double radius : {13.2, 16.8}) {
      world.push_back({radius * std::sin(a), 15.0 - radius * std::cos(a)});
    }
  }
  std::vector<Note> notes;
  int count = 0;
  for (double a = 0.0; a <= kLapEnd + 0.4; a += 0.02) {
    const double jump = a > 2.0 ? -2.7 : 0.0;
    odom(core, 15.0 * std::sin(a) + jump, 15.0 * (1.0 - std::cos(a)), a, 5.0);
    if (count++ % 5 == 0) {
      auto map = world;
      for (auto & cone : map) {
        cone[0] += jump;
      }
      for (auto & note : core.on_cones(map)) {
        notes.push_back(std::move(note));
      }
    }
  }
  return notes;
}

TEST(AutocrossCones, MoveTheFinishAndSayItOnce)
{
  MissionCore mm = make("autocross");
  drive(mm);
  const auto notes = autocross_with_cones(mm);
  ASSERT_TRUE(mm.autocross_lap().correction());
  EXPECT_NEAR(*mm.autocross_lap().correction(), 2.7, 0.05);
  EXPECT_EQ(
    texts(notes), (std::vector<std::pair<Note::Level, std::string>>{
                    {Note::Level::INFO,
                     "Autocross: found the cones of the start again. The pose drifted 3 m, so the "
                     "finish moved"}}));
  EXPECT_TRUE(mm.autocross_lap().end());
}

TEST(AutocrossCones, CountOnlyInAnAutocrossRunThatEnds)
{
  for (const std::string mission : {"acceleration", "skidpad"}) {
    MissionCore mm = make(mission);
    drive(mm);
    EXPECT_TRUE(autocross_with_cones(mm).empty()) << mission;
    EXPECT_FALSE(mm.autocross_lap().correction()) << mission;
  }
  MissionConfig config;
  config.auto_go = true;
  config.ready_hold_sec = 0.0;
  config.keep_lapping = true;
  MissionCore laps(config);
  drive(laps);
  EXPECT_TRUE(autocross_with_cones(laps).empty());
  EXPECT_FALSE(laps.autocross_lap().correction());
}

TEST(AutocrossCones, SayNothingBeforeDriving)
{
  MissionCore mm = make("autocross");
  EXPECT_TRUE(autocross_with_cones(mm).empty());
  EXPECT_FALSE(mm.autocross_lap().started());
}

TEST(MissionComplete, SpeedCountsBothComponents)
{
  MissionCore mm = make("autocross");
  drive(mm);
  autocross(mm);
  mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.4, 0.4);  // 0.57 m/s, though each is 0.4
  mm.tick(0);
  EXPECT_TRUE(mm.complete());
  EXPECT_EQ(mm.state(), State::DRIVING);
  mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.3, 0.3);
  EXPECT_TRUE(mm.tick(kStill).hold_brake);
  // Then 0.11 m/s is no standstill, though each is 0.08.
  mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.08, 0.08);
  EXPECT_EQ(mm.tick(kStill + 2 * kHeld).state, State::DRIVING);
  mm.on_odom(0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.06, 0.06);
  EXPECT_EQ(mm.tick(kStill + 3 * kHeld).state, State::FINISHED);
}

TEST(MissionComplete, ANanSpeedNeverFinishes)
{
  MissionCore mm = make("autocross");
  drive(mm);
  autocross(mm);
  odom(mm, 0.0, 0.0, 0.0, std::numeric_limits<double>::quiet_NaN());
  mm.tick(0);
  EXPECT_TRUE(mm.complete());
  EXPECT_EQ(mm.state(), State::DRIVING);
}

TEST(MissionComplete, ANonFiniteFieldSpoilsOnlyItsHalfOfTheSample)
{
  constexpr double kInf = std::numeric_limits<double>::infinity();
  for (std::size_t field = 0; field < 8; ++field) {
    for (const double bad : {std::nan(""), kInf, -kInf}) {
      MissionCore mm = make("autocross");
      odom(mm, 1.0, 2.0, 0.0, 5.0);
      EXPECT_TRUE(mm.odom_finite());
      std::array<double, 8> v{3.0, 4.0, 0.0, 0.0, 0.0, 1.0, 6.0, 0.0};
      v[field] = bad;
      mm.on_odom(v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7]);
      EXPECT_FALSE(mm.odom_finite()) << field << " " << bad;
      ASSERT_TRUE(mm.pose());
      const bool pose_bad = field < 6;
      EXPECT_EQ(mm.pose()->x, pose_bad ? 1.0 : 3.0) << field << " " << bad;
      EXPECT_EQ(mm.pose()->y, pose_bad ? 2.0 : 4.0) << field << " " << bad;
      EXPECT_EQ(mm.pose()->yaw, 0.0) << field << " " << bad;
      EXPECT_EQ(mm.current_speed(), pose_bad ? 6.0 : 5.0) << field << " " << bad;
    }
  }
}

TEST(MissionComplete, ANanVelocityDoesNotHideTheFinishLine)
{
  // Pursuit drives on the pose alone, so the car would go on past the line.
  const double nan = std::nan("");
  MissionCore mm = make("acceleration");
  odom(mm, 0.0, 0.0, 0.0, nan);
  drive(mm);
  odom(mm, kAccelFinishM + 0.1, 0.0, 0.0, nan);
  mm.tick(0);
  EXPECT_TRUE(mm.complete());
  EXPECT_EQ(mm.state(), State::DRIVING);
  // A bad pose does not hide that the car has stopped.
  odom(mm, nan, 0.0, 0.0, 0.05);
  wait_for_the_end(mm);
  EXPECT_EQ(mm.state(), State::FINISHED);
}

TEST(MissionComplete, ALowSpeedFromBeforeTheFinishDoesNotEndTheRun)
{
  // The car can be fast by then. After the finish it only brakes, so there
  // the last finite speed counts.
  const double nan = std::nan("");
  MissionCore mm = make("autocross");
  drive(mm);
  odom(mm, 0.0, 0.0, 0.0, 0.0);
  autocross(mm, nan);
  mm.tick(0);
  EXPECT_TRUE(mm.complete());
  EXPECT_EQ(mm.state(), State::DRIVING);
  // The run then waits for a finite speed, and asks for no brake.
  EXPECT_FALSE(mm.tick(2 * kStill).hold_brake);
  odom(mm, 5.0, 0.0, 0.0, 0.05);
  odom(mm, 5.0, 0.0, 0.0, nan);
  EXPECT_EQ(wait_for_the_end(mm, 2 * kStill), 2 * kStill + kHeld);
  EXPECT_EQ(mm.state(), State::FINISHED);
}

TEST(MissionComplete, AccelerationStartsFromTheFirstFinitePose)
{
  MissionCore mm = make("acceleration");
  odom(mm, std::numeric_limits<double>::quiet_NaN(), 0.0);
  drive(mm);
  mm.tick(0);
  EXPECT_FALSE(mm.start_pose());
  odom(mm, 3.0, 0.0);
  mm.tick(0);
  odom(mm, 3.0 + kAccelFinishM, 0.0, 0.0, 20.0);
  mm.tick(0);
  EXPECT_TRUE(mm.complete());
}

// ----- The selection of the mission (#653) -----

constexpr auto kInfo = Note::Level::INFO;

// An autocross run in FINISHED at the returned time.
std::int64_t finish_autocross(MissionCore & mm)
{
  odom(mm, 0.0, 0.0);
  drive(mm);
  autocross(mm);
  odom(mm, 14.0, 9.0, 1.2, 0.0);
  const std::int64_t end = wait_for_the_end(mm);
  EXPECT_EQ(mm.state(), State::FINISHED);
  return end;
}

TEST(Selection, NoMissionStaysInOffAndSaysSoOnce)
{
  MissionCore mm = make("");
  EXPECT_EQ(mm.mission(), "");
  mm.on_centerline(1);
  EXPECT_EQ(texts(mm.tick(0).notes), (Texts{{kInfo, "No mission is selected: staying in OFF"}}));
  for (std::int64_t t = kTick; t < 100 * kS; t += kTick) {
    mm.on_go(true);
    const Tick tick = mm.tick(t);
    ASSERT_EQ(tick.state, State::OFF);
    ASSERT_TRUE(tick.notes.empty());
  }
}

TEST(Selection, InOffItCountsAndTheCarStillNeedsAGo)
{
  MissionConfig config;
  config.mission = "";
  config.ready_hold_sec = 5.0;
  MissionCore mm(config);
  EXPECT_EQ(texts(mm.on_select("skidpad", kS)), (Texts{{kInfo, "Selected \"skidpad\""}}));
  EXPECT_EQ(mm.mission(), "skidpad");
  // The selection alone does not leave OFF. The planner has to send a path.
  EXPECT_EQ(mm.tick(10 * kS).state, State::OFF);
  mm.on_centerline(1);
  EXPECT_EQ(mm.tick(10 * kS).state, State::READY);
  EXPECT_EQ(mm.tick(1000 * kS).state, State::READY);
  mm.on_go(true);
  EXPECT_EQ(mm.tick(1000 * kS).state, State::DRIVING);
}

TEST(Selection, OutsideOffItDoesNothingAndTheLogSaysSo)
{
  const auto refused = [](MissionCore & mm, const std::string & state) {
    const State before = mm.state();
    EXPECT_EQ(
      texts(mm.on_select("skidpad", 0)),
      (Texts{
        {kInfo, "Ignored the selection of \"skidpad\" in " + state + ": it counts only in OFF"}}));
    EXPECT_EQ(mm.state(), before);
    EXPECT_EQ(mm.mission(), "autocross") << state;
  };
  MissionCore ready = make("autocross", 5.0);
  ready.on_centerline(1);
  ready.tick(0);
  refused(ready, "READY");
  MissionCore driving = make();
  drive(driving);
  refused(driving, "DRIVING");
  // It must not count later either.
  driving.on_emergency(true);
  driving.tick(0);
  driving.on_reset(true);
  EXPECT_EQ(driving.tick(0).state, State::OFF);
  EXPECT_EQ(driving.mission(), "");
  EXPECT_TRUE(driving.on_select("skidpad", 0).empty());
  EXPECT_EQ(driving.mission(), "");
  MissionCore finished = make();
  finish_autocross(finished);
  refused(finished, "FINISHED");
  EXPECT_TRUE(finished.hold_brake());
  finished.on_emergency(true);
  finished.tick(0);
  finished.on_select("autocross", 0);
  refused(finished, "EMERGENCY");
  EXPECT_TRUE(finished.hold_brake());
}

TEST(Selection, ASelectorThatRepeatsItsPositionSelectsOnce)
{
  MissionCore mm = make("");
  EXPECT_EQ(mm.on_select("autocross", 0).size(), 1U);
  for (std::int64_t t = kTick; t <= kPlannerChange; t += kTick) {
    EXPECT_TRUE(mm.on_select("autocross", t).empty());
    mm.on_centerline(1);
    mm.tick(t);
  }
  // The repeats did not start the wait again.
  EXPECT_EQ(mm.state(), State::READY);
}

TEST(Selection, AnUnknownNameSelectsNoMission)
{
  MissionCore mm = make("autocross");
  EXPECT_EQ(
    texts(mm.on_select("Skidpad", 0)),
    (Texts{{Note::Level::ERROR, "Unknown mission \"Skidpad\": no mission is selected"}}));
  EXPECT_EQ(mm.mission(), "");
  mm.on_centerline(1);
  EXPECT_EQ(mm.tick(10 * kS).state, State::OFF);
}

TEST(Selection, APathOfTheOldPlannerDoesNotCount)
{
  MissionCore mm = make("");
  mm.on_centerline(1);
  mm.on_select("skidpad", 10 * kS);
  EXPECT_FALSE(mm.path_available());
  // The old planner sends until it hears the selection.
  mm.on_centerline(1);
  EXPECT_EQ(mm.tick(10 * kS + kPlannerChange - 1).state, State::OFF);
  EXPECT_EQ(mm.tick(10 * kS + kPlannerChange).state, State::OFF);
  mm.on_centerline(1);
  EXPECT_EQ(mm.tick(10 * kS + kPlannerChange).state, State::READY);
}

TEST(Selection, AMissionFromTheStartNeedsNoWait)
{
  MissionCore mm = make("autocross");
  mm.on_centerline(1);
  EXPECT_EQ(mm.tick(0).state, State::READY);
}

TEST(Selection, OnlyAResetInFinishedReleasesTheBrakeAndOnlyASelectionStartsTheNextRun)
{
  MissionCore mm = make("autocross");
  const std::int64_t end = finish_autocross(mm);
  mm.on_select("skidpad", end);
  mm.on_go(true);
  Tick tick = mm.tick(end + kTick);
  ASSERT_EQ(tick.state, State::FINISHED);
  ASSERT_TRUE(tick.hold_brake);
  mm.on_reset(true);
  tick = mm.tick(end + kS);
  EXPECT_EQ(tick.state, State::OFF);
  EXPECT_FALSE(tick.hold_brake);
  EXPECT_FALSE(tick.complete);
  EXPECT_EQ(texts(tick.notes), (Texts{{kInfo, "State: FINISHED -> OFF"}}));
  // With the path and the go of the old run, and with a second press.
  for (std::int64_t t = end + kS; t < end + 60 * kS; t += kTick) {
    mm.on_centerline(5);
    mm.on_go(true);
    mm.on_reset(true);
    ASSERT_EQ(mm.tick(t).state, State::OFF);
  }
  EXPECT_EQ(mm.mission(), "");
  mm.on_select("autocross", end + 60 * kS);
  EXPECT_EQ(mm.tick(end + 62 * kS).state, State::OFF);
  mm.on_centerline(5);
  EXPECT_EQ(mm.tick(end + 62 * kS).state, State::READY);
}

TEST(Selection, NothingOfTheOldRunCountsForTheNextOne)
{
  // Autocross ends, then skidpad runs, then autocross again.
  MissionCore mm = make("autocross");
  std::int64_t t = finish_autocross(mm);
  const auto next = [&mm, &t](const std::string & mission) {
    mm.on_reset(true);
    ASSERT_EQ(mm.tick(t).state, State::OFF);
    // Nobody sent these for the new run.
    mm.on_reset(true);
    mm.on_go(true);
    mm.on_emergency(true);
    t += 100 * kS;
    select_again(mm, mission, t);
    EXPECT_FALSE(mm.start_pose());
    EXPECT_FALSE(mm.autocross_lap().started());
    EXPECT_FALSE(mm.skidpad_laps().started());
    EXPECT_FALSE(mm.skidpad_layout());
    EXPECT_FALSE(mm.complete());
    odom(mm, 100.0, 50.0, 1.0);
    mm.on_centerline(1);
    ASSERT_EQ(mm.tick(t).state, State::READY);
    ASSERT_EQ(mm.tick(t).state, State::DRIVING);
    EXPECT_FALSE(mm.tick(t).complete);
    ASSERT_TRUE(mm.start_pose());
    EXPECT_EQ(mm.start_pose()->x, 100.0);
  };
  next("skidpad");
  mm.on_layout(100.0, 50.0, 0.0, 0.0, 0.0, 1.0);
  odom(mm, 100.0, 49.0, kPi / 2.0, 5.0);
  odom(mm, 100.0, 51.0, kPi / 2.0, 5.0);
  EXPECT_TRUE(mm.skidpad_laps().started());
  EXPECT_FALSE(mm.autocross_lap().started());
  // The rest of the skidpad is a trip, and its reset ends this run too.
  mm.on_emergency(true);
  ASSERT_EQ(mm.tick(t).state, State::EMERGENCY);
  next("autocross");
  odom(mm, 101.0, 50.0, 1.0, 5.0);
  EXPECT_TRUE(mm.autocross_lap().started());
  EXPECT_FALSE(mm.skidpad_laps().started());
  EXPECT_LT(mm.autocross_lap().travel(), 5.0);
}

TEST(Selection, TheSelectedMissionDecidesWhereTheRunEndsNotTheFirstOne)
{
  for (const std::string first : {"", "manual", "skidpad", "acceleration"}) {
    SCOPED_TRACE(first);
    MissionCore mm = make(first);
    select_again(mm, "autocross");
    drive(mm);
    odom(mm, kAccelFinishM + 1.0, 0.0);
    EXPECT_FALSE(mm.tick(0).complete);
    MissionCore lap = make(first);
    select_again(lap, "autocross");
    drive(lap);
    autocross(lap);
    EXPECT_TRUE(lap.tick(0).complete);
  }
  MissionCore mm = make("autocross");
  select_again(mm, "acceleration");
  odom(mm, 0.0, 0.0);
  drive(mm);
  autocross(mm);
  EXPECT_FALSE(mm.tick(0).complete);
  odom(mm, kAccelFinishM + 1.0, 0.0);
  EXPECT_TRUE(mm.tick(0).complete);
}

TEST(Selection, EachAutocrossRunLearnsItsOwnStartCones)
{
  MissionCore mm = make("skidpad");
  for (int run = 0; run < 2; ++run) {
    SCOPED_TRACE(run);
    select_again(mm, "autocross");
    EXPECT_FALSE(mm.autocross_lap().correction());
    drive(mm);
    EXPECT_EQ(autocross_with_cones(mm).size(), 1U);
    ASSERT_TRUE(mm.autocross_lap().correction());
    EXPECT_NEAR(*mm.autocross_lap().correction(), 2.7, 0.05);
    mm.on_emergency(true);
    ASSERT_EQ(mm.tick(0).state, State::EMERGENCY);
    mm.on_reset(true);
    ASSERT_EQ(mm.tick(0).state, State::OFF);
    // The selector turns to another mission between the two runs.
    select_again(mm, "manual");
  }
}

TEST(Selection, KeepsTheLayoutOfAPlannerThatWasFaster)
{
  // The planner sends a layout only when it changes. Without it, no lap counts.
  MissionCore mm = make("autocross");
  mm.on_layout(1.0, 2.0, 0.0, 0.0, 0.0, 1.0);
  mm.on_select("skidpad", 0);
  EXPECT_TRUE(mm.skidpad_layout());
}

TEST(Selection, AWrongMissionCanBeCorrectedWithoutADrive)
{
  // READY comes by itself. A stop and a reset lead back to OFF, and the car
  // must stay there until somebody selects the right mission.
  MissionCore mm = make("autocross", 5.0);
  mm.on_centerline(1);
  ASSERT_EQ(mm.tick(0).state, State::READY);
  mm.on_emergency(true);
  mm.tick(kTick);
  mm.on_reset(true);
  for (std::int64_t t = 2 * kTick; t < 60 * kS; t += kTick) {
    mm.on_centerline(1);
    ASSERT_EQ(mm.tick(t).state, State::OFF);
  }
  mm.on_select("skidpad", 60 * kS);
  EXPECT_EQ(mm.mission(), "skidpad");
}

// ----- The emergency brake at the end of a run -----

// An autocross run whose lap ended at 5 m/s, with its last motion at 0 s.
MissionCore braking()
{
  MissionCore mm = make("autocross");
  drive(mm);
  autocross(mm);
  const Tick tick = mm.tick(0);
  EXPECT_TRUE(tick.complete);
  EXPECT_FALSE(tick.hold_brake);
  return mm;
}

TEST(FinishBrake, TheBrakeComesOnAfter3SecondsAndFinishedHalfASecondLater)
{
  MissionCore mm = braking();
  odom(mm, 14.0, 9.0, 1.2, 0.0);
  Tick tick = mm.tick(kStill - 1);
  EXPECT_EQ(tick.state, State::DRIVING);
  EXPECT_FALSE(tick.hold_brake);
  tick = mm.tick(kStill);
  // First the brake, then FINISHED (DO.1.1.1).
  EXPECT_EQ(tick.state, State::DRIVING);
  EXPECT_TRUE(tick.hold_brake);
  EXPECT_TRUE(mm.hold_brake());
  EXPECT_EQ(
    texts(tick.notes),
    (Texts{{Note::Level::INFO, "Standing still after the finish, emergency brake on"}}));
  tick = mm.tick(kStill + kHeld - 1);
  EXPECT_EQ(tick.state, State::DRIVING);
  EXPECT_TRUE(tick.hold_brake);
  EXPECT_TRUE(tick.notes.empty());
  tick = mm.tick(kStill + kHeld);
  EXPECT_EQ(tick.state, State::FINISHED);
  EXPECT_TRUE(tick.hold_brake);
  EXPECT_TRUE(tick.complete);
  EXPECT_EQ(texts(tick.notes), (Texts{{Note::Level::INFO, "State: DRIVING -> FINISHED"}}));
}

TEST(FinishBrake, TheLimitIsHalfAMetrePerSecondForThreeSeconds)
{
  // A car on a slope can creep when the motors hold it. That is slow enough
  // for the emergency brake, in both directions.
  EXPECT_EQ(kStoppedMps, 0.5);
  EXPECT_EQ(kFinishStillS, 3.0);
  for (const double speed : {kStoppedMps, kStoppedMps - 1e-9, -(kStoppedMps - 1e-9)}) {
    MissionCore mm = braking();
    for (std::int64_t t = kTick; t <= kStill; t += kTick) {
      odom(mm, 14.0, 9.0, 1.2, speed);
      EXPECT_EQ(mm.tick(t).hold_brake, t == kStill && speed < kStoppedMps) << speed << " " << t;
    }
  }
}

TEST(FinishBrake, MotionInTheWaitStartsItAgain)
{
  // Also between two ticks: a car that jerks does not stand still.
  MissionCore mm = braking();
  odom(mm, 14.0, 9.0, 1.2, 0.0);
  EXPECT_FALSE(mm.tick(kStill - kTick).hold_brake);
  odom(mm, 14.0, 9.0, 1.2, kStoppedMps);
  odom(mm, 14.0, 9.0, 1.2, 0.0);
  EXPECT_FALSE(mm.tick(kStill).hold_brake);
  EXPECT_FALSE(mm.tick(2 * kStill - 1).hold_brake);
  EXPECT_TRUE(mm.tick(2 * kStill).hold_brake);
}

TEST(FinishBrake, FinishedNeedsAStandstillWithTheBrakeOn)
{
  // The brake stops a car that creeps. FINISHED waits for that.
  EXPECT_EQ(kHeldMps, 0.1);
  EXPECT_EQ(kHeldS, 0.5);
  MissionCore mm = braking();
  odom(mm, 14.0, 9.0, 1.2, 0.3);
  ASSERT_TRUE(mm.tick(kStill).hold_brake);
  std::int64_t t = kStill;
  for (int i = 0; i < 20; ++i) {
    odom(mm, 14.0, 9.0, 1.2, kHeldMps);
    EXPECT_EQ(mm.tick(t += kTick).state, State::DRIVING);
  }
  // Below the limit, then at it again: the half second starts again.
  odom(mm, 14.0, 9.0, 1.2, kHeldMps - 1e-9);
  EXPECT_EQ(mm.tick(t + kHeld - 1).state, State::DRIVING);
  odom(mm, 14.0, 9.0, 1.2, kHeldMps);
  t += kHeld;
  EXPECT_EQ(mm.tick(t).state, State::DRIVING);
  odom(mm, 14.0, 9.0, 1.2, kHeldMps - 1e-9);
  EXPECT_EQ(mm.tick(t + kHeld - 1).state, State::DRIVING);
  EXPECT_EQ(mm.tick(t + kHeld).state, State::FINISHED);
}

TEST(FinishBrake, ACarThatTheBrakeDoesNotHoldEndsInEmergency)
{
  // A brake that does not work on a slope. Neither a slow nor a fast car may
  // stay in DRIVING, and the circuit stays open.
  for (const double speed : {kHeldMps, 3.0}) {
    MissionCore mm = braking();
    odom(mm, 14.0, 9.0, 1.2, 0.0);
    ASSERT_TRUE(mm.tick(kStill).hold_brake);
    for (std::int64_t t = kStill + kTick; t < kStill + kStand; t += kTick) {
      odom(mm, 14.0, 9.0, 1.2, speed);
      ASSERT_EQ(mm.tick(t).state, State::DRIVING) << t;
    }
    odom(mm, 14.0, 9.0, 1.2, speed);
    const Tick tick = mm.tick(kStill + kStand);
    EXPECT_EQ(tick.state, State::EMERGENCY);
    EXPECT_TRUE(tick.hold_brake);
    EXPECT_EQ(
      texts(tick.notes),
      (Texts{
        {Note::Level::ERROR, "The emergency brake did not hold the car for 30 s"},
        {Note::Level::INFO, "State: DRIVING -> EMERGENCY"}}));
  }
}

TEST(FinishBrake, AStopBeforeTheFinishAsksForNoBrake)
{
  // The car may continue after a stop in the lap (DD.3.3.1).
  MissionCore mm = make("autocross");
  odom(mm, 0.0, 0.0);
  drive(mm);
  for (std::int64_t t = 0; t < kStand; t += kTick) {
    odom(mm, 0.0, 0.0);
    const Tick tick = mm.tick(t);
    ASSERT_EQ(tick.state, State::DRIVING) << t;
    ASSERT_FALSE(tick.hold_brake) << t;
  }
  const Tick tick = mm.tick(kStand);
  EXPECT_EQ(tick.state, State::EMERGENCY);
  EXPECT_FALSE(tick.hold_brake);
}

TEST(FinishBrake, AnUnknownSpeedAfterTheFinishEndsIn30Seconds)
{
  // No finite speed says that the car stands still, so this is no FINISHED.
  // A good pose with no speed counts as motion only while the car drives.
  const double nan = std::nan("");
  MissionCore mm = make("autocross");
  drive(mm);
  autocross(mm, nan);
  for (std::int64_t t = 0; t < kStand; t += kTick) {
    const Tick tick = mm.tick(t);
    ASSERT_EQ(tick.state, State::DRIVING) << t;
    ASSERT_FALSE(tick.hold_brake) << t;
    odom(mm, 14.0, 9.0, 1.2, nan);
  }
  EXPECT_EQ(mm.tick(kStand).state, State::EMERGENCY);
}

TEST(FinishBrake, AnEmergencyInFinishedKeepsTheBrakeOnUntilTheReset)
{
  MissionCore mm = braking();
  odom(mm, 14.0, 9.0, 1.2, 0.0);
  const std::int64_t end = wait_for_the_end(mm);
  ASSERT_EQ(mm.state(), State::FINISHED);
  mm.on_emergency(true);
  Tick tick = mm.tick(end + kS);
  EXPECT_EQ(tick.state, State::EMERGENCY);
  EXPECT_TRUE(tick.hold_brake);
  EXPECT_EQ(texts(tick.notes), (Texts{{Note::Level::INFO, "State: FINISHED -> EMERGENCY"}}));
  // The sender repeats it. Only a reset ends EMERGENCY.
  mm.on_emergency(true);
  tick = mm.tick(end + 100 * kS);
  EXPECT_EQ(tick.state, State::EMERGENCY);
  EXPECT_TRUE(tick.hold_brake);
  mm.on_emergency(true);
  mm.on_reset(true);
  tick = mm.tick(end + 101 * kS);
  EXPECT_EQ(tick.state, State::OFF);
  EXPECT_FALSE(tick.hold_brake);
  EXPECT_FALSE(tick.complete);
}

TEST(FinishBrake, AnEmergencyWinsOverAResetInFinishedAndNeedsItsOwn)
{
  MissionCore mm = braking();
  odom(mm, 14.0, 9.0, 1.2, 0.0);
  const std::int64_t end = wait_for_the_end(mm);
  mm.on_reset(true);
  mm.on_emergency(true);
  EXPECT_EQ(mm.tick(end + kTick).state, State::EMERGENCY);
  const Tick tick = mm.tick(end + 2 * kTick);
  EXPECT_EQ(tick.state, State::EMERGENCY);
  EXPECT_TRUE(tick.hold_brake);
}

TEST(FinishBrake, TheNextRunHasItsOwnWait)
{
  MissionCore mm = make("acceleration");
  odom(mm, 0.0, 0.0);
  drive(mm);
  odom(mm, kAccelFinishM + 5.0, 0.0);
  std::int64_t t = wait_for_the_end(mm);
  ASSERT_EQ(mm.state(), State::FINISHED);
  mm.on_emergency(true);
  mm.tick(t);
  mm.on_reset(true);
  ASSERT_EQ(mm.tick(t).state, State::OFF);
  // The crew takes the car back to its start.
  odom(mm, 0.0, 0.0);
  select_again(mm, "acceleration", t);
  mm.on_centerline(1);
  mm.tick(t);
  ASSERT_EQ(mm.tick(t).state, State::DRIVING);
  EXPECT_FALSE(mm.hold_brake());
  t += 10 * kS;
  odom(mm, kAccelFinishM + 5.0, 0.0, 0.0, 5.0);
  ASSERT_TRUE(mm.tick(t).complete);
  odom(mm, kAccelFinishM + 9.0, 0.0);
  EXPECT_FALSE(mm.tick(t + kStill - 1).hold_brake);
  EXPECT_TRUE(mm.tick(t + kStill).hold_brake);
  EXPECT_EQ(mm.tick(t + kStill + kHeld).state, State::FINISHED);
}

// ----- The end of the autocross lap (test_autocross_lap.cpp has its limits) -----

TEST(Autocross, ALapEndsTheRunFromOdometryAlone)
{
  MissionCore mm = make("autocross");
  odom(mm, 0.0, 0.0);
  drive(mm);
  EXPECT_FALSE(mm.autocross_lap().started());
  // The whole lap but its last metre.
  EXPECT_TRUE(autocross(mm, 5.0, 0.0, kLapEnd - 0.1).empty());
  EXPECT_FALSE(mm.tick(0).complete);
  const auto notes = autocross(mm, 5.0, kLapEnd - 0.1, kLapEnd);
  EXPECT_EQ(
    texts(notes), (std::vector<std::pair<Note::Level, std::string>>{
                    {Note::Level::INFO,
                     "Autocross: crossed the finish after 106 m, 4 m beside the start pose"}}));
  Tick tick = mm.tick(0);
  EXPECT_TRUE(tick.complete);
  EXPECT_EQ(tick.state, State::DRIVING);  // braking
  EXPECT_EQ(
    texts(tick.notes), (std::vector<std::pair<Note::Level, std::string>>{
                         {Note::Level::INFO, "Mission complete, braking"}}));
  odom(mm, 14.0, 9.0, 1.2, 0.0);
  tick = mm.tick(wait_for_the_end(mm));
  EXPECT_TRUE(tick.complete);
  EXPECT_EQ(tick.state, State::FINISHED);
}

TEST(Autocross, NothingCountsBeforeDriving)
{
  // A car pushed round the course to its start has driven no lap.
  MissionCore mm = make("autocross");
  autocross(mm);
  mm.on_centerline(1);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::READY);
  autocross(mm);
  EXPECT_FALSE(mm.autocross_lap().started());
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::DRIVING);
  mm.tick(0);
  EXPECT_FALSE(mm.complete());
}

TEST(Autocross, ATripMidLapCountsTheRollOnAndTheNextRunIsAWholeLap)
{
  MissionCore mm = make("autocross");
  drive(mm);
  autocross(mm, 5.0, 0.0, kPi);
  mm.on_emergency(true);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::EMERGENCY);
  autocross(mm, 1.0, kPi, kPi + 0.5);  // it rolls on, which is part of the lap
  EXPECT_NEAR(mm.autocross_lap().travel(), 15.0 * (kPi + 0.5), 0.5);
  mm.on_reset(true);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::OFF);
  EXPECT_FALSE(mm.autocross_lap().started());
  // The crew pushes the car round the rest of the lap, to its start.
  autocross(mm, 1.0, kPi + 0.5, 2.0 * kPi);
  select_again(mm);
  drive(mm);
  autocross(mm, 5.0, 0.0, kLapEnd - 0.1);
  EXPECT_FALSE(mm.tick(0).complete);
  autocross(mm, 5.0, kLapEnd - 0.1, kLapEnd);
  EXPECT_TRUE(mm.tick(0).complete);
}

TEST(Autocross, ATripAfterTheFinishEndsTheRun)
{
  // The complete lap must not end the next run at its first tick.
  MissionCore mm = make("autocross");
  drive(mm);
  autocross(mm);
  ASSERT_TRUE(mm.tick(0).complete);
  mm.on_emergency(true);  // while it brakes
  mm.tick(0);
  odom(mm, 14.0, 9.0, 1.2, 0.0);
  mm.on_reset(true);
  EXPECT_FALSE(mm.tick(0).complete);
  odom(mm, 0.0, 0.0);
  select_again(mm);
  drive(mm);
  EXPECT_FALSE(mm.tick(0).complete);
  EXPECT_EQ(mm.state(), State::DRIVING);
}

TEST(Autocross, APoseThatIsNotFiniteDoesNotSpoilTheLap)
{
  // The first pose of the drive, which would be the start, and then each
  // field in turn. One NaN in a sum would stay there, and the car would
  // never stop.
  constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
  constexpr double kInf = std::numeric_limits<double>::infinity();
  const auto broken = [](MissionCore & mm) {
    mm.on_odom(kNan, 0.0, 0.0, 0.0, 0.0, 1.0, 5.0, 0.0);
    mm.on_odom(0.0, kInf, 0.0, 0.0, 0.0, 1.0, 5.0, 0.0);
    mm.on_odom(0.0, 0.0, 0.0, 0.0, kNan, 1.0, 5.0, 0.0);
  };
  MissionCore mm = make("autocross");
  broken(mm);
  EXPECT_FALSE(mm.pose());
  drive(mm);
  broken(mm);
  mm.tick(0);
  EXPECT_FALSE(mm.start_pose());
  EXPECT_FALSE(mm.autocross_lap().started());
  autocross(mm, 5.0, 0.0, kPi);
  broken(mm);
  autocross(mm, 5.0, kPi, kLapEnd - 0.1);
  mm.tick(0);
  EXPECT_FALSE(mm.complete());
  autocross(mm, 5.0, kLapEnd - 0.1, kLapEnd);
  mm.tick(0);
  EXPECT_TRUE(mm.complete());
}

TEST(Autocross, ARunWithNoFinishEndsAndSaysWhy)
{
  MissionCore mm = make("autocross");
  drive(mm);
  std::vector<Note> notes;
  for (int x = 0; x <= 601; ++x) {
    for (auto & note : odom(mm, x, 0.0, 0.0, 5.0)) {
      notes.push_back(std::move(note));
    }
    if (x < 600) {
      ASSERT_FALSE(mm.tick(0).complete) << x;
    }
  }
  EXPECT_EQ(
    texts(notes), (std::vector<std::pair<Note::Level, std::string>>{
                    {Note::Level::ERROR,
                     "Autocross: no finish in 600 m, so the run ends here. The pose drifted too "
                     "far, or the course is not one closed loop"}}));
  EXPECT_TRUE(mm.tick(0).complete);
}

TEST(Autocross, KeepLappingNeverEnds)
{
  MissionConfig config;
  config.auto_go = true;
  config.ready_hold_sec = 0.0;
  config.keep_lapping = true;
  MissionCore mm(config);
  drive(mm);
  EXPECT_TRUE(autocross(mm, 5.0, 0.0, 20.0 * kPi).empty());  // 942 m
  mm.tick(0);
  EXPECT_FALSE(mm.complete());
  EXPECT_FALSE(mm.autocross_lap().started());
}

TEST(Autocross, TheFinishComesFromTheConfig)
{
  MissionConfig config;
  config.auto_go = true;
  config.ready_hold_sec = 0.0;
  config.autocross_finish_m = 1.0;
  MissionCore mm(config);
  drive(mm);
  autocross(mm, 5.0, 0.0, 2.0 * kPi);
  EXPECT_FALSE(mm.autocross_lap().end());
  autocross(mm, 5.0, 2.0 * kPi, 2.0 * kPi + 0.15);
  EXPECT_TRUE(mm.autocross_lap().end());
  config.autocross_finish_m = std::numeric_limits<double>::quiet_NaN();
  EXPECT_THROW(MissionCore{config}, std::invalid_argument);
}

TEST(Autocross, OnlyAutocrossFollowsTheLap)
{
  for (const char * mission : {"acceleration", "skidpad"}) {
    MissionCore mm = make(mission);
    drive(mm);
    EXPECT_TRUE(autocross(mm).empty()) << mission;
    EXPECT_FALSE(mm.autocross_lap().started()) << mission;
  }
}

TEST(MissionComplete, YawComesFromTheWholeQuaternion)
{
  // A quaternion with x and y set (a pitched car) still reads its yaw.
  EXPECT_NEAR(yaw_from_quaternion(0.0, 0.0, std::sin(0.4), std::cos(0.4)), 0.8, 1e-15);
  EXPECT_EQ(yaw_from_quaternion(0.0, 0.0, 0.0, 1.0), 0.0);
  EXPECT_NEAR(yaw_from_quaternion(0.0, 0.0, 1.0, 0.0), kPi, 1e-15);
  // The rotation matrix of (1, 2, 3, 4) turns the x axis to (4, 28, -10) / 30.
  const double scale = 1.0 / std::sqrt(30.0);
  EXPECT_NEAR(
    yaw_from_quaternion(scale, 2.0 * scale, 3.0 * scale, 4.0 * scale), std::atan(7.0), 1e-15);
}

// ----- test_safety_settle.py -----

class SafetySettle : public ::testing::Test
{
protected:
  static MissionCore make_settle(bool require)
  {
    MissionConfig config;
    config.require_safety_heartbeat = require;
    config.safety_settle_s = 2.0;
    return MissionCore(config);
  }

  void beat(MissionCore & core, double until_s, std::int64_t step_ns = 50'000'000)
  {
    while (clock_ < std::llround(until_s * kS)) {
      clock_ += step_ns;
      core.on_heartbeat(clock_);
    }
  }

  std::int64_t clock_ = 100 * kS;
};

TEST_F(SafetySettle, WithoutSafetyReadyFollowsThePath)
{
  MissionCore mm = make_settle(false);
  mm.on_centerline(1);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::READY);
}

TEST_F(SafetySettle, NoHeartbeatKeepsTheCarOff)
{
  // A safety check that never passes must hold OFF, never arm and trip.
  MissionCore mm = make_settle(true);
  mm.on_centerline(1);
  for (int i = 0; i < 50; ++i) {
    clock_ += kS / 10;
    mm.tick(clock_);
  }
  EXPECT_EQ(mm.state(), State::OFF);
}

TEST_F(SafetySettle, ReadyOnlyAfterTheSettleTime)
{
  MissionCore mm = make_settle(true);
  mm.on_centerline(1);
  beat(mm, 101.5);
  mm.tick(clock_);
  EXPECT_EQ(mm.state(), State::OFF);
  beat(mm, 102.1);
  mm.tick(clock_);
  EXPECT_EQ(mm.state(), State::READY);
}

TEST_F(SafetySettle, AGapRestartsTheSettleTime)
{
  // A sensor that drops out during startup stops the heartbeat; the wait
  // starts over rather than arming into the next dropout.
  MissionCore mm = make_settle(true);
  mm.on_centerline(1);
  beat(mm, 101.9);
  clock_ += std::llround((kHeartbeatGapS + 0.1) * kS);
  mm.on_heartbeat(clock_);
  beat(mm, static_cast<double>(clock_) / kS + 1.5);
  mm.tick(clock_);
  EXPECT_EQ(mm.state(), State::OFF);
  beat(mm, static_cast<double>(clock_) / kS + 0.6);
  mm.tick(clock_);
  EXPECT_EQ(mm.state(), State::READY);
}

TEST_F(SafetySettle, AStaleHeartbeatDoesNotCount)
{
  // Settled once, then silent: the check is live, not a memory.
  MissionCore mm = make_settle(true);
  mm.on_centerline(1);
  beat(mm, 102.5);
  clock_ += std::llround((kHeartbeatGapS + 0.1) * kS);
  mm.tick(clock_);
  EXPECT_EQ(mm.state(), State::OFF);
}

TEST_F(SafetySettle, WaitingIsLoggedOnce)
{
  MissionCore mm = make_settle(true);
  mm.on_centerline(1);
  std::vector<std::pair<Note::Level, std::string>> notes;
  for (int i = 0; i < 5; ++i) {
    clock_ += kS / 10;
    for (auto & note : texts(mm.tick(clock_).notes)) {
      notes.push_back(std::move(note));
    }
  }
  EXPECT_EQ(
    notes, (std::vector<std::pair<Note::Level, std::string>>{
             {Note::Level::INFO, "Waiting for a steady safety heartbeat before READY"}}));
}

TEST_F(SafetySettle, SettledWithoutAPathStaysOff)
{
  MissionCore mm = make_settle(true);
  beat(mm, 103.0);
  mm.tick(clock_);
  EXPECT_EQ(mm.state(), State::OFF);
  mm.on_centerline(1);
  mm.tick(clock_);
  EXPECT_EQ(mm.state(), State::READY);
}

TEST_F(SafetySettle, TheGapAndSettleLimitsAreInclusive)
{
  // A beat exactly the gap after the last one keeps the run going, and the
  // run counts from exactly the settle time.
  MissionCore mm = make_settle(true);
  mm.on_heartbeat(0);
  mm.on_heartbeat(250'000'000);
  EXPECT_FALSE(mm.safety_settled(250'000'000));
  for (std::int64_t t = 500'000'000; t <= 2 * kS; t += 250'000'000) {
    mm.on_heartbeat(t);
  }
  EXPECT_TRUE(mm.safety_settled(2 * kS));
  EXPECT_TRUE(mm.safety_settled(2 * kS + 250'000'000));
  EXPECT_FALSE(mm.safety_settled(2 * kS + 250'000'001));
}

TEST_F(SafetySettle, WaitingIsLoggedAgainAfterAReset)
{
  MissionCore mm = make_settle(true);
  mm.on_centerline(1);
  EXPECT_EQ(mm.tick(clock_).notes.size(), 1U);
  beat(mm, 103.0);
  mm.tick(clock_);
  ASSERT_EQ(mm.state(), State::READY);
  mm.on_emergency(true);
  mm.tick(clock_);
  mm.on_reset(true);
  mm.tick(clock_);
  ASSERT_EQ(mm.state(), State::OFF);
  // Silent since: the next wait is logged again.
  clock_ += kS;
  select_again(mm, "autocross", clock_);
  mm.on_centerline(1);
  EXPECT_EQ(
    texts(mm.tick(clock_).notes),
    (std::vector<std::pair<Note::Level, std::string>>{
      {Note::Level::INFO, "Waiting for a steady safety heartbeat before READY"}}));
}

// ----- test_skidpad_completion.py -----

constexpr double kCenterSeparation = 18.25;
constexpr double kMidRadius = (kInnerRadius + kOuterRadius) / 2.0;
const Pose kLayout{12.0, -40.0, 2.2};

class Skidpad : public ::testing::Test
{
protected:
  Skidpad() : mission_(make("skidpad")) {}

  void layout()
  {
    mission_.on_layout(
      kLayout.x, kLayout.y, 0.0, 0.0, std::sin(kLayout.yaw / 2), std::cos(kLayout.yaw / 2));
  }

  // Report a layout-frame pose, as the EKF would in the map frame; the
  // stand-in route counts the same pose if there is one.
  std::vector<Note> pose(double x, double y, double yaw, double speed = 5.0)
  {
    const double c = std::cos(kLayout.yaw);
    const double s = std::sin(kLayout.yaw);
    const double mx = kLayout.x + c * x - s * y;
    const double my = kLayout.y + s * x + c * y;
    const double heading = yaw + kLayout.yaw;
    if (route_) {
      const Pose local = to_layout(Pose{mx, my, heading}, kLayout);
      route_->update(local.x, local.y, local.yaw);
    }
    return mission_.on_odom(
      mx, my, 0.0, 0.0, std::sin(heading / 2), std::cos(heading / 2), speed, 0.0);
  }

  void drive_now()
  {
    mission_.on_centerline(1);
    mission_.tick(0);
    mission_.tick(0);
    ASSERT_EQ(mission_.state(), State::DRIVING);
  }

  void entry()
  {
    for (const double y : {-3.0, -1.0, -0.1, 0.1, 1.0}) {
      pose(0.0, y, kPi / 2);
      mission_.tick(0);
    }
  }

  // One circle from the line back over it, or steps first to last of it.
  void lap(bool right, int first = 1, int last = 120, double speed = 5.0)
  {
    const double sign = right ? 1.0 : -1.0;
    for (int i = first; i <= last; ++i) {
      const double a = 2 * kPi * i / 120 + 0.02;
      pose(
        sign * (kCenterSeparation / 2 - kMidRadius * std::cos(a)), kMidRadius * std::sin(a),
        kPi / 2 - sign * a, speed);
      mission_.tick(0);
    }
  }

  std::vector<std::string> laps() const
  {
    const auto & counted = mission_.skidpad_laps().laps();
    return {counted.begin(), counted.end()};
  }

  MissionCore mission_;
  std::optional<SkidpadLaps> route_;
};

TEST_F(Skidpad, CompletesOnTheCrossingThatEndsTheFourthLap)
{
  layout();
  drive_now();
  entry();
  for (const bool right : {true, true, false, false}) {
    EXPECT_FALSE(mission_.complete());
    lap(right);
  }
  EXPECT_TRUE(mission_.complete());
  EXPECT_EQ(mission_.state(), State::DRIVING);  // still moving: brake, then FINISHED
  pose(0.0, 3.0, kPi / 2, 0.05);
  wait_for_the_end(mission_);
  EXPECT_EQ(mission_.state(), State::FINISHED);
}

TEST_F(Skidpad, NonFiniteOdometryDuringTheLapsChangesNoLap)
{
  layout();
  drive_now();
  entry();
  for (const bool right : {true, true, false, false}) {
    lap(right, 1, 60);
    for (int i = 0; i < 10; ++i) {
      pose(0.0, 0.0, std::numeric_limits<double>::quiet_NaN());
      mission_.tick(0);
    }
    lap(right, 61, 120);
  }
  EXPECT_EQ(laps(), (std::vector<std::string>{"right", "right", "left", "left"}));
  EXPECT_TRUE(mission_.complete());
}

TEST_F(Skidpad, WrongOrderNeverCompletes)
{
  layout();
  drive_now();
  entry();
  for (const bool right : {true, false, true, false, false, false}) {
    lap(right);
  }
  EXPECT_FALSE(mission_.skidpad_laps().failed().empty());
  EXPECT_FALSE(mission_.complete());
  pose(0.0, 3.0, kPi / 2, 0.0);
  mission_.tick(0);
  EXPECT_EQ(mission_.state(), State::DRIVING);
}

TEST_F(Skidpad, NoCountWithoutALayoutOrBeforeDriving)
{
  // Laps driven before the planner has a layout, or before DRIVING, count
  // for nothing.
  entry();
  lap(true);
  EXPECT_FALSE(mission_.skidpad_laps().started());
  layout();
  entry();
  EXPECT_FALSE(mission_.skidpad_laps().started());
  drive_now();
  entry();
  EXPECT_TRUE(mission_.skidpad_laps().started());
  EXPECT_TRUE(laps().empty());
}

TEST_F(Skidpad, AnAutocrossLapDoesNotFinishSkidpad)
{
  layout();
  drive_now();
  autocross(mission_);
  mission_.tick(0);
  EXPECT_FALSE(mission_.complete());
  EXPECT_FALSE(mission_.autocross_lap().started());
}

TEST_F(Skidpad, ResetAfterAnEmergencyStartsTheCountAgain)
{
  // The planner drops its route on the same step to OFF.
  layout();
  drive_now();
  entry();
  lap(true);
  ASSERT_EQ(laps(), std::vector<std::string>{"right"});
  mission_.on_emergency(true);
  mission_.tick(0);
  ASSERT_EQ(mission_.state(), State::EMERGENCY);
  EXPECT_EQ(laps(), std::vector<std::string>{"right"});
  mission_.on_reset(true);
  mission_.tick(0);
  EXPECT_EQ(mission_.state(), State::OFF);
  EXPECT_TRUE(laps().empty());
  EXPECT_FALSE(mission_.skidpad_laps().started());
  // The crew pushes the car back across the line. OFF counts nothing.
  entry();
  EXPECT_FALSE(mission_.skidpad_laps().started());
}

TEST_F(Skidpad, ACrossingAfterATripCounts)
{
  // The car rolls over the line in EMERGENCY.
  layout();
  drive_now();
  entry();
  lap(true, 1, 115);
  ASSERT_TRUE(laps().empty());
  mission_.on_emergency(true);
  mission_.tick(0);
  ASSERT_EQ(mission_.state(), State::EMERGENCY);
  lap(true, 116, 120, 1.0);
  EXPECT_EQ(laps(), std::vector<std::string>{"right"});
}

TEST_F(Skidpad, TheLatestLayoutCounts)
{
  // The planner publishes a new fit when it sees more cones.
  mission_.on_layout(kLayout.x + 10.0, kLayout.y, 0.0, 0.0, 0.0, 1.0);
  layout();
  drive_now();
  entry();
  EXPECT_TRUE(mission_.skidpad_laps().started());
}

TEST_F(Skidpad, ANewRunAfterAResetNeedsAllFourLaps)
{
  layout();
  drive_now();
  entry();
  lap(true);
  lap(true);
  lap(false, 1, 50);
  mission_.on_emergency(true);
  mission_.tick(0);
  ASSERT_EQ(mission_.state(), State::EMERGENCY);
  mission_.on_reset(true);
  mission_.tick(0);
  ASSERT_EQ(mission_.state(), State::OFF);
  select_again(mission_, "skidpad");
  // The planner fits a new layout and starts its route with the count. Stand one in.
  layout();
  route_.emplace();
  pose(0.0, -17.5, kPi / 2, 0.0);
  drive_now();
  entry();
  for (const bool right : {true, true, false, false}) {
    EXPECT_FALSE(mission_.complete());
    lap(right);
  }
  EXPECT_TRUE(route_->complete());
  EXPECT_TRUE(mission_.complete());
  pose(0.0, 3.0, kPi / 2, 0.05);
  wait_for_the_end(mission_);
  EXPECT_EQ(mission_.state(), State::FINISHED);
}

TEST_F(Skidpad, NotesNameTheStartEachLapAndAFailure)
{
  layout();
  drive_now();
  std::vector<Note> notes;
  const auto add = [&notes](std::vector<Note> more) {
    for (auto & note : more) {
      notes.push_back(std::move(note));
    }
  };
  for (const double y : {-1.0, 1.0}) {
    add(pose(0.0, y, kPi / 2));
  }
  for (const double sign : {1.0, -1.0}) {
    for (int i = 1; i <= 120; ++i) {
      const double a = 2 * kPi * i / 120 + 0.02;
      add(pose(
        sign * (kCenterSeparation / 2 - kMidRadius * std::cos(a)), kMidRadius * std::sin(a),
        kPi / 2 - sign * a));
    }
  }
  EXPECT_EQ(
    texts(notes),
    (std::vector<std::pair<Note::Level, std::string>>{
      {Note::Level::INFO, "Skidpad: crossed the timing line, laps start"},
      {Note::Level::INFO, "Skidpad: lap 1 done, right"},
      {Note::Level::INFO, "Skidpad: lap 2 done, left"},
      {Note::Level::ERROR,
       "Skidpad: lap 2 went left, the sequence needs right; this run cannot complete"},
    }));
}

TEST_F(Skidpad, LayoutReadsTheQuaternionYaw)
{
  layout();
  ASSERT_TRUE(mission_.skidpad_layout());
  EXPECT_EQ(mission_.skidpad_layout()->x, kLayout.x);
  EXPECT_EQ(mission_.skidpad_layout()->y, kLayout.y);
  EXPECT_NEAR(mission_.skidpad_layout()->yaw, kLayout.yaw, 1e-12);
}

TEST(SkidpadOtherMissions, OnlySkidpadCounts)
{
  // The same laps under autocross leave the counter untouched.
  MissionCore mm = make("autocross");
  mm.on_layout(0.0, 0.0, 0.0, 0.0, 0.0, 1.0);
  drive(mm);
  EXPECT_TRUE(
    mm.on_odom(0.0, -1.0, 0.0, 0.0, std::sin(kPi / 4), std::cos(kPi / 4), 5.0, 0.0).empty());
  EXPECT_TRUE(
    mm.on_odom(0.0, 1.0, 0.0, 0.0, std::sin(kPi / 4), std::cos(kPi / 4), 5.0, 0.0).empty());
  EXPECT_FALSE(mm.skidpad_laps().started());
}

}  // namespace
}  // namespace lhr_mission_manager
