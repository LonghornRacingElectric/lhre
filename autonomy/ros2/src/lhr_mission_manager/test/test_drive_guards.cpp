// What ends or prevents a drive besides an emergency: a safety heartbeat
// that stops, a path that goes away, a car that stands still, and a mission
// that commands no motion.
// test_drive_guards.py's cases, ported, so they also run under the sanitizers.
#include <gtest/gtest.h>

#include <cmath>
#include <cstdint>
#include <optional>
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
const std::int64_t kNoPath = std::llround(kNoPathS * kS);
constexpr std::int64_t kReadyAt = 2 * kS;
const std::int64_t kStand = std::llround(kStandstillS * kS);
const std::int64_t kPlannerChange = std::llround(kPlannerChangeS * kS);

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
  config.ready_hold_sec = 0.0;
  config.require_safety_heartbeat = true;
  config.safety_settle_s = 2.0;
  return config;
}

void odom(MissionCore & core, double x, double speed)
{
  core.on_odom(x, 0.0, 0.0, 0.0, 0.0, 1.0, speed, 0.0);
}

// Beat at 20 Hz and tick at 10 Hz, from after start to end.
void run(
  MissionCore & core, std::int64_t start, std::int64_t end,
  std::optional<double> speed = std::nullopt)
{
  for (std::int64_t t = start + kBeat; t <= end; t += kBeat) {
    core.on_heartbeat(t);
    if (speed) {
      odom(core, 0.0, *speed);
    }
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
  mm.on_select("autocross", lost + kTick - kPlannerChange);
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
  mm.on_select("autocross", kBeat - kPlannerChange);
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
  const std::int64_t finished =
    kReadyAt + std::llround(kFinishStillS * kS) + std::llround(kHeldS * kS);
  run(mm, kReadyAt, finished - kTick);
  EXPECT_EQ(mm.state(), State::DRIVING);
  run(mm, finished - kTick, finished);
  EXPECT_EQ(mm.state(), State::FINISHED);
  // The crew switches the stack off. The brake already holds the car.
  const Tick tick = mm.tick(finished + 600 * kS);
  EXPECT_EQ(tick.state, State::FINISHED);
  EXPECT_TRUE(tick.hold_brake);
}

TEST(LostHeartbeat, ALostHeartbeatWithTheBrakeOnKeepsItOn)
{
  // The brake is on, and FINISHED is half a second away. The run is not over.
  MissionCore mm(guarded("acceleration"));
  make_driving(mm);
  odom(mm, 0.0, 0.0);
  mm.tick(kReadyAt);
  odom(mm, kAccelFinishM, 0.0);
  const std::int64_t brake = kReadyAt + std::llround(kFinishStillS * kS);
  run(mm, kReadyAt, brake);
  ASSERT_TRUE(mm.hold_brake());
  const Tick tick = mm.tick(brake + kGap + 1);
  EXPECT_EQ(tick.state, State::EMERGENCY);
  EXPECT_TRUE(tick.hold_brake);
}

TEST(LostHeartbeat, ASteadyHeartbeatDrivesOn)
{
  MissionCore mm(guarded());
  make_driving(mm);
  run(mm, kReadyAt, 100 * kS, 5.0);
  EXPECT_EQ(mm.state(), State::DRIVING);
}

// READY at 0, with no hold and no heartbeat.
MissionCore ready(bool auto_go = false, double hold = 0.0)
{
  MissionConfig config;
  config.auto_go = auto_go;
  config.ready_hold_sec = hold;
  MissionCore core(config);
  core.on_centerline(1);
  EXPECT_EQ(core.tick(0).state, State::READY);
  return core;
}

TEST(NoPath, EndsReadyAfterHalfASecond)
{
  MissionCore mm = ready();
  mm.on_centerline(0);
  EXPECT_EQ(mm.tick(kTick).state, State::READY);
  EXPECT_EQ(mm.tick(kTick + kNoPath - 1).state, State::READY);
  const Tick tick = mm.tick(kTick + kNoPath);
  EXPECT_EQ(
    texts(tick),
    (Texts{{Note::Level::INFO, "No path in READY"}, {Note::Level::INFO, "State: READY -> OFF"}}));
  // The next path makes the car READY again, with a new half second.
  mm.on_centerline(1);
  EXPECT_EQ(mm.tick(10 * kS).state, State::READY);
  mm.on_centerline(0);
  EXPECT_EQ(mm.tick(10 * kS + kTick).state, State::READY);
}

TEST(NoPath, EmptyPathsBetweenGoodOnesDoNotEndReady)
{
  MissionCore mm = ready();
  for (std::int64_t t = kTick; t < 20 * kS; t += kTick) {
    mm.on_centerline((t / kTick) % 4 == 0 ? 1 : 0);
    ASSERT_EQ(mm.tick(t).state, State::READY) << t;
  }
}

TEST(NoPath, AGoWaitsForThePathAndIsLostWithReady)
{
  MissionCore mm = ready();
  mm.on_centerline(0);
  mm.on_go(true);
  EXPECT_EQ(mm.tick(kTick).state, State::READY);
  mm.on_centerline(1);
  EXPECT_EQ(mm.tick(2 * kTick).state, State::DRIVING);

  mm = ready();
  mm.on_centerline(0);
  mm.on_go(true);
  mm.tick(kTick);
  EXPECT_EQ(mm.tick(kTick + kNoPath).state, State::OFF);
  mm.on_centerline(1);
  for (std::int64_t t = kS; t < 5 * kS; t += kTick) {
    ASSERT_EQ(mm.tick(t).state, State::READY) << t;
  }
}

TEST(NoPath, AnEarlyGoDoesNotWaitForThePath)
{
  // The READY hold drops the go, also without a path.
  MissionCore mm = ready(false, 0.3);
  mm.on_centerline(0);
  mm.on_go(true);
  EXPECT_EQ(
    texts(mm.tick(kTick)),
    (Texts{{Note::Level::INFO, "Ignored a go: the READY hold is not over"}}));
  mm.on_centerline(1);
  EXPECT_EQ(mm.tick(4 * kTick).state, State::READY);
}

TEST(NoPath, AutoGoWaitsForThePath)
{
  MissionCore mm = ready(true, 0.3);
  mm.on_centerline(0);
  EXPECT_EQ(mm.tick(3 * kTick).state, State::READY);
  mm.on_centerline(1);
  EXPECT_EQ(mm.tick(4 * kTick).state, State::DRIVING);
}

TEST(NoPath, DrivingGoesOn)
{
  // pure_pursuit brakes on an empty path. The 30 s standstill ends the drive.
  MissionCore mm = ready();
  mm.on_go(true);
  mm.tick(0);
  mm.on_centerline(0);
  for (std::int64_t t = kTick; t < 5 * kS; t += kTick) {
    ASSERT_EQ(mm.tick(t).state, State::DRIVING) << t;
  }
}

TEST(LostHeartbeat, WithoutTheParameterTheHeartbeatChangesNothing)
{
  MissionCore mm{MissionConfig{}};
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

// DRIVING begins at 0, and the car stands still.
MissionCore still(std::string mission = "autocross")
{
  MissionConfig config;
  config.mission = std::move(mission);
  config.ready_hold_sec = 0.0;
  MissionCore core(config);
  core.on_centerline(1);
  core.tick(0);
  core.on_go(true);
  EXPECT_EQ(core.tick(0).state, State::DRIVING);
  return core;
}

TEST(Standstill, ThirtySecondsEndTheDrive)
{
  // The rules give the car 30 s to start after the go (DD.3.2.4) and to
  // continue after a stop (DD.3.3.1). After that it must not start by itself.
  EXPECT_EQ(kStandstillS, 30.0);
  MissionCore mm = still();
  EXPECT_EQ(mm.tick(kStand - 1).state, State::DRIVING);
  const Tick tick = mm.tick(kStand);
  EXPECT_EQ(
    texts(tick), (Texts{
                   {Note::Level::ERROR, "No motion for 30 s in DRIVING"},
                   {Note::Level::INFO, "State: DRIVING -> EMERGENCY"}}));
  EXPECT_EQ(tick.state, State::EMERGENCY);
  EXPECT_FALSE(tick.complete);
  // The path comes back, and somebody sends a go.
  for (int k = 1; k <= 100; ++k) {
    mm.on_centerline(5);
    mm.on_go(true);
    ASSERT_EQ(mm.tick(kStand + k * kTick).state, State::EMERGENCY) << k;
  }
  mm.on_reset(true);
  EXPECT_EQ(mm.tick(kStand + 101 * kTick).state, State::OFF);
}

TEST(Standstill, AShortStopDoesNotEndTheDrive)
{
  // The limit counts one stop, not the sum of several.
  MissionCore mm = still();
  std::int64_t start = 0;
  for (int stop = 0; stop < 4; ++stop) {
    for (std::int64_t t = start + kTick; t < start + kStand; t += kTick) {
      odom(mm, 0.0, 0.0);
      ASSERT_EQ(mm.tick(t).state, State::DRIVING) << t;
    }
    start += kStand - kTick;
    odom(mm, 0.0, 5.0);
    ASSERT_EQ(mm.tick(start).state, State::DRIVING);
  }
  EXPECT_EQ(mm.tick(start + kStand - 1).state, State::DRIVING);
  EXPECT_EQ(mm.tick(start + kStand).state, State::EMERGENCY);
}

TEST(Standstill, ASlowCarDoesNotStandStill)
{
  // The limit of the finish too: at 0.5 m/s the car moves, and below it stands.
  for (const double speed : {kStoppedMps, kStoppedMps - 1e-9}) {
    MissionCore mm = still();
    for (std::int64_t t = kTick; t <= kStand; t += kTick) {
      odom(mm, 0.0, speed);
      mm.tick(t);
    }
    EXPECT_EQ(mm.state(), speed < kStoppedMps ? State::EMERGENCY : State::DRIVING);
  }
}

TEST(Standstill, MotionBetweenTwoTicksCounts)
{
  MissionCore mm = still();
  odom(mm, 0.0, 5.0);
  odom(mm, 0.0, 0.0);
  mm.tick(kStand - kTick);
  EXPECT_EQ(mm.tick(kStand).state, State::DRIVING);
  EXPECT_EQ(mm.tick(2 * kStand - kTick).state, State::EMERGENCY);
}

TEST(Standstill, MotionBeforeDrivingDoesNotCount)
{
  // Someone pushes the car to its place in READY.
  MissionConfig config;
  config.ready_hold_sec = 0.0;
  MissionCore mm(config);
  mm.on_centerline(1);
  mm.tick(0);
  odom(mm, 0.0, 1.0);
  mm.on_go(true);
  mm.tick(0);
  EXPECT_EQ(mm.tick(kStand - 1).state, State::DRIVING);
  EXPECT_EQ(mm.tick(kStand).state, State::EMERGENCY);
}

TEST(Standstill, SilentOdometryIsNoMotion)
{
  // The last speed was 5 m/s. Nothing shows that the car still moves, and
  // pure_pursuit would drive on when the odometry comes back.
  MissionCore mm = still();
  odom(mm, 0.0, 5.0);
  mm.tick(kTick);
  EXPECT_EQ(mm.tick(kTick + kStand - 1).state, State::DRIVING);
  EXPECT_EQ(mm.tick(kTick + kStand).state, State::EMERGENCY);
}

TEST(Standstill, AnUnknownSpeedCountsAsMotionOnlyWithAGoodPose)
{
  // pure_pursuit drives on the pose alone, so this car can be on its way.
  for (const double x : {0.0, std::nan("")}) {
    MissionCore mm = still();
    for (std::int64_t t = kTick; t <= kStand; t += kTick) {
      odom(mm, x, std::nan(""));
      mm.tick(t);
    }
    EXPECT_EQ(mm.state(), std::isnan(x) ? State::EMERGENCY : State::DRIVING);
  }
}

TEST(Standstill, AFinishedMissionWins)
{
  MissionCore mm = still("acceleration");
  odom(mm, 0.0, 0.0);
  mm.tick(0);
  odom(mm, kAccelFinishM, 0.0);
  // The car stood for 30 s, and the last pose is over the line: no emergency.
  const Tick tick = mm.tick(kStand);
  EXPECT_EQ(tick.state, State::DRIVING);
  EXPECT_TRUE(tick.hold_brake);
  EXPECT_EQ(mm.tick(kStand + std::llround(kHeldS * kS)).state, State::FINISHED);
}

TEST(Standstill, AFinishThatNeverSeesTheStopEndsAfter30Seconds)
{
  // The odometry died while the car braked, so FINISHED has no proof.
  MissionCore mm = still("acceleration");
  odom(mm, 0.0, 0.0);
  mm.tick(0);
  odom(mm, kAccelFinishM, 20.0);
  const Tick tick = mm.tick(kTick);
  EXPECT_EQ(tick.state, State::DRIVING);
  EXPECT_TRUE(tick.complete);
  EXPECT_EQ(mm.tick(kTick + kStand - 1).state, State::DRIVING);
  EXPECT_EQ(mm.tick(kTick + kStand).state, State::EMERGENCY);
}

TEST(Standstill, AnEmergencyAndAStandstillAreOneTrip)
{
  MissionCore mm = still();
  mm.on_emergency(true);
  EXPECT_EQ(texts(mm.tick(kStand)), (Texts{{Note::Level::INFO, "State: DRIVING -> EMERGENCY"}}));
}

TEST(Standstill, TheNextDriveHasItsOwn30Seconds)
{
  MissionCore mm = still();
  ASSERT_EQ(mm.tick(kStand).state, State::EMERGENCY);
  mm.on_reset(true);
  mm.tick(kStand);
  mm.on_select("autocross", kStand - kPlannerChange);
  mm.on_centerline(1);
  mm.tick(kStand);
  mm.on_go(true);
  EXPECT_EQ(mm.tick(2 * kStand).state, State::DRIVING);
  EXPECT_EQ(mm.tick(3 * kStand - 1).state, State::DRIVING);
  EXPECT_EQ(mm.tick(3 * kStand).state, State::EMERGENCY);
}

TEST(Standstill, ReadyMayLastLonger)
{
  MissionCore mm{MissionConfig{}};
  mm.on_centerline(1);
  mm.tick(0);
  EXPECT_EQ(mm.tick(10 * kStand).state, State::READY);
}

TEST(UndrivenMission, StaysOffAndSaysSoOnce)
{
  for (const std::string mission : {"manual", "ebs_test", "inspection"}) {
    MissionConfig config;
    config.mission = mission;
    config.auto_go = true;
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
  for (const char * mission : {"acceleration", "skidpad", "autocross"}) {
    MissionConfig config;
    config.mission = mission;
    config.auto_go = true;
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
