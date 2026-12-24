// What ends or prevents a drive besides an emergency: a safety heartbeat
// that stops, and a mission that commands no motion. test_drive_guards.py's
// cases, ported, so they also run under the sanitizers.
#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

#include "lhr_mission_manager/mission_core.hpp"

namespace lhr_mission_manager
{
namespace
{

constexpr std::int64_t kS = 1'000'000'000;
constexpr std::int64_t kBeat = kS / 20;
constexpr std::int64_t kTick = kS / 10;
const std::int64_t kGap = std::llround(kHeartbeatGapS * kS);
constexpr std::int64_t kReadyAt = 2 * kS;

using Texts = std::vector<std::pair<Note::Level, std::string>>;

Texts texts(const Tick & tick)
{
  Texts out;
  for (const auto & note : tick.notes) {
    out.emplace_back(note.level, note.text);
  }
  return out;
}

MissionConfig guarded(std::string mission = "autocross")
{
  MissionConfig config;
  config.mission = std::move(mission);
  config.auto_go = false;
  config.require_safety_heartbeat = true;
  config.safety_settle_s = 2.0;
  return config;
}

// Beat at 20 Hz and tick at 10 Hz, from after start to end.
void run(MissionCore & core, std::int64_t start, std::int64_t end)
{
  for (std::int64_t t = start + kBeat; t <= end; t += kBeat) {
    core.on_heartbeat(t);
    if ((t - start) % kTick == 0) {
      core.tick(t);
    }
  }
}

// OFF -> READY at kReadyAt, with a heartbeat at that instant.
void make_ready(MissionCore & core)
{
  core.on_centerline(1);
  core.on_heartbeat(0);
  run(core, 0, kReadyAt);
  ASSERT_EQ(core.state(), State::READY);
}

// Then a go, so DRIVING begins at kReadyAt.
void make_driving(MissionCore & core)
{
  make_ready(core);
  core.on_go(true);
  core.tick(kReadyAt);
  ASSERT_EQ(core.state(), State::DRIVING);
}

void odom(MissionCore & core, double x, double speed)
{
  core.on_odom(x, 0.0, 0.0, 0.0, 0.0, 1.0, speed, 0.0);
}

TEST(LostHeartbeat, AGoWithAHeartbeatExactlyAtTheLimitStartsTheDrive)
{
  MissionCore mm(guarded());
  make_ready(mm);
  mm.on_go(true);
  EXPECT_EQ(mm.tick(kReadyAt + kGap).state, State::DRIVING);
}

TEST(LostHeartbeat, AGoJustOverTheLimitGoesBackToOff)
{
  // The go and the lost heartbeat meet on one tick: the heartbeat wins.
  MissionCore mm(guarded());
  make_ready(mm);
  mm.on_go(true);
  const Tick tick = mm.tick(kReadyAt + kGap + 1);
  EXPECT_EQ(
    texts(tick), (Texts{
                   {Note::Level::INFO, "Safety heartbeat lost in READY"},
                   {Note::Level::INFO, "State: READY -> OFF"}}));
  EXPECT_EQ(tick.state, State::OFF);
  EXPECT_EQ(tick.state_num, 0.0);
}

TEST(LostHeartbeat, TheGoThatMetALostHeartbeatIsNotUsedLater)
{
  MissionCore mm(guarded());
  make_ready(mm);
  mm.on_go(true);
  const std::int64_t lost = kReadyAt + 3 * kTick;
  ASSERT_EQ(mm.tick(lost).state, State::OFF);
  // READY needs the whole settle time again, and then a new go.
  run(mm, lost, lost + 2 * kS);
  EXPECT_EQ(mm.state(), State::OFF);
  run(mm, lost + 2 * kS, lost + 5 * kS);
  EXPECT_EQ(mm.state(), State::READY);
  mm.on_go(true);
  EXPECT_EQ(mm.tick(lost + 5 * kS).state, State::DRIVING);
}

TEST(LostHeartbeat, AutoGoDoesNotStartTheDriveWithoutAHeartbeat)
{
  MissionConfig config = guarded();
  config.auto_go = true;
  config.ready_hold_sec = 5.0;
  MissionCore mm(config);
  make_ready(mm);
  const std::int64_t hold_ends = kReadyAt + 5 * kS;
  run(mm, kReadyAt, hold_ends - 3 * kTick);
  ASSERT_EQ(mm.state(), State::READY);
  EXPECT_EQ(mm.tick(hold_ends).state, State::OFF);
  // The hold starts again at the next READY.
  run(mm, hold_ends, hold_ends + 3 * kS);
  EXPECT_EQ(mm.state(), State::READY);
  run(mm, hold_ends + 3 * kS, hold_ends + 6 * kS);
  EXPECT_EQ(mm.state(), State::READY);
  run(mm, hold_ends + 6 * kS, hold_ends + 8 * kS);
  EXPECT_EQ(mm.state(), State::DRIVING);
}

TEST(LostHeartbeat, AWaitingCarGoesBackToOffWithoutAGo)
{
  // OFF releases the brake that the simulated plants hold after a gap.
  MissionCore mm(guarded());
  make_ready(mm);
  EXPECT_EQ(mm.tick(kReadyAt + kGap).state, State::READY);
  EXPECT_EQ(mm.tick(kReadyAt + kGap + 1).state, State::OFF);
  // The path is still known, so only the heartbeat holds the car there.
  EXPECT_TRUE(mm.path_available());
  EXPECT_EQ(
    texts(mm.tick(kReadyAt + kGap + kTick)),
    (Texts{{Note::Level::INFO, "Waiting for a steady safety heartbeat before READY"}}));
}

TEST(LostHeartbeat, DrivingGoesOnAtTheLimitAndEndsJustOverIt)
{
  MissionCore mm(guarded());
  make_driving(mm);
  EXPECT_EQ(mm.tick(kReadyAt + kGap).state, State::DRIVING);
  const Tick tick = mm.tick(kReadyAt + kGap + 1);
  EXPECT_EQ(
    texts(tick), (Texts{
                   {Note::Level::ERROR, "Safety heartbeat lost in DRIVING"},
                   {Note::Level::INFO, "State: DRIVING -> EMERGENCY"}}));
  EXPECT_EQ(tick.state, State::EMERGENCY);
  EXPECT_EQ(tick.state_num, 4.0);
}

TEST(LostHeartbeat, AGapThatEndsBeforeTheTickStillCounts)
{
  // The plants fire their brake on this gap, and hold it until OFF.
  const std::int64_t late = kReadyAt + kGap + 1;
  MissionCore driving(guarded());
  make_driving(driving);
  driving.on_heartbeat(late);
  EXPECT_TRUE(driving.safety_lost(late));
  EXPECT_EQ(driving.tick(late).state, State::EMERGENCY);
  MissionCore ready(guarded());
  make_ready(ready);
  ready.on_go(true);
  ready.on_heartbeat(late);
  EXPECT_EQ(ready.tick(late).state, State::OFF);
}

TEST(LostHeartbeat, AGapOfExactlyTheLimitBetweenTwoHeartbeatsDoesNotCount)
{
  MissionCore mm(guarded());
  make_driving(mm);
  for (int k = 1; k < 5; ++k) {
    mm.on_heartbeat(kReadyAt + k * kGap);
    EXPECT_EQ(mm.tick(kReadyAt + k * kGap).state, State::DRIVING) << k;
  }
}

TEST(LostHeartbeat, AHeartbeatThatComesBackDoesNotStartTheCarAgain)
{
  MissionConfig config = guarded();
  config.auto_go = true;
  config.ready_hold_sec = 0.0;
  MissionCore mm(config);
  mm.on_centerline(1);
  mm.on_heartbeat(0);
  run(mm, 0, kReadyAt + kTick);
  ASSERT_EQ(mm.state(), State::DRIVING);
  const std::int64_t lost = kReadyAt + 4 * kTick;
  EXPECT_EQ(mm.tick(lost).state, State::EMERGENCY);
  mm.on_go(true);
  run(mm, lost, lost + 10 * kS);
  EXPECT_EQ(mm.state(), State::EMERGENCY);
}

TEST(LostHeartbeat, AResetAfterALostHeartbeatWaitsForASteadyOne)
{
  MissionCore mm(guarded());
  make_driving(mm);
  const std::int64_t lost = kReadyAt + 3 * kTick;
  mm.tick(lost);
  mm.on_reset(true);
  EXPECT_EQ(mm.tick(lost + kTick).state, State::OFF);
  mm.on_centerline(1);
  // Still silent.
  const std::int64_t start = lost + 2 * kTick;
  EXPECT_EQ(mm.tick(start).state, State::OFF);
  run(mm, start, start + 2 * kS);
  EXPECT_EQ(mm.state(), State::OFF);
  run(mm, start + 2 * kS, start + 3 * kS);
  EXPECT_EQ(mm.state(), State::READY);
  // The old gap does not end the new drive.
  mm.on_go(true);
  run(mm, start + 3 * kS, start + 4 * kS);
  EXPECT_EQ(mm.state(), State::DRIVING);
}

TEST(LostHeartbeat, AnEmergencyAndALostHeartbeatAreOneTrip)
{
  // What safety_node does on a fault: it sends the emergency and stops the
  // heartbeat. The emergency wins, also in READY.
  const std::int64_t lost = kReadyAt + 3 * kTick;
  MissionCore ready(guarded());
  make_ready(ready);
  ready.on_emergency(true);
  EXPECT_EQ(texts(ready.tick(lost)), (Texts{{Note::Level::INFO, "State: READY -> EMERGENCY"}}));
  MissionCore driving(guarded());
  make_driving(driving);
  driving.on_emergency(true);
  EXPECT_EQ(texts(driving.tick(lost)), (Texts{{Note::Level::INFO, "State: DRIVING -> EMERGENCY"}}));
  const Tick next = driving.tick(lost + kTick);
  EXPECT_EQ(next.state, State::EMERGENCY);
  EXPECT_TRUE(next.notes.empty());
}

TEST(LostHeartbeat, AClockThatGoesBackEndsTheDrive)
{
  // A restart of sim time. The age of the last heartbeat is unknown then,
  // and the old clock would hide a dead safety_node until it passed again.
  MissionCore driving(guarded());
  make_driving(driving);
  EXPECT_EQ(driving.tick(kReadyAt - 1).state, State::EMERGENCY);
  MissionCore ready(guarded());
  make_ready(ready);
  ready.on_go(true);
  EXPECT_EQ(ready.tick(0).state, State::OFF);
}

TEST(LostHeartbeat, AHeartbeatAfterTheClockWentBackDoesNotHideIt)
{
  MissionCore mm(guarded());
  make_driving(mm);
  mm.on_heartbeat(kBeat);
  EXPECT_EQ(mm.tick(kBeat).state, State::EMERGENCY);
  // The settle time then runs on the new clock, not from the old one.
  mm.on_reset(true);
  EXPECT_EQ(mm.tick(kBeat).state, State::OFF);
  mm.on_centerline(1);
  run(mm, kBeat, kBeat + 2 * kS - kTick);
  EXPECT_EQ(mm.state(), State::OFF);
  run(mm, kBeat + 2 * kS - kTick, kBeat + 3 * kS);
  EXPECT_EQ(mm.state(), State::READY);
}

TEST(LostHeartbeat, ALostHeartbeatWinsOverTheFinish)
{
  // Braking after the finish line is still DRIVING, and so is the tick that
  // would report FINISHED.
  MissionCore mm(guarded("acceleration"));
  make_driving(mm);
  odom(mm, 0.0, 20.0);
  mm.tick(kReadyAt);
  odom(mm, kAccelFinishM, 20.0);
  const Tick tick = mm.tick(kReadyAt + kTick);
  EXPECT_EQ(tick.state, State::DRIVING);
  EXPECT_TRUE(tick.complete);
  odom(mm, kAccelFinishM + 20.0, 0.0);
  EXPECT_EQ(mm.tick(kReadyAt + 3 * kTick).state, State::EMERGENCY);
}

TEST(LostHeartbeat, ALostHeartbeatEndsAFinishThatWaitsForAFiniteSpeed)
{
  // A NaN speed at the finish holds DRIVING, so the heartbeat still counts.
  MissionCore mm(guarded("acceleration"));
  make_driving(mm);
  odom(mm, 0.0, 0.0);
  mm.tick(kReadyAt);
  odom(mm, kAccelFinishM, std::nan(""));
  const Tick tick = mm.tick(kReadyAt + kGap);
  EXPECT_EQ(tick.state, State::DRIVING);
  EXPECT_TRUE(tick.complete);
  EXPECT_EQ(mm.tick(kReadyAt + kGap + 1).state, State::EMERGENCY);
}

TEST(LostHeartbeat, FinishedDoesNotNeedTheHeartbeat)
{
  MissionCore mm(guarded("acceleration"));
  make_driving(mm);
  odom(mm, 0.0, 0.0);
  mm.tick(kReadyAt);
  odom(mm, kAccelFinishM, 0.0);
  EXPECT_EQ(mm.tick(kReadyAt).state, State::FINISHED);
  EXPECT_EQ(mm.tick(kReadyAt + 10 * kS).state, State::FINISHED);
}

TEST(LostHeartbeat, ASteadyHeartbeatDrivesOn)
{
  MissionCore mm(guarded());
  make_driving(mm);
  run(mm, kReadyAt, 100 * kS);
  EXPECT_EQ(mm.state(), State::DRIVING);
}

TEST(LostHeartbeat, WithoutTheParameterTheHeartbeatChangesNothing)
{
  MissionConfig config;
  config.auto_go = false;
  MissionCore mm(config);
  mm.on_centerline(1);
  EXPECT_EQ(mm.tick(0).state, State::READY);
  EXPECT_EQ(mm.tick(10 * kS).state, State::READY);
  mm.on_go(true);
  EXPECT_EQ(mm.tick(10 * kS).state, State::DRIVING);
  // One heartbeat, silence, one more, and a clock that goes back.
  mm.on_heartbeat(10 * kS);
  EXPECT_EQ(mm.tick(20 * kS).state, State::DRIVING);
  mm.on_heartbeat(20 * kS);
  EXPECT_EQ(mm.tick(20 * kS).state, State::DRIVING);
  EXPECT_EQ(mm.tick(0).state, State::DRIVING);
  EXPECT_FALSE(mm.safety_lost(0));
}

TEST(UndrivenMission, ManualAndEbsTestStayOffAndSaySoOnce)
{
  for (const std::string mission : {"manual", "ebs_test"}) {
    MissionConfig config;
    config.mission = mission;
    config.ready_hold_sec = 0.0;
    MissionCore mm(config);
    EXPECT_TRUE(mm.known_mission()) << mission;
    EXPECT_FALSE(mm.driven_mission()) << mission;
    // The line comes at once, not only when a path is there.
    EXPECT_EQ(
      texts(mm.tick(0)),
      (Texts{
        {Note::Level::INFO, "The " + mission + " mission commands no motion: staying in OFF"}}));
    mm.on_centerline(1);
    for (std::int64_t t = kTick; t < 20 * kS; t += kTick) {
      mm.on_go(true);
      const Tick tick = mm.tick(t);
      ASSERT_EQ(tick.state, State::OFF) << mission;
      ASSERT_FALSE(tick.complete) << mission;
      ASSERT_TRUE(tick.notes.empty()) << mission;
    }
  }
}

TEST(UndrivenMission, ManualIgnoresAnEmergencyAndAHeartbeat)
{
  MissionConfig config = guarded("manual");
  config.safety_settle_s = 0.0;
  MissionCore mm(config);
  mm.on_centerline(1);
  mm.on_heartbeat(0);
  mm.on_emergency(true);
  EXPECT_EQ(mm.tick(0).state, State::OFF);
}

TEST(UndrivenMission, EveryOtherMissionDrives)
{
  for (const char * mission : {"inspection", "acceleration", "skidpad", "autocross"}) {
    MissionConfig config;
    config.mission = mission;
    config.ready_hold_sec = 0.0;
    MissionCore mm(config);
    EXPECT_TRUE(mm.known_mission()) << mission;
    EXPECT_TRUE(mm.driven_mission()) << mission;
    mm.on_centerline(1);
    EXPECT_EQ(mm.tick(0).state, State::READY) << mission;
    EXPECT_EQ(mm.tick(0).state, State::DRIVING) << mission;
  }
}

}  // namespace
}  // namespace lhr_mission_manager
