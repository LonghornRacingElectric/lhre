// What mission_manager decides between its messages and its topics: the
// state machine, each mission's completion and the skidpad lap count. The
// shell is only ROS around this, so the parity harness compares everything
// the node decides.
//
// Between the mission completing and FINISHED the state stays DRIVING, and
// /lhr/mission/complete tells the controller to brake. Once the car stands
// still, /lhr/mission/hold_brake asks for the emergency brake, and FINISHED
// comes after it (DO.1.1.1). Skidpad
// is counted here, not in the planner: every odometry pose goes to this
// core's own lap counter, in the layout that the skidpad planner fitted. The
// mission completes on the crossing that ends the fourth lap in the order
// the rules require (2 right, then 2 left). Autocross is decided here too,
// from the odometry and the cone map (autocross_lap.hpp). The sim's scorer
// judges the lap on its own and tells this node nothing.
//
// A selection starts one run. It counts only in OFF. The reset that ends the
// run also ends the selection, so each run needs a new one (#653).
//
// Time comes in as the node clock's nanoseconds and becomes seconds in two
// ways: the safety heartbeat in float seconds (ns * 1e-9), the READY hold
// and the standstill limit as a duration (ns difference / 1e9). The two can
// round differently at a threshold, so a change of either can move a
// transition by one tick.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include "lhr_mission_manager/autocross_lap.hpp"
#include "lhr_mission_manager/skidpad_laps.hpp"

namespace lhr_mission_manager
{

// The driverless states (FSAE Driverless Supplement 2027, DO.1.1).
enum class State : std::uint8_t
{
  OFF,       // system idle
  READY,     // checks passed, waiting for the go signal
  DRIVING,   // runs the selected mission
  FINISHED,  // mission complete, vehicle held by the emergency brake
  EMERGENCY  // shutdown circuit opened
};

// The state as /lhr/mission/status spells it.
std::string_view state_name(State state);
// The number /lhr/debug/mission_state plots for it.
double state_number(State state);

// In this mission a person drives from the pits, through teleop_bridge.
inline constexpr std::string_view kTeleop = "teleop";
// In this mission the car stands on supports, and pure_pursuit turns the wheels and
// the steering slowly (DO.1.3).
inline constexpr std::string_view kInspection = "inspection";
inline constexpr std::array<std::string_view, 7> kMissions = {
  kInspection, "manual", "ebs_test", "acceleration", "skidpad", "autocross", kTeleop};
// The missions that may leave OFF, because a node commands the car in them. In
// manual a person in the car drives. Nothing plans the run of the EBS test yet, so
// in DRIVING it would follow the cones.
inline constexpr std::array<std::string_view, 5> kDrivenMissions = {
  kInspection, "acceleration", "skidpad", "autocross", kTeleop};

// Acceleration finishes when the nose crosses the finish line: 75 m from
// the start line (FSAE D.9.1) plus the 0.30 m the nose is staged behind it
// (DD.4.2.2). That is also how far base_link travels, whatever the overhang.
inline constexpr double kAccelFinishM = 75.0 + 0.30;
// How long inspection drives. The rules want FINISHED after 25 s to 30 s
// (DO.1.3.2). They do not say if the 3 s of standstill after the go count, so both
// counts must be right. FINISHED comes 3.5 s after this time when the wheels stop
// at once: 28.3 s after the go and 25.3 s after the first motion. The rest of the
// 30 s is for wheels that stop slowly.
inline constexpr double kInspectionS = 24.8;
// At this speed or above, the car moves. Below it, the car stands still or is
// about to.
inline constexpr double kStoppedMps = 0.5;
// How long a car with a complete mission stays below kStoppedMps before the
// emergency brake comes on. A time and not a lower speed: motors that fade
// near zero speed can let the car creep on a slope, and it must not wait for
// a standstill that only the emergency brake can give.
inline constexpr double kFinishStillS = 3.0;
// FINISHED needs a car that stands still with the brake on: below this speed,
// for this time. The brake may take 0.2 s to act (DT.3.2.5).
inline constexpr double kHeldMps = 0.1;
inline constexpr double kHeldS = 0.5;
// How long the car may stand still in DRIVING. The rules give a car 30 s to
// start after the go (DD.3.2.4) and 30 s to continue after a stop (DD.3.3.1).
// After that the run is lost, and people expect that the car stays there.
inline constexpr double kStandstillS = 30.0;
// safety_node beats at 20 Hz while its checks pass. Silence longer than
// this means that a check failed or that the node died: the settle period
// starts over, and READY or DRIVING ends. The simulated plants fire their
// brake at the same limit and hold it until OFF, so a longer limit here
// would leave the mission in DRIVING with the brake on.
inline constexpr double kHeartbeatGapS = 0.25;
// The state of the shutdown circuit and of the brake must also be this new. An
// older one says nothing about the car.
inline constexpr double kVehicleGapS = 0.25;
// The brake must be on this long after the shutdown circuit opens. The rules
// allow 0.2 s (DT.3.2.5), and the pressure sensor adds its own delay.
inline constexpr double kBrakeOnS = 1.0;
// For this long after a selection, no path counts for READY. The planner of
// the old mission stops when it hears the selection, at the next tick of
// status_hz. A path from it must not take the car to READY.
inline constexpr double kPlannerChangeS = 1.0;

// How long the path may be empty in READY. The planner sends a path 5 times each
// second, and one of them can be empty in a normal run (#617).
inline constexpr double kNoPathS = 0.5;

// The node parameters the state machine runs on (status_hz is the shell's
// timer), with its defaults.
struct MissionConfig
{
  // The mission that is selected at the start, or empty for none.
  std::string mission = "autocross";
  // Start with no go. Only for a simulation, whose launch files set it: on
  // the car, a restarted node would then drive without a person's go.
  bool auto_go = false;
  // READY lasts at least this long before a go or auto_go counts. The rules
  // want 5 s before the go (DD.3.2.2).
  double ready_hold_sec = 5.0;
  // With safety_node running, READY waits for its heartbeat to have been
  // steady this long. Arming on the first centerline would arm in the
  // busiest moment of startup, when a sensor that is merely late reads as
  // stale and latches an emergency.
  bool require_safety_heartbeat = false;
  double safety_settle_s = 2.0;
  // Follow the real shutdown circuit and brake of the car (#649):
  // READY needs a closed circuit and a brake that was seen to work, and an open
  // circuit ends the run. For a vehicle that reports both.
  bool require_shutdown_circuit = false;
  // Where the autocross run ends: metres ahead of the start pose, along the
  // start heading.
  double autocross_finish_m = kAutocrossFinishM;
  // Never end autocross, so the car laps until someone stops it: for fault
  // trials and for a viewer. Never for a run on the car.
  bool keep_lapping = false;
};

// One log line for the shell to write.
struct Note
{
  enum class Level : std::uint8_t
  {
    INFO,
    ERROR
  };
  Level level = Level::INFO;
  std::string text;
};

// One timer tick: what the shell publishes, and what it logged on the way.
struct Tick
{
  State state = State::OFF;
  bool complete = false;
  // Open the shutdown circuit, so that the emergency brake holds the car.
  bool hold_brake = false;
  double state_num = 0.0;
  std::vector<Note> notes;
};

// The yaw of a quaternion, as the node reads odometry and the layout.
double yaw_from_quaternion(double x, double y, double z, double w);

// The mission state machine, fed by the shell's callbacks and ticked by its
// timer.
class MissionCore
{
public:
  explicit MissionCore(MissionConfig config);

