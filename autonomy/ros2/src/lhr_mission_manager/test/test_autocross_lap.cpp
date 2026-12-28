// AutocrossLap: the end of a lap found from odometry, on courses built from
// straights and arcs. A dead-reckoned pose drives them, with the gyro bias
// and the wheel scale error that the EKF would integrate. Each limit in
// autocross_lap.hpp has a case here that fails without it.
#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <limits>
#include <numbers>
#include <optional>
#include <random>
#include <stdexcept>
#include <string>
#include <vector>

#include "lhr_mission_manager/autocross_lap.hpp"

namespace lhr_mission_manager
{
namespace
{

using End = AutocrossLap::End;

constexpr double kPi = std::numbers::pi;
constexpr double kStepM = 0.1;     // 5 m/s at 50 Hz
constexpr double kSpeedMps = 5.0;  // the gate's v_max
constexpr double kHairpinM = 4.5;  // half of the 9 m minimum turning diameter
// base_link goes this far past its start pose until the front wheels are on
// the line, and this far more until the car stands at least (5 m/s, 3 m/s^2).
constexpr double kStagedM = 6.0;
constexpr double kShortestStopM = 4.0;
constexpr double kStopZoneM = 30.0;

// One piece of a course: a straight, or an arc to the left (turn > 0) or to
// the right.
struct Piece
{
  double length = 0.0;
  double turn = 0.0;
};
Piece straight(double length) { return {length, 0.0}; }
Piece arc(double radius, double turn) { return {radius * std::abs(turn), turn}; }

// The poses along the pieces, kStepM apart, from (0, 0) heading along x.
std::vector<Pose> course(const std::vector<Piece> & pieces)
{
  std::vector<Pose> poses{{}};
  for (const auto & piece : pieces) {
    const int steps = std::max(1, static_cast<int>(std::lround(piece.length / kStepM)));
    const double ds = piece.length / steps;
    const double turn = piece.turn / steps;
    // The chord of the arc, which is what odometry moves by.
    const double chord = turn == 0.0 ? ds : 2.0 * ds / turn * std::sin(turn / 2.0);
    for (int i = 0; i < steps; ++i) {
      const Pose & last = poses.back();
      const double heading = last.yaw + turn / 2.0;
      poses.push_back(
        {last.x + chord * std::cos(heading), last.y + chord * std::sin(heading),
         wrap(last.yaw + turn)});
    }
  }
  return poses;
}

// A closed course as laps end to end, without the pose they share.
std::vector<Pose> laps(const std::vector<Piece> & pieces, int count)
{
  const auto lap = course(pieces);
  EXPECT_NEAR(lap.back().x, 0.0, 1e-6) << "the course does not close";
  EXPECT_NEAR(lap.back().y, 0.0, 1e-6) << "the course does not close";
  EXPECT_NEAR(wrap(lap.back().yaw), 0.0, 1e-6) << "the course does not close";
  std::vector<Pose> poses{lap.front()};
  for (int i = 0; i < count; ++i) {
    poses.insert(poses.end(), lap.begin() + 1, lap.end());
  }
  return poses;
}

double length(const std::vector<Piece> & pieces)
{
  double total = 0.0;
  for (const auto & piece : pieces) {
    total += piece.length;
  }
  return total;
}

// The same course driven the other way round.
std::vector<Piece> mirrored(std::vector<Piece> pieces)
{
  for (auto & piece : pieces) {
    piece.turn = -piece.turn;
  }
  return pieces;
}

// What an estimator that only integrates speed and yaw rate makes of the
// poses, with a gyro bias in rad/s and a wheel scale error.
std::vector<Pose> dead_reckoned(const std::vector<Pose> & truth, double bias, double scale)
{
  std::vector<Pose> poses{truth.front()};
  for (std::size_t i = 1; i < truth.size(); ++i) {
    const Pose & a = truth[i - 1];
    const Pose & b = truth[i];
    const double step = std::hypot(b.x - a.x, b.y - a.y);
    const double turn = wrap(b.yaw - a.yaw) + bias * step / kSpeedMps;
    const Pose & last = poses.back();
    const double heading = last.yaw + turn / 2.0;
    poses.push_back(
      {last.x + scale * step * std::cos(heading), last.y + scale * step * std::sin(heading),
       wrap(last.yaw + turn)});
  }
  return poses;
}

struct Finish
{
  std::optional<End> end;
  std::size_t index = 0;
  double travel = 0.0;
};

// Feed the poses until the lap ends.
Finish drive(AutocrossLap & lap, const std::vector<Pose> & poses)
{
  for (std::size_t i = 0; i < poses.size(); ++i) {
    if (const auto end = lap.update(poses[i])) {
      return {end, i, lap.travel()};
    }
  }
  return {};
}

Finish drive(const std::vector<Pose> & poses)
{
  AutocrossLap lap;
  return drive(lap, poses);
}

// The course is driven at kStepM per pose, so the index is a distance.
double past_start(const Finish & finish, const std::vector<Piece> & pieces)
{
  return static_cast<double>(finish.index) * kStepM - length(pieces);
}

// ----- Courses -----

// Two straights and two arcs, started in the middle of a straight.
std::vector<Piece> stadium(double straight_m, double radius)
{
  return {
    straight(straight_m / 2.0), arc(radius, kPi), straight(straight_m), arc(radius, kPi),
    straight(straight_m / 2.0)};
}

// The start lane, then a lane back and a lane in the start direction, 9 m and
// 18 m to the left: both cross the finish line inside the window.
std::vector<Piece> switchbacks()
{
  return {straight(30.0), arc(kHairpinM, kPi),  straight(40.0), arc(kHairpinM, -kPi),
          straight(40.0), arc(11.0, kPi),       straight(70.0), arc(10.0, kPi / 2.0),
          straight(20.0), arc(10.0, kPi / 2.0), straight(40.0)};
}

// A course that winds inwards: one lane crosses the finish line in the start
// direction after a full turn, 35 m to the left.
std::vector<Piece> spiral()
{
  return {straight(40.0),  arc(10.0, kPi / 2.0), straight(50.0), arc(10.0, kPi / 2.0),
          straight(100.0), arc(10.0, kPi / 2.0), straight(15.0), arc(10.0, kPi / 2.0),
          straight(75.0),  arc(7.5, -kPi),       straight(75.0), arc(10.0, kPi),
          straight(60.0)};
}

// 497 m, close to the longest lap that the rules allow, in two long lanes,
// started near the end of one. A gyro bias moves the end of the lap sideways
// the most here, because the whole course is on one side of the start.
std::vector<Piece> longest()
{
  return {straight(20.0), arc(9.0, kPi), straight(220.0), arc(9.0, kPi), straight(200.0)};
}

// ----- The lap ends -----

TEST(AutocrossLap, EndsJustPastTheFinishLineInEitherDirection)
{
  for (const auto & pieces : {stadium(60.0, 10.0), mirrored(stadium(60.0, 10.0))}) {
    AutocrossLap lap;
    const auto finish = drive(lap, laps(pieces, 2));
    EXPECT_EQ(finish.end, End::FINISH);
    EXPECT_GE(past_start(finish, pieces), kAutocrossFinishM - 0.01);
    EXPECT_LE(past_start(finish, pieces), kAutocrossFinishM + 3.0 * kStepM);
    EXPECT_NEAR(lap.travel(), length(pieces) + kAutocrossFinishM, 3.0 * kStepM);
    EXPECT_NEAR(std::abs(lap.turn()), 2.0 * kPi, 1e-6);
    EXPECT_NEAR(lap.place().y, 0.0, 1e-6);
  }
}

TEST(AutocrossLap, EndsOnceAndKeepsTheEnd)
{
  AutocrossLap lap;
  const auto poses = laps(stadium(60.0, 10.0), 3);
  int ends = 0;
  for (const auto & pose : poses) {
    ends += lap.update(pose).has_value() ? 1 : 0;
  }
  EXPECT_EQ(ends, 1);
  EXPECT_EQ(lap.end(), End::FINISH);
}

TEST(AutocrossLap, TheFinishIsWhereItsParameterSays)
{
  const auto pieces = stadium(60.0, 10.0);
  for (const double finish_m : {0.0, 6.0, 20.0, kAutocrossFinishLimitM}) {
    AutocrossLap lap(finish_m);
    const auto finish = drive(lap, laps(pieces, 2));
    EXPECT_EQ(finish.end, End::FINISH);
    EXPECT_NEAR(past_start(finish, pieces), finish_m, 3.0 * kStepM);
  }
}

TEST(AutocrossLap, RefusesAFinishThatTheCarCannotStopAfter)
{
  for (const double finish_m :
       {-0.1, kAutocrossFinishLimitM + 0.1, std::numeric_limits<double>::infinity(),
        std::numeric_limits<double>::quiet_NaN()}) {
    EXPECT_THROW(AutocrossLap{finish_m}, std::invalid_argument) << finish_m;
  }
}

TEST(AutocrossLap, AStartThatIsNotOnTheCourseMovesOnlyALittle)
{
  // Staged up to 3 m along, 1 m beside and 10 degrees off the course.
  const auto pieces = stadium(60.0, 10.0);
  for (const double along : {-3.0, 0.0, 3.0}) {
    for (const double beside : {-1.0, 1.0}) {
      for (const double yaw : {-kPi / 18.0, kPi / 18.0}) {
        auto poses = laps(pieces, 2);
        poses.front() = {along, beside, yaw};
        const auto finish = drive(poses);
        EXPECT_EQ(finish.end, End::FINISH);
        EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM + along, 1.0);
      }
    }
  }
}

TEST(AutocrossLap, EndsBesideAHairpinAtTheStart)
{
  // The last hairpin ends 1 m before the start and the next one begins 11 m
  // after it. The lane back is 9 m to the left. The lap is only 52 m long, so
  // this also shows that a minimum distance does not lose the end of a lap.
  const std::vector<Piece> pieces = {
    straight(11.0), arc(kHairpinM, kPi), straight(12.0), arc(kHairpinM, kPi), straight(1.0)};
  const auto finish = drive(laps(pieces, 2));
  EXPECT_EQ(finish.end, End::FINISH);
  EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM, 3.0 * kStepM);
}

