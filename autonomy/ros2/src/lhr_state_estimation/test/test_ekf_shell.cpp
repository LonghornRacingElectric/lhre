#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <cstdint>
#include <numbers>
#include <stdexcept>
#include <string>
#include <vector>

#include "lhr_state_estimation/ekf_shell.hpp"
#include "lhr_vehicle/vehicle.hpp"

namespace lhr_state_estimation
{
namespace
{

class EkfShellTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() { rclcpp::init(0, nullptr); }
  static void TearDownTestSuite() { rclcpp::shutdown(); }
};

TEST_F(EkfShellTest, DeclaresThePythonParameters)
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
}

TEST(WheelDecoding, UsesOrderedNamesAndTheFirstOccurrence)
{
  sensor_msgs::msg::JointState msg;
  msg.name = {"rr", "rl", "rr", "fl"};
  msg.velocity = {-12.0, -8.0, 100.0, 20.0};
  const std::array<double, 2> expected{-8.0, -12.0};
  EXPECT_EQ(rear_wheel_rates(msg, {"rl", "rr", "fl"}), expected);
}

TEST(WheelDecoding, SkipsIncompleteMessages)
{
  sensor_msgs::msg::JointState msg;
  msg.name = {"rr", "rl"};
  msg.velocity = {10.0};
  EXPECT_FALSE(rear_wheel_rates(msg, {"rl", "rr"}));
  msg.velocity = {10.0, 20.0};
  EXPECT_FALSE(rear_wheel_rates(msg, {"rl", "rr", "fl"}));
  EXPECT_FALSE(rear_wheel_rates(msg, {"rl"}));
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
