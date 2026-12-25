// The running node: messages go in on its topics, its own timer ticks, and the
// tests check what it publishes. A peer node sends and receives with the QoS of
// the real nodes. Both use intra-process messages and sim time or test clocks,
// so nothing waits for discovery or for the wall clock. The expected values
// come from the timeouts and the message contents, never from the core.
#include <gtest/gtest.h>

#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <functional>
#include <lhr_vehicle/vehicle.hpp>
#include <limits>
#include <memory>
#include <numeric>
#include <optional>
#include <rclcpp/rclcpp.hpp>
#include <rosgraph_msgs/msg/clock.hpp>
#include <string>
#include <utility>
#include <vector>

#include "cloud.hpp"
#include "lhr_cpp/test_clock.hpp"
#include "lhr_safety/safety_shell.hpp"

namespace lhr_safety
{
namespace
{

using ackermann_msgs::msg::AckermannDriveStamped;
using diagnostic_msgs::msg::DiagnosticStatus;
using nav_msgs::msg::Odometry;
using nav_msgs::msg::Path;
using sensor_msgs::msg::Imu;
using sensor_msgs::msg::JointState;
using sensor_msgs::msg::PointCloud2;
using std_msgs::msg::Header;

constexpr double kNan = std::numeric_limits<double>::quiet_NaN();

// One step of the clock, which is one tick at the default rate of 20 Hz.
constexpr std::int64_t kStepNs = 50'000'000;
constexpr std::int64_t kNsPerMs = 1'000'000;

std::string topic(const std::string & name) { return "/safety_shell_test" + name; }

// What every stream carries for one step: a car that drives at 5 m/s with its
// wheels at the commanded angle.
struct Feed
{
  std::string state = "DRIVING";
  // The selected mission. Without one, its topic is silent.
  std::string mission;
  // The command, and the odometry.
  double speed = 5.0;
  double x = 0.0;
  double y = 0.0;
  double steering = 0.1;
  // The positions in the steering message. Without them it has one, and the
  // wheels are at the commanded angle.
  std::optional<std::vector<double>> measured;
  double gyro_yaw_rate = 0.0;
  // The IMU is the one in the mounted LiDAR, and its message has the axes of the sensor.
  bool imu_in_lidar = false;
  double odom_yaw_rate = 0.0;
  // The stream that brings nothing new: "odom", "imu", "wheels", "mission",
  // "command", "path" and "lidar" go silent. "steering" sends messages without
  // an angle, and "cones" sends the stamp of the last map again. "view" sends
  // clouds in which no beam came back.
  std::string stopped;
};

Odometry odometry(const Feed & feed)
{
  Odometry msg;
  msg.pose.pose.position.x = feed.x;
  msg.pose.pose.position.y = feed.y;
  msg.twist.twist.linear.x = feed.speed;
  msg.twist.twist.angular.z = feed.odom_yaw_rate;
  msg.pose.covariance[0] = 0.01;
  msg.pose.covariance[7] = 0.01;
  return msg;
}

Imu imu_message(const Feed & feed)
{
  Imu msg;
  msg.header.frame_id = "base_link";
  msg.angular_velocity.z = feed.gyro_yaw_rate;
  if (feed.imu_in_lidar) {
    msg.header.frame_id = "livox_frame";
    const auto [roll, pitch, yaw] = lhr_vehicle::load_vehicle().lidar_rpy_rad;
    msg.angular_velocity.x = -std::sin(pitch) * feed.gyro_yaw_rate;
    msg.angular_velocity.y = std::cos(pitch) * std::sin(roll) * feed.gyro_yaw_rate;
    msg.angular_velocity.z = std::cos(pitch) * std::cos(roll) * feed.gyro_yaw_rate;
  }
  return msg;
}

AckermannDriveStamped command(const Feed & feed)
{
  AckermannDriveStamped msg;
  msg.drive.speed = static_cast<float>(feed.speed);
  msg.drive.steering_angle = static_cast<float>(feed.steering);
  return msg;
}

// The planner has the cone map from a scan at scan_ns.
Header cone_map(std::int64_t scan_ns) { return Header().set__stamp(rclcpp::Time(scan_ns)); }

// Runs one callback at a time in the order of spin(), which the node has on the
// car: all that one wait found, and then the next wait. spin_once() always
// starts with a new wait.
class SteppedExecutor : public rclcpp::executors::SingleThreadedExecutor
{
public:
  void run_one()
  {
    spinning = true;
    rclcpp::AnyExecutable next;
    if (get_next_executable(next, std::chrono::nanoseconds{0})) {
      execute_any_executable(next);
    }
    spinning = false;
  }
};

class SafetyShellIo
{
public:
  // With a scan time, the map of that scan is on its topic before the safety
  // node starts. With a steady test clock, the node runs on the clocks of the
  // car and not on sim time.
  explicit SafetyShellIo(
    std::vector<rclcpp::Parameter> overrides = {}, std::int64_t latched_scan_ns = 0,
    const rclcpp::Clock::SharedPtr & steady = nullptr)
  : scan_ns_(latched_scan_ns),
    steady_(steady),
    peer_(std::make_shared<rclcpp::Node>(
      "safety_shell_test_peer",
      rclcpp::NodeOptions{}.use_global_arguments(false).use_intra_process_comms(true)))
  {
    clock_ =
      peer_->create_publisher<rosgraph_msgs::msg::Clock>(topic("/clock"), rclcpp::ClockQoS());
    odom_ = peer_->create_publisher<Odometry>(topic("/lhr/vehicle/odom"), 10);
    command_ = peer_->create_publisher<AckermannDriveStamped>(topic("/lhr/vehicle/cmd"), 10);
    status_ = peer_->create_publisher<std_msgs::msg::String>(topic("/lhr/mission/status"), 10);
    selected_ = peer_->create_publisher<std_msgs::msg::String>(topic("/lhr/mission/selected"), 10);
    reset_ = peer_->create_publisher<std_msgs::msg::Bool>(topic("/lhr/mission/reset"), 10);
    lidar_ = peer_->create_publisher<PointCloud2>(topic("/lidar"), rclcpp::SensorDataQoS());
    cones_ = peer_->create_publisher<Header>(
      topic("/lhr/track/centerline/cone_map"), rclcpp::QoS(1).reliable().transient_local());
    imu_ = peer_->create_publisher<Imu>(topic("/imu"), 10);
    wheels_ = peer_->create_publisher<JointState>(topic("/wheels"), 10);
    steering_ = peer_->create_publisher<JointState>(topic("/steering"), 10);
    path_ = peer_->create_publisher<Path>(topic("/lhr/track/centerline"), 10);
    if (latched_scan_ns > 0) {
      cones_->publish(cone_map(latched_scan_ns));
    }
    // Reliable, as mission_manager and the watchdogs subscribe.
    emergency_sub_ = peer_->create_subscription<std_msgs::msg::Bool>(
      topic("/lhr/mission/emergency"), 10,
      [this](const std_msgs::msg::Bool & msg) { emergencies.push_back(msg.data); });
    heartbeat_sub_ = peer_->create_subscription<std_msgs::msg::UInt32>(
      topic("/lhr/safety/heartbeat"), 10,
      [this](const std_msgs::msg::UInt32 & msg) { heartbeats.push_back(msg.data); });
    diagnostic_sub_ = peer_->create_subscription<DiagnosticStatus>(
      topic("/lhr/safety/status"), 10, [this](const DiagnosticStatus & msg) {
        faults.push_back(msg.message);
        level = msg.level;
      });

    // The topics that are parameters have names that are not the defaults.
    overrides.emplace_back("lidar_topic", topic("/lidar"));
    overrides.emplace_back("imu_topic", topic("/imu"));
    overrides.emplace_back("wheel_topic", topic("/wheels"));
    overrides.emplace_back("steering_measured_topic", topic("/steering"));
    overrides.emplace_back("use_sim_time", steady == nullptr);
    std::vector<std::string> args{"--ros-args"};
    for (const char * name :
         {"/clock", "/lhr/vehicle/odom", "/lhr/vehicle/cmd", "/lhr/mission/status",
          "/lhr/mission/selected", "/lhr/mission/reset", "/lhr/mission/emergency",
          "/lhr/safety/heartbeat", "/lhr/safety/status", "/lhr/track/centerline",
          "/lhr/track/centerline/cone_map"}) {
      args.insert(args.end(), {"-r", std::string(name) + ":=" + topic(name)});
    }
    shell_ = std::make_shared<SafetyShell>(
      rclcpp::NodeOptions{}
        .parameter_overrides(overrides)
        .arguments(args)
        .use_global_arguments(false)
        .use_intra_process_comms(true)
        .use_clock_thread(false),
      steady);
    executor_.add_node(shell_);
    executor_.add_node(peer_);
    spin();
  }