  const MissionConfig & config() const { return config_; }
  // The selected mission, or empty for none.
  const std::string & mission() const { return mission_; }
  // Whether the mission is one of kMissions (the shell refuses any other).
  bool known_mission() const;
  // Whether the mission is one of kDrivenMissions.
  bool driven_mission() const;

  // One /lhr/mission/select: the position of the mission selector, received
  // at now_ns. Empty is a position with no mission.
  std::vector<Note> on_select(const std::string & mission, std::int64_t now_ns);

  // Inputs: update cached state only.
  void on_go(bool data);
  void on_emergency(bool data);
  void on_reset(bool data);
  // One /lhr/track/centerline, by its number of poses.
  void on_centerline(std::size_t poses);
  // One /lhr/teleop/ready: the operator is there, with the pedal released.
  void on_teleop_ready(bool data);
  // One /lhr/vehicle/odom; returns the notes of the skidpad count and of the
  // autocross lap. The pose and the speed are checked apart, and a non-finite
  // one keeps its last finite value (#563). A car with a good pose and a NaN
  // velocity still drives, so its finish must still count. The shell warns
  // when odom_finite() is false.
  std::vector<Note> on_odom(
    double x, double y, double qx, double qy, double qz, double qw, double vx, double vy);
  // The skidpad planner's latched /lhr/skidpad/layout.
  void on_layout(double x, double y, double qx, double qy, double qz, double qw);
  // The cones of one /lhr/sensor/cones_detected, for the end of the autocross
  // lap. Returns a note when they move the finish line for the first time.
  std::vector<Note> on_cones(const std::vector<StartCones::Point> & cones);
  // One /lhr/safety/heartbeat, received at now_ns.
  void on_heartbeat(std::int64_t now_ns);
  // One /lhr/vehicle/shutdown_closed, received at now_ns: whether each contact of
  // the shutdown circuit is closed, but for the one that the stack opens itself.
  // Both this and the brake count only with require_shutdown_circuit.
  void on_shutdown_closed(bool data, std::int64_t now_ns);
  // One /lhr/vehicle/brake_applied, received at now_ns: whether the brakes
  // hold the car.
  void on_brake_applied(bool data, std::int64_t now_ns);

  // Whether safety_node has said all is well, unbroken, for the settle time.
  bool safety_settled(std::int64_t now_ns) const;
  // Whether that heartbeat has stopped since READY began, also if it is back.
  bool safety_lost(std::int64_t now_ns) const;
  // What READY still waits for on the car itself, or empty.
  std::string_view vehicle_wait(std::int64_t now_ns) const;
  // Whether the last time that the brake had to come on, it did. False until
  // the first time.
  bool brake_works() const { return brake_works_; }
  // Evaluate transitions as the shell's timer does; return what it publishes.
  Tick tick(std::int64_t now_ns);
  // Distance along the heading the car had when DRIVING began.
  double distance_driven() const;

