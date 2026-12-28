// The shell: the node's parameters (names, types, defaults), the topics it
// subscribes to under each mission, message decoding, and handlers through
// to a tick. use_sim_time with no /clock holds the node's time at zero. The
// MissionShellIo tests run the node on its topics. No test waits on
// discovery.
#include <gtest/gtest.h>
#include <rcl/time.h>
#include <rcutils/time.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <limits>
#include <map>
#include <memory>
#include <numbers>
#include <rclcpp/rclcpp.hpp>
#include <rosgraph_msgs/msg/clock.hpp>
#include <set>
#include <stdexcept>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

#include "lhr_cpp/test_clock.hpp"
#include "lhr_cpp/test_parameters.hpp"
#include "lhr_mission_manager/mission_shell.hpp"

// The log throttles read the steady clock through a function of librcutils. The definition in the
// test program replaces it, so a test can move the clock on and does not have to wait.
namespace
{
std::atomic<std::int64_t> skipped_ns{0};
void skip(std::chrono::nanoseconds time) { skipped_ns += time.count(); }
}  // namespace
rcutils_ret_t rcutils_steady_time_now(rcutils_time_point_value_t * now)
{
  *now = std::chrono::nanoseconds(std::chrono::steady_clock::now().time_since_epoch()).count();
  *now += skipped_ns;
  return RCUTILS_RET_OK;
}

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
    {"auto_go", false},
    {"require_safety_heartbeat", false},
    {"require_shutdown_circuit", false},
    {"keep_lapping", false}};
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
  EXPECT_EQ(expected.size(), 9U);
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
  EXPECT_EQ(shell.core().config().require_shutdown_circuit, defaults.require_shutdown_circuit);
  EXPECT_EQ(shell.core().config().autocross_finish_m, defaults.autocross_finish_m);
  EXPECT_EQ(shell.core().config().keep_lapping, defaults.keep_lapping);
}

TEST_F(MissionShellTest, TakesParameterOverrides)
{
  MissionShell shell(sim_time({
    {"mission", "acceleration"},
    {"auto_go", true},
    {"ready_hold_sec", 0.0},
    {"require_safety_heartbeat", true},
    {"safety_settle_s", 3.5},
    {"require_shutdown_circuit", true},
    {"autocross_finish_m", 8.5},
    {"keep_lapping", true},
  }));
  EXPECT_EQ(shell.core().config().mission, "acceleration");
  EXPECT_TRUE(shell.core().config().auto_go);
  EXPECT_EQ(shell.core().config().ready_hold_sec, 0.0);
  EXPECT_TRUE(shell.core().config().require_safety_heartbeat);
  EXPECT_EQ(shell.core().config().safety_settle_s, 3.5);
  EXPECT_TRUE(shell.core().config().require_shutdown_circuit);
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
  for (const std::string name : {"rally", "Autocross", "autocros", " "}) {
    try {
      MissionShell shell(sim_time({{"mission", name}}));
      FAIL() << name << " was accepted";
    } catch (const std::invalid_argument & error) {
      EXPECT_EQ(
        std::string(error.what()),
        "Unknown mission \"" + name +
          "\", expected one of ['inspection', 'manual', 'ebs_test', 'acceleration', 'skidpad', "
          "'autocross', 'teleop']");
    }
  }
}

std::set<std::string> topics(const MissionShell & shell)
{
  const auto names = shell.subscribed_topics();
  return {names.begin(), names.end()};
}

TEST_F(MissionShellTest, SubscribesToTheHeartbeatAndConesOnlyWhenTheyMatter)
{
  // Nothing from the sim's scorer: the car has none. The layout in each mission, because skidpad
  // can be the next one.
  const std::set<std::string> always = {
    "/lhr/mission/select",   "/lhr/mission/go",   "/lhr/mission/emergency", "/lhr/mission/reset",
    "/lhr/track/centerline", "/lhr/vehicle/odom", "/lhr/skidpad/layout",    "/lhr/teleop/ready"};
  EXPECT_EQ(topics(MissionShell(sim_time({{"keep_lapping", true}}))), always);
  std::set<std::string> with_cones = always;
  with_cones.insert("/lhr/sensor/cones_detected");
  EXPECT_EQ(topics(MissionShell(sim_time())), with_cones);
  std::set<std::string> safety = with_cones;
  safety.insert("/lhr/safety/heartbeat");
  EXPECT_EQ(topics(MissionShell(sim_time({{"require_safety_heartbeat", true}}))), safety);
  std::set<std::string> circuit = with_cones;
  circuit.insert({"/lhr/vehicle/shutdown_closed", "/lhr/vehicle/brake_applied"});
  EXPECT_EQ(topics(MissionShell(sim_time({{"require_shutdown_circuit", true}}))), circuit);
  // The cones too, because autocross can be the next mission.
  EXPECT_EQ(topics(MissionShell(sim_time({{"mission", "skidpad"}}))), with_cones);
}

