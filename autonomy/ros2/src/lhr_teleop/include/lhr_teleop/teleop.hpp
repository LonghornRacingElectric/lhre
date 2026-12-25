// What teleop_bridge does with the commands of a remote operator, with no ROS
// (ADR-020). It drives only in the teleop mission, and it holds the limits
// that the car keeps whatever the operator's page sends (#439). SI units.
// Steering is positive counterclockwise (REP-103), so a positive angle turns
// left.
#pragma once

#include <cstdint>
#include <limits>
#include <optional>
#include <string_view>

namespace lhr_teleop
{

// The mission that gives the car to the operator. mission_manager, safety_node
// and pure_pursuit know it by the same name.
inline constexpr std::string_view kMission = "teleop";
// With a command at or below this speed, the pedal counts as released.
inline constexpr double kReleasedMps = 0.05;
// mission_manager sends its state at 10 Hz. pure_pursuit has the same limit.
inline constexpr std::int64_t kMissionTimeoutNs = 600'000'000;

// The node parameters, with its defaults.
struct TeleopConfig
{
  // The speed cap: 5 km/h. The real one comes from the measured delay of the
  // link (#443).
  double max_speed = 1.4;
  // Limits only a higher speed command. A lower one passes at once.
  double max_accel = 1.0;
  // From lhr_vehicle::load_vehicle().
  double max_steer = std::numeric_limits<double>::quiet_NaN();
  // From lock to lock in 2.2 s.
  double max_steer_rate = 0.5;
  // Without a good command for longer than this, the car stops.
  double command_timeout_s = 0.25;
  // A command that needed this much longer than the fastest one of the run is
  // late, and it does not count.
  double max_extra_delay_s = 0.25;
  double control_hz = 20.0;
};

// What the operator's page shows.
enum class TeleopState : std::uint8_t
{
  IDLE,           // another mission is selected
  NO_COMMAND,     // no command arrives, so the speed is 0
  LATE_COMMAND,   // commands arrive too late to drive with, so the speed is 0
  RELEASE_PEDAL,  // the car moves only after a command with speed 0
  WAITING,        // the operator is ready, and the mission is not in DRIVING
  DRIVING         // the car follows the operator
};

std::string_view state_name(TeleopState state);

struct TeleopCommand
{
  double speed = 0.0;
  double steering_angle = 0.0;
};

// One period of the timer.
struct TeleopTick
{
  // Empty while another mission is selected: then pure_pursuit commands.
  std::optional<TeleopCommand> command;
  // Good commands arrive, and the pedal is released. mission_manager needs it
  // for READY.
  bool ready = false;
  TeleopState state = TeleopState::IDLE;
};

class TeleopCore
{
public:
  // Throws std::invalid_argument, with the parameter's name, for a value that
  // is not finite and positive, and for a control_hz outside 10 Hz to 1 kHz.
  explicit TeleopCore(const TeleopConfig & config);

  // One /lhr/mission/selected.
  void mission_selected(std::string_view mission);
  // One /lhr/mission/status, received at now_ns.
  void mission_status(std::string_view state, std::int64_t now_ns);
  // One command of the operator, received at now_ns. stamp_ns is the time on
  // the operator's clock, which has another zero.
  void operator_command(
    double speed, double steering_angle, std::int64_t stamp_ns, std::int64_t now_ns);
  // One period of control_hz.
  TeleopTick tick(std::int64_t now_ns);

  [[nodiscard]] const TeleopConfig & config() const { return config_; }

private:
  // Forgets the operator, so that a run never starts with the last one's state.
  void forget_operator();

  TeleopConfig config_;
  bool selected_ = false;
  bool driving_ = false;
  std::optional<std::int64_t> status_ns_;
  // The last good command and when it arrived.
  TeleopCommand wanted_;
  std::optional<std::int64_t> wanted_ns_;
  // The newest stamp, and the smallest difference between arrival and stamp.
  std::optional<std::int64_t> newest_stamp_ns_;
  std::optional<std::int64_t> least_delay_ns_;
  // When the last late command arrived.
  std::optional<std::int64_t> late_ns_;
  // A good command with speed 0 arrived since the car last had to stand still.
  bool released_ = false;
  std::optional<std::int64_t> last_tick_ns_;
  TeleopCommand sent_;
};

}  // namespace lhr_teleop
