#include <gtest/gtest.h>
#include <rcl/timer.h>

#include <chrono>
#include <cstdint>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <string>

#include "lhr_cpp/node_clock.hpp"
#include "lhr_cpp/test_clock.hpp"

namespace lhr_cpp
{
namespace
{

using std::chrono_literals::operator""ms;

constexpr std::int64_t kSecond = 1'000'000'000;
constexpr std::int64_t kMs = 1'000'000;

class NodeClockTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() { rclcpp::init(0, nullptr); }
  static void TearDownTestSuite() { rclcpp::shutdown(); }

  static std::shared_ptr<rclcpp::Node> make_node(bool sim_time)
  {
    rclcpp::NodeOptions options;
    options.parameter_overrides({{"use_sim_time", sim_time}});
    return std::make_shared<rclcpp::Node>("node_clock_test", options);
  }
};

rcl_clock_type_t clock_type(rclcpp::TimerBase & timer)
{
  rcl_clock_t * clock = nullptr;
  EXPECT_EQ(rcl_timer_clock(timer.get_timer_handle().get(), &clock), RCL_RET_OK);
  return clock->type;
}

TEST_F(NodeClockTest, TimersRunOnTheSteadyClockOrOnSimTime)
{
  // One node at a time: a second node of the same name leaks rcl's rosout publisher.
  for (const bool sim_time : {false, true}) {
    SCOPED_TRACE(sim_time);
    const auto node = make_node(sim_time);
    const auto timer = NodeClock(*node).create_timer(50ms, [] {});
    EXPECT_EQ(clock_type(*timer), sim_time ? RCL_ROS_TIME : RCL_STEADY_TIME);
  }
}

TEST_F(NodeClockTest, AStepOfTheSystemClockMovesOnlyTheStamp)
{
  for (const std::int64_t step : kClockSteps) {
    SCOPED_TRACE(step);
    const auto node = make_node(false);
    const auto steady = make_test_clock(7 * kSecond);
    const NodeClock clock(*node, steady);
    set_test_clock(*node->get_clock(), 100 * kSecond);
    int calls = 0;
    const auto timer = clock.create_timer(50ms, [&calls] { ++calls; });
    rclcpp::executors::SingleThreadedExecutor executor;
    executor.add_node(node);

    // 40 ms pass between the two reads. The system clock steps in them.
    set_test_clock(*steady, 7 * kSecond + 40 * kMs);
    set_test_clock(*node->get_clock(), 100 * kSecond + 40 * kMs + step);
    const auto now = clock.now();
    EXPECT_EQ(now.elapsed_ns, 7 * kSecond + 40 * kMs);
    EXPECT_DOUBLE_EQ(now.elapsed_s(), 7.04);
    EXPECT_EQ(now.stamp.nanoseconds(), 100 * kSecond + 40 * kMs + step);
    // The step makes no timer early and holds none back.
    EXPECT_EQ(due_timers(*node), 0U);
    executor.spin_all(std::chrono::nanoseconds{0});
    EXPECT_EQ(calls, 0);
    set_test_clock(*steady, 7 * kSecond + 50 * kMs);
    EXPECT_EQ(due_timers(*node), 1U);
    executor.spin_all(std::chrono::nanoseconds{0});
    EXPECT_EQ(calls, 1);
  }
}

TEST_F(NodeClockTest, SimTimeIsBothClocksAndItsPauseStopsBoth)
{
  const auto node = make_node(true);
  set_test_clock(*node->get_clock(), 3 * kSecond);
  // The steady clock has no part in sim time, so this one changes nothing.
  const auto unused = make_test_clock(7 * kSecond);
  const NodeClock clock(*node, unused);
  const auto timer = clock.create_timer(50ms, [] {});
  set_test_clock(*unused, 99 * kSecond);
  EXPECT_EQ(clock.now().elapsed_ns, 3 * kSecond);
  EXPECT_EQ(clock.now().stamp.nanoseconds(), 3 * kSecond);
  EXPECT_EQ(due_timers(*node), 0U);
  set_test_clock(*node->get_clock(), 3 * kSecond + 50 * kMs);
  EXPECT_EQ(clock.now().elapsed_ns, 3 * kSecond + 50 * kMs);
  EXPECT_EQ(due_timers(*node), 1U);
}

TEST_F(NodeClockTest, TheClockCannotChangeWhileTheNodeRuns)
{
  for (const bool sim_time : {false, true}) {
    SCOPED_TRACE(sim_time);
    const auto node = make_node(sim_time);
    node->declare_parameter("gain", 1.0);
    const NodeClock clock(*node);
    const auto change = node->set_parameter({"use_sim_time", !sim_time});
    EXPECT_FALSE(change.successful);
    EXPECT_NE(change.reason.find("restart the node"), std::string::npos) << change.reason;
    EXPECT_EQ(node->get_parameter("use_sim_time").as_bool(), sim_time);
    // The same value and every other parameter still pass.
    EXPECT_TRUE(node->set_parameter({"use_sim_time", sim_time}).successful);
    EXPECT_TRUE(node->set_parameter({"gain", 2.0}).successful);
  }
}

}  // namespace
}  // namespace lhr_cpp
