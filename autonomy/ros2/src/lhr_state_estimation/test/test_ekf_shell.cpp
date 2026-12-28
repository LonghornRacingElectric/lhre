#include <gtest/gtest.h>

#include <Eigen/Geometry>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <functional>
#include <limits>
#include <memory>
#include <numbers>
#include <rosgraph_msgs/msg/clock.hpp>
#include <set>
#include <stdexcept>
#include <string>
#include <tf2_msgs/msg/tf_message.hpp>
#include <utility>
#include <vector>

#include "lhr_cpp/test_clock.hpp"
#include "lhr_cpp/test_parameters.hpp"
#include "lhr_state_estimation/ekf_shell.hpp"
#include "lhr_vehicle/vehicle.hpp"

namespace lhr_state_estimation
{
namespace
{

class EkfShellTest : public ::testing::Test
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

TEST_F(EkfShellTest, DeclaresItsParametersAndNoOthers)
{
  EkfShell shell(rclcpp::NodeOptions{});
  const EkfConfig defaults;
  EXPECT_STREQ(shell.get_name(), "ekf_node");
  EXPECT_EQ(shell.get_parameter("imu_topic").as_string(), "/lhr/imu/data");
  EXPECT_EQ(shell.get_parameter("wheel_topic").as_string(), "/lhr/sensor/wheel_speeds");
  EXPECT_EQ(shell.get_parameter("odom_topic").as_string(), "/lhr/vehicle/odom");
  EXPECT_EQ(shell.get_parameter("init_pose_topic").as_string(), "");
  EXPECT_DOUBLE_EQ(shell.get_parameter("publish_hz").as_double(), 50.0);
  EXPECT_EQ(shell.get_parameter("frame_id").as_string(), "map");
  EXPECT_EQ(shell.get_parameter("child_frame_id").as_string(), "base_link");
  EXPECT_TRUE(shell.get_parameter("publish_tf").as_bool());
  EXPECT_EQ(
    shell.get_parameter("rear_wheel_names").as_string_array(),
    (std::vector<std::string>{"rl", "rr"}));
  EXPECT_DOUBLE_EQ(
    shell.get_parameter("wheel_radius").as_double(), lhr_vehicle::load_vehicle().wheel_radius_m);
  EXPECT_DOUBLE_EQ(shell.get_parameter("init_x").as_double(), defaults.init_x);
  EXPECT_DOUBLE_EQ(shell.get_parameter("init_y").as_double(), defaults.init_y);
  EXPECT_DOUBLE_EQ(shell.get_parameter("init_yaw").as_double(), defaults.init_yaw);
  EXPECT_DOUBLE_EQ(shell.get_parameter("sigma_accel").as_double(), defaults.sigma_accel);
  EXPECT_DOUBLE_EQ(shell.get_parameter("sigma_yaw_accel").as_double(), defaults.sigma_yaw_accel);
  EXPECT_DOUBLE_EQ(shell.get_parameter("speed_variance").as_double(), defaults.speed_variance);
  EXPECT_DOUBLE_EQ(
    shell.get_parameter("yaw_rate_variance").as_double(), defaults.yaw_rate_variance);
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
    declared,
    (std::set<std::string>{
      "imu_topic", "wheel_topic", "odom_topic", "init_pose_topic", "publish_hz", "frame_id",
      "child_frame_id", "publish_tf", "rear_wheel_names", "wheel_radius", "init_x", "init_y",
      "init_yaw", "sigma_accel", "sigma_yaw_accel", "speed_variance", "yaw_rate_variance"}));
}

TEST_F(EkfShellTest, AcceptsTypedOverrides)
{
  const std::vector<std::string> names{"back_l", "back_r"};
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"imu_topic", "/test/imu"},
     {"wheel_topic", "/test/wheels"},
     {"odom_topic", "/test/estimate"},
     {"init_pose_topic", "/test/seed"},
     {"publish_hz", 20.0},
     {"publish_tf", false},
     {"rear_wheel_names", names},
     {"init_x", 2.0},
     {"wheel_radius", 0.3},
     {"speed_variance", 0.1},
     {"use_sim_time", true}});
  EkfShell shell(options);
  EXPECT_EQ(shell.get_parameter("imu_topic").as_string(), "/test/imu");
  EXPECT_EQ(shell.get_parameter("wheel_topic").as_string(), "/test/wheels");
  EXPECT_EQ(shell.get_parameter("odom_topic").as_string(), "/test/estimate");
  EXPECT_EQ(shell.get_parameter("init_pose_topic").as_string(), "/test/seed");
  EXPECT_DOUBLE_EQ(shell.get_parameter("publish_hz").as_double(), 20.0);
  EXPECT_FALSE(shell.get_parameter("publish_tf").as_bool());
  EXPECT_EQ(shell.get_parameter("rear_wheel_names").as_string_array(), names);
  EXPECT_DOUBLE_EQ(shell.get_parameter("init_x").as_double(), 2.0);
  EXPECT_DOUBLE_EQ(shell.get_parameter("wheel_radius").as_double(), 0.3);
  EXPECT_DOUBLE_EQ(shell.get_parameter("speed_variance").as_double(), 0.1);
  EXPECT_TRUE(shell.get_parameter("use_sim_time").as_bool());
}

