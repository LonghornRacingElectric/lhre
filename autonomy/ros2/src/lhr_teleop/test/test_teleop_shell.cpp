// The node: its parameters, and passes from messages to commands on a test
// clock. Nothing waits on discovery: a peer node talks to it in-process.
#include <gtest/gtest.h>

#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

#include "lhr_cpp/test_clock.hpp"
#include "lhr_cpp/test_parameters.hpp"
#include "lhr_teleop/teleop_shell.hpp"
#include "lhr_vehicle/vehicle.hpp"

namespace lhr_teleop
{
namespace
{

using ackermann_msgs::msg::AckermannDriveStamped;
using std_msgs::msg::Bool;
using std_msgs::msg::String;

constexpr std::int64_t kPeriod = 50'000'000;
constexpr std::int64_t kSystem = 100'000'000'000;

class TeleopShellTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite()
  {
    // Another run of this file must not find this one. Intra-process messages
    // do not need discovery.
    ASSERT_EQ(setenv("ROS_AUTOMATIC_DISCOVERY_RANGE", "OFF", 1), 0);
    rclcpp::init(0, nullptr);
  }
  static void TearDownTestSuite() { rclcpp::shutdown(); }
};

TEST_F(TeleopShellTest, DeclaresItsParametersAndNoOthers)
{
  TeleopShell shell(rclcpp::NodeOptions{});
  const TeleopConfig defaults;
  EXPECT_STREQ(shell.get_name(), "teleop_bridge");
  EXPECT_EQ(shell.get_parameter("max_speed").as_double(), defaults.max_speed);
  EXPECT_EQ(shell.get_parameter("max_accel").as_double(), defaults.max_accel);
  EXPECT_EQ(
    shell.get_parameter("max_steer").as_double(), lhr_vehicle::load_vehicle().max_steer_rad);
  EXPECT_EQ(shell.get_parameter("max_steer_rate").as_double(), defaults.max_steer_rate);
  EXPECT_EQ(shell.get_parameter("command_timeout_s").as_double(), defaults.command_timeout_s);
  EXPECT_EQ(shell.get_parameter("max_extra_delay_s").as_double(), defaults.max_extra_delay_s);
  EXPECT_EQ(shell.get_parameter("control_hz").as_double(), defaults.control_hz);
  std::set<std::string> declared;
  for (const auto & name : shell.list_parameters({}, 0).names) {
    // Every rclcpp node declares these.
    if (
      name != "use_sim_time" && name != "start_type_description_service" &&
      name.rfind("qos_overrides.", 0) != 0) {
      declared.insert(name);
    }
  }
  EXPECT_EQ(
    declared, (std::set<std::string>{
                "max_speed", "max_accel", "max_steer", "max_steer_rate", "command_timeout_s",
                "max_extra_delay_s", "control_hz"}));
  EXPECT_EQ(lhr_cpp::changeable_parameters(shell), std::vector<std::string>{});
}

TEST_F(TeleopShellTest, PassesOverridesToTheCore)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"max_speed", 1.1},
     {"max_accel", 0.6},
     {"max_steer", 0.3},
     {"max_steer_rate", 0.2},
     {"command_timeout_s", 0.4},
     {"max_extra_delay_s", 0.15},
     {"control_hz", 40.0}});
  const TeleopShell shell(options);
  EXPECT_EQ(shell.config().max_speed, 1.1);
  EXPECT_EQ(shell.config().max_accel, 0.6);
  EXPECT_EQ(shell.config().max_steer, 0.3);
  EXPECT_EQ(shell.config().max_steer_rate, 0.2);
  EXPECT_EQ(shell.config().command_timeout_s, 0.4);
  EXPECT_EQ(shell.config().max_extra_delay_s, 0.15);
  EXPECT_EQ(shell.config().control_hz, 40.0);
}

TEST_F(TeleopShellTest, RefusesALimitThatIsNoLimit)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"max_speed", 0.0}});
  EXPECT_THROW(TeleopShell{options}, std::invalid_argument);
}

TEST_F(TeleopShellTest, AStepOfTheSystemClockDoesNotMoveTheTimer)
{
  const auto steady = lhr_cpp::make_test_clock(0);
  TeleopShell shell(rclcpp::NodeOptions{}, steady);
  EXPECT_TRUE(lhr_cpp::first_timer_follows(shell, *steady, kPeriod));
}

std::string topic(const std::string & name) { return "/teleop_shell_test" + name; }

