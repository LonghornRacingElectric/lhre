#include "lhr_mission_manager/mission_core.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <string>
#include <utility>

namespace lhr_mission_manager
{

std::string_view state_name(State state)
{
  switch (state) {
    case State::OFF:
      return "OFF";
    case State::READY:
      return "READY";
    case State::DRIVING:
      return "DRIVING";
    case State::FINISHED:
      return "FINISHED";
    case State::EMERGENCY:
      return "EMERGENCY";
  }
  return "";
}

double state_number(State state)
{
  // Numeric mapping for PlotJuggler (plot /lhr/debug/mission_state).
  switch (state) {
    case State::OFF:
      return 0.0;
    case State::READY:
      return 1.0;
    case State::DRIVING:
      return 2.0;
    case State::FINISHED:
      return 3.0;
    case State::EMERGENCY:
      return 4.0;
  }
  return -1.0;
}

double yaw_from_quaternion(double x, double y, double z, double w)
{
  return std::atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z));
}

MissionCore::MissionCore(MissionConfig config)
: config_(std::move(config)), mission_(config_.mission), autocross_lap_(config_.autocross_finish_m)
{
}

bool MissionCore::known_mission() const
{
  return std::ranges::find(kMissions, mission_) != kMissions.end();
}

bool MissionCore::driven_mission() const
{
  return std::ranges::find(kDrivenMissions, mission_) != kDrivenMissions.end();
}

std::vector<Note> MissionCore::on_select(const std::string & mission, std::int64_t now_ns)
{
  // The sender can repeat the position of its switch. Only a change of the
  // position is a selection. So a switch that nobody turned since the last
  // run cannot select the mission of the next one.
  if (mission == last_selection_) {
    return {};
  }
  last_selection_ = mission;
  const std::string name = mission.empty() ? "no mission" : "\"" + mission + "\"";
  if (state_ != State::OFF) {
    return {
      {Note::Level::INFO, "Ignored the selection of " + name + " in " +
                            std::string(state_name(state_)) + ": it counts only in OFF"}};
  }
  mission_ = mission;
  selected_ns_ = now_ns;
  path_available_ = false;
  teleop_ready_ = false;
  waiting_.clear();
  if (!mission.empty() && !known_mission()) {
    // Not the old mission: the person who turned the switch expects another one.
    mission_.clear();
    return {{Note::Level::ERROR, "Unknown mission " + name + ": no mission is selected"}};
  }
  return {{Note::Level::INFO, "Selected " + name}};
}

void MissionCore::on_go(bool data)
{
  // A go only means something in READY. Keeping one sent in any other state
  // would start the car by itself at the next READY, also after a reset.
  if (data && state_ == State::READY) {
    go_received_ = true;
  }
}

void MissionCore::on_emergency(bool data)
{
  if (data) {
    emergency_received_ = true;
  }
}

void MissionCore::on_reset(bool data)
{
  // A reset only means something after a run. Latching one sent in any other
  // state would end the next emergency the moment it began.
  if (data && (state_ == State::EMERGENCY || state_ == State::FINISHED)) {
    reset_received_ = true;
  }
}

void MissionCore::on_centerline(std::size_t poses) { path_available_ = poses > 0; }

void MissionCore::on_teleop_ready(bool data) { teleop_ready_ = data; }

std::vector<Note> MissionCore::on_odom(
  double x, double y, double qx, double qy, double qz, double qw, double vx, double vy)
{
  const double speed = std::hypot(vx, vy);
  const Pose pose{x, y, yaw_from_quaternion(qx, qy, qz, qw)};
  // The quaternion too: an infinite component can give a finite yaw.
  const std::array<double, 7> fields{x, y, qx, qy, qz, qw, pose.yaw};
  const bool pose_finite =
    std::ranges::all_of(fields, [](double value) { return std::isfinite(value); });
  const bool speed_finite = std::isfinite(speed);
  odom_finite_ = pose_finite && speed_finite;
  // pure_pursuit drives on the pose alone. So a car with a good pose and an
  // unknown speed can be on its way, and it must not end as a standstill.
  // With a complete mission the car only brakes, and the run has to end.
  // An operator can drive slower than the planners do, and that is motion too.
  const double motion = mission_ == kTeleop ? kHeldMps : kStoppedMps;
  if (speed_finite ? speed >= motion : pose_finite && !complete_) {
    moved_ = true;
  }
  if (speed_finite) {
    current_speed_ = speed;
    speed_known_ = true;
  } else if (!complete_) {
    // The car can be fast by the time the mission completes. After that it
    // only brakes, so the last finite speed stays good.
    speed_known_ = false;
  }
  if (!pose_finite) {
    return {};
  }
  pose_ = pose;
  // The counts start in DRIVING, then follow the car in every state: a car
  // that rolls on after a trip has moved along the course too. A reset ends
  // them (end_run).
  if (
    mission_ == "skidpad" && skidpad_layout_ &&
    (state_ == State::DRIVING || skidpad_laps_.started())) {
    return count_skidpad(pose, *skidpad_layout_);
  }
  if (
    mission_ == "autocross" && !config_.keep_lapping &&
    (state_ == State::DRIVING || autocross_lap_.started())) {
    return follow_autocross(pose);
  }
  return {};
}