TEST_F(EkfShellTest, RejectsAnInvalidTimerRate)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"publish_hz", 0.0}});
  EXPECT_THROW(EkfShell{options}, std::invalid_argument);
  options.parameter_overrides({{"publish_hz", 1e-12}});
  EXPECT_THROW(EkfShell{options}, std::invalid_argument);
  // Two periods must fit in the longest interval that the core predicts over.
  options.parameter_overrides({{"publish_hz", 3.99}});
  EXPECT_THROW(EkfShell{options}, std::invalid_argument);
  options.parameter_overrides({{"publish_hz", 4.0}});
  EXPECT_NO_THROW(EkfShell{options});
  // A period of 0 ns, so the timer is always due.
  options.parameter_overrides({{"publish_hz", std::numeric_limits<double>::infinity()}});
  EXPECT_THROW(EkfShell{options}, std::invalid_argument);
}

TEST_F(EkfShellTest, RefusesEachFilterParameterThatIsNotFiniteOrTooSmall)
{
  constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
  constexpr double kInf = std::numeric_limits<double>::infinity();
  const std::vector<std::pair<std::string, std::vector<double>>> bad_values = {
    {"sigma_accel", {kNan, kInf, -1.0}},
    {"sigma_yaw_accel", {kNan, kInf, -1.0}},
    {"speed_variance", {kNan, kInf, -0.01, 0.0}},
    {"yaw_rate_variance", {kNan, kInf, -0.0004, 0.0}},
    {"wheel_radius", {kNan, kInf, -0.2, 0.0}},
    {"init_x", {kNan, kInf, -kInf}},
    {"init_y", {kNan, kInf, -kInf}},
    {"init_yaw", {kNan, kInf, -kInf}}};
  for (const auto & [name, values] : bad_values) {
    for (const double value : values) {
      SCOPED_TRACE(name);
      SCOPED_TRACE(value);
      try {
        const EkfShell shell(rclcpp::NodeOptions{}.append_parameter_override(name, value));
        ADD_FAILURE() << "The node started.";
      } catch (const std::invalid_argument & error) {
        // The message says which parameter to correct.
        EXPECT_NE(std::string(error.what()).find(name), std::string::npos) << error.what();
      }
    }
  }
}

using nav_msgs::msg::Odometry;
using rosgraph_msgs::msg::Clock;
using sensor_msgs::msg::Imu;
using sensor_msgs::msg::JointState;
using tf2_msgs::msg::TFMessage;

constexpr char kImuTopic[] = "/ekf_shell_test/imu";
constexpr char kWheelTopic[] = "/ekf_shell_test/wheels";
constexpr char kOdomTopic[] = "/ekf_shell_test/odom";
constexpr char kSeedTopic[] = "/ekf_shell_test/seed";
constexpr char kClockTopic[] = "/ekf_shell_test/clock";
constexpr char kTfTopic[] = "/ekf_shell_test/tf";
constexpr double kWheelRadius = 0.25;
constexpr double kSpeedVariance = 0.04;
constexpr double kYawRateVariance = 0.02;
constexpr double kSigmaAccel = 1.5;
constexpr double kSigmaYawAccel = 0.6;

rclcpp::NodeOptions shell_options(bool use_seed, bool publish_tf)
{
  rclcpp::NodeOptions options;
  options.use_global_arguments(false).use_intra_process_comms(true).use_clock_thread(false);
  options.arguments(
    {"--ros-args", "-r", std::string{"/clock:="} + kClockTopic, "-r",
     std::string{"/tf:="} + kTfTopic});
  options.parameter_overrides(
    {{"use_sim_time", true},
     {"imu_topic", kImuTopic},
     {"wheel_topic", kWheelTopic},
     {"odom_topic", kOdomTopic},
     {"init_pose_topic", use_seed ? kSeedTopic : ""},
     {"publish_hz", 20.0},
     {"frame_id", "test_map"},
     {"child_frame_id", "test_base"},
     {"publish_tf", publish_tf},
     {"rear_wheel_names", std::vector<std::string>{"back_l", "back_r"}},
     {"wheel_radius", kWheelRadius},
     {"speed_variance", kSpeedVariance},
     {"yaw_rate_variance", kYawRateVariance},
     {"sigma_accel", kSigmaAccel},
     {"sigma_yaw_accel", kSigmaYawAccel},
     {"init_x", -4.0},
     {"init_y", 5.0},
     {"init_yaw", -0.55}});
  return options;
}

// A simulated IMU, which has the axes of the car.
Imu car_imu()
{
  Imu imu;
  imu.header.frame_id = "base_link";
  return imu;
}

class EkfShellIo
{
public:
  EkfShellIo(bool use_seed, bool publish_tf) : EkfShellIo(shell_options(use_seed, publish_tf)) {}

