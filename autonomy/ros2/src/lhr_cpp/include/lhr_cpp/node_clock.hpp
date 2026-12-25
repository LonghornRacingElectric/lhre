// The two clocks of a node on the car: the system clock for message headers,
// and a clock that never steps for its timers, ages and intervals (#611).
#pragma once

#include <chrono>
#include <cstdint>
#include <functional>
#include <rclcpp/rclcpp.hpp>

namespace lhr_cpp
{

// One read of both clocks.
struct ClockReading
{
  // The node's clock, for message headers. It can step on the car, so compare
  // it only with other stamps.
  rclcpp::Time stamp;
  // The time that the timers follow, for ages and intervals. Its zero is
  // arbitrary on the car, so compare it only with other readings.
  std::int64_t elapsed_ns;

  double elapsed_s() const { return static_cast<double>(elapsed_ns) * 1e-9; }
};

// Picks the clock of a node's timers, ages and intervals from use_sim_time.
// Without sim time it is a steady clock, so a step of the system clock neither
// stops a timer nor changes an age. With sim time both clocks are /clock: a
// pause of /clock stops the timers and the ages together.
//
// The choice holds for the life of the node: it refuses a later change of
// use_sim_time, because the timers and the stored times cannot move to the
// other clock.
class NodeClock
{
public:
  // steady replaces the steady clock, so that a test can set the time.
  explicit NodeClock(rclcpp::Node & node, rclcpp::Clock::SharedPtr steady = nullptr);

  ClockReading now() const;
  // Like rclcpp::Node::create_timer, but on the clock of elapsed_ns.
  rclcpp::TimerBase::SharedPtr create_timer(
    std::chrono::nanoseconds period, std::function<void()> callback) const;

private:
  rclcpp::node_interfaces::NodeBaseInterface::SharedPtr node_base_;
  rclcpp::node_interfaces::NodeTimersInterface::SharedPtr node_timers_;
  rclcpp::Clock::SharedPtr stamp_clock_;
  rclcpp::Clock::SharedPtr elapsed_clock_;
  rclcpp::node_interfaces::OnSetParametersCallbackHandle::SharedPtr use_sim_time_guard_;
};

}  // namespace lhr_cpp