void MissionCore::on_layout(double x, double y, double qx, double qy, double qz, double qw)
{
  skidpad_layout_ = Pose{x, y, yaw_from_quaternion(qx, qy, qz, qw)};
}

std::vector<Note> MissionCore::on_cones(const std::vector<StartCones::Point> & cones)
{
  const bool known = autocross_lap_.correction().has_value();
  autocross_lap_.see(cones);  // does nothing before the lap starts
  const auto correction = autocross_lap_.correction();
  if (known || !correction) {
    return {};
  }
  return {
    {Note::Level::INFO, "Autocross: found the cones of the start again. The pose drifted " +
                          std::to_string(std::lround(*correction)) + " m, so the finish moved"}};
}

void MissionCore::on_shutdown_closed(bool data, std::int64_t now_ns)
{
  circuit_closed_ = Reading{data, now_ns};
  circuit_opened_ = circuit_opened_ || !data;
}

void MissionCore::on_brake_applied(bool data, std::int64_t now_ns)
{
  brake_applied_ = Reading{data, now_ns};
}

void MissionCore::on_heartbeat(std::int64_t now_ns)
{
  const double now = static_cast<double>(now_ns) * 1e-9;
  if (!heartbeat_alive(now)) {
    healthy_since_ = now;
    // A gap can end between two ticks. The plants brake on that gap too, so
    // the next tick must still see it.
    heartbeat_broken_ = true;
  }
  last_heartbeat_ = now;
}

bool MissionCore::heartbeat_alive(double now) const
{
  if (!last_heartbeat_) {
    return false;
  }
  // A clock that goes back (sim time restarting) says nothing about how long
  // the heartbeat has been silent, so it counts as lost.
  const double age = now - *last_heartbeat_;
  return age >= 0.0 && age <= kHeartbeatGapS;
}

std::vector<Note> MissionCore::count_skidpad(const Pose & pose, const Pose & layout)
{
  const bool was_failed = !skidpad_laps_.failed().empty();
  const Pose local = to_layout(pose, layout);
  const auto event = skidpad_laps_.update(local.x, local.y, local.yaw);
  std::vector<Note> notes;
  if (event == kStart) {
    notes.push_back({Note::Level::INFO, "Skidpad: crossed the timing line, laps start"});
  } else if (event) {
    notes.push_back(
      {Note::Level::INFO, "Skidpad: lap " + std::to_string(skidpad_laps_.laps().size()) +
                            " done, " + std::string(*event)});
  }
  if (!skidpad_laps_.failed().empty() && !was_failed) {
    // Incorrect laps are a DNF (DD.4.3): the run never completes.
    notes.push_back(
      {Note::Level::ERROR, "Skidpad: " + skidpad_laps_.failed() + "; this run cannot complete"});
  }
  return notes;
}

std::vector<Note> MissionCore::follow_autocross(const Pose & pose)
{
  const auto end = autocross_lap_.update(pose);
  if (!end) {
    return {};
  }
  const auto whole = [](double value) { return std::to_string(std::lround(value)); };
  const std::string travel = whole(autocross_lap_.travel()) + " m";
  if (*end == AutocrossLap::End::NO_FINISH) {
    return {
      {Note::Level::ERROR, "Autocross: no finish in " + travel +
                             ", so the run ends here. The pose drifted too far, or the course is "
                             "not one closed loop"}};
  }
  // How far beside the start pose the lap closed shows the drift.
  return {
    {Note::Level::INFO, "Autocross: crossed the finish after " + travel + ", " +
                          whole(std::abs(autocross_lap_.place().y)) + " m beside the start pose"}};
}

std::optional<bool> MissionCore::latest(const std::optional<Reading> & reading, std::int64_t now_ns)
{
  // A clock that goes back makes the age negative, and the reading is then unknown.
  if (
    !reading || now_ns < reading->at_ns ||
    static_cast<double>(now_ns - reading->at_ns) / 1e9 > kVehicleGapS) {
    return std::nullopt;
  }
  return reading->value;
}