// ----- Lanes near the start -----

TEST(AutocrossLap, ALaneBackBesideTheStartIsNotTheFinish)
{
  // The lane back is 9 m away, the closest that a hairpin allows, and passes
  // the finish line after 100 m, so only its direction tells it apart.
  for (const auto & pieces : {stadium(100.0, kHairpinM), mirrored(stadium(100.0, kHairpinM))}) {
    const auto finish = drive(laps(pieces, 2));
    EXPECT_EQ(finish.end, End::FINISH);
    EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM, 3.0 * kStepM);
  }
}

TEST(AutocrossLap, ALaneInTheStartDirectionIsNotTheFinishWithoutAFullTurn)
{
  // The third lane runs in the start direction, inside the window. The car
  // turned left and then right to get there, so it turned through nothing.
  for (const auto & pieces : {switchbacks(), mirrored(switchbacks())}) {
    const auto finish = drive(laps(pieces, 2));
    EXPECT_EQ(finish.end, End::FINISH);
    EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM, 3.0 * kStepM);
  }
}

TEST(AutocrossLap, ALaneInTheStartDirectionFarBesideTheStartIsNotTheFinish)
{
  // This lane comes after a full turn, so only the window tells it apart.
  for (const auto & pieces : {spiral(), mirrored(spiral())}) {
    const auto finish = drive(laps(pieces, 2));
    EXPECT_EQ(finish.end, End::FINISH);
    EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM, 3.0 * kStepM);
  }
}