  // Moves the clock by one step, which runs the timer, and then sends each
  // stream. So the tick of a step judges what the steps before it sent.
  void step(const Feed & feed = {})
  {
    now_ns_ += kStepNs;
    if (steady_) {
      lhr_cpp::set_test_clock(*shell_->get_clock(), now_ns_);
      lhr_cpp::set_test_clock(*steady_, now_ns_);
      spin();
    } else {
      publish(*clock_, rosgraph_msgs::msg::Clock().set__clock(rclcpp::Time(now_ns_)));
    }
    if (feed.stopped != "odom") {
      send(odometry(feed));
    }
    if (feed.stopped != "command") {
      send(command(feed));
    }
    if (!feed.mission.empty()) {
      publish(*selected_, std_msgs::msg::String().set__data(feed.mission));
    }
    if (feed.stopped != "mission") {
      publish(*status_, std_msgs::msg::String().set__data(feed.state));
    }
    if (feed.stopped != "lidar") {
      publish(*lidar_, make_cloud(now_ns_, feed.stopped == "view" ? 0 : 1000, 10.0F, 1000));
    }
    if (feed.stopped != "path") {
      publish(*path_, Path{});
    }
    if (feed.stopped != "cones") {
      scan_ns_ = now_ns_;
    }
    publish(*cones_, cone_map(scan_ns_));
    if (feed.stopped != "imu") {
      publish(*imu_, imu_message(feed));
    }
    if (feed.stopped != "wheels") {
      publish(
        *wheels_,
        JointState().set__name({"fl", "fr", "rl", "rr"}).set__velocity({25.0, 25.0, 25.0, 25.0}));
    }
    JointState measured;
    if (feed.stopped != "steering") {
      measured.position = feed.measured.value_or(std::vector<double>{feed.steering});
    }
    publish(*steering_, measured);
  }
  // The node stands still for this time. Its timer is then due, and a new
  // message of each stream waits.
  void freeze(std::int64_t length_ns)
  {
    frozen_ = true;
    now_ns_ += length_ns - kStepNs;
    step();
    frozen_ = false;
  }
  // The node runs again, for this number of callbacks at most.
  void run(int callbacks)
  {
    for (int i = 0; i < callbacks; ++i) {
      executor_.run_one();
    }
  }
  void send(const Odometry & msg) { publish(*odom_, msg); }
  void send(const AckermannDriveStamped & msg) { publish(*command_, msg); }
  void reset(bool request) { publish(*reset_, std_msgs::msg::Bool().set__data(request)); }

