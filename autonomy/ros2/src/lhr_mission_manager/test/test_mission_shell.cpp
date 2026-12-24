// The shell: the node's parameters (names, types, defaults), the topics it
// subscribes to under each mission, message decoding, and handlers through
// to a published tick. Nothing spins an executor or waits
// on discovery. use_sim_time with no /clock holds the node's time at zero.
#include <gtest/gtest.h>
#include <rcl/time.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <limits>
#include <map>
#include <memory>
#include <numbers>
#include <rclcpp/rclcpp.hpp>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

#include "lhr_mission_manager/mission_shell.hpp"

namespace lhr_mission_manager
{
namespace
{

class MissionShellTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() { rclcpp::init(0, nullptr); }
  static void TearDownTestSuite() { rclcpp::shutdown(); }

  static rclcpp::NodeOptions sim_time(std::vector<rclcpp::Parameter> overrides = {})
  {
    overrides.emplace_back("use_sim_time", true);
    rclcpp::NodeOptions options;
    options.parameter_overrides(overrides);
    return options;
  }
};

TEST_F(MissionShellTest, DeclaresItsParametersAndNoOthers)
{
  MissionShell shell(sim_time());
  EXPECT_EQ(shell.get_name(), std::string("mission_manager"));
  const std::map<std::string, double> doubles = {
    {"ready_hold_sec", 5.0},
    {"status_hz", 10.0},
    {"safety_settle_s", 2.0},
    {"autocross_finish_m", 10.0}};
  const std::map<std::string, bool> bools = {
    {"auto_go", true}, {"require_safety_heartbeat", false}, {"keep_lapping", false}};
  std::set<std::string> expected = {"mission"};
  // as_double() and the others throw on the wrong type, so these check it.
  EXPECT_EQ(shell.get_parameter("mission").as_string(), "autocross");
  for (const auto & [name, value] : doubles) {
    EXPECT_EQ(shell.get_parameter(name).as_double(), value) << name;
    expected.insert(name);
  }
  for (const auto & [name, value] : bools) {
    EXPECT_EQ(shell.get_parameter(name).as_bool(), value) << name;
    expected.insert(name);
  }
  EXPECT_EQ(expected.size(), 8U);
  std::set<std::string> declared;
  for (const auto & name : shell.list_parameters({}, 0).names) {
    // Every rclcpp node declares these two, and the QoS overrides of its own
    // /clock and /parameter_events.
    if (
      name != "use_sim_time" && name != "start_type_description_service" &&
      name.rfind("qos_overrides.", 0) != 0) {
      declared.insert(name);
    }
  }
  EXPECT_EQ(declared, expected);
  // The defaults reach the core.
  const MissionConfig defaults;
  EXPECT_EQ(shell.core().config().mission, defaults.mission);
  EXPECT_EQ(shell.core().config().auto_go, defaults.auto_go);
  EXPECT_EQ(shell.core().config().ready_hold_sec, defaults.ready_hold_sec);
  EXPECT_EQ(shell.core().config().require_safety_heartbeat, defaults.require_safety_heartbeat);
  EXPECT_EQ(shell.core().config().safety_settle_s, defaults.safety_settle_s);
  EXPECT_EQ(shell.core().config().autocross_finish_m, defaults.autocross_finish_m);
  EXPECT_EQ(shell.core().config().keep_lapping, defaults.keep_lapping);
}

TEST_F(MissionShellTest, TakesParameterOverrides)
{
  MissionShell shell(sim_time({
    {"mission", "acceleration"},
    {"auto_go", false},
    {"ready_hold_sec", 0.0},
    {"require_safety_heartbeat", true},
    {"safety_settle_s", 3.5},
    {"autocross_finish_m", 8.5},
    {"keep_lapping", true},
  }));
  EXPECT_EQ(shell.core().config().mission, "acceleration");
  EXPECT_FALSE(shell.core().config().auto_go);
  EXPECT_EQ(shell.core().config().ready_hold_sec, 0.0);
  EXPECT_TRUE(shell.core().config().require_safety_heartbeat);
  EXPECT_EQ(shell.core().config().safety_settle_s, 3.5);
  EXPECT_EQ(shell.core().config().autocross_finish_m, 8.5);
  EXPECT_TRUE(shell.core().config().keep_lapping);
}

TEST_F(MissionShellTest, RefusesAnAutocrossFinishThatTheCarCannotStopAfter)
{
  for (const double finish : {-1.0, 31.0, std::numeric_limits<double>::quiet_NaN()}) {
    EXPECT_THROW(MissionShell(sim_time({{"autocross_finish_m", finish}})), std::invalid_argument)
      << finish;
  }
}

TEST_F(MissionShellTest, TicksAtStatusHzTruncatedToNanoseconds)
{
  EXPECT_EQ(MissionShell(sim_time()).tick_period(), std::chrono::milliseconds(100));
  // 1 / 30 s is 33333333.33 ns; the timer keeps the whole nanoseconds.
  EXPECT_EQ(
    MissionShell(sim_time({{"status_hz", 30.0}})).tick_period(),
    std::chrono::nanoseconds(static_cast<std::int64_t>(1.0 / 30.0 * 1e9)));
}

TEST_F(MissionShellTest, RefusesAStatusRateThatIsNotPositive)
{
  // The node cannot run without a tick.
  EXPECT_THROW(MissionShell(sim_time({{"status_hz", 0.0}})), std::invalid_argument);
  EXPECT_THROW(MissionShell(sim_time({{"status_hz", -5.0}})), std::invalid_argument);
  EXPECT_THROW(
    MissionShell(sim_time({{"status_hz", std::numeric_limits<double>::quiet_NaN()}})),
    std::invalid_argument);
  // 1 / inf is a zero period: a timer that never waits.
  EXPECT_THROW(
    MissionShell(sim_time({{"status_hz", std::numeric_limits<double>::infinity()}})),
    std::invalid_argument);
}

TEST_F(MissionShellTest, RefusesAStatusRateWhosePeriodOverflowsNanoseconds)
{
  // 1e-10 Hz is a 1e19 ns period, past int64's 9.2e18; 1e-9 Hz (1e18 ns)
  // still fits, so the limit refuses only what can't be cast.
  EXPECT_THROW(MissionShell(sim_time({{"status_hz", 1e-10}})), std::invalid_argument);
  EXPECT_THROW(
    MissionShell(sim_time({{"status_hz", std::numeric_limits<double>::denorm_min()}})),
    std::invalid_argument);
  EXPECT_EQ(
    MissionShell(sim_time({{"status_hz", 1e-9}})).tick_period(),
    std::chrono::nanoseconds(static_cast<std::int64_t>(1.0 / 1e-9 * 1e9)));
}

TEST_F(MissionShellTest, RefusesAStatusRateAboveOneKilohertz)
{
  // 1e12 Hz truncated to a 0 ns timer and 1e6 Hz is a 1 us one; both fire
  // back to back. 1 kHz (1 ms) still fits.
  EXPECT_THROW(MissionShell(sim_time({{"status_hz", 1e12}})), std::invalid_argument);
  EXPECT_THROW(MissionShell(sim_time({{"status_hz", 1e6}})), std::invalid_argument);
  EXPECT_THROW(MissionShell(sim_time({{"status_hz", 1000.5}})), std::invalid_argument);
  EXPECT_EQ(
    MissionShell(sim_time({{"status_hz", 1000.0}})).tick_period(), std::chrono::milliseconds(1));
}

TEST_F(MissionShellTest, RefusesAnUnknownMissionAndListsTheNames)
{
  // A misspelled name used to drive as a mission that never completes.
  for (const std::string name : {"rally", "Autocross", "autocros", ""}) {
    try {
      MissionShell shell(sim_time({{"mission", name}}));
      FAIL() << name << " was accepted";
    } catch (const std::invalid_argument & error) {
      EXPECT_EQ(
        std::string(error.what()),
        "Unknown mission \"" + name +
          "\", expected one of ['inspection', 'manual', 'ebs_test', 'acceleration', 'skidpad', "
          "'autocross']");
    }
  }
}

std::set<std::string> topics(const MissionShell & shell)
{
  const auto names = shell.subscribed_topics();
  return {names.begin(), names.end()};
}

TEST_F(MissionShellTest, SubscribesToTheHeartbeatAndLayoutOnlyWhenTheyMatter)
{
  // Nothing from the sim's scorer: the car has none.
  const std::set<std::string> always = {
    "/lhr/mission/go", "/lhr/mission/emergency", "/lhr/mission/reset", "/lhr/track/centerline",
    "/lhr/vehicle/odom"};
  EXPECT_EQ(topics(MissionShell(sim_time())), always);
  std::set<std::string> safety = always;
  safety.insert("/lhr/safety/heartbeat");
  EXPECT_EQ(topics(MissionShell(sim_time({{"require_safety_heartbeat", true}}))), safety);
  std::set<std::string> skidpad = always;
  skidpad.insert("/lhr/skidpad/layout");
  EXPECT_EQ(topics(MissionShell(sim_time({{"mission", "skidpad"}}))), skidpad);
}

TEST(PythonFloat, WritesDoublesAsPythonsStrDoes)
{
  const std::vector<std::pair<double, std::string>> cases = {
    {5.0, "5.0"},
    {0.0, "0.0"},
    {-0.0, "-0.0"},
    {0.25, "0.25"},
    {2.5, "2.5"},
    {0.1, "0.1"},
    {123456.789, "123456.789"},
    {100000.0, "100000.0"},
    {0.0001, "0.0001"},
    {0.00001, "1e-05"},
    {1e16, "1e+16"},
    {1.5e16, "1.5e+16"},
    {1e15, "1000000000000000.0"},
    {-3.25, "-3.25"},
    {1e100, "1e+100"},
    {std::numeric_limits<double>::infinity(), "inf"},
    {-std::numeric_limits<double>::infinity(), "-inf"},
    {std::numeric_limits<double>::quiet_NaN(), "nan"},
  };
  for (const auto & [value, text] : cases) {
    EXPECT_EQ(python_float(value), text) << text;
  }
}

std_msgs::msg::Bool::ConstSharedPtr flag(bool data)
{
  auto msg = std::make_shared<std_msgs::msg::Bool>();
  msg->data = data;
  return msg;
}

nav_msgs::msg::Path::ConstSharedPtr path(std::size_t poses)
{
  auto msg = std::make_shared<nav_msgs::msg::Path>();
  msg->poses.resize(poses);
  return msg;
}

nav_msgs::msg::Odometry::ConstSharedPtr odom(
  double x, double y, double yaw, double vx, double vy = 0.0)
{
  auto msg = std::make_shared<nav_msgs::msg::Odometry>();
  msg->pose.pose.position.x = x;
  msg->pose.pose.position.y = y;
  msg->pose.pose.orientation.z = std::sin(yaw / 2.0);
  msg->pose.pose.orientation.w = std::cos(yaw / 2.0);
  msg->twist.twist.linear.x = vx;
  msg->twist.twist.linear.y = vy;
  return msg;
}

// A unit quaternion (x, y, z, w) with distinct components, so one read in
// another order gives another yaw.
std::array<double, 4> distinct_quaternion()
{
  const double norm = std::sqrt(0.1 * 0.1 + 0.3 * 0.3 + 0.5 * 0.5 + 0.8 * 0.8);
  return {0.1 / norm, 0.3 / norm, 0.5 / norm, 0.8 / norm};
}

double yaw_of(const std::array<double, 4> & q)
{
  return yaw_from_quaternion(q[0], q[1], q[2], q[3]);
}

TEST(MessageDecoding, AnyOrderButTheReversalChangesTheYaw)
{
  // What makes the two field-by-field tests below catch a swapped field. The
  // one exception is the full reversal: yaw(x, y, z, w) equals yaw(w, z, y, x)
  // for every quaternion, so reading it reversed changes nothing.
  const auto q = distinct_quaternion();
  const std::array<double, 4> reversed = {q[3], q[2], q[1], q[0]};
  auto order = q;  // ascending, so next_permutation gives every order
  int orders = 0;
  do {
    if (order == q || order == reversed) {
      EXPECT_EQ(yaw_of(order), yaw_of(q));
    } else {
      EXPECT_GT(std::abs(yaw_of(order) - yaw_of(q)), 0.1);
    }
    ++orders;
  } while (std::next_permutation(order.begin(), order.end()));
  EXPECT_EQ(orders, 24);
}

TEST_F(MissionShellTest, OdometryReachesTheCoreFieldByField)
{
  const auto q = distinct_quaternion();
  auto msg = std::make_shared<nav_msgs::msg::Odometry>();
  msg->pose.pose.position.x = 12.5;
  msg->pose.pose.position.y = -3.25;
  msg->pose.pose.position.z = 40.0;
  msg->pose.pose.orientation.x = q[0];
  msg->pose.pose.orientation.y = q[1];
  msg->pose.pose.orientation.z = q[2];
  msg->pose.pose.orientation.w = q[3];
  msg->twist.twist.linear.x = 3.0;
  msg->twist.twist.linear.y = 4.0;
  msg->twist.twist.linear.z = 50.0;  // not part of the speed
  MissionShell shell(sim_time());
  shell.on_odom(msg);
  ASSERT_TRUE(shell.core().pose());
  EXPECT_EQ(shell.core().pose()->x, 12.5);
  EXPECT_EQ(shell.core().pose()->y, -3.25);
  EXPECT_EQ(shell.core().pose()->yaw, yaw_of(q));
  EXPECT_EQ(shell.core().current_speed(), 5.0);
}

TEST_F(MissionShellTest, LayoutReachesTheCoreFieldByField)
{
  const auto q = distinct_quaternion();
  auto msg = std::make_shared<geometry_msgs::msg::PoseStamped>();
  msg->pose.position.x = -7.5;
  msg->pose.position.y = 20.0;
  msg->pose.position.z = 40.0;
  msg->pose.orientation.x = q[0];
  msg->pose.orientation.y = q[1];
  msg->pose.orientation.z = q[2];
  msg->pose.orientation.w = q[3];
  MissionShell shell(sim_time({{"mission", "skidpad"}}));
  shell.on_layout(msg);
  ASSERT_TRUE(shell.core().skidpad_layout());
  EXPECT_EQ(shell.core().skidpad_layout()->x, -7.5);
  EXPECT_EQ(shell.core().skidpad_layout()->y, 20.0);
  EXPECT_EQ(shell.core().skidpad_layout()->yaw, yaw_of(q));
}

TEST_F(MissionShellTest, HandlersReachTheCoreAndTheTickDecides)
{
  MissionShell shell(sim_time({{"ready_hold_sec", 0.0}}));
  EXPECT_EQ(shell.tick().state, State::OFF);
  shell.on_centerline(path(0));
  EXPECT_EQ(shell.tick().state, State::OFF);
  shell.on_centerline(path(4));
  EXPECT_EQ(shell.tick().state, State::READY);
  EXPECT_EQ(shell.tick().state, State::DRIVING);

  // Odometry decodes position, quaternion yaw and both speed components.
  shell.on_odom(odom(1.0, 2.0, 0.5, 3.0, 4.0));
  ASSERT_TRUE(shell.core().pose());
  EXPECT_EQ(shell.core().pose()->x, 1.0);
  EXPECT_EQ(shell.core().pose()->y, 2.0);
  EXPECT_NEAR(shell.core().pose()->yaw, 0.5, 1e-15);
  EXPECT_EQ(shell.core().current_speed(), 5.0);

  EXPECT_FALSE(shell.tick().complete);
  EXPECT_FALSE(shell.core().autocross_lap().end());
  Tick tick = shell.tick();

  // A stop anywhere but past the finish is no FINISHED.
  shell.on_odom(odom(1.0, 2.0, 0.5, 0.0));
  EXPECT_EQ(shell.tick().state, State::DRIVING);

  // A lap round a 15 m circle from that pose, then a stop: complete, then
  // FINISHED.
  double a = 0.0;
  for (; !tick.complete && a < 4.0 * std::numbers::pi; a += 0.02) {
    const double ahead = 15.0 * std::sin(a);
    const double left = 15.0 * (1.0 - std::cos(a));
    shell.on_odom(odom(
      1.0 + ahead * std::cos(0.5) - left * std::sin(0.5),
      2.0 + ahead * std::sin(0.5) + left * std::cos(0.5), 0.5 + a, 5.0));
    tick = shell.tick();
  }
  // 10 m ahead of the start is 0.73 rad into the second lap.
  EXPECT_NEAR(a, 2.0 * std::numbers::pi + 0.75, 0.05);
  EXPECT_TRUE(tick.complete);
  EXPECT_EQ(tick.state, State::DRIVING);
  shell.on_odom(odom(1.0, 2.0, 0.5, 0.0));
  tick = shell.tick();
  EXPECT_EQ(tick.state, State::FINISHED);
  EXPECT_EQ(tick.state_num, 3.0);
}

// How often a captured log says that the odometry was not finite.
int warnings(const std::string & log)
{
  const std::string text = "Ignored a NaN or an infinity in the odometry.";
  int found = 0;
  for (auto at = log.find(text); at != std::string::npos; at = log.find(text, at + 1)) {
    ++found;
  }
  return found;
}

TEST_F(MissionShellTest, ANanKeepsThePoseOrTheSpeed)
{
  MissionShell shell(sim_time());
  testing::internal::CaptureStderr();
  shell.on_odom(odom(1.0, 2.0, 0.5, 3.0, 4.0));
  EXPECT_EQ(warnings(testing::internal::GetCapturedStderr()), 0);
  const double nan = std::numeric_limits<double>::quiet_NaN();
  // The second bad sample comes inside the 5 s of the throttle.
  testing::internal::CaptureStderr();
  shell.on_odom(odom(nan, 2.0, 0.5, 6.0));
  EXPECT_FALSE(shell.core().odom_finite());
  ASSERT_TRUE(shell.core().pose());
  EXPECT_EQ(shell.core().pose()->x, 1.0);
  EXPECT_EQ(shell.core().current_speed(), 6.0);
  shell.on_odom(odom(7.0, 2.0, 0.5, nan));
  EXPECT_FALSE(shell.core().odom_finite());
  EXPECT_EQ(shell.core().pose()->x, 7.0);
  EXPECT_EQ(shell.core().current_speed(), 6.0);
  shell.on_odom(odom(8.0, 2.0, 0.5, 1.0));
  EXPECT_TRUE(shell.core().odom_finite());
  EXPECT_EQ(warnings(testing::internal::GetCapturedStderr()), 1);
}

TEST_F(MissionShellTest, GoEmergencyAndResetReachTheCore)
{
  MissionShell shell(sim_time({{"auto_go", false}}));
  shell.on_centerline(path(1));
  shell.tick();
  shell.tick();
  EXPECT_EQ(shell.tick().state, State::READY);
  shell.on_go(flag(true));
  EXPECT_EQ(shell.tick().state, State::DRIVING);
  shell.on_emergency(flag(true));
  EXPECT_EQ(shell.tick().state, State::EMERGENCY);
  shell.on_reset(flag(false));
  EXPECT_EQ(shell.tick().state, State::EMERGENCY);
  shell.on_reset(flag(true));
  EXPECT_EQ(shell.tick().state, State::OFF);
}

TEST_F(MissionShellTest, HeartbeatsAtOneTimeNeverSettle)
{
  // With the clock held at zero every beat lands at once, so the run never
  // lasts the settle time: OFF until a real clock moves.
  MissionShell shell(sim_time({{"require_safety_heartbeat", true}}));
  shell.on_centerline(path(1));
  EXPECT_FALSE(shell.core().last_heartbeat());
  for (int i = 0; i < 5; ++i) {
    shell.on_heartbeat(std::make_shared<std_msgs::msg::UInt32>());
  }
  // The beats arrived, at the node's time.
  EXPECT_EQ(shell.core().last_heartbeat(), 0.0);
  EXPECT_EQ(shell.tick().state, State::OFF);
  EXPECT_FALSE(shell.core().safety_settled(0));
}

TEST_F(MissionShellTest, AHeartbeatThatStopsEndsTheDriveOnTheNodesClock)
{
  MissionShell shell(sim_time({
    {"auto_go", false},
    {"require_safety_heartbeat", true},
    {"safety_settle_s", 0.0},
  }));
  const auto set_time = [&shell](std::int64_t ns) {
    return rcl_set_ros_time_override(shell.get_clock()->get_clock_handle(), ns) == RCL_RET_OK;
  };
  ASSERT_TRUE(set_time(2'000'000'000));
  shell.on_centerline(path(1));
  shell.on_heartbeat(std::make_shared<std_msgs::msg::UInt32>());
  EXPECT_EQ(shell.tick().state, State::READY);
  shell.on_go(flag(true));
  EXPECT_EQ(shell.tick().state, State::DRIVING);
  ASSERT_TRUE(set_time(2'250'000'000));
  EXPECT_EQ(shell.tick().state, State::DRIVING);
  ASSERT_TRUE(set_time(2'250'000'001));
  EXPECT_EQ(shell.tick().state, State::EMERGENCY);
}

TEST_F(MissionShellTest, TheMissionsWithoutADriveStillStartTheNode)
{
  for (const char * mission : {"manual", "ebs_test"}) {
    MissionShell shell(sim_time({{"mission", mission}, {"ready_hold_sec", 0.0}}));
    shell.on_centerline(path(1));
    shell.tick();
    EXPECT_EQ(shell.tick().state, State::OFF) << mission;
  }
}

TEST_F(MissionShellTest, LayoutDecodesPositionAndYaw)
{
  MissionShell shell(sim_time({{"mission", "skidpad"}}));
  auto layout = std::make_shared<geometry_msgs::msg::PoseStamped>();
  layout->pose.position.x = 12.0;
  layout->pose.position.y = -40.0;
  layout->pose.orientation.z = std::sin(1.1);
  layout->pose.orientation.w = std::cos(1.1);
  shell.on_layout(layout);
  ASSERT_TRUE(shell.core().skidpad_layout());
  EXPECT_EQ(shell.core().skidpad_layout()->x, 12.0);
  EXPECT_EQ(shell.core().skidpad_layout()->y, -40.0);
  EXPECT_NEAR(shell.core().skidpad_layout()->yaw, 2.2, 1e-12);
}

}  // namespace
}  // namespace lhr_mission_manager