TEST(AutocrossLap, ALaneAcrossTheFinishIsNotTheFinish)
{
  // After 270 degrees a lane comes in from the left, square to the start lane
  // and 15 m ahead of the start. It turns back 9 m beside the start lane.
  const std::vector<Piece> pieces = {
    straight(80.0), arc(10.0, kPi / 2.0), straight(30.0), arc(10.0, kPi / 2.0),
    straight(55.0), arc(10.0, kPi / 2.0), straight(21.0), arc(10.0, -kPi / 2.0),
    straight(15.0), arc(kHairpinM, kPi),  straight(10.0)};
  for (const auto & course : {pieces, mirrored(pieces)}) {
    const auto finish = drive(laps(course, 2));
    EXPECT_EQ(finish.end, End::FINISH);
    EXPECT_NEAR(past_start(finish, course), kAutocrossFinishM, 3.0 * kStepM);
  }
}

TEST(AutocrossLap, ALaneFarAheadOfTheStartIsNotTheFinish)
{
  // The course turns once round before it comes back: a pose far past the
  // line, in the start direction, that did not cross the line.
  AutocrossLap lap;
  const auto poses = course(
    {straight(80.0), arc(10.0, kPi / 2.0), arc(10.0, kPi / 2.0), arc(10.0, kPi), straight(30.0)});
  EXPECT_FALSE(drive(lap, poses).end);
  EXPECT_NEAR(lap.turn(), 2.0 * kPi, 1e-6);
  EXPECT_GT(lap.travel(), AutocrossLap::kMinTravelM);
  EXPECT_LT(std::abs(lap.place().y), AutocrossLap::kHalfWidthM);
}

