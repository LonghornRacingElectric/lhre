// The shell: parameter names, types, defaults and overrides, message
// decoding and encoding, and passes from messages to commands on a
// simulated clock. Nothing waits on discovery: the peer node talks to the
// shell in-process.
#include <gtest/gtest.h>
#include <rcutils/time.h>

#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <limits>
#include <memory>
#include <rosgraph_msgs/msg/clock.hpp>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

#include "lhr_control/pursuit_shell.hpp"
#include "lhr_cpp/test_clock.hpp"
#include "lhr_cpp/test_parameters.hpp"
#include "lhr_vehicle/vehicle.hpp"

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

namespace lhr_control
{
namespace
{

using ackermann_msgs::msg::AckermannDriveStamped;
using nav_msgs::msg::Odometry;
using nav_msgs::msg::Path;
using rosgraph_msgs::msg::Clock;
using std_msgs::msg::Bool;
using std_msgs::msg::Float32;
using std_msgs::msg::String;
using visualization_msgs::msg::Marker;

class PursuitShellTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite()
  {
    // Another run of this file on the same ROS domain uses the same topics. Without discovery, the
    // two processes do not find each other. Intra-process messages do not need it.
    ASSERT_EQ(setenv("ROS_AUTOMATIC_DISCOVERY_RANGE", "OFF", 1), 0);
    rclcpp::init(0, nullptr);
  }
  static void TearDownTestSuite() { rclcpp::shutdown(); }
};

TEST_F(PursuitShellTest, DeclaresItsParametersAndNoOthers)
{
  PursuitShell shell(rclcpp::NodeOptions{});
  const auto vehicle = lhr_vehicle::load_vehicle();
  const PursuitConfig d;
  EXPECT_STREQ(shell.get_name(), "pure_pursuit");
  EXPECT_FALSE(shell.get_parameter("trace_replay_lineage").as_bool());
  EXPECT_EQ(shell.get_parameter("lookahead_dist").as_double(), d.lookahead_dist);
  EXPECT_EQ(shell.get_parameter("lookahead_min").as_double(), d.lookahead_min);
  EXPECT_EQ(
    shell.get_parameter("lookahead_curvature_gain").as_double(), d.lookahead_curvature_gain);
  EXPECT_EQ(shell.get_parameter("max_steer").as_double(), vehicle.max_steer_rad);
  EXPECT_EQ(shell.get_parameter("wheelbase").as_double(), vehicle.wheelbase_m);
  EXPECT_EQ(shell.get_parameter("control_hz").as_double(), d.control_hz);
  EXPECT_EQ(shell.get_parameter("closed_path").as_bool(), d.closed_path);
  EXPECT_EQ(shell.get_parameter("path_timeout_sec").as_double(), d.path_timeout_sec);
  EXPECT_EQ(shell.get_parameter("wait_for_mission").as_bool(), d.wait_for_mission);
  EXPECT_EQ(shell.get_parameter("a_lat_max").as_double(), d.a_lat_max);
  EXPECT_EQ(shell.get_parameter("v_min").as_double(), d.v_min);
  EXPECT_EQ(shell.get_parameter("v_max").as_double(), d.v_max);
  EXPECT_EQ(shell.get_parameter("kappa_eps").as_double(), d.kappa_eps);
  EXPECT_EQ(shell.get_parameter("curvature_window").as_int(), d.curvature_window);
  EXPECT_EQ(shell.get_parameter("max_accel").as_double(), d.max_accel);
  EXPECT_EQ(shell.get_parameter("max_decel").as_double(), d.max_decel);
  EXPECT_EQ(shell.get_parameter("target_speed").as_double(), 5.0);
  EXPECT_EQ(shell.config().wheelbase, vehicle.wheelbase_m);
  EXPECT_EQ(shell.config().max_steer, vehicle.max_steer_rad);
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
  EXPECT_EQ(
    declared, (std::set<std::string>{
                "lookahead_dist", "lookahead_min", "lookahead_curvature_gain", "max_steer",
                "wheelbase", "control_hz", "closed_path", "path_timeout_sec", "wait_for_mission",
                "a_lat_max", "v_min", "v_max", "kappa_eps", "curvature_window", "max_accel",
                "max_decel", "target_speed", "trace_replay_lineage"}));
}

TEST_F(PursuitShellTest, PassesOverridesToTheCore)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"lookahead_dist", 6.0},
     {"lookahead_min", 3.0},
     {"lookahead_curvature_gain", 4.0},
     {"max_steer", 0.3},
     {"wheelbase", 1.7},
     {"control_hz", 50.0},
     {"closed_path", false},
     {"path_timeout_sec", 2.0},
     {"wait_for_mission", true},
     {"a_lat_max", 4.0},
     {"v_min", 3.0},
     {"v_max", 8.0},
     {"kappa_eps", 0.01},
     {"curvature_window", 3},
     {"max_accel", 3.0},
     {"max_decel", 4.0}});
  PursuitShell shell(options);
  const auto & c = shell.config();
  EXPECT_EQ(c.lookahead_dist, 6.0);
  EXPECT_EQ(c.lookahead_min, 3.0);
  EXPECT_EQ(c.lookahead_curvature_gain, 4.0);
  EXPECT_EQ(c.max_steer, 0.3);
  EXPECT_EQ(c.wheelbase, 1.7);
  EXPECT_EQ(c.control_hz, 50.0);
  EXPECT_FALSE(c.closed_path);
  EXPECT_EQ(c.path_timeout_sec, 2.0);
  EXPECT_TRUE(c.wait_for_mission);
  EXPECT_EQ(c.a_lat_max, 4.0);
  EXPECT_EQ(c.v_min, 3.0);
  EXPECT_EQ(c.v_max, 8.0);
  EXPECT_EQ(c.kappa_eps, 0.01);
  EXPECT_EQ(c.curvature_window, 3);
  EXPECT_EQ(c.max_accel, 3.0);
  EXPECT_EQ(c.max_decel, 4.0);
}

