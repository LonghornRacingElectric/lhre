// The shell: the node's parameters (names, types, defaults), the vehicle
// numbers in its config, the topics it subscribes to, message
// decoding, and handlers through to a published tick. Nothing spins an
// executor or waits on discovery. use_sim_time with no /clock holds the
// node's time at zero until a test moves it, so every output is exact.
#include <gtest/gtest.h>
#include <rcl/time.h>

#include <ackermann_msgs/msg/ackermann_drive_stamped.hpp>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <functional>
#include <lhr_vehicle/vehicle.hpp>
#include <limits>
#include <map>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <set>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>
#include <visualization_msgs/msg/marker.hpp>

#include "cloud.hpp"
#include "lhr_cpp/test_clock.hpp"
#include "lhr_cpp/test_parameters.hpp"
#include "lhr_safety/safety_shell.hpp"

namespace lhr_safety
{
namespace
{

class SafetyShellTest : public ::testing::Test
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

TEST_F(SafetyShellTest, DeclaresItsParametersAndNoOthers)
{
  SafetyShell shell(sim_time());
  EXPECT_EQ(shell.get_name(), std::string("safety_node"));
  const SafetyConfig defaults;
  const std::map<std::string, double> doubles = {
    {"rate_hz", 20.0},
    {"lidar_timeout_s", defaults.lidar_timeout_s},
    {"perception_timeout_s", defaults.perception_timeout_s},
    {"odom_timeout_s", defaults.odom_timeout_s},
    {"imu_timeout_s", defaults.imu_timeout_s},
    {"wheel_timeout_s", defaults.wheel_timeout_s},
    {"mission_timeout_s", defaults.mission_timeout_s},
    {"cmd_timeout_s", defaults.cmd_timeout_s},
    {"path_timeout_s", defaults.path_timeout_s},
    {"max_position_std_m", defaults.max_position_std_m},
    {"max_speed_factor", defaults.max_speed_factor},
    {"geofence_radius_m", defaults.geofence_radius_m},
    {"steer_lag_s", defaults.steer_lag_s},
    {"steer_angle_tol_rad", defaults.steer_angle_tol_rad},
    {"steer_angle_window_s", defaults.steer_angle_window_s},
    {"steer_angle_timeout_s", defaults.steer_angle_timeout_s},
    {"steer_min_speed_mps", defaults.steer_min_speed_mps},
    {"steer_yaw_rate_tol", defaults.steer_yaw_rate_tol},
    {"steer_rel_tol", defaults.steer_rel_tol},
    {"steer_window_s", defaults.steer_window_s},
  };
  const std::map<std::string, bool> bools = {
    {"monitor_lidar", true},
    {"monitor_imu", true},
    {"monitor_wheels", true},
    {"monitor_perception", true},
    {"require_steer_measurement", true},
  };
  const std::map<std::string, std::string> strings = {
    {"steering_measured_topic", "/lhr/vehicle/steering_measured"},
    {"lidar_topic", "/lhr/lidar/points"},
    {"cone_topic", "/lhr/sensor/cones_detected"},
    {"imu_topic", "/lhr/imu/data"},
    {"wheel_topic", "/lhr/sensor/wheel_speeds"},
  };
  std::set<std::string> expected;
  // as_double() and the others throw on the wrong type, so these check it.
  for (const auto & [name, value] : doubles) {
    EXPECT_EQ(shell.get_parameter(name).as_double(), value) << name;
    expected.insert(name);
  }
  for (const auto & [name, value] : bools) {
    EXPECT_EQ(shell.get_parameter(name).as_bool(), value) << name;
    expected.insert(name);
  }
  for (const auto & [name, value] : strings) {
    EXPECT_EQ(shell.get_parameter(name).as_string(), value) << name;
    expected.insert(name);
  }
  EXPECT_EQ(
    shell.get_parameter("rear_wheel_names").as_string_array(),
    (std::vector<std::string>{"rl", "rr"}));
  expected.insert("rear_wheel_names");
  EXPECT_EQ(expected.size(), 31U);
  std::set<std::string> declared;
  for (const auto & name : shell.list_parameters({}, 0).names) {
    // Every rclcpp and rclpy node declares these two, and every rclcpp node
    // the QoS overrides of its own /clock and /parameter_events.
    if (
      name != "use_sim_time" && name != "start_type_description_service" &&
      name.rfind("qos_overrides.", 0) != 0) {
      declared.insert(name);
    }
  }
  EXPECT_EQ(declared, expected);
}

TEST_F(SafetyShellTest, TakesTheVehicleNumbersFromVehicleYaml)
{
  SafetyShell shell(sim_time());
  const lhr_vehicle::Vehicle vehicle = lhr_vehicle::load_vehicle();
  EXPECT_EQ(shell.config().wheelbase_m, vehicle.wheelbase_m);
  EXPECT_EQ(shell.config().max_speed_mps, vehicle.max_speed_mps);
  EXPECT_EQ(shell.config().max_steer_rad, vehicle.max_steer_rad);
  EXPECT_EQ(shell.config().max_steer_rate_rad_s, vehicle.max_steer_rate_rad_s);
}

TEST_F(SafetyShellTest, TakesParameterOverrides)
{
  // Each threshold gets its own value and each flag is off alone, so a
  // parameter that the node ignores or stores in the wrong place shows.
  const std::vector<std::pair<std::string, double SafetyConfig::*>> thresholds = {
    {"lidar_timeout_s", &SafetyConfig::lidar_timeout_s},
    {"perception_timeout_s", &SafetyConfig::perception_timeout_s},
    {"odom_timeout_s", &SafetyConfig::odom_timeout_s},
    {"imu_timeout_s", &SafetyConfig::imu_timeout_s},
    {"wheel_timeout_s", &SafetyConfig::wheel_timeout_s},
    {"mission_timeout_s", &SafetyConfig::mission_timeout_s},
    {"cmd_timeout_s", &SafetyConfig::cmd_timeout_s},
    {"path_timeout_s", &SafetyConfig::path_timeout_s},
    {"max_position_std_m", &SafetyConfig::max_position_std_m},
    {"max_speed_factor", &SafetyConfig::max_speed_factor},
    {"geofence_radius_m", &SafetyConfig::geofence_radius_m},
    {"steer_lag_s", &SafetyConfig::steer_lag_s},
    {"steer_angle_tol_rad", &SafetyConfig::steer_angle_tol_rad},
    {"steer_angle_window_s", &SafetyConfig::steer_angle_window_s},
    {"steer_angle_timeout_s", &SafetyConfig::steer_angle_timeout_s},
    {"steer_min_speed_mps", &SafetyConfig::steer_min_speed_mps},
    {"steer_yaw_rate_tol", &SafetyConfig::steer_yaw_rate_tol},
    {"steer_rel_tol", &SafetyConfig::steer_rel_tol},
    {"steer_window_s", &SafetyConfig::steer_window_s},
  };
  std::vector<rclcpp::Parameter> overrides;
  double value = 1000.0;
  for (const auto & [name, member] : thresholds) {
    overrides.emplace_back(name, value += 1.0);
  }
  {
    // This node ends before the next ones start. Two nodes with one name in
    // one process leak a rosout publisher, which fails the ASan run.
    const SafetyShell shell(sim_time(overrides));
    value = 1000.0;
    for (const auto & [name, member] : thresholds) {
      EXPECT_EQ(shell.config().*member, value += 1.0) << name;
    }
  }

  const std::vector<std::pair<std::string, bool SafetyConfig::*>> flags = {
    {"monitor_lidar", &SafetyConfig::monitor_lidar},
    {"monitor_perception", &SafetyConfig::monitor_perception},
    {"monitor_imu", &SafetyConfig::monitor_imu},
    {"monitor_wheels", &SafetyConfig::monitor_wheels},
    {"require_steer_measurement", &SafetyConfig::require_steer_measurement},
  };
  for (const auto & off : flags) {
    const SafetyShell one_off(sim_time({{off.first, false}}));
    for (const auto & [name, member] : flags) {
      EXPECT_EQ(one_off.config().*member, name != off.first) << name << ", off: " << off.first;
    }
  }
}

TEST_F(SafetyShellTest, RefusesARateThatIsNotPositive)
{
  // The node cannot run without a tick.
  EXPECT_THROW(SafetyShell(sim_time({{"rate_hz", 0.0}})), std::invalid_argument);
  EXPECT_THROW(SafetyShell(sim_time({{"rate_hz", -5.0}})), std::invalid_argument);
}

TEST_F(SafetyShellTest, RefusesARateOutsideTenHertzToOneKilohertz)
{
  // 1e-10 Hz is a 1e19 ns period, past int64's 9.2e18, and 1 / denorm_min is
  // infinite: casting either was undefined. 0.2 Hz (a typo for 20) checks
  // every 5 s, and 9.5 Hz is just too slow to trip within the fault matrix's
  // 0.2 s. 1e12 Hz truncated to a 0 ns timer and 1e6 Hz is a 1 us one; both
  // fire back to back and keep the heartbeat going. The node refuses them
  // itself now, by name, like inf and NaN.
  const double rates[] = {
    1e-10,
    std::numeric_limits<double>::denorm_min(),
    1e-9,
    0.2,
    9.5,
    1e12,
    1e6,
    1000.5,
    std::numeric_limits<double>::infinity(),
    std::numeric_limits<double>::quiet_NaN()};
  for (const double rate_hz : rates) {
    try {
      SafetyShell shell(sim_time({{"rate_hz", rate_hz}}));
      ADD_FAILURE() << "accepted rate_hz " << rate_hz;
    } catch (const std::invalid_argument & error) {
      EXPECT_NE(std::string(error.what()).find("rate_hz"), std::string::npos)
        << rate_hz << ": " << error.what();
    }
  }
  // Both ends of the range still run.
  EXPECT_NO_THROW(SafetyShell(sim_time({{"rate_hz", 10.0}})));
  EXPECT_NO_THROW(SafetyShell(sim_time({{"rate_hz", 1000.0}})));
}

std::set<std::string> topics(const SafetyShell & shell)
{
  const auto names = shell.subscribed_topics();
  return {names.begin(), names.end()};
}

TEST_F(SafetyShellTest, SubscribesToWhatEachCheckReads)
{
  const std::set<std::string> always = {
    "/lhr/vehicle/odom",   "/lhr/vehicle/cmd",   "/lhr/vehicle/steering_measured",
    "/lhr/mission/status", "/lhr/mission/reset", "/lhr/track/centerline"};
  std::set<std::string> all = always;
  all.insert(
    {"/lhr/lidar/points", "/lhr/sensor/cones_detected", "/lhr/imu/data",
     "/lhr/sensor/wheel_speeds"});
  EXPECT_EQ(topics(SafetyShell(sim_time())), all);
  EXPECT_EQ(
    topics(SafetyShell(sim_time({
      {"monitor_lidar", false},
      {"monitor_perception", false},
      {"monitor_imu", false},
      {"monitor_wheels", false},
    }))),
    always);
  // One check off removes the topic of that check and no other.
  const std::vector<std::pair<std::string, std::string>> checks = {
    {"monitor_lidar", "/lhr/lidar/points"},
    {"monitor_perception", "/lhr/sensor/cones_detected"},
    {"monitor_imu", "/lhr/imu/data"},
    {"monitor_wheels", "/lhr/sensor/wheel_speeds"}};
  for (const auto & [flag, removed] : checks) {
    std::set<std::string> rest = all;
    rest.erase(removed);
    EXPECT_EQ(topics(SafetyShell(sim_time({{flag, false}}))), rest) << flag;
  }
  // The launch file points the cone check at the planner's topic.
  const auto fused =
    topics(SafetyShell(sim_time({{"cone_topic", "/lhr/perception/cones_classified"}})));
  EXPECT_EQ(fused.count("/lhr/perception/cones_classified"), 1U);
  EXPECT_EQ(fused.count("/lhr/sensor/cones_detected"), 0U);
}

visualization_msgs::msg::Marker marker(std::int32_t action, std::int32_t sec, std::uint32_t nanosec)
{
  visualization_msgs::msg::Marker cone;
  cone.action = action;
  cone.header.stamp.sec = sec;
  cone.header.stamp.nanosec = nanosec;
  return cone;
}

TEST(NewestConeStamp, TakesTheNewestAddMarkerOnly)
{
  using visualization_msgs::msg::Marker;
  visualization_msgs::msg::MarkerArray map;
  EXPECT_FALSE(newest_cone_stamp(map));
  map.markers.push_back(marker(Marker::DELETEALL, 9, 0));
  EXPECT_FALSE(newest_cone_stamp(map));
  map.markers.push_back(marker(Marker::ADD, 1, 500000000));
  map.markers.push_back(marker(Marker::ADD, 2, 250000000));
  map.markers.push_back(marker(Marker::ADD, 2, 0));
  ASSERT_TRUE(newest_cone_stamp(map));
  EXPECT_EQ(*newest_cone_stamp(map), 2.0 + 250000000.0 * 1e-9);
}

TEST(StatusMessage, FillsEveryField)
{
  const Tick latched{
    Decision{
      .emergency = true,
      .heartbeat = std::nullopt,
      .shown = Fault::CMD_STALE,
      .newly_tripped = true,
      .newly_armed = false},
    Fault::NONE, 7, "DRIVING"};
  const auto status = status_message(latched);
  EXPECT_EQ(status.name, "lhr_safety");
  EXPECT_EQ(status.hardware_id, "safety_node");
  EXPECT_EQ(status.level, diagnostic_msgs::msg::DiagnosticStatus::ERROR);
  EXPECT_EQ(status.message, "CMD_STALE");
  const std::vector<std::pair<std::string, std::string>> expected = {
    {"code", "6"},
    {"latched", "True"},
    {"live", "NONE"},
    {"heartbeat", "7"},
    {"mission_state", "DRIVING"}};
  ASSERT_EQ(status.values.size(), expected.size());
  for (std::size_t i = 0; i < expected.size(); ++i) {
    EXPECT_EQ(status.values[i].key, expected[i].first);
    EXPECT_EQ(status.values[i].value, expected[i].second);
  }
  const Tick healthy{
    Decision{
      .emergency = false,
      .heartbeat = 3,
      .shown = Fault::NONE,
      .newly_tripped = false,
      .newly_armed = false},
    Fault::NONE, 3, "OFF"};
  const auto ok = status_message(healthy);
  EXPECT_EQ(ok.level, diagnostic_msgs::msg::DiagnosticStatus::OK);
  EXPECT_EQ(ok.message, "NONE");
  EXPECT_EQ(ok.values[1].value, "False");
}

// Messages that the EKF uses: a simulated IMU has the axes of the car.
sensor_msgs::msg::Imu car_imu()
{
  sensor_msgs::msg::Imu imu;
  imu.header.frame_id = "base_link";
  return imu;
}

sensor_msgs::msg::JointState wheel_speeds()
{
  sensor_msgs::msg::JointState wheels;
  wheels.name = {"fl", "fr", "rl", "rr"};
  wheels.velocity = {25.0, 25.0, 25.0, 25.0};
  return wheels;
}

// Every stream once, all at time zero.
void feed_healthy(SafetyShell & shell, float steering)
{
  using visualization_msgs::msg::Marker;
  shell.on_lidar(std::make_shared<const sensor_msgs::msg::PointCloud2>(make_cloud(0)));
  shell.on_path(std::make_shared<const nav_msgs::msg::Path>());
  visualization_msgs::msg::MarkerArray map;
  map.markers.push_back(marker(Marker::ADD, 1, 0));
  shell.on_cones(map);
  shell.on_imu(car_imu());
  shell.on_wheels(std::make_shared<const sensor_msgs::msg::JointState>(wheel_speeds()));
  ackermann_msgs::msg::AckermannDriveStamped cmd;
  cmd.drive.steering_angle = steering;
  shell.on_command(cmd);
  sensor_msgs::msg::JointState measured;
  measured.position = {static_cast<double>(steering)};
  shell.on_steering(measured);
  nav_msgs::msg::Odometry odom;
  odom.twist.twist.linear.x = 5.0;
  odom.pose.covariance[0] = 0.01;
  odom.pose.covariance[7] = 0.01;
  shell.on_odom(odom);
}

std_msgs::msg::String state(const std::string & name)
{
  std_msgs::msg::String status;
  status.data = name;
  return status;
}

std_msgs::msg::Bool request(bool reset)
{
  std_msgs::msg::Bool msg;
  msg.data = reset;
  return msg;
}

TEST_F(SafetyShellTest, HandlersReachTheCoreAndTheTickDecides)
{
  SafetyShell shell(sim_time());
  feed_healthy(shell, 0.1F);
  shell.on_status(state("READY"));
  Tick tick = shell.tick();
  EXPECT_EQ(tick.live, Fault::NONE);
  EXPECT_EQ(tick.decision.heartbeat, 1U);
  EXPECT_TRUE(tick.decision.newly_armed);
  EXPECT_EQ(tick.mission_state, "READY");

  // A NaN steering command in READY trips and latches.
  ackermann_msgs::msg::AckermannDriveStamped nan_cmd;
  nan_cmd.drive.steering_angle = std::numeric_limits<float>::quiet_NaN();
  shell.on_command(nan_cmd);
  tick = shell.tick();
  EXPECT_TRUE(tick.decision.newly_tripped);
  EXPECT_TRUE(tick.decision.emergency);
  EXPECT_EQ(tick.decision.shown, Fault::CMD_INVALID);

  // The command recovers; the latch holds until a reset that asks for it.
  feed_healthy(shell, 0.1F);
  tick = shell.tick();
  EXPECT_EQ(tick.live, Fault::NONE);
  EXPECT_TRUE(tick.decision.emergency);
  shell.on_reset(request(false));
  EXPECT_TRUE(shell.tick().decision.emergency);
  shell.on_reset(request(true));
  tick = shell.tick();
  EXPECT_FALSE(tick.decision.emergency);
  EXPECT_EQ(tick.decision.heartbeat, 2U);
}

TEST_F(SafetyShellTest, ReadsTheVarianceFromThePoseCovarianceDiagonal)
{
  // Row-major 6x6: [0] is x's variance and [7] is y's; [1] is a cross term.
  for (const auto & [index, diverges] :
       std::vector<std::pair<std::size_t, bool>>{{0, true}, {7, true}, {1, false}}) {
    SafetyShell shell(sim_time({{"max_position_std_m", 1.0}}));
    feed_healthy(shell, 0.0F);
    nav_msgs::msg::Odometry odom;
    odom.twist.twist.linear.x = 5.0;
    odom.pose.covariance[index] = 4.0;
    shell.on_odom(odom);
    EXPECT_EQ(shell.tick().live == Fault::EKF_DIVERGED, diverges) << "covariance[" << index << "]";
  }
}

// Moves the node's clock, which has no /clock publisher here.
void set_time(SafetyShell & shell, double seconds)
{
  const auto now_ns = static_cast<rcl_time_point_value_t>(std::llround(seconds * 1e9));
  ASSERT_EQ(rcl_set_ros_time_override(shell.get_clock()->get_clock_handle(), now_ns), RCL_RET_OK);
}

std::int64_t to_ns(double seconds) { return std::llround(seconds * 1e9); }

// Every stream of a car that drives straight at 5 m/s, except the silent one.
void feed_driving(
  SafetyShell & shell, double seconds, const std::string & silent,
  const sensor_msgs::msg::Imu & imu = car_imu())
{
  using visualization_msgs::msg::Marker;
  if (silent != "lidar") {
    shell.on_lidar(
      std::make_shared<const sensor_msgs::msg::PointCloud2>(make_cloud(to_ns(seconds))));
  }
  if (silent != "path") {
    // Also an empty path shows that the planner runs.
    shell.on_path(std::make_shared<const nav_msgs::msg::Path>());
  }
  if (silent != "cones") {
    visualization_msgs::msg::MarkerArray map;
    map.markers.push_back(
      marker(Marker::ADD, 1, static_cast<std::uint32_t>(std::llround(seconds * 1e8))));
    shell.on_cones(map);
  }
  if (silent != "imu") {
    shell.on_imu(imu);
  }
  if (silent != "wheels") {
    shell.on_wheels(std::make_shared<const sensor_msgs::msg::JointState>(wheel_speeds()));
  }
  if (silent != "command") {
    shell.on_command(ackermann_msgs::msg::AckermannDriveStamped{});
  }
  if (silent != "steering") {
    sensor_msgs::msg::JointState measured;
    measured.position = {0.0};
    shell.on_steering(measured);
  }
  if (silent != "odom") {
    nav_msgs::msg::Odometry odom;
    odom.twist.twist.linear.x = 5.0;
    shell.on_odom(odom);
  }
  if (silent != "status") {
    shell.on_status(state("DRIVING"));
  }
}

TEST_F(SafetyShellTest, AStreamThatStopsTripsItsOwnCheck)
{
  // Each handler is the only path from its topic to a check (#126, #127).
  const std::vector<std::pair<std::string, Fault>> cases = {
    {"none", Fault::NONE},         {"lidar", Fault::LIDAR_STALE},
    {"path", Fault::PATH_STALE},   {"cones", Fault::PERCEPTION_STALE},
    {"imu", Fault::IMU_STALE},     {"wheels", Fault::WHEEL_STALE},
    {"command", Fault::CMD_STALE}, {"steering", Fault::STEER_TRACKING},
    {"odom", Fault::ODOM_STALE},   {"status", Fault::MISSION_STALE}};
  for (const auto & [silent, fault] : cases) {
    SafetyShell shell(sim_time());
    feed_driving(shell, 0.0, "none");
    Fault first = shell.tick().live;
    for (int step = 1; step <= 30 && first == Fault::NONE; ++step) {
      const double seconds = 0.1 * step;
      set_time(shell, seconds);
      feed_driving(shell, seconds, silent);
      first = shell.tick().live;
    }
    EXPECT_EQ(first, fault) << silent;
  }
}

TEST(LidarSees, CountsTheReturnsInTheRangeOfTheDetector)
{
  struct Case
  {
    std::string name;
    std::uint32_t returns;
    float range;
    std::uint32_t no_returns;
    bool sees;
  };
  // A Mid-360 frame has 20,000 points, also with a covered window. One packet
  // has 96.
  const std::vector<Case> cases = {
    {"enough", 1000, 10.0F, 19000, true},
    {"one too few", 999, 10.0F, 19001, false},
    {"a covered window", 0, 0.0F, 20000, false},
    {"one packet", 96, 10.0F, 0, false},
    {"empty", 0, 0.0F, 0, false},
    {"on the window", 20000, 0.1F, 0, false},
    {"just too near", 20000, 0.79F, 0, false},
    {"near", 20000, 0.81F, 0, true},
    {"far", 20000, 19.9F, 0, true},
    {"just too far", 20000, 20.1F, 0, false},
    {"not a number", 20000, std::numeric_limits<float>::quiet_NaN(), 0, false}};
  for (const Case & c : cases) {
    EXPECT_EQ(lidar_sees(make_cloud(0, c.returns, c.range, c.no_returns)), c.sees) << c.name;
  }
}

TEST(LidarSees, MeasuresTheRangeInEachDirection)
{
  for (const std::size_t axis : {0U, 1U, 2U}) {
    for (const float range : {-10.0F, 10.0F}) {
      auto cloud = make_cloud(0, 1000, 0.0F);
      for (std::size_t point = 0; point < cloud.width; ++point) {
        std::memcpy(&cloud.data[point * cloud.point_step + 4 * axis], &range, sizeof(range));
      }
      EXPECT_TRUE(lidar_sees(cloud)) << axis << ": " << range;
    }
  }
}

TEST(LidarSees, ReadsRowsWithPadding)
{
  // The last of the 1000 returns is in the second row.
  auto cloud = make_cloud(0, 1000);
  cloud.height = 2;
  cloud.width = 500;
  cloud.row_step = 500 * cloud.point_step + 7;
  cloud.data.insert(cloud.data.begin() + 500 * cloud.point_step, 7, 0);
  cloud.data.resize(2 * cloud.row_step);
  EXPECT_TRUE(lidar_sees(cloud));
}

TEST(LidarSees, AnUnreadableCloudSeesNothing)
{
  const std::map<std::string, std::function<void(sensor_msgs::msg::PointCloud2 &)>> cases = {
    {"no fields", [](auto & cloud) { cloud.fields.clear(); }},
    {"no z", [](auto & cloud) { cloud.fields.pop_back(); }},
    {"float64", [](auto & cloud) { cloud.fields[1].datatype = 8; }},
    {"offset past the point", [](auto & cloud) { cloud.fields[2].offset = 23; }},
    {"offset that overflows", [](auto & cloud) { cloud.fields[2].offset = 0xFFFFFFFEU; }},
    {"too little data", [](auto & cloud) { cloud.data.pop_back(); }},
    {"a width past the row", [](auto & cloud) { ++cloud.width; }},
    {"the other byte order", [](auto & cloud) { cloud.is_bigendian = !cloud.is_bigendian; }}};
  for (const auto & [name, damage] : cases) {
    auto cloud = make_cloud(0, 20000);
    ASSERT_TRUE(lidar_sees(cloud));
    damage(cloud);
    EXPECT_FALSE(lidar_sees(cloud)) << name;
  }
}

// The first fault of a car that drives, whose clouds are these from 0.1 s on.
// cloud makes each one from the time (s).
Fault first_lidar_fault(const std::function<sensor_msgs::msg::PointCloud2(double)> & cloud)
{
  SafetyShell shell(rclcpp::NodeOptions().parameter_overrides({{"use_sim_time", true}}));
  set_time(shell, 20.0);
  feed_driving(shell, 20.0, "none");
  shell.tick();
  Fault first = Fault::NONE;
  for (int step = 1; step <= 40 && first == Fault::NONE; ++step) {
    const double seconds = 20.0 + 0.05 * step;
    set_time(shell, seconds);
    feed_driving(shell, seconds, "lidar");
    shell.on_lidar(std::make_shared<const sensor_msgs::msg::PointCloud2>(cloud(seconds)));
    first = shell.tick().live;
  }
  return first;
}

TEST_F(SafetyShellTest, CloudsThatShowNoCourseTripAlthoughTheyArrive)
{
  const auto from = [](double age_s, std::uint32_t returns = 1000) {
    return first_lidar_fault([age_s, returns](double seconds) {
      return make_cloud(to_ns(seconds - age_s), returns, 10.0F, 20000 - returns);
    });
  };
  EXPECT_EQ(from(0.0), Fault::NONE);
  EXPECT_EQ(from(0.0, 0), Fault::LIDAR_BLIND);
  EXPECT_EQ(from(0.0, 999), Fault::LIDAR_BLIND);
  // The detector accepts a cloud that is up to 10 s old.
  EXPECT_EQ(from(0.45), Fault::NONE);
  EXPECT_EQ(from(0.55), Fault::LIDAR_STALE);
  EXPECT_EQ(from(9.0), Fault::LIDAR_STALE);
  EXPECT_EQ(from(-0.45), Fault::NONE);
  EXPECT_EQ(from(-0.55), Fault::LIDAR_STALE);
}

TEST_F(SafetyShellTest, ACloudWithANegativeStampDoesNotStopTheNode)
{
  EXPECT_EQ(
    first_lidar_fault([](double) {
      auto cloud = make_cloud(0);
      cloud.header.stamp.sec = -1;
      return cloud;
    }),
    Fault::LIDAR_STALE);
}

TEST_F(SafetyShellTest, RefusesALimitThatIsNotANumber)
{
  // With such a limit the check would never trip, and nothing would show it.
  for (const std::string name :
       {"lidar_timeout_s", "perception_timeout_s", "odom_timeout_s", "imu_timeout_s",
        "wheel_timeout_s", "mission_timeout_s", "cmd_timeout_s", "path_timeout_s",
        "max_position_std_m", "max_speed_factor", "geofence_radius_m", "steer_lag_s",
        "steer_angle_tol_rad", "steer_angle_window_s", "steer_angle_timeout_s",
        "steer_min_speed_mps", "steer_yaw_rate_tol", "steer_rel_tol", "steer_window_s"}) {
    std::vector<rclcpp::Parameter> overrides;
    overrides.emplace_back(name, std::numeric_limits<double>::quiet_NaN());
    try {
      SafetyShell shell(sim_time(overrides));
      ADD_FAILURE() << "accepted " << name;
    } catch (const std::invalid_argument & error) {
      EXPECT_EQ(std::string(error.what()).rfind(name + " must be", 0), 0U) << error.what();
    }
  }
}

// The first fault of a car that drives, whose IMU and wheels send these messages from 0.1 s on.
Fault first_fault(
  const rclcpp::NodeOptions & options, const sensor_msgs::msg::Imu & imu,
  const sensor_msgs::msg::JointState & wheels)
{
  SafetyShell shell(options);
  feed_driving(shell, 0.0, "none");
  Fault first = shell.tick().live;
  for (int step = 1; step <= 10 && first == Fault::NONE; ++step) {
    set_time(shell, 0.1 * step);
    feed_driving(shell, 0.1 * step, "wheels", imu);
    shell.on_wheels(std::make_shared<const sensor_msgs::msg::JointState>(wheels));
    first = shell.tick().live;
  }
  return first;
}

TEST_F(SafetyShellTest, AMessageThatTheEkfDropsDoesNotCountAsFresh)
{
  constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
  EXPECT_EQ(first_fault(sim_time(), car_imu(), wheel_speeds()), Fault::NONE);

  std::vector<sensor_msgs::msg::Imu> bad_imu(3, car_imu());
  bad_imu[0].header.frame_id = "";
  bad_imu[1].angular_velocity.z = kNan;
  bad_imu[2].linear_acceleration.x = kNan;
  for (std::size_t i = 0; i < bad_imu.size(); ++i) {
    SCOPED_TRACE(i);
    EXPECT_EQ(first_fault(sim_time(), bad_imu[i], wheel_speeds()), Fault::IMU_STALE);
  }

  std::vector<sensor_msgs::msg::JointState> bad_wheels(4, wheel_speeds());
  bad_wheels[0].name.clear();
  bad_wheels[1].name[3] = "back_r";
  bad_wheels[2].velocity.resize(3);
  bad_wheels[3].velocity[2] = kNan;
  for (std::size_t i = 0; i < bad_wheels.size(); ++i) {
    SCOPED_TRACE(i);
    EXPECT_EQ(first_fault(sim_time(), car_imu(), bad_wheels[i]), Fault::WHEEL_STALE);
  }
}

TEST_F(SafetyShellTest, TheRearWheelNamesAreAParameter)
{
  auto wheels = wheel_speeds();
  wheels.name = {"front_l", "front_r", "back_l", "back_r"};
  const auto options =
    sim_time({{"rear_wheel_names", std::vector<std::string>{"back_l", "back_r"}}});
  EXPECT_EQ(first_fault(options, car_imu(), wheels), Fault::NONE);
}

constexpr std::int64_t kMs = 1'000'000;

// The system clock was at 8 s when the steady clock was at zero, and has
// stepped by step_ns since then.
void set_clocks(
  SafetyShell & shell, rclcpp::Clock & steady, std::int64_t elapsed_ns, std::int64_t step_ns)
{
  lhr_cpp::set_test_clock(steady, elapsed_ns);
  lhr_cpp::set_test_clock(*shell.get_clock(), 8000 * kMs + elapsed_ns + step_ns);
}

TEST_F(SafetyShellTest, AStepOfTheSystemClockTripsAndStopsNoTick)
{
  // The step comes in the 20th tick of a drive.
  for (const std::int64_t step : lhr_cpp::kClockSteps) {
    SCOPED_TRACE(step);
    const auto steady = lhr_cpp::make_test_clock(0);
    SafetyShell shell(rclcpp::NodeOptions{}, steady);
    for (int i = 1; i <= 45; ++i) {
      set_clocks(shell, *steady, i * 50 * kMs, i >= 20 ? step : 0);
      feed_driving(shell, shell.now().seconds(), "none");
      const Tick tick = shell.tick();
      // The hold of the fault ends 1 s after the step.
      const bool stepped = i >= 20 && i < 40;
      if (i != 40) {
        EXPECT_EQ(tick.live, stepped ? Fault::CLOCK_STEP : Fault::NONE) << i;
      }
      EXPECT_EQ(tick.decision.newly_tripped, i == 20) << i;
      EXPECT_EQ(tick.decision.emergency, i >= 20) << i;
    }
  }
}

TEST_F(SafetyShellTest, AfterAStepAStreamThatStopsTripsInItsOwnTime)
{
  for (const std::int64_t step : lhr_cpp::kClockSteps) {
    SCOPED_TRACE(step);
    const auto steady = lhr_cpp::make_test_clock(0);
    SafetyShell shell(rclcpp::NodeOptions{}, steady);
    set_clocks(shell, *steady, 0, 0);
    shell.tick();
    set_clocks(shell, *steady, 50 * kMs, step);
    feed_driving(shell, shell.now().seconds(), "none");
    EXPECT_EQ(shell.tick().live, Fault::CLOCK_STEP);
    // Past the hold of CLOCK_STEP, with every stream fresh for the last time.
    set_clocks(shell, *steady, 2000 * kMs, step);
    feed_driving(shell, shell.now().seconds(), "none");
    shell.tick();
    set_clocks(shell, *steady, 2200 * kMs, step);
    EXPECT_EQ(shell.tick().live, Fault::NONE);
    // odom_timeout_s is 0.25 s.
    set_clocks(shell, *steady, 2251 * kMs, step);
    EXPECT_EQ(shell.tick().live, Fault::ODOM_STALE);
  }
}

TEST_F(SafetyShellTest, NoParameterChangesWhileTheNodeRuns)
{
  SafetyShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(lhr_cpp::changeable_parameters(shell), std::vector<std::string>{});
}

TEST_F(SafetyShellTest, AStepOfTheSystemClockDoesNotMoveTheTimer)
{
  const auto steady = lhr_cpp::make_test_clock(0);
  SafetyShell shell(rclcpp::NodeOptions{}, steady);
  EXPECT_TRUE(lhr_cpp::first_timer_follows(shell, *steady, 50 * kMs));
}

TEST_F(SafetyShellTest, ARepublishedMapIsNotAFreshOne)
{
  // odom_nan_v8_r2: fusion relays the detector's stamp, so the same map again
  // is not a new one. A snapshot of deletions alone carries no map.
  using visualization_msgs::msg::Marker;
  SafetyShell shell(sim_time());
  feed_driving(shell, 0.0, "none");
  visualization_msgs::msg::MarkerArray same;
  same.markers = {marker(Marker::DELETEALL, 0, 0), marker(Marker::ADD, 1, 0)};
  visualization_msgs::msg::MarkerArray deletions;
  deletions.markers = {marker(Marker::DELETE, 21, 0)};
  for (int step = 1; step <= 11; ++step) {
    const double seconds = 0.1 * step;
    set_time(shell, seconds);
    feed_driving(shell, seconds, "cones");
    shell.on_cones(same);
    shell.on_cones(deletions);
    EXPECT_EQ(shell.tick().live, step < 11 ? Fault::NONE : Fault::PERCEPTION_STALE) << seconds;
  }
  feed_driving(shell, 1.1, "none");
  EXPECT_EQ(shell.tick().live, Fault::NONE);
}

TEST_F(SafetyShellTest, TheYawRuleReadsTheGyrosYawAxis)
{
  SafetyShell shell(sim_time({{"require_steer_measurement", false}}));
  sensor_msgs::msg::Imu imu = car_imu();
  imu.angular_velocity.x = 3.0;
  imu.angular_velocity.y = 2.0;
  Tick tick;
  for (int step = 0; step <= 30; ++step) {
    const double seconds = 0.1 * step;
    set_time(shell, seconds);
    // Straight ahead until 1.5 s, then the car yaws with the wheels straight.
    imu.angular_velocity.z = step <= 15 ? 0.0 : 1.0;
    feed_driving(shell, seconds, "steering", imu);
    tick = shell.tick();
    if (step <= 15) {
      ASSERT_EQ(tick.live, Fault::NONE) << seconds;
    }
  }
  EXPECT_EQ(tick.live, Fault::STEER_TRACKING);
}

TEST_F(SafetyShellTest, TheConeMapSubscriptionHasThePlannersQos)
{
  // A latched map reaches a late subscriber.
  SafetyShell shell(sim_time());
  const auto info = shell.get_subscriptions_info_by_topic("/lhr/sensor/cones_detected");
  ASSERT_EQ(info.size(), 1U);
  EXPECT_EQ(info[0].qos_profile().durability(), rclcpp::DurabilityPolicy::TransientLocal);
  EXPECT_EQ(info[0].qos_profile().reliability(), rclcpp::ReliabilityPolicy::Reliable);
}

}  // namespace
}  // namespace lhr_safety