TEST(AutocrossLap, ATurnOnTheSpotAtTheStartIsNotALap)
{
  // Everything is right at the finish line but the 38 m that it took.
  AutocrossLap lap;
  const auto poses = course({arc(kHairpinM, 2.0 * kPi), straight(15.0)});
  EXPECT_FALSE(drive(lap, poses).end);
  EXPECT_NEAR(lap.turn(), 2.0 * kPi, 1e-6);
  EXPECT_LT(lap.travel(), AutocrossLap::kMinTravelM);
}

// ----- Drift, gaps and jumps of the pose -----

TEST(AutocrossLap, EndsInsideTheStopZoneWithADriftedPose)
{
  const auto pieces = longest();
  const auto truth = laps(pieces, 2);
  double widest = 0.0;
  for (const double bias : {-0.002, -0.001, 0.0, 0.001, 0.002}) {
    for (const double scale : {0.97, 1.0, 1.03}) {
      AutocrossLap lap;
      const auto finish = drive(lap, dead_reckoned(truth, bias, scale));
      SCOPED_TRACE("bias " + std::to_string(bias) + " scale " + std::to_string(scale));
      ASSERT_EQ(finish.end, End::FINISH);
      // The front wheels are past the line when the car stands, and the car
      // has room to stop in at 8 m/s and 2 m/s^2 too (16 m).
      EXPECT_GE(past_start(finish, pieces), kStagedM - kShortestStopM);
      EXPECT_LE(past_start(finish, pieces), kStagedM + kStopZoneM - 16.0);
      widest = std::max(widest, std::abs(lap.place().y));
    }
  }
  // The pose was metres beside the start, or this showed nothing.
  EXPECT_GT(widest, 18.0);
}

TEST(AutocrossLap, StopsAfterTheLongestLapWhenThePoseMissesTheWindow)
{
  // 1 deg/s of bias, the Mid-360 at rest: the pose is far away after a lap.
  AutocrossLap lap;
  const auto finish = drive(lap, dead_reckoned(laps(longest(), 3), kPi / 180.0, 1.0));
  EXPECT_EQ(finish.end, End::NO_FINISH);
  EXPECT_NEAR(finish.travel, AutocrossLap::kMaxTravelM, 3.0 * kStepM);
}

TEST(AutocrossLap, ALongLegalLapIsNeverCutShort)
{
  // 497 m read as 547 m by wheels that turn 10% too much.
  const auto pieces = longest();
  const auto finish = drive(dead_reckoned(laps(pieces, 2), 0.0, 1.1));
  EXPECT_EQ(finish.end, End::FINISH);
  EXPECT_GT(finish.travel, 540.0);
}

TEST(AutocrossLap, AGapInTheOdometryOverTheFinishStillEnds)
{
  // No pose from 3 m before the line to 12 m after it: past the zone where
  // the end counts, in one step.
  const auto pieces = stadium(60.0, 10.0);
  const auto poses = laps(pieces, 2);
  AutocrossLap lap;
  std::optional<End> end;
  double place = 0.0;
  for (std::size_t i = 0; i < poses.size() && !end; ++i) {
    place = static_cast<double>(i) * kStepM - length(pieces);
    if (place > kAutocrossFinishM - 3.0 && place < kAutocrossFinishM + 12.0) {
      continue;
    }
    end = lap.update(poses[i]);
  }
  EXPECT_EQ(end, End::FINISH);
  EXPECT_NEAR(place, kAutocrossFinishM + 12.0, 3.0 * kStepM);
}

TEST(AutocrossLap, AJumpOfThePoseIsNotTravel)
{
  // One sample a kilometre ahead, as a glitch gives, at the start of the lap.
  const auto pieces = stadium(60.0, 10.0);
  auto poses = laps(pieces, 2);
  poses[100].x += 1000.0;
  const auto finish = drive(poses);
  EXPECT_EQ(finish.end, End::FINISH);
  EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM, 3.0 * kStepM);
}

TEST(AutocrossLap, AJumpOfThePoseOverTheLineIsNotTheFinish)
{
  // The same glitch on the last straight, where everything but the place
  // already agrees: 20 m before the start, and once more in the zone where
  // the end counts.
  const auto pieces = stadium(60.0, 10.0);
  const auto before = static_cast<std::size_t>(std::lround((length(pieces) - 20.0) / kStepM));
  for (const double jump : {1000.0, 35.0}) {
    auto poses = laps(pieces, 2);
    poses[before].x += jump;
    const auto finish = drive(poses);
    EXPECT_EQ(finish.end, End::FINISH);
    EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM, 3.0 * kStepM) << jump;
  }
}

