// The end of the autocross lap, found from the odometry and the cones at the
// start: the car has no scorer that tells it. The README ("Autocross") gives
// the measurements behind the numbers below.
//
// The finish is a line across the start heading, at a known distance ahead
// of the start pose. The run ends when the car is past that line and these
// things agree, on two poses in a row, because one pose can be a glitch:
//  - it drove forward far enough to have left the start,
//  - it turned through one full turn since the start. A closed course that
//    does not cross itself always gives that at the end of the lap. A
//    neighbor lane gives half a turn or none, whichever way it runs,
//  - it is beside the start pose within a wide window, because the pose
//    drifts over the lap and too narrow a window means that the car never
//    stops,
//  - it was not already far past the line one pose before the first of them.
//
// The pose drifts, so the line drifts too. When the cones around the car are
// the cones of the start again (start_cones.hpp), they put the line back. A
// wrong match would end the run early, so it must also agree with the drift:
// a heading error that grows evenly over the lap gives a known error of the
// place. If the course has other parts that look like the start, the odometry
// alone counts.
//
// If the pose drifts out of that window, the lap has no end. The car then
// stops after more distance than the longest course the rules allow.
#pragma once

#include <cstdint>
#include <numbers>
#include <optional>
#include <vector>

#include "lhr_mission_manager/skidpad_laps.hpp"
#include "lhr_mission_manager/start_cones.hpp"

namespace lhr_mission_manager
{

// The front wheels are staged 6 m behind the line (DD.4.4.3), so base_link
// goes 6 m until they are on it. The other 4 m are for the pose drift along
// the course: an early finish stops the car before the line and loses the
// run, and a late one only uses some of the 30 m that the car may stop in.
inline constexpr double kAutocrossFinishM = 10.0;
// The largest finish distance that leaves the car room to stop in.
inline constexpr double kAutocrossFinishLimitM = 30.0;

class AutocrossLap
{
public:
  // A quarter of the shortest lap that the rules allow (200 m).
  static constexpr double kMinTravelM = 50.0;
  // The rules allow laps of up to 500 m. The rest is for the odometry's
  // scale error.
  static constexpr double kMaxTravelM = 600.0;
  static constexpr double kHalfWidthM = 25.0;
  // The end counts this far past the line too, so that a gap in the
  // odometry or a late agreement does not lose it.
  static constexpr double kDepthM = 10.0;
  static constexpr double kMaxTurnError = std::numbers::pi / 3.0;
  // A longer step between two poses is a jump of the estimate, not travel.
  static constexpr double kMaxStepM = 5.0;
  // The car learns the start cones for this far. The LiDAR sees 20 m, so it
  // then knows the cones up to kStartRadiusM.
  static constexpr double kLearnM = 15.0;
  // The heading may drift this much for each meter: 1 degree in 5 m. A match
  // that needs more is at another part of the course.
  static constexpr double kMaxDriftPerM = 0.0035;
  // The start that the cones give may be this far from where the drift puts
  // it. The rest is for the wheels and for a drift that is not even.
  static constexpr double kMaxRestM = 3.0;
  // The cones may move the line this far. On the longest lap that the rules
  // allow, a gyro bias of 10 mrad/s moves it by 87 m.
  static constexpr double kMaxCorrectionM = 100.0;
  // After this many matches where the car cannot be, the course has parts
  // that look like the start. The next match could be another one of them.
  static constexpr int kMaxLookAlikes = 3;
  // This many matches, one after the other, must put the start at one place.
  static constexpr int kFoundInARow = 5;
  static constexpr double kSameStartM = 1.0;
  // Past the finish of the odometry, the car drives this much farther to find
  // the start cones. It then still stops in the 30 m after the line.
  static constexpr double kSearchM = 10.0;

  enum class End : std::uint8_t
  {
    FINISH,    // the car crossed the finish
    NO_FINISH  // the car drove kMaxTravelM and found no finish
  };

  // Throws std::invalid_argument if finish_m is not from 0 to
  // kAutocrossFinishLimitM: a car with such a finish would not stop in time.
  explicit AutocrossLap(double finish_m = kAutocrossFinishM);

  // Feed one finite pose; return how the lap ended, on the pose that ends
  // it. The first pose is the start.
  std::optional<End> update(const Pose & pose);

  // Feed the cones around the car, in the frame of the poses. Call it for
  // each new cone map.
  void see(const std::vector<StartCones::Point> & cones);

  bool started() const { return start_.has_value(); }
  const std::optional<End> & end() const { return end_; }
  // The newest pose in the frame of the start pose: x ahead, y to the left.
  // The cones correct the start pose when they find it.
  const Pose & place() const { return place_; }
  // How far the start moved in the frame of the poses, if the cones found it.
  std::optional<double> correction() const;
  // Distance driven forward since the start. Driving backwards subtracts.
  double travel() const { return travel_; }
  // The angle turned through since the start, with no wrap.
  double turn() const { return turn_; }

private:
  // One place on the way, in the frame of the start pose.
  struct Step
  {
    double time;  // the count of poses, because they come at a fixed rate
    double x;
    double y;
  };

  bool past_finish() const;
  // Whether the cones can still find the start.
  bool can_find_start() const;
  // How far the heading drifted, if the car has this heading at the start.
  double drift(double heading) const;
  // The place of the car without a drift that grew evenly over the lap.
  Pose without_drift(const Pose & start, double heading) const;
  // Whether the drift of the pose can explain this place of the car.
  bool explained(const Pose & start, const Pose & place) const;

  double finish_m_;
  std::optional<Pose> start_;
  Pose last_;
  Pose place_;
  double travel_ = 0.0;
  double turn_ = 0.0;
  bool crossed_ = false;  // on the newest pose
  std::optional<End> end_;

  StartCones start_cones_;
  std::vector<Step> way_;
  double time_ = 0.0;
  std::optional<Pose> seen_start_;  // where the last match puts the start pose
  int seen_in_a_row_ = 0;
  int look_alikes_ = 0;
  std::optional<Pose> found_start_;  // the start pose after the correction, once
  std::optional<double> due_at_;     // the travel at the finish of the odometry
};

}  // namespace lhr_mission_manager