TEST_F(MissionShellTest, SubscribesReliably)
{
  // The operator sends a go or a reset once. A best-effort subscription can lose it.
  for (const std::string mission : {"skidpad", "autocross"}) {
    const MissionShell shell(sim_time(
      {{"mission", mission},
       {"require_safety_heartbeat", true},
       {"require_shutdown_circuit", true}}));
    for (const auto & name : shell.subscribed_topics()) {
      int found = 0;
      for (const auto & endpoint : shell.get_subscriptions_info_by_topic(name)) {
        if (endpoint.node_name() == shell.get_name()) {
          ++found;
          EXPECT_EQ(endpoint.qos_profile().reliability(), rclcpp::ReliabilityPolicy::Reliable)
            << name;
        }
      }
      EXPECT_GE(found, 1) << name;
    }
  }
}

TEST_F(MissionShellTest, ReadsTheConesOfAllSidesAndNoOtherMarker)
{
  using visualization_msgs::msg::Marker;
  using visualization_msgs::msg::MarkerArray;
  const auto add = [](MarkerArray & map, const std::string & ns, int action, double x, double y) {
    Marker marker;
    marker.ns = ns;
    marker.action = action;
    marker.pose.position.x = x;
    marker.pose.position.y = y;
    map.markers.push_back(marker);
  };
  auto map = std::make_shared<MarkerArray>();
  // A circle of 15 m radius, and four cones before and after the line.
  for (double a = 0.1; a < 2.0 * std::numbers::pi; a += 0.25) {
    add(*map, "right_cones", Marker::ADD, 16.8 * std::sin(a), 15.0 - 16.8 * std::cos(a));
    add(*map, "left_cones", Marker::ADD, 13.2 * std::sin(a), 15.0 - 13.2 * std::cos(a));
  }
  for (const double x : {4.0, 6.0}) {
    add(*map, "cones", Marker::ADD, x, -3.0);
    add(*map, "cones", Marker::ADD, x, 4.0);
  }
  MissionShell shell(sim_time({{"auto_go", true}, {"ready_hold_sec", 0.0}}));
  auto path = std::make_shared<nav_msgs::msg::Path>();
  path->poses.resize(1);
  shell.on_centerline(path);
  shell.tick();
  shell.tick();
  for (double a = 0.0; a < 2.0 * std::numbers::pi + 0.3; a += 0.02) {
    auto odom = std::make_shared<nav_msgs::msg::Odometry>();
    odom->pose.pose.position.x = 15.0 * std::sin(a);
    odom->pose.pose.position.y = 15.0 * (1.0 - std::cos(a));
    odom->pose.pose.orientation.z = std::sin(a / 2.0);
    odom->pose.pose.orientation.w = std::cos(a / 2.0);
    shell.on_odom(odom);
    auto now = std::make_shared<MarkerArray>(*map);
    if (a > 4.0) {
      // These would spoil the match.
      for (int i = 0; i < 10; ++i) {
        add(*now, "cones", Marker::DELETE, i, 0.5);
        add(*now, "boundary", Marker::ADD, i, -0.5);
      }
    }
    shell.on_cones(now);
  }
  const auto correction = shell.core().autocross_lap().correction();
  ASSERT_TRUE(correction);
  EXPECT_NEAR(*correction, 0.0, 1e-6);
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

// Four different components, so that a swapped field changes the heading. The
// rotation matrix turns the x axis to (4, 28, -10) / 30: a heading of atan(7),
// along (1, 7) / sqrt(50).
geometry_msgs::msg::Quaternion tilted()
{
  const double scale = 1.0 / std::sqrt(30.0);
  geometry_msgs::msg::Quaternion q;
  q.x = scale;
  q.y = 2.0 * scale;
  q.z = 3.0 * scale;
  q.w = 4.0 * scale;
  return q;
}
const double kTiltedYaw = std::atan(7.0);

// A pose on a lap round a 15 m circle, which starts at (1, 2) with a heading of 0.5 rad.
nav_msgs::msg::Odometry::ConstSharedPtr lap_pose(double turned, double speed)
{
  const double ahead = 15.0 * std::sin(turned);
  const double left = 15.0 * (1.0 - std::cos(turned));
  return odom(
    1.0 + ahead * std::cos(0.5) - left * std::sin(0.5),
    2.0 + ahead * std::sin(0.5) + left * std::cos(0.5), 0.5 + turned, speed);
}

TEST_F(MissionShellTest, HandlersReachTheCoreAndTheTickDecides)
{
  MissionShell shell(sim_time({{"auto_go", true}, {"ready_hold_sec", 0.0}}));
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

  // A lap round a 15 m circle from that pose, then a stop: complete, then the
  // emergency brake. FINISHED needs time, which the test on topics gives.
  double a = 0.0;
  for (; !tick.complete && a < 4.0 * std::numbers::pi; a += 0.02) {
    shell.on_odom(lap_pose(a, 5.0));
    tick = shell.tick();
  }
  // 10 m ahead of the start is 0.73 rad into the second lap.
  EXPECT_NEAR(a, 2.0 * std::numbers::pi + 0.75, 0.05);
  EXPECT_TRUE(tick.complete);
  EXPECT_EQ(tick.state, State::DRIVING);
  shell.on_odom(odom(1.0, 2.0, 0.5, 0.0));
  tick = shell.tick();
  EXPECT_EQ(tick.state, State::DRIVING);
  EXPECT_FALSE(tick.hold_brake);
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
  // The second bad sample comes 4 s after the first one, inside the 5 s of the throttle.
  testing::internal::CaptureStderr();
  shell.on_odom(odom(nan, 2.0, 0.5, 6.0));
  EXPECT_FALSE(shell.core().odom_finite());
  ASSERT_TRUE(shell.core().pose());
  EXPECT_EQ(shell.core().pose()->x, 1.0);
  EXPECT_EQ(shell.core().current_speed(), 6.0);
  skip(std::chrono::seconds{4});
  shell.on_odom(odom(7.0, 2.0, 0.5, nan));
  EXPECT_FALSE(shell.core().odom_finite());
  EXPECT_EQ(shell.core().pose()->x, 7.0);
  EXPECT_EQ(shell.core().current_speed(), 6.0);
  shell.on_odom(odom(8.0, 2.0, 0.5, 1.0));
  EXPECT_TRUE(shell.core().odom_finite());
  EXPECT_EQ(warnings(testing::internal::GetCapturedStderr()), 1);
  skip(std::chrono::seconds{2});
  testing::internal::CaptureStderr();
  shell.on_odom(odom(nan, 2.0, 0.5, 1.0));
  EXPECT_EQ(warnings(testing::internal::GetCapturedStderr()), 1);
}

TEST_F(MissionShellTest, GoEmergencyAndResetReachTheCore)
{
  MissionShell shell(sim_time({{"auto_go", false}, {"ready_hold_sec", 0.0}}));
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

TEST_F(MissionShellTest, StartsWithNoMission)
{
  // The car starts like this, and the mission comes from its selector.
  MissionShell shell(sim_time({{"mission", ""}}));
  EXPECT_EQ(shell.core().mission(), "");
  shell.on_centerline(path(1));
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
    {"ready_hold_sec", 0.0},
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

TEST_F(MissionShellTest, TheShutdownCircuitAndTheBrakeAreReadOnTheNodesClock)
{
  MissionShell shell(sim_time({{"ready_hold_sec", 0.0}, {"require_shutdown_circuit", true}}));
  const auto set_time = [&shell](std::int64_t ns) {
    return rcl_set_ros_time_override(shell.get_clock()->get_clock_handle(), ns) == RCL_RET_OK;
  };
  ASSERT_TRUE(set_time(2'000'000'000));
  shell.on_centerline(path(1));
  shell.on_shutdown_closed(flag(false));
  shell.on_brake_applied(flag(true));
  EXPECT_EQ(shell.tick().state, State::OFF);
  shell.on_shutdown_closed(flag(true));
  shell.on_brake_applied(flag(false));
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
    MissionShell shell(
      sim_time({{"mission", mission}, {"auto_go", true}, {"ready_hold_sec", 0.0}}));
    shell.on_centerline(path(1));
    shell.tick();
    EXPECT_EQ(shell.tick().state, State::OFF) << mission;
  }
}

// The system clock was at 100 s when the steady clock was at zero, and has
// stepped by step_ns since then.
void set_clocks(
  MissionShell & shell, rclcpp::Clock & steady, std::int64_t elapsed_ns, std::int64_t step_ns)
{
  lhr_cpp::set_test_clock(steady, elapsed_ns);
  lhr_cpp::set_test_clock(*shell.get_clock(), 100'000'000'000 + elapsed_ns + step_ns);
}

TEST_F(MissionShellTest, AStepOfTheSystemClockDoesNotChangeTheReadyHold)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"auto_go", true}});
  for (const std::int64_t step : lhr_cpp::kClockSteps) {
    SCOPED_TRACE(step);
    const auto steady = lhr_cpp::make_test_clock(0);
    MissionShell shell(options, steady);
    set_clocks(shell, *steady, 0, 0);
    shell.on_centerline(path(1));
    EXPECT_EQ(shell.tick().state, State::READY);
    // ready_hold_sec is 5 s.
    set_clocks(shell, *steady, 4'900'000'000, step);
    EXPECT_EQ(shell.tick().state, State::READY);
    set_clocks(shell, *steady, 5'000'000'000, step);
    EXPECT_EQ(shell.tick().state, State::DRIVING);
    // The car then stands still, and it may do that for 30 s.
    set_clocks(shell, *steady, 34'900'000'000, 2 * step);
    EXPECT_EQ(shell.tick().state, State::DRIVING);
    set_clocks(shell, *steady, 35'000'000'000, 2 * step);
    EXPECT_EQ(shell.tick().state, State::EMERGENCY);
  }
}

TEST_F(MissionShellTest, AStepOfTheSystemClockDoesNotChangeTheWaitAfterASelection)
{
  for (const std::int64_t step : lhr_cpp::kClockSteps) {
    SCOPED_TRACE(step);
    const auto steady = lhr_cpp::make_test_clock(0);
    MissionShell shell(rclcpp::NodeOptions{}, steady);
    set_clocks(shell, *steady, 5'000'000'000, 0);
    auto mission = std::make_shared<std_msgs::msg::String>();
    mission->data = "acceleration";
    shell.on_select(mission);
    set_clocks(shell, *steady, 5'900'000'000, step);
    shell.on_centerline(path(1));
    EXPECT_EQ(shell.tick().state, State::OFF);
    set_clocks(shell, *steady, 6'000'000'000, step);
    shell.on_centerline(path(1));
    EXPECT_EQ(shell.tick().state, State::READY);
  }
}

TEST_F(MissionShellTest, AStepOfTheSystemClockDoesNotAgeTheHeartbeat)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"auto_go", true}, {"require_safety_heartbeat", true}, {"ready_hold_sec", 0.0}});
  for (const std::int64_t step : lhr_cpp::kClockSteps) {
    SCOPED_TRACE(step);
    const auto steady = lhr_cpp::make_test_clock(0);
    MissionShell shell(options, steady);
    shell.on_centerline(path(1));
    // A beat each 50 ms and a tick each 100 ms. The clock steps in the settle time, at 1 s.
    State state = State::OFF;
    for (int i = 0; i <= 80; ++i) {
      set_clocks(shell, *steady, i * 50'000'000LL, i < 20 ? 0 : step);
      shell.on_heartbeat(std::make_shared<std_msgs::msg::UInt32>());
      if (i % 2 == 0) {
        state = shell.tick().state;
        // safety_settle_s is 2 s, from the first beat.
        EXPECT_EQ(state == State::OFF, i < 40) << i;
      }
    }
    EXPECT_EQ(state, State::DRIVING);
    // The beats stop, and the clock steps again. That does not hide the gap.
    set_clocks(shell, *steady, 4'300'000'000, 2 * step);
    EXPECT_EQ(shell.tick().state, State::EMERGENCY);
  }
}

TEST_F(MissionShellTest, NoParameterChangesWhileTheNodeRuns)
{
  MissionShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(lhr_cpp::changeable_parameters(shell), std::vector<std::string>{});
}

TEST_F(MissionShellTest, AStepOfTheSystemClockDoesNotMoveTheTimer)
{
  const auto steady = lhr_cpp::make_test_clock(0);
  MissionShell shell(rclcpp::NodeOptions{}, steady);
  EXPECT_TRUE(lhr_cpp::first_timer_follows(shell, *steady, 100'000'000));
}

TEST_F(MissionShellTest, LayoutDecodesPositionAndYaw)
{
  MissionShell shell(sim_time({{"mission", "skidpad"}}));
  auto layout = std::make_shared<geometry_msgs::msg::PoseStamped>();
  layout->pose.position.x = 12.0;
  layout->pose.position.y = -40.0;
  layout->pose.orientation = tilted();
  shell.on_layout(layout);
  ASSERT_TRUE(shell.core().skidpad_layout());
  EXPECT_EQ(shell.core().skidpad_layout()->x, 12.0);
  EXPECT_EQ(shell.core().skidpad_layout()->y, -40.0);
  EXPECT_NEAR(shell.core().skidpad_layout()->yaw, kTiltedYaw, 1e-12);
}

constexpr char kPrefix[] = "/mission_shell_test";

std::string topic(const char * name) { return std::string(kPrefix) + name; }

// What the node publishes at one tick: the status, the completion, the brake request and the
// plot number.
using Output = std::tuple<std::string, bool, bool, float>;
const Output kOff{"OFF", false, false, 0.0F};
const Output kReady{"READY", false, false, 1.0F};
const Output kDriving{"DRIVING", false, false, 2.0F};
const Output kBraking{"DRIVING", true, false, 2.0F};
const Output kHolding{"DRIVING", true, true, 2.0F};
const Output kFinished{"FINISHED", true, true, 3.0F};
const Output kFinishedThenEmergency{"EMERGENCY", true, true, 4.0F};
const Output kEmergency{"EMERGENCY", false, false, 4.0F};

// The real node and a peer on its topics, on sim time. Both use intra-process messages, so
// spin_all() delivers everything without a wait for DDS discovery.
class MissionShellIo
{
public:
  explicit MissionShellIo(std::vector<rclcpp::Parameter> overrides)
  : peer_(std::make_shared<rclcpp::Node>(
      "mission_shell_test_peer",
      rclcpp::NodeOptions{}.use_global_arguments(false).use_intra_process_comms(true)))
  {
    select = peer_->create_publisher<std_msgs::msg::String>(topic("/lhr/mission/select"), 10);
    go = peer_->create_publisher<std_msgs::msg::Bool>(topic("/lhr/mission/go"), 10);
    emergency = peer_->create_publisher<std_msgs::msg::Bool>(topic("/lhr/mission/emergency"), 10);
    reset = peer_->create_publisher<std_msgs::msg::Bool>(topic("/lhr/mission/reset"), 10);
    centerline = peer_->create_publisher<nav_msgs::msg::Path>(topic("/lhr/track/centerline"), 10);
    odometry = peer_->create_publisher<nav_msgs::msg::Odometry>(topic("/lhr/vehicle/odom"), 10);
    teleop_ready = peer_->create_publisher<std_msgs::msg::Bool>(topic("/lhr/teleop/ready"), 10);
    heartbeat = peer_->create_publisher<std_msgs::msg::UInt32>(topic("/lhr/safety/heartbeat"), 10);
    layout_ = peer_->create_publisher<geometry_msgs::msg::PoseStamped>(
      topic("/lhr/skidpad/layout"), rclcpp::QoS(1).reliable().transient_local());
    clock_ =
      peer_->create_publisher<rosgraph_msgs::msg::Clock>(topic("/clock"), rclcpp::ClockQoS());
    status_sub_ = peer_->create_subscription<std_msgs::msg::String>(
      topic("/lhr/mission/status"), 10,
      [this](const std_msgs::msg::String & msg) { status_.push_back(msg); });
    selected_sub_ = peer_->create_subscription<std_msgs::msg::String>(
      topic("/lhr/mission/selected"), 10,
      [this](const std_msgs::msg::String & msg) { selected_.push_back(msg); });
    complete_sub_ = peer_->create_subscription<std_msgs::msg::Bool>(
      topic("/lhr/mission/complete"), 10,
      [this](const std_msgs::msg::Bool & msg) { complete_.push_back(msg); });
    hold_brake_sub_ = peer_->create_subscription<std_msgs::msg::Bool>(
      topic("/lhr/mission/hold_brake"), 10,
      [this](const std_msgs::msg::Bool & msg) { hold_brake_.push_back(msg); });
    state_num_sub_ = peer_->create_subscription<std_msgs::msg::Float32>(
      topic("/lhr/debug/mission_state"), 10,
      [this](const std_msgs::msg::Float32 & msg) { state_num_.push_back(msg); });
    // The planner can publish its latched layout before this node starts.
    send_layout();
    shell_ = std::make_shared<MissionShell>(options(std::move(overrides)));
    executor_.add_node(shell_);
    executor_.add_node(peer_);
  }

  template <typename MessageT>
  void send(rclcpp::Publisher<MessageT> & publisher, const MessageT & msg)
  {
    publisher.publish(msg);
    executor_.spin_all(std::chrono::nanoseconds{0});
  }

  void send_layout()
  {
    geometry_msgs::msg::PoseStamped layout;
    layout.pose.position.x = 12.0;
    layout.pose.position.y = -40.0;
    layout.pose.orientation = tilted();
    layout_->publish(layout);
    executor_.spin_all(std::chrono::nanoseconds{0});
  }

  // Moves the clock to a tick of the timer. The node must publish on each topic once, and only at
  // a tick.
  Output tick(std::int64_t now_ms)
  {
    send(*clock_, rosgraph_msgs::msg::Clock().set__clock(rclcpp::Time(now_ms * 1'000'000)));
    const auto only = [now_ms](auto & messages) {
      EXPECT_EQ(messages.size(), 1U) << "at " << now_ms << " ms";
      messages.resize(1);
      const auto data = messages.front().data;
      messages.clear();
      return data;
    };
    selected = only(selected_);
    return {only(status_), only(complete_), only(hold_brake_), only(state_num_)};
  }

  std::string selected;  // at the last tick
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr select;
  rclcpp::Publisher<std_msgs::msg::Bool>::SharedPtr go;
  rclcpp::Publisher<std_msgs::msg::Bool>::SharedPtr emergency;
  rclcpp::Publisher<std_msgs::msg::Bool>::SharedPtr reset;
  rclcpp::Publisher<nav_msgs::msg::Path>::SharedPtr centerline;
  rclcpp::Publisher<nav_msgs::msg::Odometry>::SharedPtr odometry;
  rclcpp::Publisher<std_msgs::msg::Bool>::SharedPtr teleop_ready;
  rclcpp::Publisher<std_msgs::msg::UInt32>::SharedPtr heartbeat;

private:
  static rclcpp::NodeOptions options(std::vector<rclcpp::Parameter> overrides)
  {
    overrides.emplace_back("use_sim_time", true);
    rclcpp::NodeOptions result;
    result.parameter_overrides(overrides);
    result.use_global_arguments(false).use_intra_process_comms(true).use_clock_thread(false);
    std::vector<std::string> args{"--ros-args"};
    for (const char * name :
         {"/clock", "/lhr/mission/select", "/lhr/mission/go", "/lhr/mission/emergency",
          "/lhr/mission/reset", "/lhr/track/centerline", "/lhr/vehicle/odom",
          "/lhr/safety/heartbeat", "/lhr/skidpad/layout", "/lhr/teleop/ready",
          "/lhr/mission/status", "/lhr/mission/selected", "/lhr/mission/complete",
          "/lhr/mission/hold_brake", "/lhr/debug/mission_state"}) {
      args.insert(args.end(), {"-r", std::string(name) + ":=" + topic(name)});
    }
    result.arguments(args);
    return result;
  }

  rclcpp::Node::SharedPtr peer_;
  std::shared_ptr<MissionShell> shell_;
  rclcpp::Publisher<geometry_msgs::msg::PoseStamped>::SharedPtr layout_;
  rclcpp::Publisher<rosgraph_msgs::msg::Clock>::SharedPtr clock_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr status_sub_;
  rclcpp::Subscription<std_msgs::msg::String>::SharedPtr selected_sub_;
  rclcpp::Subscription<std_msgs::msg::Bool>::SharedPtr complete_sub_;
  rclcpp::Subscription<std_msgs::msg::Bool>::SharedPtr hold_brake_sub_;
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr state_num_sub_;
  std::vector<std_msgs::msg::String> status_;
  std::vector<std_msgs::msg::String> selected_;
  std::vector<std_msgs::msg::Bool> complete_;
  std::vector<std_msgs::msg::Bool> hold_brake_;
  std::vector<std_msgs::msg::Float32> state_num_;
  rclcpp::executors::SingleThreadedExecutor executor_;
};

TEST_F(MissionShellTest, DrivesAnAutocrossLapFromTopicsOnTheSimClock)
{
  // No tick is on a limit: READY after 150 ms of heartbeats, DRIVING after 150 ms of READY.
  MissionShellIo io(
    {{"status_hz", 20.0},
     {"auto_go", true},
     {"ready_hold_sec", 0.12},
     {"require_safety_heartbeat", true},
     {"safety_settle_s", 0.12}});
  io.send(*io.centerline, *path(4));
  // The heartbeat goes on for the whole drive: a gap over 250 ms is an emergency.
  const auto expect = [&io](int ms, const auto & expected) {
    EXPECT_EQ(io.tick(ms), expected) << ms << " ms";
    io.send(*io.heartbeat, std_msgs::msg::UInt32());
  };
  for (const int ms : {50, 100, 150}) {
    expect(ms, kOff);
  }
  for (const int ms : {200, 250, 300}) {
    expect(ms, kReady);
  }
  expect(350, kDriving);
  constexpr double kLap = 2.0 * std::numbers::pi;
  for (double turned = 0.0; turned < kLap + 0.7; turned += 0.1) {
    io.send(*io.odometry, *lap_pose(turned, 5.0));
  }
  // 9 m past the start pose, and the finish is at 10 m.
  expect(400, kDriving);
  io.send(*io.odometry, *lap_pose(kLap + 0.75, 5.0));
  io.send(*io.odometry, *lap_pose(kLap + 0.8, 5.0));
  expect(450, kBraking);
  io.send(*io.odometry, *lap_pose(kLap + 0.8, 0.05));
  // The last motion was at 450 ms. The brake comes 3 s later, FINISHED 0.5 s after it.
  for (int ms = 500; ms < 3450; ms += 50) {
    expect(ms, kBraking);
  }
  for (int ms = 3450; ms < 3950; ms += 50) {
    expect(ms, kHolding);
  }
  expect(3950, kFinished);
  // The heartbeat stops with the stack, and a remote stop still counts.
  EXPECT_EQ(io.tick(60'000), kFinished);
  io.send(*io.emergency, *flag(true));
  EXPECT_EQ(io.tick(60'050), kFinishedThenEmergency);
  io.send(*io.reset, *flag(true));
  EXPECT_EQ(io.tick(60'100), kOff);
}

TEST_F(MissionShellTest, WarnsAndDrivesOnWhenACommandTopicGetsASecondPublisher)
{
  MissionShellIo io(
    {{"auto_go", true},
     {"ready_hold_sec", 0.0},
     {"require_safety_heartbeat", true},
     {"safety_settle_s", 0.0}});
  const auto other =
    std::make_shared<rclcpp::Node>("other", rclcpp::NodeOptions{}.use_global_arguments(false));
  int now_ms = 0;
  const auto drive = [&io, &now_ms] {
    io.send(*io.heartbeat, std_msgs::msg::UInt32());
    return io.tick(now_ms += 100);
  };
  const auto log = [&drive] {
    testing::internal::CaptureStderr();
    EXPECT_EQ(drive(), kDriving);
    return testing::internal::GetCapturedStderr();
  };
  io.send(*io.centerline, *path(1));
  drive();
  drive();
  EXPECT_EQ(log().find("publishers"), std::string::npos);
  std::vector<rclcpp::GenericPublisher::SharedPtr> second;
  for (const auto & [name, type] : std::map<const char *, const char *>{
         {"/lhr/mission/select", "std_msgs/msg/String"},
         {"/lhr/mission/go", "std_msgs/msg/Bool"},
         {"/lhr/mission/reset", "std_msgs/msg/Bool"},
         {"/lhr/safety/heartbeat", "std_msgs/msg/UInt32"}}) {
    second.push_back(other->create_generic_publisher(topic(name), type, 10));
    const auto warning = log();
    EXPECT_NE(warning.find(topic(name) + " has 2 publishers"), std::string::npos) << warning;
  }
}

TEST_F(MissionShellTest, ObeysTheGoEmergencyAndResetTopics)
{
  MissionShellIo io({{"auto_go", false}, {"ready_hold_sec", 0.0}});
  io.send(*io.centerline, *path(1));
  EXPECT_EQ(io.tick(100), kReady);
  EXPECT_EQ(io.tick(200), kReady);
  io.send(*io.go, *flag(true));
  EXPECT_EQ(io.tick(300), kDriving);
  io.send(*io.emergency, *flag(true));
  EXPECT_EQ(io.tick(400), kEmergency);
  EXPECT_EQ(io.tick(500), kEmergency);
  io.send(*io.reset, *flag(true));
  EXPECT_EQ(io.tick(600), kOff);
}

TEST_F(MissionShellTest, TeleopStartsWithTheOperatorAndNotWithAPath)
{
  MissionShellIo io({{"mission", ""}, {"ready_hold_sec", 0.0}, {"auto_go", false}});
  io.send(*io.select, std_msgs::msg::String().set__data("teleop"));
  io.send(*io.centerline, *path(1));
  EXPECT_EQ(io.tick(100), kOff);
  EXPECT_EQ(io.selected, "teleop");
  io.send(*io.teleop_ready, *flag(true));
  EXPECT_EQ(io.tick(200), kReady);
  io.send(*io.go, *flag(true));
  EXPECT_EQ(io.tick(300), kDriving);
}

TEST_F(MissionShellTest, SelectsTheNextMissionFromItsTopicAndSaysWhichOneIsSelected)
{
  // Two missions with one node: a trip ends autocross, and the skidpad counts in the layout that
  // comes after its selection.
  MissionShellIo io({{"mission", ""}, {"auto_go", true}, {"ready_hold_sec", 0.0}});
  const auto select = [&io](const char * mission) {
    io.send(*io.select, std_msgs::msg::String().set__data(mission));
  };
  io.send(*io.centerline, *path(1));
  EXPECT_EQ(io.tick(100), kOff);
  EXPECT_EQ(io.selected, "");
  select("autocross");
  for (const int ms : {200, 300, 1000}) {
    io.send(*io.centerline, *path(1));
    EXPECT_EQ(io.tick(ms), kOff) << ms;
    EXPECT_EQ(io.selected, "autocross");
  }
  io.send(*io.centerline, *path(1));
  EXPECT_EQ(io.tick(1100), kReady);
  select("skidpad");
  EXPECT_EQ(io.tick(1200), kDriving);
  EXPECT_EQ(io.selected, "autocross");
  io.send(*io.emergency, *flag(true));
  EXPECT_EQ(io.tick(1300), kEmergency);
  EXPECT_EQ(io.selected, "autocross");
  io.send(*io.reset, *flag(true));
  EXPECT_EQ(io.tick(1400), kOff);
  EXPECT_EQ(io.selected, "");
  select("");
  select("skidpad");
  EXPECT_EQ(io.tick(1500), kOff);
  EXPECT_EQ(io.selected, "skidpad");
  io.send_layout();
  EXPECT_EQ(io.tick(2400), kOff);
  io.send(*io.centerline, *path(1));
  EXPECT_EQ(io.tick(2500), kReady);
  EXPECT_EQ(io.tick(2600), kDriving);
}

TEST_F(MissionShellTest, AccelerationEnds75Point3MetresAlongTheStartHeading)
{
  MissionShellIo io({{"mission", "acceleration"}, {"auto_go", true}, {"ready_hold_sec", 0.0}});
  // A heading 1 degree off reads 75.31 m as less than 75.30 m.
  const auto drive_to = [&io](double metres, double speed) {
    auto msg = *odom(3.0 + metres / std::sqrt(50.0), -2.0 + 7.0 * metres / std::sqrt(50.0), 0, 0);
    msg.pose.pose.orientation = tilted();
    msg.twist.twist.linear.x = 0.6 * speed;
    msg.twist.twist.linear.y = 0.8 * speed;
    io.send(*io.odometry, msg);
  };
  io.send(*io.centerline, *path(1));
  drive_to(0.0, 0.0);
  EXPECT_EQ(io.tick(100), kReady);
  EXPECT_EQ(io.tick(200), kDriving);
  drive_to(75.29, 20.0);
  EXPECT_EQ(io.tick(300), kDriving);
  drive_to(75.31, 20.0);
  EXPECT_EQ(io.tick(400), kBraking);
  // A correction of the position estimate must not release the brakes.
  drive_to(75.2, 20.0);
  EXPECT_EQ(io.tick(500), kBraking);
  drive_to(100.0, 0.6);
  EXPECT_EQ(io.tick(600), kBraking);
  drive_to(100.0, 0.05);
  EXPECT_EQ(io.tick(700), kBraking);
  EXPECT_EQ(io.tick(3500), kBraking);
  EXPECT_EQ(io.tick(3600), kHolding);
  EXPECT_EQ(io.tick(4100), kFinished);
}

TEST_F(MissionShellTest, SkidpadCompletesOnTheFourthLapInTheLatchedLayout)
{
  MissionShellIo io({{"mission", "skidpad"}, {"auto_go", true}, {"ready_hold_sec", 0.0}});
  // A layout-frame pose in the map: the layout is at (12, -40) with a heading of atan(7).
  const auto drive_to = [&io](double x, double y, double yaw) {
    const double c = 1.0 / std::sqrt(50.0);
    const double s = 7.0 / std::sqrt(50.0);
    io.send(
      *io.odometry, *odom(12.0 + c * x - s * y, -40.0 + s * x + c * y, yaw + kTiltedYaw, 5.0));
  };
  io.send(*io.centerline, *path(1));
  EXPECT_EQ(io.tick(100), kReady);
  EXPECT_EQ(io.tick(200), kDriving);
  constexpr double kPi = std::numbers::pi;
  constexpr double kRadius = 9.125;  // the middle of the lane (D.10.1)
  drive_to(0.0, -1.0, kPi / 2.0);
  drive_to(0.0, 1.0, kPi / 2.0);
  int now_ms = 200;
  int step = 0;
  for (const double side : {1.0, 1.0, -1.0, -1.0}) {
    for (int i = 1; i <= 12; ++i) {
      const double turned = 2.0 * kPi * i / 12.0 + 0.1;
      drive_to(
        side * kRadius * (1.0 - std::cos(turned)), kRadius * std::sin(turned),
        kPi / 2.0 - side * turned);
      now_ms += 100;
      ++step;
      EXPECT_EQ(io.tick(now_ms), step < 48 ? kDriving : kBraking) << "step " << step;
    }
  }
}

}  // namespace
}  // namespace lhr_mission_manager