TEST(AutocrossLap, ASmallCorrectionOfThePoseMidLapStillEnds)
{
  // From half way round, the pose is 4 m and 5 degrees off for good.
  const auto pieces = stadium(60.0, 10.0);
  auto poses = laps(pieces, 2);
  for (std::size_t i = poses.size() / 4; i < poses.size(); ++i) {
    poses[i] = {poses[i].x - 3.0, poses[i].y + 3.0, wrap(poses[i].yaw + kPi / 36.0)};
  }
  const auto finish = drive(poses);
  EXPECT_EQ(finish.end, End::FINISH);
  EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM + 3.0, 3.0 * kStepM);
}

// ----- Standing still and driving backwards -----

TEST(AutocrossLap, ACarThatStandsOnTheLineDrivesNoLap)
{
  // Ten minutes at the start, then ten on the finish line, with a pose that
  // moves up to 5 cm and 1 degree each way.
  std::mt19937 random(1);
  const auto noise = [&random](double limit) {
    return limit * (2.0 * static_cast<double>(random()) / std::mt19937::max() - 1.0);
  };
  AutocrossLap lap;
  for (const double ahead : {0.0, kAutocrossFinishM}) {
    for (int i = 0; i < 30000; ++i) {
      EXPECT_FALSE(lap.update({ahead + noise(0.05), noise(0.05), noise(kPi / 180.0)}));
    }
  }
  EXPECT_LT(std::abs(lap.travel()), 1.0);
}

TEST(AutocrossLap, DrivingBackIsNegativeTravel)
{
  // Back and forth over the line, 200 m each way in all.
  AutocrossLap lap;
  for (int k = 0; k < 10; ++k) {
    for (int i = 0; i <= 400; ++i) {
      const double x = 20.0 - std::abs(200 - i) * kStepM;
      EXPECT_FALSE(lap.update({x, 0.0, 0.0}));
    }
  }
  EXPECT_NEAR(lap.travel(), 0.0, 1e-6);
}

TEST(AutocrossLap, ALapDrivenBackwardsNeverFinishes)
{
  // The poses in reverse, with the car still facing the course direction. It
  // turns through a full turn and comes back over the line.
  auto poses = laps(stadium(60.0, 10.0), 4);
  std::ranges::reverse(poses);
  AutocrossLap lap;
  EXPECT_FALSE(drive(lap, poses).end);
  EXPECT_LT(lap.travel(), -AutocrossLap::kMaxTravelM);
}

// ----- The cones of the start -----

using Cones = std::vector<StartCones::Point>;

// The four large cones before and after the line of a start at a pose.
void add_line(Cones & cones, const Pose & at)
{
  for (const double x : {5.0, 7.0}) {
    for (const double y : {-2.8, 2.8}) {
      const double c = std::cos(at.yaw);
      const double s = std::sin(at.yaw);
      cones.push_back({at.x + c * x - s * y, at.y + s * x + c * y});
    }
  }
}

// A cone on each side of the lap for each 4 m.
Cones rows(const std::vector<Piece> & pieces)
{
  const auto lap = course(pieces);
  Cones cones;
  for (std::size_t i = 20; i < lap.size(); i += static_cast<std::size_t>(4.0 / kStepM)) {
    for (const double y : {-1.8, 1.8}) {
      cones.push_back({lap[i].x - y * std::sin(lap[i].yaw), lap[i].y + y * std::cos(lap[i].yaw)});
    }
  }
  return cones;
}

Cones with_line(const std::vector<Piece> & pieces)
{
  auto cones = rows(pieces);
  add_line(cones, {});
  return cones;
}

// The fresh cones of the map at a true pose, in the frame of the estimate. The
// map keeps the cones that the car passed.
Cones map_from(const Cones & world, const Pose & truth, const Pose & estimate)
{
  Cones map;
  for (const auto & cone : world) {
    const Pose seen = to_layout({cone[0], cone[1], 0.0}, truth);
    if (std::hypot(seen.x, seen.y) < 20.0) {
      const double c = std::cos(estimate.yaw);
      const double s = std::sin(estimate.yaw);
      map.push_back({estimate.x + c * seen.x - s * seen.y, estimate.y + s * seen.x + c * seen.y});
    }
  }
  return map;
}