  // On the car's two clocks when options turn use_sim_time off and steady is a test clock.
  explicit EkfShellIo(
    const rclcpp::NodeOptions & options, const rclcpp::Clock::SharedPtr & steady = nullptr)
  : shell_(std::make_shared<EkfShell>(options, steady)),
    peer_(std::make_shared<rclcpp::Node>(
      "ekf_shell_test_peer",
      rclcpp::NodeOptions{}.use_global_arguments(false).use_intra_process_comms(true)))
  {
    seed = peer_->create_publisher<Odometry>(kSeedTopic, 10);
    imu = peer_->create_publisher<Imu>(kImuTopic, 50);
    wheels = peer_->create_publisher<JointState>(kWheelTopic, 50);
    clock_ = peer_->create_publisher<Clock>(kClockTopic, rclcpp::ClockQoS());
    odom_sub_ = peer_->create_subscription<Odometry>(
      kOdomTopic, 10, [this](const Odometry & msg) { odometry.push_back(msg); });
    tf_sub_ = peer_->create_subscription<TFMessage>(
      kTfTopic, 100, [this](const TFMessage & msg) { transforms.push_back(msg); });
    executor_.add_node(shell_);
    executor_.add_node(peer_);
  }

  void spin() { executor_.spin_all(std::chrono::nanoseconds{0}); }

  void spin_once(std::chrono::nanoseconds limit) { executor_.spin_once(limit); }

  void tick(std::int64_t now_ns)
  {
    clock_->publish(Clock().set__clock(rclcpp::Time(now_ns)));
    spin();
  }

  rclcpp::Clock & system_clock() { return *shell_->get_clock(); }

  rclcpp::Publisher<Odometry>::SharedPtr seed;
  rclcpp::Publisher<Imu>::SharedPtr imu;
  rclcpp::Publisher<JointState>::SharedPtr wheels;
  std::vector<Odometry> odometry;
  std::vector<TFMessage> transforms;

private:
  std::shared_ptr<EkfShell> shell_;
  rclcpp::Node::SharedPtr peer_;
  rclcpp::Publisher<Clock>::SharedPtr clock_;
  rclcpp::Subscription<Odometry>::SharedPtr odom_sub_;
  rclcpp::Subscription<TFMessage>::SharedPtr tf_sub_;
  rclcpp::executors::SingleThreadedExecutor executor_;
};

TEST_F(EkfShellTest, ConvertsSensorMessagesToOdometryAndTf)
{
  EkfShellIo io(true, true);
  ASSERT_EQ(io.seed->get_intra_process_subscription_count(), 1u);
  io.tick(50'000'000);
  EXPECT_TRUE(io.odometry.empty());
  EXPECT_TRUE(io.transforms.empty());

  Odometry seed;
  seed.pose.pose.position.x = 3.0;
  seed.pose.pose.position.y = -2.0;
  const double quaternion_scale = 1.0 / std::sqrt(30.0);
  seed.pose.pose.orientation.x = quaternion_scale;
  seed.pose.pose.orientation.y = 2.0 * quaternion_scale;
  seed.pose.pose.orientation.z = 3.0 * quaternion_scale;
  seed.pose.pose.orientation.w = 4.0 * quaternion_scale;
  io.seed->publish(seed);
  io.spin();
  EXPECT_EQ(io.seed->get_intra_process_subscription_count(), 0u);

  Imu imu = car_imu();
  imu.linear_acceleration.x = 0.7;
  imu.linear_acceleration.y = -1.5;
  imu.linear_acceleration.z = 9.8;
  imu.angular_velocity.x = 3.5;
  imu.angular_velocity.y = -1.2;
  imu.angular_velocity.z = 0.4;
  JointState wheels;
  wheels.name = {"back_r", "front_l", "back_l"};
  wheels.velocity = {6.0, 42.0, 2.0};
  io.imu->publish(imu);
  io.wheels->publish(wheels);
  io.spin();
  EXPECT_TRUE(io.odometry.empty());
  io.tick(100'000'000);

  ASSERT_EQ(io.odometry.size(), 1u);
  ASSERT_EQ(io.transforms.size(), 1u);
  ASSERT_EQ(io.transforms.front().transforms.size(), 1u);
  const auto & odom = io.odometry.front();
  const auto & transform = io.transforms.front().transforms.front();
  constexpr double dt = 0.05;
  constexpr double initial_variance = 0.1;
  constexpr double speed_gain = initial_variance / (initial_variance + kSpeedVariance);
  constexpr double yaw_rate_gain = initial_variance / (initial_variance + kYawRateVariance);
  constexpr double speed = speed_gain * 4.0 * kWheelRadius;
  constexpr double yaw_rate = yaw_rate_gain * 0.4;
  const double seed_yaw = std::atan(7.0);
  const double yaw = seed_yaw + yaw_rate * dt;

  EXPECT_EQ(odom.header.stamp.nanosec, 100'000'000u);
  EXPECT_EQ(odom.header.frame_id, "test_map");
  EXPECT_EQ(odom.child_frame_id, "test_base");
  EXPECT_NEAR(odom.pose.pose.position.x, 3.0 + speed * std::cos(seed_yaw) * dt, 1e-12);
  EXPECT_NEAR(odom.pose.pose.position.y, -2.0 + speed * std::sin(seed_yaw) * dt, 1e-12);
  EXPECT_NEAR(odom.pose.pose.orientation.z, std::sin(yaw / 2.0), 1e-12);
  EXPECT_NEAR(odom.pose.pose.orientation.w, std::cos(yaw / 2.0), 1e-12);
  EXPECT_NEAR(odom.twist.twist.linear.x, speed + 0.7 * dt, 1e-12);
  EXPECT_NEAR(odom.twist.twist.angular.z, yaw_rate, 1e-12);
  EXPECT_NEAR(
    odom.twist.covariance[0],
    (1.0 - speed_gain) * initial_variance + kSigmaAccel * kSigmaAccel * dt * dt, 1e-12);
  EXPECT_NEAR(
    odom.twist.covariance[35],
    (1.0 - yaw_rate_gain) * initial_variance + kSigmaYawAccel * kSigmaYawAccel * dt * dt, 1e-12);
  EXPECT_EQ(transform.header, odom.header);
  EXPECT_EQ(transform.child_frame_id, odom.child_frame_id);
  EXPECT_DOUBLE_EQ(transform.transform.translation.x, odom.pose.pose.position.x);
  EXPECT_DOUBLE_EQ(transform.transform.translation.y, odom.pose.pose.position.y);
  EXPECT_DOUBLE_EQ(transform.transform.translation.z, odom.pose.pose.position.z);
  EXPECT_EQ(transform.transform.rotation, odom.pose.pose.orientation);
}