// The node, and a peer that is the mission manager, the operator and the car.
class Io
{
public:
  Io() : steady_(lhr_cpp::make_test_clock(0))
  {
    std::vector<std::string> args{"--ros-args"};
    for (const char * name :
         {"/lhr/mission/selected", "/lhr/mission/status", "/lhr/teleop/command", "/lhr/vehicle/cmd",
          "/lhr/teleop/ready", "/lhr/teleop/state"}) {
      args.insert(args.end(), {"-r", std::string(name) + ":=" + topic(name)});
    }
    shell_ = std::make_shared<TeleopShell>(
      rclcpp::NodeOptions{}.arguments(args).use_global_arguments(false).use_intra_process_comms(
        true),
      steady_);
    peer_ = std::make_shared<rclcpp::Node>(
      "teleop_shell_test_peer",
      rclcpp::NodeOptions{}.use_global_arguments(false).use_intra_process_comms(true));
    selected_ = peer_->create_publisher<String>(topic("/lhr/mission/selected"), 10);
    status_ = peer_->create_publisher<String>(topic("/lhr/mission/status"), 10);
    operator_ = peer_->create_publisher<AckermannDriveStamped>(topic("/lhr/teleop/command"), 1);
    subscriptions_.push_back(peer_->create_subscription<AckermannDriveStamped>(
      topic("/lhr/vehicle/cmd"), 10,
      [this](const AckermannDriveStamped & msg) { commands.push_back(msg); }));
    subscriptions_.push_back(peer_->create_subscription<Bool>(
      topic("/lhr/teleop/ready"), 10, [this](const Bool & msg) { ready.push_back(msg.data); }));
    subscriptions_.push_back(peer_->create_subscription<String>(
      topic("/lhr/teleop/state"), 10, [this](const String & msg) { states.push_back(msg.data); }));
    executor_.add_node(shell_);
    executor_.add_node(peer_);
  }

  void select(const std::string & mission) { send(*selected_, String().set__data(mission)); }

  // The operator's clock can have any zero and any sign.
  void command(float speed, float steering, std::int64_t stamp_ns)
  {
    AckermannDriveStamped msg;
    msg.header.stamp.sec = static_cast<std::int32_t>(stamp_ns / 1'000'000'000);
    msg.header.stamp.nanosec = static_cast<std::uint32_t>(stamp_ns % 1'000'000'000);
    msg.drive.speed = speed;
    msg.drive.steering_angle = steering;
    send(*operator_, msg);
  }

  // One period, with this state of the mission.
  void tick(const std::string & state)
  {
    now += kPeriod;
    lhr_cpp::set_test_clock(*shell_->get_clock(), kSystem + now);
    send(*status_, String().set__data(state));
    lhr_cpp::set_test_clock(*steady_, now);
    executor_.spin_all(std::chrono::nanoseconds{0});
  }

  std::int64_t now = 0;
  std::vector<AckermannDriveStamped> commands;
  std::vector<bool> ready;
  std::vector<std::string> states;

private:
  template <typename MessageT>
  void send(rclcpp::Publisher<MessageT> & publisher, const MessageT & msg)
  {
    publisher.publish(msg);
    executor_.spin_all(std::chrono::nanoseconds{0});
  }

  rclcpp::Clock::SharedPtr steady_;
  std::shared_ptr<TeleopShell> shell_;
  rclcpp::Node::SharedPtr peer_;
  rclcpp::Publisher<String>::SharedPtr selected_;
  rclcpp::Publisher<String>::SharedPtr status_;
  rclcpp::Publisher<AckermannDriveStamped>::SharedPtr operator_;
  std::vector<rclcpp::SubscriptionBase::SharedPtr> subscriptions_;
  rclcpp::executors::SingleThreadedExecutor executor_;
};

TEST_F(TeleopShellTest, SendsNoCommandInAnotherMission)
{
  Io io;
  io.select("autocross");
  for (int i = 0; i < 10; ++i) {
    io.command(1.0F, 0.1F, io.now + 1);
    io.tick("DRIVING");
  }
  EXPECT_TRUE(io.commands.empty());
  // The page still sees that the node lives.
  EXPECT_EQ(io.ready, std::vector<bool>(10, false));
  EXPECT_EQ(io.states, std::vector<std::string>(10, "IDLE"));
}

TEST_F(TeleopShellTest, TurnsTheOperatorsMessagesIntoCommands)
{
  Io io;
  io.select("teleop");
  io.command(0.0F, 0.0F, 7'000'000'000);
  io.tick("READY");
  ASSERT_EQ(io.commands.size(), 1U);
  EXPECT_EQ(io.ready.back(), true);
  EXPECT_EQ(io.states.back(), "WAITING");
  for (int i = 1; i <= 40; ++i) {
    io.command(i == 1 ? 0.0F : 0.75F, 0.25F, 7'000'000'000 + io.now);
    io.tick("DRIVING");
  }
  ASSERT_EQ(io.commands.size(), 41U);
  const auto & last = io.commands.back();
  EXPECT_FLOAT_EQ(last.drive.speed, 0.75F);
  EXPECT_FLOAT_EQ(last.drive.steering_angle, 0.25F);
  EXPECT_EQ(rclcpp::Time(last.header.stamp).nanoseconds(), kSystem + io.now);
  EXPECT_EQ(io.states.back(), "DRIVING");
  EXPECT_EQ(io.ready.back(), false);
  // The page dies. The car stops, and the commands go on.
  for (int i = 0; i < 6; ++i) {
    io.tick("DRIVING");
  }
  ASSERT_EQ(io.commands.size(), 47U);
  EXPECT_EQ(io.commands.back().drive.speed, 0.0F);
  EXPECT_FLOAT_EQ(io.commands.back().drive.steering_angle, 0.25F);
  EXPECT_EQ(io.states.back(), "NO_COMMAND");
}

TEST_F(TeleopShellTest, TheOldestStampOfAMessageIsNoReasonToEnd)
{
  Io io;
  io.select("teleop");
  // rclcpp::Time throws for a time below 0.
  io.command(0.0F, 0.0F, -5'000'000'000);
  io.tick("READY");
  EXPECT_EQ(io.ready.back(), true);
  EXPECT_EQ(io.commands.size(), 1U);
}

}  // namespace
}  // namespace lhr_teleop