struct Seen
{
  std::size_t from = 0;  // the poses with a cone map after the first 20 m
  std::size_t to = std::numeric_limits<std::size_t>::max();
  std::size_t learn_from = 0;  // the first pose with a cone map
  double shake = 0.0;          // each second map is this far ahead
};

// Two laps with a cone map at 10 Hz, as the core gets them.
Finish drive(
  AutocrossLap & lap, const std::vector<Pose> & truth, const std::vector<Pose> & estimate,
  const Cones & world, const Seen & end = {})
{
  const auto learned = static_cast<std::size_t>(20.0 / kStepM);
  for (std::size_t i = 0; i < truth.size(); ++i) {
    if (const auto done = lap.update(estimate[i])) {
      return {done, i, lap.travel()};
    }
    if (i % 5 == 0 && i >= end.learn_from && (i < learned || (i >= end.from && i <= end.to))) {
      Pose from = truth[i];
      if (i >= learned && i % 10 == 0) {
        from.x += end.shake;
      }
      lap.see(map_from(world, from, estimate[i]));
    }
  }
  return {};
}

// 183 m and 497 m.
const std::vector<std::vector<Piece>> & lengths()
{
  static const std::vector<std::vector<Piece>> kCourses = {stadium(60.0, 10.0), longest()};
  return kCourses;
}

std::size_t index_at(const std::vector<Piece> & pieces, double past_start_m)
{
  return static_cast<std::size_t>(std::lround((length(pieces) + past_start_m) / kStepM));
}

TEST(AutocrossLapCones, PutADriftedFinishBack)
{
  double worst_without = 0.0;
  for (const auto & pieces : lengths()) {
    const auto truth = laps(pieces, 2);
    for (const double bias : {-0.005, -0.002, 0.0, 0.002, 0.005}) {
      for (const double scale : {0.98, 1.0, 1.02}) {
        SCOPED_TRACE(
          testing::Message() << length(pieces) << " m, bias " << bias << ", scale " << scale);
        const auto estimate = dead_reckoned(truth, bias, scale);
        AutocrossLap lap;
        const auto finish = drive(lap, truth, estimate, with_line(pieces));
        ASSERT_EQ(finish.end, End::FINISH);
        EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM, 1.0);
        EXPECT_TRUE(lap.correction());
        const auto without = drive(estimate);
        worst_without = std::max(
          worst_without, without.end == End::FINISH
                           ? std::abs(past_start(without, pieces) - kAutocrossFinishM)
                           : AutocrossLap::kMaxTravelM);
      }
    }
  }
  // The odometry alone finds no finish on one of them, or this showed nothing.
  EXPECT_EQ(worst_without, AutocrossLap::kMaxTravelM);
}

TEST(AutocrossLapCones, AMissingOrAFalseConeAtTheLineIsNoProblem)
{
  const auto pieces = longest();
  const auto truth = laps(pieces, 2);
  const auto estimate = dead_reckoned(truth, 0.004, 1.0);
  for (const bool missing : {true, false}) {
    auto world = with_line(pieces);
    if (missing) {
      world.pop_back();
    } else {
      world.push_back({6.0, 3.8});
    }
    AutocrossLap lap;
    const auto finish = drive(lap, truth, estimate, world);
    EXPECT_EQ(finish.end, End::FINISH);
    EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM, 1.0);
  }
}

TEST(AutocrossLapCones, NoConesIsTheFinishOfTheOdometry)
{
  const auto pieces = longest();
  const auto truth = laps(pieces, 2);
  for (const double bias : {0.0, 0.002}) {
    const auto estimate = dead_reckoned(truth, bias, 1.0);
    AutocrossLap lap;
    const auto finish = drive(lap, truth, estimate, {});
    EXPECT_EQ(finish.end, End::FINISH);
    EXPECT_EQ(finish.index, drive(estimate).index);
    EXPECT_FALSE(lap.correction());
  }
}

TEST(AutocrossLapCones, AnEvenRowDoesNotMoveTheFinish)
{
  // Without the large cones, all straights look like the start.
  const auto pieces = stadium(100.0, 10.0);
  const auto truth = laps(pieces, 2);
  for (const double bias : {-0.002, 0.0, 0.002}) {
    const auto estimate = dead_reckoned(truth, bias, 1.0);
    AutocrossLap lap;
    const auto finish = drive(lap, truth, estimate, rows(pieces));
    EXPECT_EQ(finish.end, End::FINISH);
    EXPECT_EQ(finish.index, drive(estimate).index);
    EXPECT_FALSE(lap.correction());
  }
}