TEST_F(EkfShellTest, UsesConfiguredPoseWithoutASeedSubscriptionOrTf)
{
  EkfShellIo io(false, false);
  EXPECT_EQ(io.seed->get_intra_process_subscription_count(), 0u);
  io.tick(50'000'000);

  ASSERT_EQ(io.odometry.size(), 1u);
  EXPECT_TRUE(io.transforms.empty());
  const auto & pose = io.odometry.front().pose.pose;
  EXPECT_DOUBLE_EQ(pose.position.x, -4.0);
  EXPECT_DOUBLE_EQ(pose.position.y, 5.0);
  EXPECT_NEAR(pose.orientation.z, std::sin(-0.55 / 2.0), 1e-12);
  EXPECT_NEAR(pose.orientation.w, std::cos(-0.55 / 2.0), 1e-12);
}

// The node starts before the simulator's first /clock message, so its first
// interval starts at 0 s. With the noise of the sensors at standstill, that
// interval moved the pose by metres.
TEST_F(EkfShellTest, AFirstClockMessageLongAfterZeroKeepsTheConfiguredPose)
{
  EkfShellIo io(false, false);
  Imu noise = car_imu();
  noise.linear_acceleration.x = 0.02;
  noise.angular_velocity.z = 0.01;
  io.imu->publish(noise);
  JointState wheels;
  wheels.name = {"back_l", "back_r"};
  wheels.velocity = {0.05 / kWheelRadius, 0.05 / kWheelRadius};
  io.wheels->publish(wheels);
  io.spin();
  io.tick(12'000'000'000);
  ASSERT_EQ(io.odometry.size(), 1U);
  const auto & first = io.odometry.front().pose.pose;
  EXPECT_DOUBLE_EQ(first.position.x, -4.0);
  EXPECT_DOUBLE_EQ(first.position.y, 5.0);
  EXPECT_NEAR(first.orientation.z, std::sin(-0.55 / 2.0), 1e-12);
  // The next interval is a real one, so the speed counts again. The filter takes
  // this part of the first 0.05 m/s that it gets.
  constexpr double speed = 0.1 / (0.1 + kSpeedVariance) * 0.05;
  io.tick(12'050'000'000);
  ASSERT_EQ(io.odometry.size(), 2U);
  const auto & second = io.odometry.back().pose.pose;
  EXPECT_NEAR(std::hypot(second.position.x + 4.0, second.position.y - 5.0), speed * 0.05, 1e-12);
}

// The pose at 5 m/s in a straight line, on the car's two clocks. Each call is
// one 50 ms period: it moves the clocks, sends the sensors and spins.
class EkfOnTheCar
{
public:
  EkfOnTheCar()
  : steady_(lhr_cpp::make_test_clock(0)),
    options_(shell_options(false, false).append_parameter_override("use_sim_time", false)),
    io(options_, steady_)
  {
    wheels_.name = {"back_l", "back_r"};
    wheels_.velocity = {5.0 / kWheelRadius, 5.0 / kWheelRadius};
  }

  void period(std::int64_t elapsed_step_ns = 50'000'000)
  {
    elapsed_ns_ += elapsed_step_ns;
    io.imu->publish(car_imu());
    io.wheels->publish(wheels_);
    io.spin();
    lhr_cpp::set_test_clock(io.system_clock(), system_ns());
    lhr_cpp::set_test_clock(*steady_, elapsed_ns_);
    io.spin();
  }

  // How far the last period moved the pose (m).
  double last_move() const
  {
    const auto & a = io.odometry.at(io.odometry.size() - 2).pose.pose.position;
    const auto & b = io.odometry.back().pose.pose.position;
    return std::hypot(b.x - a.x, b.y - a.y);
  }

  std::int64_t system_ns() const { return 100'000'000'000 + elapsed_ns_ + step_ns; }

  std::int64_t step_ns = 0;

private:
  std::int64_t elapsed_ns_ = 0;
  rclcpp::Clock::SharedPtr steady_;
  rclcpp::NodeOptions options_;
  sensor_msgs::msg::JointState wheels_;

public:
  EkfShellIo io;
};

TEST_F(EkfShellTest, AStepOfTheSystemClockChangesOnlyTheStamp)
{
  for (const std::int64_t step : lhr_cpp::kClockSteps) {
    SCOPED_TRACE(step);
    EkfOnTheCar car;
    for (int i = 0; i < 40; ++i) {
      car.period();
    }
    ASSERT_EQ(car.io.odometry.size(), 40U);
    EXPECT_NEAR(car.last_move(), 0.25, 0.005);
    car.step_ns = step;
    for (std::size_t i = 41; i <= 60; ++i) {
      car.period();
      // Each period has its odometry, and the pose moves on as before.
      ASSERT_EQ(car.io.odometry.size(), i);
      EXPECT_NEAR(car.last_move(), 0.25, 0.005);
      EXPECT_EQ(rclcpp::Time(car.io.odometry.back().header.stamp).nanoseconds(), car.system_ns());
    }
  }
}

TEST_F(EkfShellTest, KeepsThePoseWhenTheNodeStoodStill)
{
  EkfOnTheCar car;
  for (int i = 0; i < 40; ++i) {
    car.period();
  }
  // The process got no CPU time for 2 s, in which the car drove an unknown path.
  car.period(2'000'000'000);
  ASSERT_EQ(car.io.odometry.size(), 41U);
  // The sensor messages of the period still correct the state.
  EXPECT_NEAR(car.last_move(), 0.0, 1e-6);
  car.period();
  EXPECT_NEAR(car.last_move(), 0.25, 0.005);
}

TEST_F(EkfShellTest, NoParameterChangesWhileTheNodeRuns)
{
  EkfShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(lhr_cpp::changeable_parameters(shell), std::vector<std::string>{});
}

TEST_F(EkfShellTest, AStepOfTheSystemClockDoesNotMoveTheTimer)
{
  const auto steady = lhr_cpp::make_test_clock(0);
  EkfShell shell(rclcpp::NodeOptions{}, steady);
  EXPECT_TRUE(lhr_cpp::first_timer_follows(shell, *steady, 20'000'000));
}

TEST_F(EkfShellTest, FollowsATurnAndPublishesOnceEachPeriod)
{
  EkfShellIo io(false, true);
  // The car starts from rest at the configured pose. It accelerates in a left turn. The sensors
  // are exact and send 100 samples in a second.
  constexpr double kAccel = 2.0;
  constexpr double kTurn = 0.6;
  constexpr double kHalfTrack = 0.6;
  constexpr double kSeconds = 2.0;
  // The car stands still until the first estimate, so the first interval does not change the result.
  constexpr std::int64_t kStartMs = 50;
  io.tick(kStartMs * 1'000'000);
  std::vector<std::int64_t> expected_stamps{kStartMs * 1'000'000};
  for (std::int64_t drive_ms = 10; drive_ms <= 2000; drive_ms += 10) {
    const std::int64_t now_ms = kStartMs + drive_ms;
    const double speed = kAccel * static_cast<double>(drive_ms) * 1e-3;
    Imu imu = car_imu();
    imu.linear_acceleration.x = kAccel;
    imu.linear_acceleration.y = speed * kTurn;
    imu.linear_acceleration.z = 9.81;
    imu.angular_velocity.z = kTurn;
    JointState wheels;
    wheels.name = {"front_l", "front_r", "back_l", "back_r"};
    wheels.velocity = {
      0.0, 0.0, (speed - kTurn * kHalfTrack) / kWheelRadius,
      (speed + kTurn * kHalfTrack) / kWheelRadius};
    io.imu->publish(imu);
    io.wheels->publish(wheels);
    io.tick(now_ms * 1'000'000);
    // 20 Hz
    if (now_ms % 50 == 0) {
      expected_stamps.push_back(now_ms * 1'000'000);
    }
  }

  std::vector<std::int64_t> stamps;
  for (const auto & odom : io.odometry) {
    stamps.push_back(rclcpp::Time(odom.header.stamp).nanoseconds());
  }
  ASSERT_EQ(stamps, expected_stamps);
  EXPECT_EQ(io.transforms.size(), stamps.size());
  // The integral of the speed along the heading. The car drives 4 m.
  constexpr double kStartYaw = -0.55;
  constexpr double yaw = kStartYaw + kTurn * kSeconds;
  const double x = -4.0 + kAccel * (kSeconds * std::sin(yaw) / kTurn +
                                    (std::cos(yaw) - std::cos(kStartYaw)) / (kTurn * kTurn));
  const double y = 5.0 + kAccel * (-kSeconds * std::cos(yaw) / kTurn +
                                   (std::sin(yaw) - std::sin(kStartYaw)) / (kTurn * kTurn));
  const auto & last = io.odometry.back();
  EXPECT_NEAR(last.pose.pose.position.x, x, 0.15);
  EXPECT_NEAR(last.pose.pose.position.y, y, 0.15);
  EXPECT_NEAR(
    2.0 * std::atan2(last.pose.pose.orientation.z, last.pose.pose.orientation.w), yaw, 0.05);
  EXPECT_NEAR(last.twist.twist.linear.x, kAccel * kSeconds, 0.15);
  EXPECT_NEAR(last.twist.twist.angular.z, kTurn, 0.05);
}

TEST_F(EkfShellTest, UsesEachWaitingSampleAndNoIncompleteWheelMessage)
{
  EkfShellIo io(false, false);
  // The first estimate gives the start variances, so the first interval does not change the result.
  io.tick(50'000'000);
  ASSERT_EQ(io.odometry.size(), 1u);
  const auto start = io.odometry.front().twist;
  // A missing name or velocity does not mean that the car stands still. The node must also use the
  // complete messages that follow.
  JointState wheels;
  wheels.name = {"back_l"};
  wheels.velocity = {0.0};
  io.wheels->publish(wheels);
  wheels.name = {"back_l", "back_r"};
  io.wheels->publish(wheels);
  // One 50 ms period of a 200 Hz sensor. All samples wait before the node reads the first one.
  constexpr int kSamples = 10;
  double yaw_rate_sum = 0.0;
  double speed_sum = 0.0;
  Imu imu = car_imu();
  for (int i = 1; i <= kSamples; ++i) {
    imu.linear_acceleration.x = 0.5 * i;
    imu.angular_velocity.z = 0.1 * i;
    yaw_rate_sum += imu.angular_velocity.z;
    io.imu->publish(imu);
    wheels.velocity = {8.0 + i, 12.0 + i};
    speed_sum += (10.0 + i) * kWheelRadius;
    io.wheels->publish(wheels);
  }
  io.spin();
  io.tick(100'000'000);

  ASSERT_EQ(io.odometry.size(), 2u);
  const auto & twist = io.odometry.back().twist;
  // Before the prediction, each state is the weighted mean of its start value of 0 and its samples.
  // The prediction then adds the last acceleration.
  constexpr double dt = 0.05;
  const double speed_variance = 1.0 / (1.0 / start.covariance[0] + kSamples / kSpeedVariance);
  const double yaw_rate_variance = 1.0 / (1.0 / start.covariance[35] + kSamples / kYawRateVariance);
  EXPECT_NEAR(
    twist.twist.linear.x,
    speed_variance * speed_sum / kSpeedVariance + imu.linear_acceleration.x * dt, 1e-9);
  EXPECT_NEAR(twist.twist.angular.z, yaw_rate_variance * yaw_rate_sum / kYawRateVariance, 1e-9);
  EXPECT_NEAR(twist.covariance[0], speed_variance + kSigmaAccel * kSigmaAccel * dt * dt, 1e-9);
  EXPECT_NEAR(
    twist.covariance[35], yaw_rate_variance + kSigmaYawAccel * kSigmaYawAccel * dt * dt, 1e-9);
}

// Drives a left turn at 5 m/s for 2 s. to_message puts the accelerometer and gyro values of the
// car's axes in an IMU message. Returns the last odometry.
template <typename ToMessage>
Odometry drive_a_left_turn(const ToMessage & to_message)
{
  EkfShellIo io(false, false);
  constexpr double kSpeed = 5.0;
  constexpr double kTurn = 0.6;
  JointState wheels;
  wheels.name = {"back_l", "back_r"};
  wheels.velocity = {kSpeed / kWheelRadius, kSpeed / kWheelRadius};
  for (std::int64_t i = 1; i <= 200; ++i) {
    io.imu->publish(to_message({0.0, kSpeed * kTurn, 9.81}, {0.0, 0.0, kTurn}));
    io.wheels->publish(wheels);
    io.spin();
    io.tick(i * 10'000'000);
  }
  EXPECT_EQ(io.odometry.size(), 40U);
  return io.odometry.empty() ? Odometry{} : io.odometry.back();
}

TEST_F(EkfShellTest, TurnsTheImuInTheLidarWithItsMountAndASimulatedImuNot)
{
  const auto fill = [](const Eigen::Vector3d & accel, const Eigen::Vector3d & gyro) {
    Imu imu;
    imu.linear_acceleration.x = accel.x();
    imu.linear_acceleration.y = accel.y();
    imu.linear_acceleration.z = accel.z();
    imu.angular_velocity.x = gyro.x();
    imu.angular_velocity.y = gyro.y();
    imu.angular_velocity.z = gyro.z();
    return imu;
  };
  const Odometry simulated =
    drive_a_left_turn([&fill](const Eigen::Vector3d & accel, const Eigen::Vector3d & gyro) {
      Imu imu = fill(accel, gyro);
      imu.header.frame_id = "base_link";
      return imu;
    });
  // The same drive, as the IMU in the mounted LiDAR reads it.
  const auto rpy = lhr_vehicle::load_vehicle().lidar_rpy_rad;
  const Eigen::Quaterniond mount = Eigen::AngleAxisd(rpy[2], Eigen::Vector3d::UnitZ()) *
                                   Eigen::AngleAxisd(rpy[1], Eigen::Vector3d::UnitY()) *
                                   Eigen::AngleAxisd(rpy[0], Eigen::Vector3d::UnitX());
  const Odometry mounted =
    drive_a_left_turn([&fill, &mount](const Eigen::Vector3d & accel, const Eigen::Vector3d & gyro) {
      Imu imu = fill(mount.inverse() * accel, mount.inverse() * gyro);
      imu.header.frame_id = "livox_frame";
      return imu;
    });
  EXPECT_NEAR(simulated.twist.twist.linear.x, 5.0, 0.01);
  EXPECT_NEAR(simulated.twist.twist.angular.z, 0.6, 0.01);
  EXPECT_NEAR(mounted.twist.twist.linear.x, simulated.twist.twist.linear.x, 1e-9);
  EXPECT_NEAR(mounted.twist.twist.angular.z, simulated.twist.twist.angular.z, 1e-9);
  EXPECT_NEAR(mounted.pose.pose.position.x, simulated.pose.pose.position.x, 1e-9);
  EXPECT_NEAR(mounted.pose.pose.position.y, simulated.pose.pose.position.y, 1e-9);
  EXPECT_NEAR(mounted.pose.pose.orientation.z, simulated.pose.pose.orientation.z, 1e-9);
}

// The odometry of a drive of 2 s. At half of it, the extra messages come.
std::vector<Odometry> drive_with(
  const std::vector<Imu> & extra_imu, const std::vector<JointState> & extra_wheels)
{
  EkfShellIo io(false, false);
  // One message at a time, because the order of the corrections changes the rounding.
  const auto send = [&io](const auto & publisher, const auto & msg) {
    publisher->publish(msg);
    io.spin();
  };
  Imu imu = car_imu();
  imu.linear_acceleration.x = 0.5;
  imu.angular_velocity.z = 0.4;
  JointState wheels;
  wheels.name = {"back_l", "back_r"};
  wheels.velocity = {20.0, 20.0};
  for (std::int64_t i = 1; i <= 40; ++i) {
    send(io.imu, imu);
    send(io.wheels, wheels);
    if (i == 20) {
      for (const auto & msg : extra_imu) {
        send(io.imu, msg);
      }
      for (const auto & msg : extra_wheels) {
        send(io.wheels, msg);
      }
    }
    io.tick(i * 50'000'000);
  }
  return io.odometry;
}

TEST_F(EkfShellTest, DropsSensorMessagesWithABadValueOrFrameAndGoesOn)
{
  constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
  std::vector<Imu> bad_imu;
  for (const auto & set_bad : std::vector<std::function<void(Imu &)>>{
         [](Imu & imu) { imu.linear_acceleration.x = kNan; },
         [](Imu & imu) { imu.angular_velocity.z = std::numeric_limits<double>::infinity(); },
         [](Imu & imu) { imu.header.frame_id = "imu_link"; },
         [](Imu & imu) { imu.header.frame_id = ""; }}) {
    Imu imu = car_imu();
    imu.linear_acceleration.x = -9.0;
    imu.angular_velocity.z = -3.0;
    set_bad(imu);
    bad_imu.push_back(imu);
  }
  JointState nan_wheel;
  nan_wheel.name = {"back_l", "back_r"};
  nan_wheel.velocity = {20.0, kNan};
  JointState no_names;
  no_names.velocity = {0.0, 0.0};

  testing::internal::CaptureStderr();
  const auto odometry = drive_with(bad_imu, {nan_wheel, no_names});
  const std::string log = testing::internal::GetCapturedStderr();
  // Exactly the odometry of the same drive without the bad messages.
  EXPECT_EQ(odometry, drive_with({}, {}));
  EXPECT_NE(log.find("Dropped an IMU message"), std::string::npos) << log;
  EXPECT_NE(log.find("Dropped a wheel message"), std::string::npos) << log;
}

TEST_F(EkfShellTest, AfterABadStartPoseTheNodeTakesTheNextGoodOne)
{
  constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
  EkfShellIo io(true, false);
  Odometry seed;
  seed.pose.pose.position.x = kNan;
  seed.pose.pose.orientation.w = 1.0;
  io.seed->publish(seed);
  seed.pose.pose.position.x = 3.0;
  seed.pose.pose.orientation.z = kNan;
  io.seed->publish(seed);
  io.tick(50'000'000);
  EXPECT_TRUE(io.odometry.empty());
  EXPECT_EQ(io.seed->get_intra_process_subscription_count(), 1U);
  seed.pose.pose.orientation.z = 0.0;
  io.seed->publish(seed);
  io.tick(100'000'000);
  EXPECT_EQ(io.seed->get_intra_process_subscription_count(), 0U);
  ASSERT_EQ(io.odometry.size(), 1U);
  EXPECT_DOUBLE_EQ(io.odometry.front().pose.pose.position.x, 3.0);
}

TEST_F(EkfShellTest, KeepsAFractionalPublishRate)
{
  auto options = shell_options(false, false);
  options.append_parameter_override("publish_hz", 12.5);
  EkfShellIo io(options);
  for (std::int64_t now_ms = 10; now_ms <= 400; now_ms += 10) {
    io.tick(now_ms * 1'000'000);
  }
  std::vector<std::int64_t> stamps_ms;
  for (const auto & odom : io.odometry) {
    stamps_ms.push_back(rclcpp::Time(odom.header.stamp).nanoseconds() / 1'000'000);
  }
  EXPECT_EQ(stamps_ms, (std::vector<std::int64_t>{80, 160, 240, 320, 400}));
}

// A replay that starts again sends the clock back. The node must not wait for the old time.
TEST_F(EkfShellTest, ContinuesWhenTheClockGoesBack)
{
  EkfShellIo io(false, false);
  constexpr double kAccel = 2.0;
  Imu imu = car_imu();
  imu.linear_acceleration.x = kAccel;
  io.imu->publish(imu);
  for (std::int64_t now_ms = 50; now_ms <= 1000; now_ms += 50) {
    io.tick(now_ms * 1'000'000);
  }
  ASSERT_FALSE(io.odometry.empty());
  io.odometry.clear();
  for (std::int64_t now_ms = 100; now_ms <= 500; now_ms += 50) {
    io.tick(now_ms * 1'000'000);
  }

  ASSERT_FALSE(io.odometry.empty());
  const auto & first = io.odometry.front();
  const auto & last = io.odometry.back();
  const double first_s = rclcpp::Time(first.header.stamp).seconds();
  const double last_s = rclcpp::Time(last.header.stamp).seconds();
  // Two periods after the jump at most.
  EXPECT_LE(first_s, 0.2);
  EXPECT_DOUBLE_EQ(last_s, 0.5);
  EXPECT_NEAR(
    last.twist.twist.linear.x - first.twist.twist.linear.x, kAccel * (last_s - first_s), 1e-9);
}

// On the car, the node uses the system clock, which is far from 0. Simulated time is 0 while the
// node starts, so it cannot show this error. The result does not depend on the time of day.
TEST_F(EkfShellTest, FirstIntervalStartsWithTheNode)
{
  auto options = shell_options(false, false);
  options.append_parameter_override("use_sim_time", false);
  EkfShellIo io(options);
  for (int i = 0; i < 100 && io.odometry.empty(); ++i) {
    // The timer, then the message that it published.
    io.spin_once(std::chrono::milliseconds{100});
    io.spin();
  }
  ASSERT_FALSE(io.odometry.empty());
  // An interval from time 0 gives more than 1e30 m^2. A start that takes 30 s gives less than 1e6.
  EXPECT_LT(io.odometry.front().pose.covariance[0], 1e6);
}

TEST(OdometryEncoding, PreservesFramesTimeAndPlanarFields)
{
  const EkfEstimate estimate{
    .x = 1.0,
    .y = 2.0,
    .yaw = std::numbers::pi / 2.0,
    .v = -3.0,
    .yaw_rate = 0.4,
    .variance = {0.5, 0.6, 0.7, 0.8, 0.9}};
  const rclcpp::Time stamp(1, 2, RCL_ROS_TIME);
  const auto odom = make_odometry(estimate, stamp, "test_map", "test_base");
  EXPECT_EQ(odom.header.stamp.sec, 1);
  EXPECT_EQ(odom.header.stamp.nanosec, std::uint32_t{2});
  EXPECT_EQ(odom.header.frame_id, "test_map");
  EXPECT_EQ(odom.child_frame_id, "test_base");
  EXPECT_DOUBLE_EQ(odom.pose.pose.position.x, 1.0);
  EXPECT_DOUBLE_EQ(odom.pose.pose.position.y, 2.0);
  EXPECT_DOUBLE_EQ(odom.pose.pose.position.z, 0.0);
  EXPECT_DOUBLE_EQ(odom.pose.pose.orientation.x, 0.0);
  EXPECT_DOUBLE_EQ(odom.pose.pose.orientation.y, 0.0);
  EXPECT_DOUBLE_EQ(odom.pose.pose.orientation.z, std::sqrt(0.5));
  EXPECT_DOUBLE_EQ(odom.pose.pose.orientation.w, std::sqrt(0.5));
  EXPECT_DOUBLE_EQ(odom.twist.twist.linear.x, -3.0);
  EXPECT_DOUBLE_EQ(odom.twist.twist.linear.y, 0.0);
  EXPECT_DOUBLE_EQ(odom.twist.twist.linear.z, 0.0);
  EXPECT_DOUBLE_EQ(odom.twist.twist.angular.x, 0.0);
  EXPECT_DOUBLE_EQ(odom.twist.twist.angular.y, 0.0);
  EXPECT_DOUBLE_EQ(odom.twist.twist.angular.z, 0.4);
  std::array<double, 36> pose_covariance{};
  pose_covariance[0] = 0.5;
  pose_covariance[7] = 0.6;
  pose_covariance[35] = 0.7;
  std::array<double, 36> twist_covariance{};
  twist_covariance[0] = 0.8;
  twist_covariance[35] = 0.9;
  EXPECT_EQ(odom.pose.covariance, pose_covariance);
  EXPECT_EQ(odom.twist.covariance, twist_covariance);
}

}  // namespace
}  // namespace lhr_state_estimation