TEST_F(PursuitShellTest, RefusesMistypedOverridesAndBadRates)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"lookahead_dist", 6}});
  EXPECT_THROW(PursuitShell{options}, rclcpp::exceptions::InvalidParameterTypeException);
  options.parameter_overrides({{"curvature_window", 3.0}});
  EXPECT_THROW(PursuitShell{options}, rclcpp::exceptions::InvalidParameterTypeException);
  for (const double hz : {0.0, -20.0, 1e-12, 1e10}) {
    options.parameter_overrides({{"control_hz", hz}});
    EXPECT_THROW(PursuitShell{options}, std::invalid_argument) << hz;
  }
  options.parameter_overrides({{"wheelbase", 0.0}});
  EXPECT_THROW(PursuitShell{options}, std::invalid_argument);
  options.parameter_overrides({{"a_lat_max", std::numeric_limits<double>::quiet_NaN()}});
  EXPECT_THROW(PursuitShell{options}, std::invalid_argument);
}

TEST(PathDecoding, ReadsXAndYInOrderAndReusesTheBuffer)
{
  Path msg;
  for (const auto & [x, y] : {std::pair{1.0, -2.0}, std::pair{3.5, 4.0}}) {
    geometry_msgs::msg::PoseStamped pose;
    pose.pose.position.x = x;
    pose.pose.position.y = y;
    pose.pose.position.z = 99.0;
    msg.poses.push_back(pose);
  }
  std::vector<Point> points{{7.0, 7.0}, {8.0, 8.0}, {9.0, 9.0}};
  const auto * buffer = points.data();
  path_points(msg, points);
  ASSERT_EQ(points.size(), 2U);
  EXPECT_EQ(points[0].x, 1.0);
  EXPECT_EQ(points[0].y, -2.0);
  EXPECT_EQ(points[1].x, 3.5);
  EXPECT_EQ(points[1].y, 4.0);
  EXPECT_EQ(points.data(), buffer);
  path_points(Path{}, points);
  EXPECT_TRUE(points.empty());
}