TEST(AutocrossLapCones, ASecondLineOnTheCourseDoesNotEndTheLap)
{
  // The same four cones in the middle of the other straight.
  const auto pieces = stadium(100.0, 10.0);
  const auto truth = laps(pieces, 2);
  auto world = with_line(pieces);
  add_line(world, course(pieces)[index_at({}, length(pieces) / 2.0)]);
  for (const double bias : {-0.004, 0.0, 0.004}) {
    AutocrossLap lap;
    const auto finish = drive(lap, truth, dead_reckoned(truth, bias, 1.0), world);
    EXPECT_EQ(finish.end, End::FINISH);
    EXPECT_GT(past_start(finish, pieces), 0.0) << bias;
  }
}

TEST(AutocrossLapCones, TheCarLooksForTheConesOnlyALittlePastTheLine)
{
  // The car knows the start, but the cones never come back.
  const auto pieces = stadium(60.0, 10.0);
  const auto truth = laps(pieces, 2);
  AutocrossLap lap;
  const auto finish = drive(lap, truth, truth, with_line(pieces), {truth.size(), truth.size()});
  EXPECT_EQ(finish.end, End::FINISH);
  EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM + AutocrossLap::kSearchM, 3.0 * kStepM);
  // It still stops at 8 m/s and 2 m/s^2 (16 m) in the 30 m after the line.
  EXPECT_LE(kAutocrossFinishM + AutocrossLap::kSearchM + 16.0, kStagedM + kStopZoneM + 1e-9);
  // Never past the last finish that the parameter allows.
  AutocrossLap late(kAutocrossFinishLimitM - 4.0);
  const auto last = drive(late, truth, truth, with_line(pieces), {truth.size(), truth.size()});
  EXPECT_EQ(last.end, End::FINISH);
  EXPECT_NEAR(past_start(last, pieces), kAutocrossFinishLimitM, 3.0 * kStepM);
}

TEST(AutocrossLapCones, AFinishOfTheOdometryThatIsTooEarlyWaitsForTheCones)
{
  // The odometry ends the lap 7 m too early. The maps with the cones come after that.
  const auto pieces = stadium(60.0, 20.0);
  const auto truth = laps(pieces, 2);
  const auto estimate = dead_reckoned(truth, 0.009, 1.0);
  ASSERT_LT(past_start(drive(estimate), pieces), 3.5);
  AutocrossLap lap;
  const auto finish =
    drive(lap, truth, estimate, with_line(pieces), {index_at(pieces, 3.5), truth.size()});
  EXPECT_EQ(finish.end, End::FINISH);
  EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM, 1.0);
}

TEST(AutocrossLapCones, FindTheStartWithATurnFarFromAFullOne)
{
  // The heading drifts more than kMaxTurnError, so the odometry has no finish.
  const auto pieces = stadium(110.0, 20.0);
  const auto truth = laps(pieces, 2);
  const auto estimate = dead_reckoned(truth, 0.0165, 1.0);
  ASSERT_NE(drive(estimate).end, End::FINISH);
  AutocrossLap lap;
  const auto finish = drive(lap, truth, estimate, with_line(pieces));
  EXPECT_EQ(finish.end, End::FINISH);
  EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM, 1.5);
  EXPECT_GT(std::abs(std::abs(lap.turn()) - 2.0 * kPi), AutocrossLap::kMaxTurnError);
}

TEST(AutocrossLapCones, ALineSoonAfterTheStartIsNotALookAlike)
{
  // The same four cones 28 m after the start. A search there would find them
  // three times, and then the car would not look for the start any more.
  const auto pieces = stadium(100.0, 12.0);
  const auto truth = laps(pieces, 2);
  auto world = with_line(pieces);
  add_line(world, {28.0, 0.0, 0.0});
  AutocrossLap lap;
  const auto finish = drive(lap, truth, dead_reckoned(truth, -0.008, 1.0), world);
  EXPECT_EQ(finish.end, End::FINISH);
  EXPECT_NEAR(past_start(finish, pieces), kAutocrossFinishM, 1.0);
}

TEST(AutocrossLapCones, TheCarLearnsTheStartWhileItDrivesOff)
{
  // The map has no cones in the first meters, because each cone needs some scans.
  const auto pieces = stadium(60.0, 10.0);
  const auto truth = laps(pieces, 2);
  for (const double from : {10.0, 16.0}) {
    Seen seen;
    seen.learn_from = static_cast<std::size_t>(from / kStepM);
    AutocrossLap lap;
    drive(lap, truth, truth, with_line(pieces), seen);
    EXPECT_EQ(lap.correction().has_value(), from < 15.0) << from;
  }
}