  State state() const { return state_; }
  bool complete() const { return complete_; }
  bool hold_brake() const { return hold_brake_; }
  bool path_available() const { return path_available_; }
  // Whether something can drive the selected mission now: a path, or the
  // operator in teleop. Inspection has a fixed motion and needs nothing.
  bool can_drive() const
  {
    return mission_ == kInspection || (mission_ == kTeleop ? teleop_ready_ : path_available_);
  }
  // The last finite speed, or 0 before the first one.
  double current_speed() const { return current_speed_; }
  // Whether the last odometry sample was finite.
  bool odom_finite() const { return odom_finite_; }
  const std::optional<Pose> & pose() const { return pose_; }
  const std::optional<Pose> & start_pose() const { return start_pose_; }
  const std::optional<Pose> & skidpad_layout() const { return skidpad_layout_; }
  const SkidpadLaps & skidpad_laps() const { return skidpad_laps_; }
  const AutocrossLap & autocross_lap() const { return autocross_lap_; }
  // The last heartbeat's time in seconds, if one has come.
  const std::optional<double> & last_heartbeat() const { return last_heartbeat_; }

private:
  // A value that the car reports at a steady rate, and when it came.
  struct Reading
  {
    bool value = false;
    std::int64_t at_ns = 0;
  };
  // What the car reported in the last kVehicleGapS, or nothing.
  static std::optional<bool> latest(const std::optional<Reading> & reading, std::int64_t now_ns);

  bool heartbeat_alive(double now) const;
  // Whether the car says that its shutdown circuit is open, or was since the last tick.
  bool circuit_open(std::int64_t now_ns) const;
  void check_brake(std::int64_t now_ns, std::vector<Note> & notes);
  // Log once what the car waits for in OFF.
  void wait_for(std::string text, std::vector<Note> & notes);
  std::vector<Note> count_skidpad(const Pose & pose, const Pose & layout);
  std::vector<Note> follow_autocross(const Pose & pose);
  void tick_off(std::int64_t now_ns, std::vector<Note> & notes);
  void tick_ready(std::int64_t now_ns, std::vector<Note> & notes);
  void start_driving(std::int64_t now_ns, std::vector<Note> & notes);
  void tick_driving(std::int64_t now_ns, std::vector<Note> & notes);
  void tick_finished(std::int64_t now_ns, std::vector<Note> & notes);
  void tick_emergency(std::vector<Note> & notes);
  // What a reset does: forgets the run, releases the brake and waits in OFF
  // for a selection. So the next run starts as after a new launch.
  void end_run(std::vector<Note> & notes);
  bool mission_complete(std::int64_t now_ns) const;
  void transition(State new_state, std::vector<Note> & notes);

  MissionConfig config_;
  std::string mission_;
  std::optional<std::string> last_selection_;  // the last message, also if it did not count
  std::optional<std::int64_t> selected_ns_;    // when a message selected mission_
  State state_ = State::OFF;
  std::int64_t ready_enter_ns_ = 0;
  std::optional<std::int64_t> no_path_since_ns_;  // in READY, the first tick without can_drive()
  std::int64_t driving_since_ns_ = 0;             // the first tick of DRIVING
  std::int64_t last_motion_ns_ = 0;               // in DRIVING, from its first tick
  std::int64_t held_since_ns_ = 0;                // with hold_brake_, the start of the standstill

  // Cached inputs
  bool path_available_ = false;
  bool teleop_ready_ = false;
  bool go_received_ = false;
  bool emergency_received_ = false;
  bool reset_received_ = false;
  bool complete_ = false;
  // Like complete_, it stays until a reset. The circuit must not close for a
  // moment when an emergency ends FINISHED.
  bool hold_brake_ = false;
  double current_speed_ = 0.0;
  bool speed_known_ = true;  // false if FINISHED must not use current_speed_
  bool moved_ = false;       // an odometry sample since the last tick showed motion
  bool odom_finite_ = true;
  std::optional<Pose> pose_;            // from odometry
  std::optional<Pose> start_pose_;      // pose on entering DRIVING
  std::optional<Pose> skidpad_layout_;  // the fitted layout
  SkidpadLaps skidpad_laps_;
  AutocrossLap autocross_lap_;
  std::optional<double> last_heartbeat_;  // seconds
  double healthy_since_ = 0.0;            // start of the current unbroken run
  bool heartbeat_broken_ = false;         // a run ended since READY began
  std::string waiting_;                   // why the car waits in OFF, as logged
  std::optional<Reading> circuit_closed_;
  std::optional<Reading> brake_applied_;
  // Stays until the next tick, so that a contact that opens for a moment counts.
  bool circuit_opened_ = false;
  bool brake_works_ = false;
  std::optional<std::int64_t> brake_due_ns_;  // since when the brake must be on
};

}  // namespace lhr_mission_manager