bool MissionCore::circuit_open(std::int64_t now_ns) const
{
  return config_.require_shutdown_circuit &&
         (circuit_opened_ || latest(circuit_closed_, now_ns) == false);
}

std::string_view MissionCore::vehicle_wait(std::int64_t now_ns) const
{
  if (!config_.require_shutdown_circuit) {
    return {};
  }
  if (circuit_open(now_ns)) {
    return "the shutdown circuit to close";
  }
  if (!latest(circuit_closed_, now_ns)) {
    return "the state of the shutdown circuit";
  }
  if (!latest(brake_applied_, now_ns)) {
    return "the state of the brake";
  }
  // Not whether the brake is off now: the rules want a brake that holds the car
  // in Ready (DO.1.1.1).
  return brake_works_ ? "" : "a brake check: open the shutdown circuit for 1 s, then close it";
}

void MissionCore::check_brake(std::int64_t now_ns, std::vector<Note> & notes)
{
  // The stack opens the circuit itself in EMERGENCY and with hold_brake_.
  if (!circuit_open(now_ns) && !hold_brake_ && state_ != State::EMERGENCY) {
    brake_due_ns_.reset();
    return;
  }
  if (!brake_due_ns_) {
    brake_due_ns_ = now_ns;
  }
  // A brake that comes on later than this does not count for this opening.
  const bool late = static_cast<double>(now_ns - *brake_due_ns_) / 1e9 >= kBrakeOnS;
  if (latest(brake_applied_, now_ns) == true) {
    brake_works_ = brake_works_ || !late;
    if (brake_works_) {
      // The circuit and the brake arrive in two messages. When the circuit closes, the
      // brake can be off at a tick that still counts the circuit as open.
      brake_due_ns_ = now_ns;
    }
  } else if (brake_works_ && late) {
    brake_works_ = false;
    notes.push_back({Note::Level::ERROR, "The shutdown circuit is open, but the brake is not on"});
  }
}

void MissionCore::wait_for(std::string text, std::vector<Note> & notes)
{
  if (text != waiting_) {
    notes.push_back({Note::Level::INFO, text});
    waiting_ = std::move(text);
  }
}

bool MissionCore::safety_settled(std::int64_t now_ns) const
{
  if (!config_.require_safety_heartbeat) {
    return true;
  }
  const double now = static_cast<double>(now_ns) * 1e-9;
  return heartbeat_alive(now) && now - healthy_since_ >= config_.safety_settle_s;
}

bool MissionCore::safety_lost(std::int64_t now_ns) const
{
  if (!config_.require_safety_heartbeat) {
    return false;
  }
  return heartbeat_broken_ || !heartbeat_alive(static_cast<double>(now_ns) * 1e-9);
}

Tick MissionCore::tick(std::int64_t now_ns)
{
  std::vector<Note> notes;
  if (config_.require_shutdown_circuit) {
    check_brake(now_ns, notes);
  }
  switch (state_) {
    case State::OFF:
      tick_off(now_ns, notes);
      break;
    case State::READY:
      tick_ready(now_ns, notes);
      break;
    case State::DRIVING:
      tick_driving(now_ns, notes);
      break;
    case State::EMERGENCY:
      tick_emergency(notes);
      break;
    case State::FINISHED:
      tick_finished(now_ns, notes);
      break;
  }
  circuit_opened_ = false;
  return Tick{state_, complete_, hold_brake_, state_number(state_), std::move(notes)};
}

void MissionCore::tick_off(std::int64_t now_ns, std::vector<Note> & notes)
{
  // An e-stop that arrived before READY (including the tail of the one
  // just reset) is stale. A supervisor that is still tripped, like
  // safety_node, keeps sending it and trips READY again.
  emergency_received_ = false;
  if (!driven_mission()) {
    wait_for(
      (mission_.empty() ? "No mission is selected"
                        : "The " + mission_ + " mission commands no motion") +
        ": staying in OFF",
      notes);
    return;
  }
  if (selected_ns_ && static_cast<double>(now_ns - *selected_ns_) / 1e9 < kPlannerChangeS) {
    path_available_ = false;
  }
  // First, because a person must act on it.
  if (const auto wait = vehicle_wait(now_ns); !wait.empty()) {
    wait_for("Waiting for " + std::string(wait), notes);
    return;
  }
  if (!can_drive()) {
    return;
  }
  if (!safety_settled(now_ns)) {
    // A sensor that never comes up keeps the car here, in OFF, rather than
    // arming safety and latching an emergency.
    wait_for("Waiting for a steady safety heartbeat before READY", notes);
    return;
  }
  waiting_.clear();
  // An e-stop on the same tick as a go wins and leaves that go unused.
  go_received_ = false;
  heartbeat_broken_ = false;
  transition(State::READY, notes);
  ready_enter_ns_ = now_ns;
  no_path_since_ns_.reset();
}

