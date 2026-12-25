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

std::vector<std::pair<Note::Level, std::string>> texts(const std::vector<Note> & notes)
{
  std::vector<std::pair<Note::Level, std::string>> out;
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
  mm.on_centerline(1);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::READY);
  mm.on_emergency(true);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::EMERGENCY);
}

TEST(StateMachine, ResetOutsideEmergencyIsIgnored)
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
  MissionCore stopped = make();
  drive(stopped);
  autocross(stopped, 0.0);
  stopped.on_emergency(true);
  EXPECT_EQ(stopped.tick(0).state, State::EMERGENCY);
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
  odom(mm, -2.0 + kAccelFinishM + 30.0, 0.0, 0.0, 0.2);
  mm.tick(0);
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
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::FINISHED);
}

TEST(MissionComplete, AccelerationFinishStaysPutAfterAnEmergencyRestart)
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
  drive(mm);  // re-armed with the car stopped mid-course
  odom(mm, -2.0 + kAccelFinishM - 0.1, 0.0, 0.0, 10.0);
  mm.tick(0);
  EXPECT_FALSE(mm.complete());
  odom(mm, -2.0 + kAccelFinishM + 0.1, 0.0, 0.0, 10.0);
  mm.tick(0);
  EXPECT_TRUE(mm.complete());  // the physical finish, not 75 m past x = 40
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

TEST(MissionComplete, FinishedIsTerminal)
{
  MissionCore mm = make("autocross");
  drive(mm);
  autocross(mm, 0.0);
  mm.tick(0);
  ASSERT_EQ(mm.state(), State::FINISHED);
  mm.on_emergency(true);
  mm.on_reset(true);
  mm.on_go(true);
  const Tick tick = mm.tick(0);
  EXPECT_EQ(mm.state(), State::FINISHED);
  EXPECT_TRUE(tick.complete);
  EXPECT_EQ(tick.state_num, 3.0);
  EXPECT_TRUE(tick.notes.empty());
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
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::FINISHED);
}

TEST(MissionComplete, StoppedMeansBelowHalfAMetrePerSecond)
{
  MissionCore mm = make("autocross");
  drive(mm);
  autocross(mm);
  odom(mm, 0.0, 0.0, 0.0, kStoppedMps);
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::DRIVING);
  odom(mm, 0.0, 0.0, 0.0, -0.2);  // reversing slowly is stopped enough
  mm.tick(0);
  EXPECT_EQ(mm.state(), State::FINISHED);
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
  odom(mm, nan, 0.0, 0.0, 0.2);
  mm.tick(0);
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
  odom(mm, 5.0, 0.0, 0.0, 0.2);
  odom(mm, 5.0, 0.0, 0.0, nan);
  mm.tick(0);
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
  tick = mm.tick(0);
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

TEST(Autocross, ATripAndResetMidLapEndsTheSameLap)
{
  // As acceleration keeps its start pose: the finish stays where it is, and
  // the car does not drive a whole lap from where it stopped.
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
  drive(mm);
  autocross(mm, 5.0, kPi + 0.5, kLapEnd - 0.1);
  mm.tick(0);
  EXPECT_FALSE(mm.complete());
  autocross(mm, 5.0, kLapEnd - 0.1, kLapEnd);
  mm.tick(0);
  EXPECT_TRUE(mm.complete());
}

TEST(Autocross, ATripAfterTheFinishDoesNotStartAnotherLap)
{
  MissionCore mm = make("autocross");
  drive(mm);
  autocross(mm);
  ASSERT_TRUE(mm.tick(0).complete);
  mm.on_emergency(true);  // while it brakes
  mm.tick(0);
  odom(mm, 14.0, 9.0, 1.2, 0.0);
  mm.on_reset(true);
  EXPECT_FALSE(mm.tick(0).complete);
  mm.on_centerline(1);
  mm.tick(0);
  EXPECT_EQ(mm.tick(0).state, State::DRIVING);
  const Tick tick = mm.tick(0);
  EXPECT_TRUE(tick.complete);
  EXPECT_EQ(tick.state, State::FINISHED);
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
  mm.on_centerline(1);
  clock_ += kS;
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
  pose(0.0, 3.0, kPi / 2, 0.2);
  mission_.tick(0);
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

TEST_F(Skidpad, ResetAfterAnEmergencyKeepsTheCount)
{
  // The planner keeps its place on the route across a reset, so the count
  // does too.
  layout();
  drive_now();
  entry();
  lap(true);
  ASSERT_EQ(laps(), std::vector<std::string>{"right"});
  mission_.on_emergency(true);
  mission_.tick(0);
  ASSERT_EQ(mission_.state(), State::EMERGENCY);
  mission_.on_reset(true);
  mission_.tick(0);
  EXPECT_EQ(mission_.state(), State::OFF);
  EXPECT_EQ(laps(), std::vector<std::string>{"right"});
  EXPECT_TRUE(mission_.skidpad_laps().started());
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

TEST_F(Skidpad, ATripAndResetMidSequenceFinishesWithThePlannerRoute)
{
  // The planner's route counts every pose with SkidpadLaps; stand one in.
  route_.emplace();
  layout();
  drive_now();
  entry();
  lap(true);
  lap(true, 1, 50);
  // Safety trips half way round the second right lap; the car brakes on.
  mission_.on_emergency(true);
  mission_.tick(0);
  ASSERT_EQ(mission_.state(), State::EMERGENCY);
  lap(true, 51, 60, 1.0);
  lap(true, 60, 60, 0.0);
  mission_.on_reset(true);
  mission_.tick(0);
  ASSERT_EQ(mission_.state(), State::OFF);
  drive_now();
  // The car drives on along the route from where it stopped.
  lap(true, 61);
  EXPECT_EQ(laps(), (std::vector<std::string>{"right", "right"}));
  EXPECT_EQ(route_->laps().size(), 2U);
  for (const bool right : {false, false}) {
    EXPECT_FALSE(mission_.complete());
    lap(right);
  }
  EXPECT_TRUE(route_->complete());
  EXPECT_TRUE(mission_.complete());
  pose(0.0, 3.0, kPi / 2, 0.2);
  mission_.tick(0);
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
