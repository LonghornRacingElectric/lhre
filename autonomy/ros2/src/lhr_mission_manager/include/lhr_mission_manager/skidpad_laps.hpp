// The skidpad's timed-lap count (D.10.1.8) in the layout frame: a
// line-for-line port of lhr_trackgen.skidpad_geometry's SkidpadLaps and
// to_layout, the parts the mission manager runs on every odometry pose
// (#379). The Python module stays the one source for the layout itself; the
// planner and the metrics still read it there.
#pragma once

#include <array>
#include <numbers>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace lhr_mission_manager
{

// D.10.1: inner circles 15.25 m across, outer 21.25 m, so the path and the
// lanes are 3.0 m wide.
inline constexpr double kInnerRadius = 15.25 / 2.0;
inline constexpr double kOuterRadius = 21.25 / 2.0;
inline constexpr double kLaneHalfWidth = (kOuterRadius - kInnerRadius) / 2.0;

inline constexpr std::string_view kRight = "right";
inline constexpr std::string_view kLeft = "left";
inline constexpr std::string_view kStart = "start";
inline constexpr std::array<std::string_view, 4> kLapSequence = {kRight, kRight, kLeft, kLeft};

// A pose in some frame: position and heading.
struct Pose
{
  double x = 0.0;
  double y = 0.0;
  double yaw = 0.0;
};

// An angle wrapped into [-pi, pi] the way skidpad_geometry does it.
double wrap(double angle);

// A map pose expressed in the frame of the layout pose.
Pose to_layout(const Pose & pose, const Pose & layout);

// Count timed laps from layout-frame poses, as D.10.1.8 defines them.
//
// A lap is one forward crossing of the timing line to the next. Which
// circle it went round comes from the heading the car turned through in
// between: clockwise is a right lap, counterclockwise a left one. The first
// crossing starts the clock. A crossing after less than three quarters of a
// turn is jitter on the line, not a lap, so it neither counts nor resets
// the turn.
class SkidpadLaps
{
public:
  explicit SkidpadLaps(
    double gate_half_width = kLaneHalfWidth, double max_heading_error = std::numbers::pi / 3.0);

  // Feed one layout-frame pose; return "start", "right", "left" or nothing.
  std::optional<std::string_view> update(double x, double y, double yaw);

  // Whether the full sequence is done, in order.
  bool complete() const;
  bool started() const { return started_; }
  // The laps so far, each kRight or kLeft.
  const std::vector<std::string_view> & laps() const { return laps_; }
  // Why the run can't complete, or empty while it still can.
  const std::string & failed() const { return failed_; }
  double gate_half_width() const { return gate_half_width_; }
  double max_heading_error() const { return max_heading_error_; }

private:
  std::optional<std::string_view> cross();

  double gate_half_width_;
  double max_heading_error_;
  bool started_ = false;
  std::vector<std::string_view> laps_;
  std::string failed_;
  double turn_ = 0.0;
  std::optional<Pose> last_;
};

}  // namespace lhr_mission_manager