void MissionCore::tick_ready(std::int64_t now_ns, std::vector<Note> & notes)
{
  if (emergency_received_) {
    // Going via DRIVING would command one tick of motion first.
    emergency_received_ = false;
    transition(State::EMERGENCY, notes);
    return;
  }
  if (circuit_open(now_ns)) {
    // A person or a fault opened it. The brake is on (DO.1.1.1).
    notes.push_back({Note::Level::INFO, "The shutdown circuit opened in READY"});
    transition(State::EMERGENCY, notes);
    return;
  }
  if (const auto wait = vehicle_wait(now_ns); !wait.empty()) {
    // Like a lost heartbeat below: nobody has to reset a car that stands still.
    notes.push_back({Note::Level::INFO, "READY ends, waiting for " + std::string(wait)});
    transition(State::OFF, notes);
    return;
  }
  if (safety_lost(now_ns)) {
    // The car stands still, so this needs no reset. OFF waits for a steady
    // heartbeat again, and it releases the brake that the plants hold after
    // a gap. A go in READY would drive against that brake.
    notes.push_back({Note::Level::INFO, "Safety heartbeat lost in READY"});
    transition(State::OFF, notes);
    return;
  }
  if (can_drive()) {
    no_path_since_ns_.reset();
  } else if (!no_path_since_ns_) {
    no_path_since_ns_ = now_ns;
  } else if (static_cast<double>(now_ns - *no_path_since_ns_) / 1e9 >= kNoPathS) {
    // READY says that the car can drive after a go. Without a path it cannot.
    notes.push_back(
      {Note::Level::INFO,
       mission_ == kTeleop ? "The operator is not ready in READY" : "No path in READY"});
    transition(State::OFF, notes);
    return;
  }
  const double held = static_cast<double>(now_ns - ready_enter_ns_) / 1e9;
  const bool go = std::exchange(go_received_, false);
  if (held >= config_.ready_hold_sec) {
    if (can_drive() && (go || config_.auto_go)) {
      start_driving(now_ns, notes);
    }
    // One empty path must not lose the go. It waits for at most kNoPathS, because
    // READY ends then, and the next READY drops it.
    go_received_ = go && !can_drive();
  } else if (go) {
    // Dropped, not kept for the end of the hold: the car must not start
    // seconds after the operator pressed the button.
    notes.push_back({Note::Level::INFO, "Ignored a go: the READY hold is not over"});
  }
}

void MissionCore::start_driving(std::int64_t now_ns, std::vector<Note> & notes)
{
  transition(State::DRIVING, notes);
  driving_since_ns_ = now_ns;
  last_motion_ns_ = now_ns;
  moved_ = false;
  start_pose_ = pose_;
}

