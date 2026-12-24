// Clocks that a test sets, so that a test can step the system clock.
#pragma once

#include <rcl/time.h>

#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <stdexcept>

namespace lhr_cpp
{

// Put a ROS clock at time_ns, in either direction. A node's own clock is one.
// Without use_sim_time it then stands in for the system clock.
inline void set_test_clock(rclcpp::Clock & clock, std::int64_t time_ns)
{
  rcl_clock_t * handle = clock.get_clock_handle();
  if (
    rcl_enable_ros_time_override(handle) != RCL_RET_OK ||
    rcl_set_ros_time_override(handle, time_ns) != RCL_RET_OK) {
    throw std::invalid_argument("Only a ROS clock can take the time of a test");
  }
}

// The steps of the system clock that the tests of the nodes use, in ns.
inline constexpr std::array<std::int64_t, 4> kClockSteps{
  5'000'000'000, -5'000'000'000, 150'000'000, -150'000'000};

// A clock at time_ns to give a NodeClock in place of its steady clock.
inline rclcpp::Clock::SharedPtr make_test_clock(std::int64_t time_ns)
{
  auto clock = std::make_shared<rclcpp::Clock>(RCL_ROS_TIME);
  set_test_clock(*clock, time_ns);
  return clock;
}

// How many timers of the node an executor would call now.
inline std::size_t due_timers(rclcpp::Node & node)
{
  std::size_t due = 0;
  node.for_each_callback_group([&due](const rclcpp::CallbackGroup::SharedPtr & group) {
    group->find_timer_ptrs_if([&due](const rclcpp::TimerBase::SharedPtr & timer) {
      due += timer->is_ready() ? 1U : 0U;
      return false;
    });
  });
  return due;
}

// Whether the first timer of a new node comes due period_ns after now on the
// steady clock, and no sooner or later when the node's system clock steps.
inline bool first_timer_follows(rclcpp::Node & node, rclcpp::Clock & steady, std::int64_t period_ns)
{
  constexpr std::int64_t kSystem = 100'000'000'000;
  const std::int64_t start = steady.now().nanoseconds();
  set_test_clock(steady, start + period_ns - 1);
  for (const std::int64_t step : kClockSteps) {
    set_test_clock(*node.get_clock(), kSystem);
    set_test_clock(*node.get_clock(), kSystem + step);
    if (due_timers(node) != 0) {
      return false;
    }
  }
  set_test_clock(*node.get_clock(), kSystem - 5'000'000'000);
  set_test_clock(steady, start + period_ns);
  return due_timers(node) == 1;
}

}  // namespace lhr_cpp
