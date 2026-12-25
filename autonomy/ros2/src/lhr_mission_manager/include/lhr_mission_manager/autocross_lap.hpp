// The end of the autocross lap, found from odometry alone: the car has no
// scorer that tells it. The README ("Autocross") gives the measurements
// behind the numbers below.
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
// If the pose drifts out of that window, the lap has no end. The car then
// stops after more distance than the longest course the rules allow.
#pragma once

#include <cstdint>
#include <numbers>
#include <optional>

#include "lhr_mission_manager/skidpad_laps.hpp"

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

  bool started() const { return start_.has_value(); }
  const std::optional<End> & end() const { return end_; }
  // The newest pose in the frame of the start pose: x ahead, y to the left.
  const Pose & place() const { return place_; }
  // Distance driven forward since the start. Driving backwards subtracts.
  double travel() const { return travel_; }
  // The angle turned through since the start, with no wrap.
  double turn() const { return turn_; }

private:
  bool past_finish() const;

  double finish_m_;
  std::optional<Pose> start_;
  Pose last_;
  Pose place_;
  double travel_ = 0.0;
  double turn_ = 0.0;
  bool crossed_ = false;  // on the newest pose
  std::optional<End> end_;
};

}  // namespace lhr_mission_manager