void MissionCore::tick_driving(std::int64_t now_ns, std::vector<Note> & notes)
{
  if (emergency_received_) {
    emergency_received_ = false;
    transition(State::EMERGENCY, notes);
    return;
  }
  // Latched, so the car does not start again by itself when the circuit
  // closes, for example with a phone that gets its signal back.
  if (circuit_open(now_ns)) {
    notes.push_back({Note::Level::ERROR, "The shutdown circuit opened in DRIVING"});
    transition(State::EMERGENCY, notes);
    return;
  }
  if (
    config_.require_shutdown_circuit &&
    !(latest(circuit_closed_, now_ns) && latest(brake_applied_, now_ns))) {
    notes.push_back(
      {Note::Level::ERROR, "No news of the shutdown circuit or the brake in DRIVING"});
    transition(State::EMERGENCY, notes);
    return;
  }
  if (safety_lost(now_ns)) {
    // Latched like any other trip, so the car does not start again by itself
    // when safety_node comes back.
    notes.push_back({Note::Level::ERROR, "Safety heartbeat lost in DRIVING"});
    transition(State::EMERGENCY, notes);
    return;
  }
  if (!start_pose_) {
    start_pose_ = pose_;  // odometry arrived after the go
  }
  if (!complete_ && mission_complete(now_ns)) {
    complete_ = true;
    notes.push_back({Note::Level::INFO, "Mission complete, braking"});
  }
  const auto since = [now_ns](std::int64_t then_ns) {
    return static_cast<double>(now_ns - then_ns) / 1e9;
  };
  // With the emergency brake on, motion gives no more time: a car that the
  // brake does not hold must not stay in DRIVING.
  if (std::exchange(moved_, false) && !hold_brake_) {
    last_motion_ns_ = now_ns;
  }
  if (
    complete_ && !hold_brake_ && speed_known_ && current_speed_ < kStoppedMps &&
    since(last_motion_ns_) >= kFinishStillS) {
    hold_brake_ = true;
    // The brake gets its own 30 s to hold the car.
    last_motion_ns_ = now_ns;
    held_since_ns_ = now_ns;
    notes.push_back({Note::Level::INFO, "Standing still after the finish, emergency brake on"});
  }
  if (hold_brake_) {
    const bool brake_missing =
      config_.require_shutdown_circuit && latest(brake_applied_, now_ns) != true;
    if (current_speed_ >= kHeldMps || brake_missing) {
      held_since_ns_ = now_ns;
    } else if (since(held_since_ns_) >= kHeldS) {
      transition(State::FINISHED, notes);
      return;
    }
  }
  if (since(last_motion_ns_) >= kStandstillS) {
    // A path or a pose that comes back would start the car again by itself.
    // EMERGENCY holds the brakes and needs a person's reset. FINISHED would
    // say that the mission is complete and that the brake holds the car.
    notes.push_back(
      {Note::Level::ERROR, hold_brake_ ? "The emergency brake did not hold the car for 30 s"
                                       : "No motion for 30 s in DRIVING"});
    transition(State::EMERGENCY, notes);
  }
}

void MissionCore::tick_finished(std::int64_t now_ns, std::vector<Note> & notes)
{
  // An emergency gives EMERGENCY, and a person's reset gives OFF (DO.1.1.1: a
  // remote stop in Finished gives Emergency, a released brake gives Off). A
  // lost safety heartbeat or a silent car changes nothing: the brake already
  // holds the car, and the crew may switch the stack off.
  if (emergency_received_ || circuit_open(now_ns)) {
    emergency_received_ = false;
    // The emergency wins, and it needs a reset that comes after it.
    reset_received_ = false;
    transition(State::EMERGENCY, notes);
  } else if (reset_received_) {
    end_run(notes);
  }
}

void MissionCore::tick_emergency(std::vector<Note> & notes)
{
  if (reset_received_) {
    emergency_received_ = false;
    end_run(notes);
  }
}

void MissionCore::end_run(std::vector<Note> & notes)
{
  reset_received_ = false;
  // Only here: on a person's reset and on the step to OFF, where nothing asks
  // for motion.
  hold_brake_ = false;
  complete_ = false;
  start_pose_.reset();
  autocross_lap_ = AutocrossLap(config_.autocross_finish_m);
  skidpad_laps_ = SkidpadLaps{};
  // The planner drops its route on this step to OFF too, and sends a new
  // layout with its next fit.
  skidpad_layout_.reset();
  path_available_ = false;
  // With the mission still selected, READY would come back with the next path,
  // while the crew pushes the car. That would also leave no time in OFF to
  // select another mission.
  mission_.clear();
  transition(State::OFF, notes);
}

bool MissionCore::mission_complete(std::int64_t now_ns) const
{
  if (mission_ == kInspection) {
    return static_cast<double>(now_ns - driving_since_ns_) / 1e9 >= kInspectionS;
  }
  if (mission_ == "autocross") {
    return autocross_lap_.end().has_value();
  }
  if (mission_ == "acceleration") {
    return distance_driven() >= kAccelFinishM;
  }
  if (mission_ == "skidpad") {
    return skidpad_laps_.complete();
  }
  // Teleop has no finish: it ends with an emergency or with the standstill
  // limit. The other missions never drive (kDrivenMissions).
  return false;
}

double MissionCore::distance_driven() const
{
  if (!start_pose_ || !pose_) {
    return 0.0;
  }
  const Pose & start = *start_pose_;
  return (pose_->x - start.x) * std::cos(start.yaw) + (pose_->y - start.y) * std::sin(start.yaw);
}

void MissionCore::transition(State new_state, std::vector<Note> & notes)
{
  notes.push_back(
    {Note::Level::INFO,
     "State: " + std::string(state_name(state_)) + " -> " + std::string(state_name(new_state))});
  state_ = new_state;
}

}  // namespace lhr_mission_manager