TEST(CommandEncoding, StampsAndRoundsToFloat)
{
  const rclcpp::Time stamp(3, 40, RCL_ROS_TIME);
  const auto cmd = make_command(PursuitCommand{0.1, -0.2, std::nullopt}, stamp);
  EXPECT_EQ(cmd.header.stamp.sec, 3);
  EXPECT_EQ(cmd.header.stamp.nanosec, 40U);
  EXPECT_EQ(cmd.header.frame_id, "");
  EXPECT_EQ(cmd.drive.speed, 0.1F);
  EXPECT_EQ(cmd.drive.steering_angle, -0.2F);
  EXPECT_EQ(cmd.drive.acceleration, 0.0F);

  const auto marker = make_lookahead_marker(PursuitTarget{1.5, -2.5, 0.25}, stamp);
  EXPECT_EQ(marker.header.stamp, cmd.header.stamp);
  EXPECT_EQ(marker.header.frame_id, "map");
  EXPECT_EQ(marker.ns, "lookahead");
  EXPECT_EQ(marker.id, 0);
  EXPECT_EQ(marker.type, Marker::SPHERE);
  EXPECT_EQ(marker.action, Marker::ADD);
  EXPECT_EQ(marker.pose.position.x, 1.5);
  EXPECT_EQ(marker.pose.position.y, -2.5);
  EXPECT_EQ(marker.pose.position.z, 0.3);
  EXPECT_EQ(marker.pose.orientation.w, 1.0);
  EXPECT_EQ(marker.scale.x, 0.4);
  EXPECT_EQ(marker.scale.y, 0.4);
  EXPECT_EQ(marker.scale.z, 0.4);
  EXPECT_EQ(marker.color.r, 1.0F);
  EXPECT_EQ(marker.color.g, 0.0F);
  EXPECT_EQ(marker.color.b, 1.0F);
  EXPECT_EQ(marker.color.a, 1.0F);
}

constexpr char kPrefix[] = "/pursuit_shell_test";

std::string topic(const char * name) { return std::string(kPrefix) + name; }

rclcpp::NodeOptions io_options()
{
  rclcpp::NodeOptions options;
  options.use_global_arguments(false).use_intra_process_comms(true).use_clock_thread(false);
  std::vector<std::string> args{"--ros-args"};
  for (const char * name :
       {"/clock", "/lhr/track/centerline", "/lhr/vehicle/odom", "/lhr/mission/status",
        "/lhr/mission/selected", "/lhr/mission/complete", "/lhr/vehicle/cmd",
        "/lhr/control/lookahead", "/lhr/debug/curvature", "/lhr/debug/v_cmd"}) {
    args.insert(args.end(), {"-r", std::string(name) + ":=" + topic(name)});
  }
  options.arguments(args);
  options.parameter_overrides(
    {{"use_sim_time", true}, {"wheelbase", 1.55}, {"max_steer", 0.45}, {"curvature_window", 2}});
  return options;
}

class PursuitShellIo
{
public:
  explicit PursuitShellIo(
    const rclcpp::NodeOptions & options = io_options(),
    const rclcpp::Clock::SharedPtr & steady = nullptr)
  : shell_(std::make_shared<PursuitShell>(options, steady)),
    peer_(std::make_shared<rclcpp::Node>(
      "pursuit_shell_test_peer",
      rclcpp::NodeOptions{}.use_global_arguments(false).use_intra_process_comms(true)))
  {
    path = peer_->create_publisher<Path>(topic("/lhr/track/centerline"), 10);
    odom = peer_->create_publisher<Odometry>(topic("/lhr/vehicle/odom"), 10);
    status = peer_->create_publisher<String>(topic("/lhr/mission/status"), 10);
    selected = peer_->create_publisher<String>(topic("/lhr/mission/selected"), 10);
    complete = peer_->create_publisher<Bool>(topic("/lhr/mission/complete"), 10);
    clock_ = peer_->create_publisher<Clock>(topic("/clock"), rclcpp::ClockQoS());
    cmd_sub_ = peer_->create_subscription<AckermannDriveStamped>(
      topic("/lhr/vehicle/cmd"), 10,
      [this](const AckermannDriveStamped & msg) { commands.push_back(msg); });
    marker_sub_ = peer_->create_subscription<Marker>(
      topic("/lhr/control/lookahead"), 10, [this](const Marker & msg) { markers.push_back(msg); });
    curvature_sub_ = peer_->create_subscription<Float32>(
      topic("/lhr/debug/curvature"), 10,
      [this](const Float32 & msg) { curvatures.push_back(msg.data); });
    v_cmd_sub_ = peer_->create_subscription<Float32>(
      topic("/lhr/debug/v_cmd"), 10, [this](const Float32 & msg) { speeds.push_back(msg.data); });
    executor_.add_node(shell_);
    executor_.add_node(peer_);
  }

  void spin() { executor_.spin_all(std::chrono::nanoseconds{0}); }