TEST(AutocrossLapCones, MatchesAtDifferentPlacesDoNotCount)
{
  const auto pieces = stadium(60.0, 10.0);
  const auto truth = laps(pieces, 2);
  for (const double shake : {0.8, 1.2}) {
    Seen seen;
    seen.shake = shake;
    AutocrossLap lap;
    drive(lap, truth, truth, with_line(pieces), seen);
    EXPECT_EQ(lap.correction().has_value(), shake < 1.0) << shake;
  }
}

TEST(AutocrossLapCones, AStartFoundPastTheLineEndsTheLapAtOnce)
{
  const auto pieces = stadium(60.0, 10.0);
  const auto truth = laps(pieces, 2);
  // The estimate jumps back, so the odometry finds the line late. The cones
  // then find the start more than kDepthM past the line.
  auto estimate = truth;
  for (std::size_t i = estimate.size() / 4; i < estimate.size(); ++i) {
    estimate[i].x -= 2.8;
  }
  AutocrossLap lap(2.0);
  const double from = 2.0 + AutocrossLap::kDepthM - 1.0;
  const auto finish =
    drive(lap, truth, estimate, with_line(pieces), {index_at(pieces, from), truth.size()});
  EXPECT_EQ(finish.end, End::FINISH);
  EXPECT_NEAR(past_start(finish, pieces), from + 2.5, 0.6);
  EXPECT_GT(lap.place().x, 2.0 + AutocrossLap::kDepthM);
}

TEST(AutocrossLapCones, OneMatchIsNotEnough)
{
  const auto pieces = longest();
  const auto truth = laps(pieces, 2);
  const auto estimate = dead_reckoned(truth, 0.002, 1.0);
  const auto from = index_at(pieces, 0.0);
  for (const int maps : {AutocrossLap::kFoundInARow - 1, AutocrossLap::kFoundInARow}) {
    AutocrossLap lap;
    // One map for each five poses, and the first pose is one of them.
    const auto first = (from + 4) / 5 * 5;
    drive(
      lap, truth, estimate, with_line(pieces),
      {first, first + static_cast<std::size_t>(maps - 1) * 5});
    EXPECT_EQ(lap.correction().has_value(), maps == AutocrossLap::kFoundInARow);
  }
}

// What the cones do on a lap with a pose error, and the correction.
std::optional<double> corrected(const std::vector<Piece> & pieces, double bias, double jump = 0.0)
{
  const auto truth = laps(pieces, 2);
  auto estimate = dead_reckoned(truth, bias, 1.0);
  for (std::size_t i = estimate.size() / 4; i < estimate.size(); ++i) {
    estimate[i].x += jump;
  }
  AutocrossLap lap;
  drive(lap, truth, estimate, with_line(pieces));
  return lap.correction();
}

TEST(AutocrossLapCones, ADriftOfTheHeadingThatIsTooLargeIsAWrongMatch)
{
  // The limit is 17.5 mrad/s at this speed.
  for (const double sign : {-1.0, 1.0}) {
    EXPECT_TRUE(corrected(stadium(60.0, 10.0), sign * 0.016));
    EXPECT_FALSE(corrected(stadium(60.0, 10.0), sign * 0.020));
  }
}

TEST(AutocrossLapCones, AnErrorThatTheDriftDoesNotExplainIsAWrongMatch)
{
  const double limit = AutocrossLap::kMaxRestM;
  for (const double sign : {-1.0, 1.0}) {
    const auto correction = corrected(stadium(60.0, 10.0), 0.0, sign * (limit - 0.2));
    ASSERT_TRUE(correction);
    EXPECT_NEAR(*correction, limit - 0.2, 0.05);
    EXPECT_FALSE(corrected(stadium(60.0, 10.0), 0.0, sign * (limit + 0.2)));
  }
}

TEST(AutocrossLapCones, TheConesMoveTheLineOnlySoFar)
{
  // On this wide course, the two drifts move the line by 98 m and by 108 m.
  const auto correction = corrected(stadium(150.0, 40.0), -0.014);
  ASSERT_TRUE(correction);
  EXPECT_NEAR(*correction, 98.0, 1.0);
  EXPECT_FALSE(corrected(stadium(150.0, 40.0), -0.015));
}

}  // namespace
}  // namespace lhr_mission_manager