  // Sends without a spin, so the node finds the message in its queue together
  // with the next one.
  void queue(const Odometry & msg) { odom_->publish(msg); }
  void queue(const AckermannDriveStamped & msg) { command_->publish(msg); }
  void queue_reset(bool request) { reset_->publish(std_msgs::msg::Bool().set__data(request)); }

  // What the node published, in order. faults has the message of each status.
  std::vector<bool> emergencies;
  std::vector<std::uint32_t> heartbeats;
  std::vector<std::string> faults;
  std::uint8_t level = DiagnosticStatus::STALE;

private:
  template <typename MessageT>
  void publish(rclcpp::Publisher<MessageT> & publisher, const MessageT & msg)
  {
    publisher.publish(msg);
    spin();
  }
  void spin()
  {
    if (!frozen_) {
      executor_.spin_all(std::chrono::nanoseconds{0});
    }
  }

  std::int64_t now_ns_ = 0;
  std::int64_t scan_ns_;
  rclcpp::Clock::SharedPtr steady_;
  bool frozen_ = false;
  rclcpp::Node::SharedPtr peer_;
  std::shared_ptr<SafetyShell> shell_;
  rclcpp::Publisher<rosgraph_msgs::msg::Clock>::SharedPtr clock_;
  rclcpp::Publisher<Odometry>::SharedPtr odom_;
  rclcpp::Publisher<AckermannDriveStamped>::SharedPtr command_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr status_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr selected_;
  rclcpp::Publisher<std_msgs::msg::Bool>::SharedPtr reset_;
  rclcpp::Publisher<PointCloud2>::SharedPtr lidar_;
  rclcpp::Publisher<Header>::SharedPtr cones_;
  rclcpp::Publisher<Imu>::SharedPtr imu_;
  rclcpp::Publisher<JointState>::SharedPtr wheels_;
  rclcpp::Publisher<JointState>::SharedPtr steering_;
  rclcpp::Publisher<Path>::SharedPtr path_;
  rclcpp::Subscription<std_msgs::msg::Bool>::SharedPtr emergency_sub_;
  rclcpp::Subscription<std_msgs::msg::UInt32>::SharedPtr heartbeat_sub_;
  rclcpp::Subscription<DiagnosticStatus>::SharedPtr diagnostic_sub_;
  SteppedExecutor executor_;
};

class SafetyShellIoTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite()
  {
    // Discovery off keeps the messages of other processes out of this test,
    // such as a second copy of it. The peer needs no discovery.
    setenv("ROS_AUTOMATIC_DISCOVERY_RANGE", "OFF", 1);
    rclcpp::init(0, nullptr);
  }
  static void TearDownTestSuite() { rclcpp::shutdown(); }
};

// 1, 2, 3 and so on up to last.
std::vector<std::uint32_t> count_to(std::size_t last)
{
  std::vector<std::uint32_t> result(last);
  std::iota(result.begin(), result.end(), 1U);
  return result;
}

// The status of each tick: healthy, and then the fault from the tick of the trip.
std::vector<std::string> trips_at(std::size_t trip, const std::string & fault, std::size_t ticks)
{
  std::vector<std::string> result(trip - 1, "NONE");
  result.resize(ticks, fault);
  return result;
}

TEST_F(SafetyShellIoTest, EachStreamThatStopsTripsItsOwnCheckAfterItsOwnTimeout)
{
  // The timeouts are all different and lie between two ticks of 0.05 s, so the
  // tick of the trip shows which timeout the check used.
  const std::vector<rclcpp::Parameter> timeouts{
    {"odom_timeout_s", 0.22},        {"imu_timeout_s", 0.32},        {"wheel_timeout_s", 0.42},
    {"mission_timeout_s", 0.52},     {"cmd_timeout_s", 0.62},        {"lidar_timeout_s", 0.72},
    {"steer_angle_timeout_s", 0.82}, {"perception_timeout_s", 0.92}, {"path_timeout_s", 1.02}};
  struct Case
  {
    std::string stream;
    std::string fault;
    std::size_t ticks;  // from the last good message to the trip
  };
  // The age of the map counts from the newest cloud, which is one tick old.
  const std::vector<Case> cases{
    {"odom", "ODOM_STALE", 5},          {"imu", "IMU_STALE", 7},
    {"wheels", "WHEEL_STALE", 9},       {"mission", "MISSION_STALE", 11},
    {"command", "CMD_STALE", 13},       {"lidar", "LIDAR_STALE", 15},
    {"steering", "STEER_TRACKING", 17}, {"cones", "PERCEPTION_STALE", 20},
    {"path", "PATH_STALE", 21},         {"view", "LIDAR_BLIND", 15}};
  for (const Case & c : cases) {
    SCOPED_TRACE(c.stream);
    SafetyShellIo io(timeouts);
    constexpr std::size_t kGood = 10;
    const std::size_t trip = kGood + c.ticks;
    const std::size_t end = trip + 3;
    for (std::size_t step = 1; step <= end; ++step) {
      Feed feed;
      feed.stopped = step > kGood ? c.stream : "";
      io.step(feed);
    }
    EXPECT_EQ(io.faults, trips_at(trip, c.fault, end));
    EXPECT_EQ(io.heartbeats, count_to(trip - 1));
    // Again on each tick, for a mission_manager that missed the first one.
    EXPECT_EQ(io.emergencies, std::vector<bool>(4, true));
  }
}

TEST_F(SafetyShellIoTest, ASecondPublisherOnACommandTopicGivesAWarningAndNoFault)
{
  SafetyShellIo io;
  const auto other =
    std::make_shared<rclcpp::Node>("other", rclcpp::NodeOptions{}.use_global_arguments(false));
  const auto log = [&io] {
    testing::internal::CaptureStderr();
    io.step();
    return testing::internal::GetCapturedStderr();
  };
  io.step();
  EXPECT_EQ(log().find("publishers"), std::string::npos);
  const auto command =
    other->create_publisher<AckermannDriveStamped>(topic("/lhr/vehicle/cmd"), 10);
  auto warning = log();
  EXPECT_NE(warning.find(topic("/lhr/vehicle/cmd") + " has 2 publishers"), std::string::npos)
    << warning;
  const auto status =
    other->create_publisher<std_msgs::msg::String>(topic("/lhr/mission/status"), 10);
  warning = log();
  EXPECT_NE(warning.find(topic("/lhr/mission/status") + " has 2 publishers"), std::string::npos)
    << warning;
  io.step();
  EXPECT_EQ(io.faults, std::vector<std::string>(5, "NONE"));
  EXPECT_EQ(io.heartbeats, count_to(5));
}

TEST_F(SafetyShellIoTest, ExpectsAsManyCommandPublishersAsTheParameterSays)
{
  // pure_pursuit and teleop_bridge.
  SafetyShellIo io({{"command_publishers", 2}});
  const auto other =
    std::make_shared<rclcpp::Node>("other", rclcpp::NodeOptions{}.use_global_arguments(false));
  const auto log = [&io] {
    testing::internal::CaptureStderr();
    io.step();
    return testing::internal::GetCapturedStderr();
  };
  const auto second = other->create_publisher<AckermannDriveStamped>(topic("/lhr/vehicle/cmd"), 10);
  EXPECT_EQ(log().find("publishers"), std::string::npos);
  const auto third = other->create_publisher<AckermannDriveStamped>(topic("/lhr/vehicle/cmd"), 10);
  const auto warning = log();
  EXPECT_NE(warning.find(topic("/lhr/vehicle/cmd") + " has 3 publishers"), std::string::npos)
    << warning;
}

TEST_F(SafetyShellIoTest, InTeleopTheOperatorReplacesTheLidarAndThePlanner)
{
  for (const char * stopped : {"lidar", "view", "path", "cones"}) {
    for (const char * mission : {"autocross", "teleop"}) {
      SafetyShellIo io;
      Feed feed;
      feed.mission = mission;
      feed.speed = 1.0;
      feed.state = "OFF";
      io.step(feed);
      feed.state = "DRIVING";
      feed.stopped = stopped;
      for (int i = 0; i < 40; ++i) {
        io.step(feed);
      }
      EXPECT_EQ(io.faults.back() == "NONE", feed.mission == "teleop") << stopped;
    }
  }
}

TEST_F(SafetyShellIoTest, InTeleopACommandAboveTheCapTrips)
{
  SafetyShellIo io({{"teleop_max_speed_mps", 1.1}});
  Feed feed;
  feed.mission = "teleop";
  feed.state = "OFF";
  feed.speed = 0.0;
  io.step(feed);
  // The message has 32 bits for the speed, so 1.1 becomes a little more than 1.1.
  feed.state = "DRIVING";
  feed.speed = 1.1;
  io.step(feed);
  io.step(feed);
  io.step(feed);
  EXPECT_EQ(io.faults, std::vector<std::string>(4, "NONE"));
  // The command of a step is in the tick of the next one. A mission from a wrong node does not
  // end the check while the car is armed.
  feed.mission = "autocross";
  feed.speed = 1.11;
  io.step(feed);
  io.step(feed);
  EXPECT_EQ(io.faults.back(), "TELEOP_SPEED");
  EXPECT_EQ(io.emergencies, std::vector<bool>(1, true));
}

TEST_F(SafetyShellIoTest, ATripHoldsUntilAResetAndTheNextArmingCentersANewFence)
{
  SafetyShellIo io({{"geofence_radius_m", 20.0}});
  io.step();
  io.step();
  Feed bad;
  bad.steering = kNan;
  io.step(bad);
  EXPECT_EQ(io.heartbeats, count_to(3));
  EXPECT_TRUE(io.emergencies.empty());
  EXPECT_EQ(io.level, DiagnosticStatus::OK);

  // The trip holds after the command recovers, after the mission stops, and
  // after a reset message that does not ask for a reset.
  io.step();
  io.step();
  Feed towed;
  towed.state = "EMERGENCY";
  towed.x = 100.0;
  towed.y = 50.0;
  io.step(towed);
  io.reset(false);
  io.step(towed);
  EXPECT_EQ(io.heartbeats, count_to(3));
  EXPECT_EQ(io.emergencies, std::vector<bool>(4, true));
  EXPECT_EQ(io.faults.back(), "CMD_INVALID");
  EXPECT_EQ(io.level, DiagnosticStatus::ERROR);

  // A reset ends it. The car arms where it stands now, 112 m from the first
  // fence, and the new fence of 20 m counts from there.
  io.reset(true);
  Feed armed = towed;
  armed.state = "READY";
  io.step(armed);
  armed.y = 50.0 + 19.0;
  io.step(armed);
  armed.y = 50.0 + 21.0;
  io.step(armed);
  EXPECT_EQ(io.heartbeats, count_to(6));
  EXPECT_EQ(io.emergencies.size(), 4U);
  EXPECT_EQ(io.faults.back(), "NONE");
  EXPECT_EQ(io.level, DiagnosticStatus::OK);
  io.step(armed);
  EXPECT_EQ(io.heartbeats, count_to(6));
  EXPECT_EQ(io.emergencies.size(), 5U);
  EXPECT_EQ(io.faults.back(), "GEOFENCE");
}

TEST_F(SafetyShellIoTest, EachOdometryNumberThatIsNotFiniteIsADivergence)
{
  const std::vector<std::pair<std::string, std::function<double &(Odometry &)>>> fields{
    {"x", [](Odometry & msg) -> double & { return msg.pose.pose.position.x; }},
    {"y", [](Odometry & msg) -> double & { return msg.pose.pose.position.y; }},
    {"vx", [](Odometry & msg) -> double & { return msg.twist.twist.linear.x; }},
    {"vy", [](Odometry & msg) -> double & { return msg.twist.twist.linear.y; }},
    {"yaw rate", [](Odometry & msg) -> double & { return msg.twist.twist.angular.z; }},
    {"variance of x", [](Odometry & msg) -> double & { return msg.pose.covariance[0]; }},
    {"variance of y", [](Odometry & msg) -> double & { return msg.pose.covariance[7]; }}};
  SafetyShellIo io;
  // Not armed, so the status follows the live fault. mission_manager waits for
  // the heartbeat before READY, so a fault must also stop the heartbeat here.
  Feed feed;
  feed.state = "OFF";
  for (const auto & [name, field] : fields) {
    SCOPED_TRACE(name);
    feed.stopped = "";
    io.step(feed);
    io.step(feed);
    EXPECT_EQ(io.faults.back(), "NONE");
    const std::vector<std::uint32_t> healthy_beats = io.heartbeats;
    Odometry msg = odometry(feed);
    field(msg) = kNan;
    io.send(msg);
    // No better sample comes, so the second tick still sees the fault.
    feed.stopped = "odom";
    io.step(feed);
    EXPECT_EQ(io.faults.back(), "EKF_DIVERGED");
    io.step(feed);
    EXPECT_EQ(io.faults.back(), "EKF_DIVERGED");
    EXPECT_EQ(io.heartbeats, healthy_beats);
  }
  EXPECT_TRUE(io.emergencies.empty());
}

TEST_F(SafetyShellIoTest, MessagesThatWaitInAQueueTogetherAllCount)
{
  // A node that runs late finds more than one message in a queue. The last one
  // must not replace the ones before it.
  SafetyShellIo io;
  Feed off;
  off.state = "OFF";
  io.step(off);
  Odometry bad_odometry = odometry(off);
  bad_odometry.twist.twist.linear.x = kNan;
  io.queue(bad_odometry);
  io.send(odometry(off));
  io.step(off);
  EXPECT_EQ(io.faults.back(), "EKF_DIVERGED");
  io.step();
  EXPECT_EQ(io.faults.back(), "NONE");

  Feed bad;
  bad.steering = kNan;
  io.queue(command(bad));
  io.send(command({}));
  io.step();
  EXPECT_EQ(io.faults.back(), "CMD_INVALID");
  EXPECT_EQ(io.emergencies.size(), 1U);

  // A button that sends true and then false when it is released.
  io.queue_reset(true);
  io.reset(false);
  io.step();
  EXPECT_EQ(io.faults.back(), "NONE");
  EXPECT_EQ(io.emergencies.size(), 1U);
}

// The whole computer stands still while the car drives on, for example with no
// CPU time. The tick is due then, and it finds the old ages.
TEST_F(SafetyShellIoTest, AFreezeOfEveryNodeTripsInTheFirstTickAfterIt)
{
  for (const std::int64_t length_ms : {200, 300, 600, 1000, 3000}) {
    SCOPED_TRACE(length_ms);
    SafetyShellIo io({}, 0, lhr_cpp::make_test_clock(0));
    for (int i = 0; i < 20; ++i) {
      io.step();
    }
    ASSERT_EQ(io.faults, std::vector<std::string>(20, "NONE"));
    io.freeze(length_ms * kNsPerMs);
    io.run(100);
    ASSERT_EQ(io.faults.size(), 21U);
    // odom_timeout_s is 0.25 s.
    EXPECT_EQ(io.faults.back(), length_ms > 250 ? "ODOM_STALE" : "NONE");
    // The new messages do not clear the trip.
    io.step();
    EXPECT_EQ(io.faults.back(), length_ms > 250 ? "ODOM_STALE" : "NONE");
  }
}

// With too little CPU time, one freeze follows another. The second one starts
// after the tick, when the node already has the messages that waited. They run
// before the next tick and make every age new.
TEST_F(SafetyShellIoTest, AFreezeBetweenATickAndTheMessagesThatWaitTrips)
{
  for (const std::int64_t length_ms : {100, 600, 3000}) {
    SCOPED_TRACE(length_ms);
    SafetyShellIo io({}, 0, lhr_cpp::make_test_clock(0));
    for (int i = 0; i < 20; ++i) {
      io.step();
    }
    io.freeze(200 * kNsPerMs);
    io.run(1);
    io.freeze(length_ms * kNsPerMs);
    io.run(100);
    ASSERT_EQ(io.faults.size(), 22U);
    EXPECT_EQ(io.faults[20], "NONE");
    EXPECT_EQ(io.faults[21], length_ms > 250 ? "ODOM_STALE" : "NONE");
  }
}

TEST_F(SafetyShellIoTest, TheFirstSteeringPositionIsTheMeasuredAngleAndMustBeANumber)
{
  // The timeout is too long to trip here, so only the angle can do it.
  SafetyShellIo io({{"steer_angle_window_s", 0.12}, {"steer_angle_timeout_s", 10.0}});
  Feed feed;
  feed.measured = {feed.steering, kNan};
  for (int step = 1; step <= 10; ++step) {
    io.step(feed);
  }
  // Step 14 is the first one with 0.12 s since the bad angle of step 11, and
  // the tick after it trips.
  feed.measured = {kNan, feed.steering};
  for (int step = 11; step <= 20; ++step) {
    io.step(feed);
  }
  EXPECT_EQ(io.faults, trips_at(15, "STEER_TRACKING", 20));
}

TEST_F(SafetyShellIoTest, WithoutAMeasuredAngleTheYawRateComesFromTheGyroOrElseTheOdometry)
{
  Feed turning;
  turning.steering = 0.3;
  turning.stopped = "steering";
  const double yaw_rate = 5.0 * std::tan(0.3) / lhr_vehicle::load_vehicle().wheelbase_m;
  for (const bool gyro : {true, false}) {
    SCOPED_TRACE(gyro ? "gyro" : "odometry");
    SafetyShellIo io(
      {{"require_steer_measurement", false}, {"monitor_imu", gyro}, {"steer_window_s", 0.47}});
    // Only the source that counts shows the turn that the command asks for.
    (gyro ? turning.gyro_yaw_rate : turning.odom_yaw_rate) = yaw_rate;
    (gyro ? turning.odom_yaw_rate : turning.gyro_yaw_rate) = 0.0;
    for (int step = 1; step <= 30; ++step) {
      io.step(turning);
    }
    // The car goes straight from step 31. Step 41 is the first one past the
    // window, and the tick after it trips.
    turning.gyro_yaw_rate = 0.0;
    turning.odom_yaw_rate = 0.0;
    for (int step = 31; step <= 45; ++step) {
      io.step(turning);
    }
    EXPECT_EQ(io.faults, trips_at(42, "STEER_TRACKING", 45));
  }
}

TEST_F(SafetyShellIoTest, TheYawRateOfTheImuInTheLidarIsInTheAxesOfTheCar)
{
  // The LiDAR hangs upside down, so its own z axis reads this turn with the wrong sign.
  SafetyShellIo io({{"require_steer_measurement", false}, {"steer_window_s", 0.47}});
  Feed turning;
  turning.steering = 0.3;
  turning.stopped = "steering";
  turning.imu_in_lidar = true;
  turning.gyro_yaw_rate = 5.0 * std::tan(0.3) / lhr_vehicle::load_vehicle().wheelbase_m;
  for (int step = 1; step <= 30; ++step) {
    io.step(turning);
  }
  EXPECT_EQ(io.faults, std::vector<std::string>(30, "NONE"));
}

TEST_F(SafetyShellIoTest, AMapFromBeforeTheStartIsNotFreshWhenItComesAgain)
{
  // The topic is latched, so a node that starts late gets the stamp of the last
  // map at once, here at 0 s. The same map again at each step does not make it new.
  SafetyShellIo io({{"perception_timeout_s", 0.52}}, kStepNs);
  Feed feed;
  feed.stopped = "cones";
  for (int step = 1; step <= 15; ++step) {
    io.step(feed);
  }
  // Tick 12 at 0.6 s is the first one with more than 0.52 s from the map to
  // the newest cloud, which is one tick old.
  EXPECT_EQ(io.faults, trips_at(12, "PERCEPTION_STALE", 15));
}

TEST_F(SafetyShellIoTest, TicksAtTheRateOfTheParameter)
{
  // 1 s of sim time in steps of 0.05 s, at half the default rate.
  SafetyShellIo io({{"rate_hz", 10.0}});
  for (int step = 1; step <= 20; ++step) {
    io.step();
  }
  EXPECT_EQ(io.heartbeats, count_to(10));
}

// The topic has one endpoint, and it has this QoS.
void expect_qos(
  const std::string & name, const std::vector<rclcpp::TopicEndpointInfo> & endpoints,
  rclcpp::ReliabilityPolicy reliability, rclcpp::DurabilityPolicy durability)
{
  SCOPED_TRACE(name);
  ASSERT_EQ(endpoints.size(), 1U);
  EXPECT_EQ(endpoints.front().qos_profile().reliability(), reliability);
  EXPECT_EQ(endpoints.front().qos_profile().durability(), durability);
}

TEST_F(SafetyShellIoTest, OnlyTheLidarMayLoseMessagesAndOnlyTheConeMapIsLatched)
{
  // The node must not miss a reset or a mission status, and a watchdog that
  // starts late must not get an old heartbeat.
  const SafetyShell shell(rclcpp::NodeOptions{}.use_global_arguments(false).parameter_overrides(
    {{"use_sim_time", true}}));
  for (const std::string & name : shell.subscribed_topics()) {
    expect_qos(
      name, shell.get_subscriptions_info_by_topic(name),
      name == "/lhr/lidar/points" ? rclcpp::ReliabilityPolicy::BestEffort
                                  : rclcpp::ReliabilityPolicy::Reliable,
      name == "/lhr/track/centerline/cone_map" ? rclcpp::DurabilityPolicy::TransientLocal
                                               : rclcpp::DurabilityPolicy::Volatile);
  }
  for (const std::string name :
       {"/lhr/mission/emergency", "/lhr/safety/heartbeat", "/lhr/safety/status"}) {
    expect_qos(
      name, shell.get_publishers_info_by_topic(name), rclcpp::ReliabilityPolicy::Reliable,
      rclcpp::DurabilityPolicy::Volatile);
  }
}

TEST_F(SafetyShellIoTest, ATopicThatNeverCameAgesFromTheStartOfTheNode)
{
  // On the system clock, as on the car. Its time is more than 10^9 s, so ages
  // that count from 0 are past this timeout, and ages from the start are not.
  SafetyShell shell(rclcpp::NodeOptions{}.use_global_arguments(false).parameter_overrides(
    {{"use_sim_time", false}, {"odom_timeout_s", 1e6}}));
  EXPECT_NE(shell.tick().live, Fault::ODOM_STALE);
}

}  // namespace
}  // namespace lhr_safety