  void tick(std::int64_t nanoseconds)
  {
    Clock msg;
    msg.clock.sec = static_cast<std::int32_t>(nanoseconds / 1'000'000'000);
    msg.clock.nanosec = static_cast<std::uint32_t>(nanoseconds % 1'000'000'000);
    clock_->publish(msg);
    spin();
  }

  rclcpp::Clock & system_clock() { return *shell_->get_clock(); }

  rclcpp::Publisher<Path>::SharedPtr path;
  rclcpp::Publisher<Odometry>::SharedPtr odom;
  rclcpp::Publisher<String>::SharedPtr status;
  rclcpp::Publisher<String>::SharedPtr selected;
  rclcpp::Publisher<Bool>::SharedPtr complete;
  std::vector<AckermannDriveStamped> commands;
  std::vector<Marker> markers;
  std::vector<float> curvatures;
  std::vector<float> speeds;

private:
  std::shared_ptr<PursuitShell> shell_;
  rclcpp::Node::SharedPtr peer_;
  rclcpp::Publisher<Clock>::SharedPtr clock_;
  rclcpp::Subscription<AckermannDriveStamped>::SharedPtr cmd_sub_;
  rclcpp::Subscription<Marker>::SharedPtr marker_sub_;
  rclcpp::Subscription<Float32>::SharedPtr curvature_sub_;
  rclcpp::Subscription<Float32>::SharedPtr v_cmd_sub_;
  rclcpp::executors::SingleThreadedExecutor executor_;
};

TEST_F(PursuitShellTest, TurnsMessagesIntoCommandsOnTheTimer)
{
  PursuitShellIo io;
  // Odometry with distinct quaternion components, so a swapped field changes the yaw.
  const double scale = 1.0 / std::sqrt(0.99);
  Odometry odom;
  odom.pose.pose.position.x = 3.2;
  odom.pose.pose.position.y = -0.9;
  odom.pose.pose.orientation.x = 0.1 * scale;
  odom.pose.pose.orientation.y = 0.3 * scale;
  odom.pose.pose.orientation.z = 0.5 * scale;
  odom.pose.pose.orientation.w = 0.8 * scale;
  odom.twist.twist.linear.x = 1.7;
  std::vector<Point> arc;
  Path path;
  for (int a = 0; a < 40; ++a) {
    const Point p{3.0 + 20.0 * std::sin(a / 20.0), -1.0 + 20.0 * (1.0 - std::cos(a / 20.0))};
    arc.push_back(p);
    geometry_msgs::msg::PoseStamped pose;
    pose.pose.position.x = p.x;
    pose.pose.position.y = p.y;
    path.poses.push_back(pose);
  }
  String driving;
  driving.data = "DRIVING";
  io.tick(10'000'000);
  io.path->publish(path);
  io.odom->publish(odom);
  io.status->publish(driving);
  io.spin();
  EXPECT_TRUE(io.commands.empty());
  // The car stands still for the first 3 s of DRIVING. They count from this tick.
  io.tick(50'000'000);
  ASSERT_EQ(io.commands.size(), 1U);
  EXPECT_EQ(io.commands.front().drive.speed, 0.0F);
  EXPECT_TRUE(io.markers.empty());
  // A state that is too old or a node that stood still also stops the car. So the mission
  // manager sends the state again, and the clock does not jump.
  for (std::int64_t t = 500'000'000; t <= 3'000'000'000; t += 500'000'000) {
    io.status->publish(driving);
    io.spin();
    io.tick(t);
  }
  io.commands.clear();
  io.tick(3'050'000'000);

  PursuitConfig config;
  config.wheelbase = 1.55;
  config.max_steer = 0.45;
  config.curvature_window = 2;
  PursuitCore expected(config);
  expected.centerline(arc, 10'000'000);
  const auto & q = odom.pose.pose.orientation;
  expected.odom(3.2, -0.9, q.x, q.y, q.z, q.w, 1.7);
  const auto want = expected.tick(3'050'000'000);
  ASSERT_TRUE(want && want->target);
  EXPECT_NE(want->steering_angle, 0.0);

  ASSERT_EQ(io.commands.size(), 1U);
  const auto & cmd = io.commands.front();
  EXPECT_EQ(rclcpp::Time(cmd.header.stamp).nanoseconds(), 3'050'000'000);
  EXPECT_EQ(cmd.drive.speed, static_cast<float>(want->speed));
  EXPECT_EQ(cmd.drive.steering_angle, static_cast<float>(want->steering_angle));
  ASSERT_EQ(io.markers.size(), 1U);
  EXPECT_EQ(io.markers.front().pose.position.x, want->target->x);
  EXPECT_EQ(io.markers.front().pose.position.y, want->target->y);
  EXPECT_EQ(io.markers.front().header.stamp, cmd.header.stamp);
  ASSERT_EQ(io.curvatures.size(), 1U);
  EXPECT_EQ(io.curvatures.front(), static_cast<float>(want->target->curvature));
  ASSERT_EQ(io.speeds.size(), 1U);
  EXPECT_EQ(io.speeds.front(), static_cast<float>(want->speed));

  // Completion alone brakes, still on the path.
  Bool done;
  done.data = true;
  io.complete->publish(done);
  io.spin();
  io.tick(3'100'000'000);
  ASSERT_EQ(io.commands.size(), 2U);
  EXPECT_EQ(io.commands.back().drive.speed, 0.0F);
  EXPECT_NE(io.commands.back().drive.steering_angle, 0.0F);
  EXPECT_EQ(io.markers.size(), 2U);

  String ready;
  ready.data = "READY";
  io.status->publish(ready);
  io.spin();
  io.tick(3'150'000'000);
  ASSERT_EQ(io.commands.size(), 3U);
  EXPECT_EQ(io.commands.back().drive.speed, 0.0F);
  // A stop holds the last steering angle, which is not zero here.
  EXPECT_EQ(io.commands.back().drive.steering_angle, io.commands[1].drive.steering_angle);
  // A stop publishes no goal point and no debug values.
  EXPECT_EQ(io.markers.size(), 2U);
  EXPECT_EQ(io.curvatures.size(), 2U);
  EXPECT_EQ(io.speeds.size(), 2U);
}

TEST_F(PursuitShellTest, PublishesNothingForANanPoseUntilAFiniteOneArrives)
{
  PursuitShellIo io;
  Path path;
  for (int x = 0; x < 31; ++x) {
    geometry_msgs::msg::PoseStamped pose;
    pose.pose.position.x = x;
    path.poses.push_back(pose);
  }
  Odometry odom;
  odom.pose.pose.position.x = std::numeric_limits<double>::quiet_NaN();
  odom.pose.pose.orientation.w = 1.0;
  io.tick(10'000'000);
  io.path->publish(path);
  io.odom->publish(odom);
  io.spin();
  ::testing::internal::CaptureStdout();
  ::testing::internal::CaptureStderr();
  io.tick(50'000'000);
  io.tick(100'000'000);
  skip(std::chrono::seconds{4});
  io.tick(150'000'000);
  const auto log =
    ::testing::internal::GetCapturedStderr() + ::testing::internal::GetCapturedStdout();
  // #554: this was full left lock at v_min.
  EXPECT_TRUE(io.commands.empty());
  EXPECT_TRUE(io.markers.empty());
  // Three ticks sent nothing, but the throttle of 5 s lets only the first one warn.
  const std::string warning = "Sent no drive command: the odom input has a NaN or an infinity.";
  const auto first = log.find(warning);
  ASSERT_NE(first, std::string::npos) << log;
  EXPECT_EQ(log.find(warning, first + warning.size()), std::string::npos) << log;
  skip(std::chrono::seconds{2});
  ::testing::internal::CaptureStdout();
  ::testing::internal::CaptureStderr();
  io.tick(200'000'000);
  const auto later =
    ::testing::internal::GetCapturedStderr() + ::testing::internal::GetCapturedStdout();
  EXPECT_NE(later.find(warning), std::string::npos) << later;

  odom.pose.pose.position.x = 2.0;
  io.odom->publish(odom);
  io.spin();
  io.tick(250'000'000);
  ASSERT_EQ(io.commands.size(), 1U);
  EXPECT_EQ(io.commands.front().drive.steering_angle, 0.0F);
  EXPECT_GT(io.commands.front().drive.speed, 0.0F);
}

TEST_F(PursuitShellTest, EachInputTopicStartsAndStopsTheCarAtControlHz)
{
  auto options = io_options();
  options.append_parameter_override("closed_path", false);
  options.append_parameter_override("control_hz", 50.0);
  options.append_parameter_override("max_accel", 2.0);
  options.append_parameter_override("path_timeout_sec", 10.0);
  PursuitShellIo io(options);
  // At 50 Hz the timer is due each 20 ms, and 2 m/s^2 is 0.04 m/s for each command.
  std::int64_t now_ns = 0;
  String state;
  const auto send_status = [&io, &state](const char * name) {
    state.data = name;
    io.status->publish(state);
    io.spin();
  };
  const auto next_speed = [&io, &now_ns, &state] {
    // The mission manager repeats its state at 10 Hz.
    if (now_ns % 100'000'000 == 0) {
      io.status->publish(state);
      io.spin();
    }
    now_ns += 20'000'000;
    io.commands.clear();
    io.tick(now_ns);
    EXPECT_EQ(io.commands.size(), 1U) << now_ns;
    return io.commands.empty() ? -1.0F : io.commands.front().drive.speed;
  };
  // The car stands still for the first 3 s of DRIVING, which are 150 commands.
  const auto stand_still = [&next_speed] {
    for (int k = 0; k < 150; ++k) {
      EXPECT_EQ(next_speed(), 0.0F) << k;
    }
  };
  const auto send_complete = [&io](bool value) {
    Bool msg;
    msg.data = value;
    io.complete->publish(msg);
    io.spin();
  };
  // A rotation with roll and pitch that turns the x axis to (4, 28, -10) / 30. So the heading is
  // along (1, 7) / sqrt(50). The path goes straight ahead from the car.
  Odometry odom;
  odom.pose.pose.position.x = 3.0;
  odom.pose.pose.position.y = -2.0;
  odom.pose.pose.orientation.x = 1.0 / std::sqrt(30.0);
  odom.pose.pose.orientation.y = 2.0 / std::sqrt(30.0);
  odom.pose.pose.orientation.z = 3.0 / std::sqrt(30.0);
  odom.pose.pose.orientation.w = 4.0 / std::sqrt(30.0);
  Path path;
  for (int s = 0; s < 40; ++s) {
    auto & position = path.poses.emplace_back().pose.position;
    position.x = 3.0 + s / std::sqrt(50.0);
    position.y = -2.0 + 7.0 * s / std::sqrt(50.0);
  }

  io.tick(10'000'000);
  io.path->publish(path);
  io.odom->publish(odom);
  send_status("DRIVING");
  // The mission manager also sends the completion while it is false.
  send_complete(false);
  stand_still();
  EXPECT_FLOAT_EQ(next_speed(), 0.04F);
  ASSERT_EQ(io.commands.size(), 1U);
  EXPECT_NEAR(io.commands.front().drive.steering_angle, 0.0F, 1e-6F);
  EXPECT_FLOAT_EQ(next_speed(), 0.08F);

  // An empty path stops the car now, not after path_timeout_sec.
  io.path->publish(Path{});
  io.spin();
  EXPECT_EQ(next_speed(), 0.0F);
  io.path->publish(path);
  io.spin();
  EXPECT_FLOAT_EQ(next_speed(), 0.04F);

  send_complete(true);
  EXPECT_EQ(next_speed(), 0.0F);
  send_complete(false);
  EXPECT_FLOAT_EQ(next_speed(), 0.04F);

  send_status("EMERGENCY");
  EXPECT_EQ(next_speed(), 0.0F);
  send_status("DRIVING");
  stand_still();
  EXPECT_FLOAT_EQ(next_speed(), 0.04F);

  // In teleop, teleop_bridge sends the commands, and this node sends none.
  const auto select = [&io](const char * mission) {
    io.selected->publish(String().set__data(mission));
    io.spin();
  };
  select("teleop");
  io.commands.clear();
  now_ns += 20'000'000;
  io.tick(now_ns);
  EXPECT_TRUE(io.commands.empty());
  select("autocross");
  EXPECT_GE(next_speed(), 0.0F);
}

// The car does not follow the command, so the command waits at the speed of the car plus what
// max_accel gives in 1.5 s (#617).
TEST_F(PursuitShellTest, TheCommandWaitsForTheMeasuredForwardSpeed)
{
  auto options = io_options();
  options.append_parameter_override("closed_path", false);
  options.append_parameter_override("max_accel", 1.0);
  options.append_parameter_override("path_timeout_sec", 10.0);
  PursuitShellIo io(options);
  Path path;
  for (int x = 0; x < 40; ++x) {
    path.poses.emplace_back().pose.position.x = x;
  }
  Odometry odom;
  odom.pose.pose.orientation.w = 1.0;
  odom.twist.twist.linear.x = 0.25;
  odom.twist.twist.linear.y = 7.0;
  odom.twist.twist.linear.z = 8.0;
  odom.twist.twist.angular.z = 9.0;
  io.tick(10'000'000);
  io.path->publish(path);
  io.odom->publish(odom);
  io.spin();
  for (std::uint32_t k = 1; k <= 60; ++k) {
    io.tick(k * 50'000'000U);
  }
  ASSERT_FALSE(io.commands.empty());
  EXPECT_FLOAT_EQ(io.commands.back().drive.speed, 1.75F);
}

// A best-effort subscription can lose the message that stops the car.
TEST_F(PursuitShellTest, SubscribesReliably)
{
  const PursuitShell shell(io_options());
  for (const char * name :
       {"/lhr/track/centerline", "/lhr/vehicle/odom", "/lhr/mission/status",
        "/lhr/mission/selected", "/lhr/mission/complete"}) {
    const auto endpoints = shell.get_subscriptions_info_by_topic(topic(name));
    ASSERT_EQ(endpoints.size(), 1U) << name;
    EXPECT_EQ(endpoints[0].qos_profile().reliability(), rclcpp::ReliabilityPolicy::Reliable)
      << name;
  }
}

TEST_F(PursuitShellTest, AStepOfTheSystemClockDoesNotAgeThePath)
{
  constexpr std::int64_t kSystem = 100'000'000'000;
  auto options = io_options();
  options.append_parameter_override("use_sim_time", false);
  options.append_parameter_override("closed_path", false);
  options.append_parameter_override("path_timeout_sec", 0.12);
  Path path;
  for (const double x : {0.0, 5.0, 10.0}) {
    path.poses.emplace_back().pose.position.x = x;
  }
  Odometry odom;
  odom.pose.pose.orientation.w = 1.0;
  for (const std::int64_t step : lhr_cpp::kClockSteps) {
    SCOPED_TRACE(step);
    const auto steady = lhr_cpp::make_test_clock(0);
    PursuitShellIo io(options, steady);
    lhr_cpp::set_test_clock(io.system_clock(), kSystem);
    io.path->publish(path);
    io.odom->publish(odom);
    io.spin();
    EXPECT_TRUE(io.commands.empty());
    // The command comes in each period, and the path ends in its own 0.12 s.
    for (std::size_t period = 1; period <= 3; ++period) {
      const auto elapsed = static_cast<std::int64_t>(period) * 50'000'000;
      lhr_cpp::set_test_clock(io.system_clock(), kSystem + step + elapsed);
      lhr_cpp::set_test_clock(*steady, elapsed);
      io.spin();
      ASSERT_EQ(io.commands.size(), period);
      EXPECT_EQ(
        rclcpp::Time(io.commands.back().header.stamp).nanoseconds(), kSystem + step + elapsed);
      EXPECT_EQ(io.commands.back().drive.speed > 0.0F, period < 3) << period;
    }
  }
}

// The mission manager dies in a drive (#678). The path and the pose are still there.
TEST_F(PursuitShellTest, TheCarStopsWhenNoMissionStateComes)
{
  constexpr std::int64_t kSystem = 100'000'000'000;
  constexpr std::int64_t kPeriod = 50'000'000;
  auto options = io_options();
  options.append_parameter_override("use_sim_time", false);
  Path path;
  for (int x = 0; x < 40; ++x) {
    path.poses.emplace_back().pose.position.x = x;
  }
  Odometry odom;
  odom.pose.pose.orientation.w = 1.0;
  String driving;
  driving.data = "DRIVING";
  // A step of the system clock does not make the state older or newer.
  for (const std::int64_t step : lhr_cpp::kClockSteps) {
    SCOPED_TRACE(step);
    const auto steady = lhr_cpp::make_test_clock(0);
    PursuitShellIo io(options, steady);
    lhr_cpp::set_test_clock(io.system_clock(), kSystem);
    io.path->publish(path);
    io.odom->publish(odom);
    io.spin();
    // The last state comes at 3.5 s. It is too old after 4.1 s.
    for (int k = 1; k <= 86; ++k) {
      lhr_cpp::set_test_clock(io.system_clock(), kSystem + k * kPeriod + (k > 70 ? step : 0));
      lhr_cpp::set_test_clock(*steady, k * kPeriod);
      io.spin();
      ASSERT_FALSE(io.commands.empty()) << k;
      if (k > 62) {
        EXPECT_EQ(io.commands.back().drive.speed > 0.0F, k <= 82) << k;
      }
      if (k % 2 == 0 && k <= 70) {
        io.status->publish(driving);
        io.spin();
      }
    }
  }
}

TEST_F(PursuitShellTest, NoParameterChangesWhileTheNodeRuns)
{
  PursuitShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(lhr_cpp::changeable_parameters(shell), std::vector<std::string>{});
}

TEST_F(PursuitShellTest, AStepOfTheSystemClockDoesNotMoveTheTimer)
{
  const auto steady = lhr_cpp::make_test_clock(0);
  PursuitShell shell(rclcpp::NodeOptions{}, steady);
  EXPECT_TRUE(lhr_cpp::first_timer_follows(shell, *steady, 50'000'000));
}

TEST_F(PursuitShellTest, TracesPathFollowingAndCompletionBraking)
{
  auto options = io_options();
  options.append_parameter_override("trace_replay_lineage", true);
  options.append_parameter_override("closed_path", false);
  options.append_parameter_override("path_timeout_sec", 0.045);
  PursuitShellIo io(options);

  Odometry odom;
  odom.pose.pose.orientation.w = 1.0;
  Path path;
  path.header.stamp.nanosec = 1;
  geometry_msgs::msg::PoseStamped pose;
  pose.pose.position.x = 10.0;
  pose.pose.position.y = 1.0;
  path.poses.push_back(pose);

  ::testing::internal::CaptureStdout();
  ::testing::internal::CaptureStderr();
  io.tick(10'000'000);
  io.path->publish(path);
  io.odom->publish(odom);
  io.spin();
  io.tick(50'000'000);

  path.header.stamp.nanosec = 51'000'000;
  io.tick(60'000'000);
  io.path->publish(path);
  Bool done;
  done.data = true;
  io.complete->publish(done);
  io.spin();
  io.tick(100'000'000);
  io.tick(150'000'000);

  io.tick(160'000'000);
  path.header.stamp.sec = -1;
  io.path->publish(path);
  io.spin();
  io.tick(200'000'000);
  io.path->publish(Path{});
  io.spin();
  io.tick(250'000'000);

  const auto log =
    ::testing::internal::GetCapturedStderr() + ::testing::internal::GetCapturedStdout();
  ASSERT_EQ(io.commands.size(), 5U);
  EXPECT_GT(io.commands.front().drive.speed, 0.0F);
  EXPECT_EQ(io.commands[1].drive.speed, 0.0F);
  EXPECT_NE(io.commands[1].drive.steering_angle, 0.0F);
  // Commands 2 and 4 stop on an old and on an empty path, and hold the angle.
  EXPECT_EQ(io.commands[2].drive.speed, 0.0F);
  EXPECT_EQ(io.commands[2].drive.steering_angle, io.commands[1].drive.steering_angle);
  EXPECT_NE(io.commands[3].drive.steering_angle, 0.0F);
  EXPECT_EQ(io.commands[4].drive.speed, 0.0F);
  EXPECT_EQ(io.commands[4].drive.steering_angle, io.commands[3].drive.steering_angle);
  EXPECT_NE(log.find("LHR_HEADROOM_CMD path_ns=1 cmd_ns=50000000"), std::string::npos);
  EXPECT_NE(log.find("LHR_HEADROOM_CMD path_ns=51000000 cmd_ns=100000000"), std::string::npos);
  EXPECT_NE(log.find("LHR_HEADROOM_CMD path_ns=0 cmd_ns=150000000"), std::string::npos);
  EXPECT_NE(log.find("LHR_HEADROOM_CMD path_ns=0 cmd_ns=200000000"), std::string::npos);
  EXPECT_NE(log.find("LHR_HEADROOM_CMD path_ns=0 cmd_ns=250000000"), std::string::npos);
}

}  // namespace
}  // namespace lhr_control
