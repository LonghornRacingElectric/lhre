// Finds the start of the lap again by its cones. The pose drifts over a lap,
// but the cones stand where they stood. So the shape that they make around
// the car says where the car is, in the frame of the start pose. Only the
// shape counts, because colors are not reliable yet.
//
// The large cones before and after the start line make the start different
// from the rest of the course (DD.1.1). Two even rows of cones look the same
// at many places. So find() can also return at a place that only looks like
// the start, and the caller must check for that (autocross_lap.hpp).
#pragma once

#include <array>
#include <cstddef>
#include <optional>
#include <vector>

#include "lhr_mission_manager/skidpad_laps.hpp"

namespace lhr_mission_manager
{

class StartCones
{
public:
  using Point = std::array<double, 2>;

  // The start is the cones this near to the start pose.
  static constexpr double kStartRadiusM = 30.0;
  // The cones this near to the car count. The cone map drops an old cone in
  // this range, so all of them come from the end of the lap.
  static constexpr double kCarRadiusM = 15.0;
  // The start cones this near to the car must all be there. It is less than
  // kCarRadiusM, because the drift bends the shape a little.
  static constexpr double kExpectedRadiusM = 12.0;
  // Two cones closer than this are the same cone.
  static constexpr double kSameConeM = 0.4;
  // Fewer cones than this are no shape.
  static constexpr std::size_t kMinCones = 7;
  // The part of the cones that must agree. Without the four large cones, the
  // start does not reach it.
  static constexpr double kMinShare = 0.9;
  // The place of the car at the start: before the finish, and in the lane.
  static constexpr double kBehindM = 8.0;
  static constexpr double kAheadM = 15.0;
  static constexpr double kBesideM = 3.0;
  static constexpr double kMaxHeading = 0.6;

  // Replaces what is known with the cones around the start, in the frame of
  // the start pose.
  void learn(const std::vector<Point> & cones);
  // Whether there are enough cones to find the start again.
  bool known() const { return start_.size() >= kMinCones; }
  // The place of the car in the frame of the start pose, if the cones around
  // the car are the cones of the start. The cones are in the frame of the car.
  std::optional<Pose> find(const std::vector<Point> & cones) const;

private:
  // Two cones of the start: their distance, and the direction from a to b.
  struct Pair
  {
    double distance;
    double direction;
    Point middle;
  };
  // The start cone nearest to each cone of the car, with the car at a place.
  struct Fit
  {
    std::vector<std::optional<std::size_t>> partners;
    double value = 0.0;  // the share, less for each distance to a partner
    double share = 0.0;  // the part of the cones that agree
    std::size_t agreed = 0;
  };
  static std::vector<Pair> pairs_of(const std::vector<Point> & cones);
  Fit fit(const std::vector<Point> & cones, const Pose & place) const;
  // The place that brings the cones closest to their partners.
  Pose refined(const std::vector<Point> & cones, const Pose & place) const;

  std::vector<Point> start_;
  std::vector<Pair> pairs_;  // sorted by distance
  double reach_ = 0.0;       // the distance to the farthest cone
};

}  // namespace lhr_mission_manager
