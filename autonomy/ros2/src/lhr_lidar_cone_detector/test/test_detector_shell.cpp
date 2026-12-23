#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <bit>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <numbers>
#include <rclcpp/rclcpp.hpp>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

#include "lhr_lidar_cone_detector/detector_shell.hpp"
#include "lhr_vehicle/vehicle.hpp"

namespace lhr_lidar_cone_detector
{
namespace
{

sensor_msgs::msg::PointCloud2::SharedPtr cloud(int seconds = 1)
{
  auto result = std::make_shared<sensor_msgs::msg::PointCloud2>();
  result->header.frame_id = "lidar";
  result->header.stamp.sec = seconds;
  result->height = 1;
  result->width = 3;
  result->point_step = 16;
  result->row_step = 48;
  result->is_bigendian = std::endian::native == std::endian::big;
  result->data.resize(48);
  const std::array<std::string, 3> names{"z", "x", "y"};
  for (std::size_t i = 0; i < names.size(); ++i) {
    sensor_msgs::msg::PointField field;
    field.name = names[i];
    field.offset = static_cast<std::uint32_t>(i * sizeof(float));
    field.datatype = sensor_msgs::msg::PointField::FLOAT32;
    field.count = 1;
    result->fields.push_back(field);
  }
  for (std::size_t i = 0; i < 3; ++i) {
    const std::array<float, 3> point{0.2F, 4.0F + static_cast<float>(i) * 0.05F, 2.0F};
    std::memcpy(result->data.data() + i * 16, point.data(), 12);
  }
  return result;
}

// Points as (x, y, z), each with the Mid-360 driver's float64 time in ns after the coordinates.
sensor_msgs::msg::PointCloud2::SharedPtr timed_cloud(
  const std::vector<std::array<float, 3>> & points, const std::vector<double> & times_ns)
{
  auto result = cloud();
  result->width = static_cast<std::uint32_t>(points.size());
  result->point_step = 24;
  result->row_step = 24 * result->width;
  result->data.assign(result->row_step, 0);
  sensor_msgs::msg::PointField field;
  field.name = "timestamp";
  field.offset = 16;
  field.datatype = sensor_msgs::msg::PointField::FLOAT64;
  field.count = 1;
  result->fields.push_back(field);
  for (std::size_t i = 0; i < points.size(); ++i) {
    const std::array<float, 3> stored{points[i][2], points[i][0], points[i][1]};
    std::memcpy(result->data.data() + i * 24, stored.data(), 12);
    std::memcpy(result->data.data() + i * 24 + 16, &times_ns[i], sizeof(double));
  }
  return result;
}

nav_msgs::msg::Odometry odom(int seconds)
{
  nav_msgs::msg::Odometry result;
  result.header.frame_id = "map";
  result.child_frame_id = "base_link";
  result.header.stamp.sec = seconds;
  result.pose.pose.orientation.w = 1.0;
  return result;
}

void mount(DetectorShell & shell)
{
  geometry_msgs::msg::TransformStamped transform;
  transform.header.frame_id = "base_link";
  transform.child_frame_id = "lidar";
  transform.transform.rotation.w = 1.0;
  ASSERT_TRUE(shell.tf_buffer().setTransform(transform, "test", true));
}

void set_time(DetectorShell & shell, std::int64_t nanoseconds)
{
  ASSERT_EQ(
    rcl_set_ros_time_override(shell.get_clock()->get_clock_handle(), nanoseconds), RCL_RET_OK);
}

class DetectorShellTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() { rclcpp::init(0, nullptr); }
  static void TearDownTestSuite() { rclcpp::shutdown(); }
};

TEST_F(DetectorShellTest, DeclaresAllPythonDefaultsAndTypes)
{
  DetectorShell shell(rclcpp::NodeOptions{});
  EXPECT_EQ(shell.get_name(), std::string("lidar_cone_detector"));
  const std::vector<rclcpp::Parameter> expected{
    {"sensor_transform_source", "tf"},
    {"height_filter_frame", "base_link"},
    {"max_range", 20.0},
    {"min_range", 0.9},
    {"ground_z_min", 0.05},
    {"ground_z_max", 0.55},
    {"ground_model", "plane"},
    {"ground_fit_max_points", 5000},
    {"ground_fit_min_range", 1.0},
    {"ground_fit_max_range", 15.0},
    {"ground_fit_window", 0.3},
    {"ground_fit_inlier_threshold", 0.08},
    {"ground_fit_trim_passes", 2},
    {"ground_fit_min_inliers", 200},
    {"ground_fit_min_spread", 1.0},
    {"ground_fit_max_tilt_deg", 5.0},
    {"ground_fit_max_offset", 0.15},
    {"stack_window_sec", 0.5},
    {"stack_max_frames", 10},
    {"transform_wait_sec", 0.5},
    {"cluster_radius", 0.35},
    {"min_cluster_points", 3},
    {"max_cluster_extent", 0.5},
    {"max_cluster_points", 500},
    {"dedup_radius", 0.6},
    {"publish_hz", 10.0},
    {"classify_sides", true},
    {"side_vote_max_range", 7.0},
    {"side_vote_max_forward", 3.0},
    {"side_vote_max_lateral", 5.0},
    {"side_vote_deadband", 0.5},
    {"side_update_distance", 1.0},
    {"side_confirmations", 2},
    {"boundary_link_distance", 3.0},
    {"boundary_gap_distance", 3.3},
    {"boundary_gap_angle_deg", 40.0},
    {"trace_replay_lineage", false}};
  for (const auto & parameter : expected) {
    EXPECT_EQ(shell.get_parameter(parameter.get_name()), parameter);
  }
  // test_binding.py checks car_box() against Python's car_box(load_vehicle()).
  const auto vehicle = lhr_vehicle::load_vehicle();
  const auto box = car_box(
    vehicle.wheel_radius_m, vehicle.body_front_x_m(), vehicle.half_track_m(),
    vehicle.wheel_width_m);
  EXPECT_EQ(shell.core().config().car_x_min, box.x_min);
  EXPECT_EQ(shell.core().config().car_x_max, box.x_max);
  EXPECT_EQ(shell.core().config().car_half_width, box.half_width);
}

TEST_F(DetectorShellTest, PreservesTopicNamesAndQos)
{
  DetectorShell shell(rclcpp::NodeOptions{});
  const auto & detected = shell.detected_publisher();
  EXPECT_EQ(std::string(detected.get_topic_name()), "/lhr/sensor/cones_detected");
  EXPECT_EQ(detected.get_actual_qos().depth(), 1U);
  EXPECT_EQ(detected.get_actual_qos().reliability(), rclcpp::ReliabilityPolicy::Reliable);
  EXPECT_EQ(detected.get_actual_qos().durability(), rclcpp::DurabilityPolicy::TransientLocal);
  const auto & scan = shell.scan_publisher();
  EXPECT_EQ(std::string(scan.get_topic_name()), "/lhr/sensor/cones_detected/scan_received");
  EXPECT_EQ(scan.get_actual_qos().depth(), 1U);
  EXPECT_EQ(scan.get_actual_qos().reliability(), rclcpp::ReliabilityPolicy::Reliable);
  EXPECT_EQ(scan.get_actual_qos().durability(), rclcpp::DurabilityPolicy::TransientLocal);
  const auto & debug = shell.debug_publisher();
  EXPECT_EQ(std::string(debug.get_topic_name()), "/lhr/perception/debug");
  EXPECT_EQ(debug.get_actual_qos().depth(), 10U);
  EXPECT_EQ(debug.get_actual_qos().durability(), rclcpp::DurabilityPolicy::Volatile);
  const auto & points = shell.cloud_subscription();
  EXPECT_EQ(std::string(points.get_topic_name()), "/lhr/lidar/points");
  EXPECT_EQ(points.get_actual_qos().reliability(), rclcpp::ReliabilityPolicy::BestEffort);
  EXPECT_EQ(points.get_actual_qos().depth(), 5U);
  const auto & odometry = shell.odom_subscription();
  EXPECT_EQ(std::string(odometry.get_topic_name()), "/lhr/vehicle/odom");
  EXPECT_EQ(odometry.get_actual_qos().reliability(), rclcpp::ReliabilityPolicy::Reliable);
  EXPECT_EQ(odometry.get_actual_qos().depth(), 10U);
  ASSERT_NE(shell.ground_publisher(), nullptr);
  EXPECT_EQ(
    std::string(shell.ground_publisher()->get_topic_name()), "/lhr/perception/ground_plane");
  EXPECT_EQ(shell.ground_publisher()->get_actual_qos().depth(), 100U);
}

TEST_F(DetectorShellTest, GroundSettingsReachTheCoreAndBandHasNoGroundTopic)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"ground_model", "band"},
     {"ground_fit_window", 0.4},
     {"ground_fit_trim_passes", 3},
     {"height_filter_frame", "sensor"}});
  {
    DetectorShell shell(options);
    EXPECT_EQ(shell.core().config().ground_model, "band");
    EXPECT_DOUBLE_EQ(shell.core().config().ground_fit.window, 0.4);
    EXPECT_EQ(shell.core().config().ground_fit.trim_passes, 3);
    EXPECT_EQ(shell.ground_publisher(), nullptr);
  }
  // The plane, the default, needs base_link heights.
  options.parameter_overrides({{"height_filter_frame", "sensor"}});
  EXPECT_THROW(DetectorShell{options}, std::invalid_argument);
  options.parameter_overrides({{"ground_model", "mesh"}});
  EXPECT_THROW(DetectorShell{options}, std::invalid_argument);
  options.parameter_overrides({{"ground_fit_min_inliers", 2}});
  EXPECT_THROW(DetectorShell{options}, std::invalid_argument);
}

TEST_F(DetectorShellTest, PlaneFitsEveryProcessedScan)
{
  DetectorShell shell(rclcpp::NodeOptions{});
  mount(shell);
  shell.on_odom(odom(1));
  shell.on_cloud(cloud(1));
  shell.process();
  ASSERT_TRUE(shell.core().last_ground.has_value());
  // Three returns are too few to fit, so the band cut them.
  EXPECT_EQ(shell.core().last_ground->reason, GroundFitReason::too_few_points);
  EXPECT_EQ(shell.core().ground_frames, 1);
  EXPECT_EQ(shell.core().cone_map.size(), 1U);
}

TEST_F(DetectorShellTest, AppliesOverridesAndRejectsInvalidModes)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides(
    {{"max_range", 12.0},
     {"stack_max_frames", 4},
     {"classify_sides", false},
     // A sensor-frame cut needs the band since the plane became the default.
     {"ground_model", "band"},
     {"height_filter_frame", "sensor"}});
  // One node at a time: a second node of the same name leaks rcl's rosout publisher.
  {
    DetectorShell shell(options);
    EXPECT_DOUBLE_EQ(shell.core().config().max_range, 12.0);
    EXPECT_EQ(shell.core().config().stack_max_frames, 4);
    EXPECT_FALSE(shell.core().config().classify_sides);
    EXPECT_EQ(shell.core().config().height_filter_frame, "sensor");
  }
  options.parameter_overrides({{"sensor_transform_source", "latest"}});
  EXPECT_THROW(DetectorShell{options}, std::invalid_argument);
  options.parameter_overrides({{"height_filter_frame", "map"}});
  EXPECT_THROW(DetectorShell{options}, std::invalid_argument);
}

TEST_F(DetectorShellTest, RejectsInvalidTimerRatesBeforeDurationConversion)
{
  const double boundary = 1e9 / static_cast<double>(std::numeric_limits<std::int64_t>::max());
  for (const double rate :
       {0.0, -1.0, std::numeric_limits<double>::quiet_NaN(),
        std::numeric_limits<double>::infinity(), -std::numeric_limits<double>::infinity(),
        std::numeric_limits<double>::min(), std::numeric_limits<double>::denorm_min(), boundary}) {
    SCOPED_TRACE(rate);
    rclcpp::NodeOptions options;
    options.parameter_overrides({{"publish_hz", rate}});
    EXPECT_THROW(DetectorShell{options}, std::invalid_argument);
  }
}

TEST_F(DetectorShellTest, UsesNanosecondTimerPeriods)
{
  std::int64_t period_ns = 0;
  {
    DetectorShell defaults(rclcpp::NodeOptions{});
    ASSERT_EQ(
      rcl_timer_get_period(defaults.timer().get_timer_handle().get(), &period_ns), RCL_RET_OK);
    EXPECT_EQ(period_ns, 100000000);
  }
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"publish_hz", 3.0}});
  DetectorShell overridden(options);
  ASSERT_EQ(
    rcl_timer_get_period(overridden.timer().get_timer_handle().get(), &period_ns), RCL_RET_OK);
  EXPECT_EQ(period_ns, 333333333);
}

TEST(TransformMatrix, NormalizesValidQuaternionAndPreservesTranslation)
{
  geometry_msgs::msg::Transform input;
  input.rotation.w = 2.0;
  input.rotation.z = 2.0;
  input.translation.x = 1.0;
  input.translation.y = 2.0;
  input.translation.z = 3.0;
  const Eigen::Vector3d transformed = transform_matrix(input) * Eigen::Vector3d(1.0, 0.0, 0.0);
  EXPECT_NEAR(transformed.x(), 1.0, 1e-12);
  EXPECT_NEAR(transformed.y(), 3.0, 1e-12);
  EXPECT_NEAR(transformed.z(), 3.0, 1e-12);
}

TEST(TransformMatrix, RejectsZeroNonfiniteAndUnrepresentableQuaternionNorms)
{
  geometry_msgs::msg::Transform input;
  input.rotation.w = 0.0;
  EXPECT_THROW(transform_matrix(input), std::invalid_argument);
  for (const double value :
       {std::numeric_limits<double>::quiet_NaN(), std::numeric_limits<double>::infinity(),
        -std::numeric_limits<double>::infinity(), std::numeric_limits<double>::max(),
        std::numeric_limits<double>::denorm_min()}) {
    SCOPED_TRACE(value);
    input.rotation.w = value;
    EXPECT_THROW(transform_matrix(input), std::invalid_argument);
  }
}

TEST(TransformMatrix, RejectsNonfiniteTranslationOnEveryAxis)
{
  for (const double value :
       {std::numeric_limits<double>::quiet_NaN(), std::numeric_limits<double>::infinity(),
        -std::numeric_limits<double>::infinity()}) {
    for (std::size_t axis = 0; axis < 3; ++axis) {
      geometry_msgs::msg::Transform input;
      input.rotation.w = 1.0;
      std::array<double *, 3> coordinates{
        &input.translation.x, &input.translation.y, &input.translation.z};
      *coordinates[axis] = value;
      EXPECT_THROW(transform_matrix(input), std::invalid_argument);
    }
  }
}

TEST(CloudToXyz, ReadsReorderedFieldsAndDiscardsNonfinitePoints)
{
  auto input = cloud();
  const float infinity = std::numeric_limits<float>::infinity();
  const float nan = std::numeric_limits<float>::quiet_NaN();
  std::memcpy(input->data.data() + 16, &infinity, sizeof(float));
  std::memcpy(input->data.data() + 32, &nan, sizeof(float));
  std::vector<float> xyz;
  cloud_to_xyz(*input, xyz);
  EXPECT_EQ(xyz, (std::vector<float>{4.0F, 2.0F, 0.2F}));
  input->is_bigendian = !input->is_bigendian;
  for (std::size_t i = 0; i < input->data.size(); i += 4) {
    std::reverse(
      input->data.begin() + static_cast<std::ptrdiff_t>(i),
      input->data.begin() + static_cast<std::ptrdiff_t>(i + 4));
  }
  cloud_to_xyz(*input, xyz);
  EXPECT_EQ(xyz, (std::vector<float>{4.0F, 2.0F, 0.2F}));
}

TEST(CloudToXyz, ValidatesFieldsAndPayloadBeforeReading)
{
  std::vector<float> xyz;
  auto input = cloud();
  input->data.pop_back();
  EXPECT_THROW(cloud_to_xyz(*input, xyz), std::runtime_error);
  input = cloud();
  input->fields[0].offset = std::numeric_limits<std::uint32_t>::max();
  EXPECT_THROW(cloud_to_xyz(*input, xyz), std::runtime_error);
  input = cloud();
  input->fields[0].count = 0;
  EXPECT_THROW(cloud_to_xyz(*input, xyz), std::runtime_error);
  input = cloud();
  input->fields[0].datatype = sensor_msgs::msg::PointField::FLOAT64;
  EXPECT_THROW(cloud_to_xyz(*input, xyz), std::runtime_error);
  input = cloud();
  input->fields.pop_back();
  EXPECT_THROW(cloud_to_xyz(*input, xyz), std::runtime_error);
  input = cloud();
  input->row_step = 1;
  EXPECT_THROW(cloud_to_xyz(*input, xyz), std::runtime_error);
}

TEST(CloudToXyz, ReadsPaddedRowsAndEmptyClouds)
{
  auto input = cloud();
  input->row_step += 8;
  input->data.resize(input->row_step);
  input->height = 2;
  const auto first_row = input->data;
  input->data.insert(input->data.end(), first_row.begin(), first_row.end());
  std::vector<float> xyz;
  cloud_to_xyz(*input, xyz);
  ASSERT_EQ(xyz.size(), 18U);
  EXPECT_EQ(xyz[9], xyz[0]);
  input->width = 0;
  input->row_step = 0;
  input->data.clear();
  cloud_to_xyz(*input, xyz);
  EXPECT_TRUE(xyz.empty());
}

TEST(CloudToXyz, ReadsPointTimesAndDropsPointsWithoutAFiniteTime)
{
  const double nan = std::numeric_limits<double>::quiet_NaN();
  auto input = timed_cloud({{4.F, 2.F, .2F}, {5.F, 2.F, .2F}, {6.F, 2.F, .2F}}, {1e9, nan, 1.1e9});
  std::vector<float> xyz;
  std::vector<double> times;
  cloud_to_xyz(*input, xyz, &times);
  EXPECT_EQ(xyz, (std::vector<float>{4.F, 2.F, .2F, 6.F, 2.F, .2F}));
  EXPECT_EQ(times, (std::vector<double>{1e9, 1.1e9}));
  input->is_bigendian = !input->is_bigendian;
  for (std::size_t point = 0; point < input->data.size(); point += 24) {
    for (const auto & [offset, size] : {std::pair{0, 4}, {4, 4}, {8, 4}, {16, 8}}) {
      const auto begin = input->data.begin() + static_cast<std::ptrdiff_t>(point) + offset;
      std::reverse(begin, begin + size);
    }
  }
  cloud_to_xyz(*input, xyz, &times);
  EXPECT_EQ(xyz, (std::vector<float>{4.F, 2.F, .2F, 6.F, 2.F, .2F}));
  EXPECT_EQ(times, (std::vector<double>{1e9, 1.1e9}));
  cloud_to_xyz(*cloud(), xyz, &times);
  EXPECT_EQ(xyz.size(), 9U);
  EXPECT_TRUE(times.empty());
  input->fields.back().datatype = sensor_msgs::msg::PointField::FLOAT32;
  EXPECT_THROW(cloud_to_xyz(*input, xyz, &times), std::runtime_error);
}

TEST_F(DetectorShellTest, DeskewsATimedCloudWithThePosesAtItsFirstAndLastPoint)
{
  // The driver stamps a frame at its first point, and lhr_lidar_sim at its last. The car
  // drives at 10 m/s toward a cone 4 m ahead, so its returns come 0.5 m nearer every 50 ms.
  for (const std::uint32_t stamp_nanosec : {0U, 100000000U}) {
    SCOPED_TRACE(stamp_nanosec);
    DetectorShell shell(rclcpp::NodeOptions{});
    mount(shell);
    shell.on_odom(odom(1));
    auto input =
      timed_cloud({{4.F, 2.F, .2F}, {3.5F, 2.F, .2F}, {3.F, 2.F, .2F}}, {1e9, 1.05e9, 1.1e9});
    input->header.stamp.nanosec = stamp_nanosec;
    shell.on_cloud(input);
    shell.process();
    EXPECT_EQ(shell.pending_count(), 1U);
    EXPECT_FALSE(shell.core().last_scan_ns.has_value());
    auto pose = odom(1);
    pose.header.stamp.nanosec = 200000000;
    pose.pose.pose.position.x = 2.0;
    shell.on_odom(pose);
    shell.process();
    EXPECT_EQ(shell.pending_count(), 0U);
    EXPECT_EQ(shell.core().last_scan_ns, 1000000000LL + stamp_nanosec);
    ASSERT_EQ(shell.core().cone_map.size(), 1U);
    EXPECT_NEAR(shell.core().cone_map[0][0], 4.0, 1e-6);
    EXPECT_NEAR(shell.core().cone_map[0][1], 2.0, 1e-6);
  }
}

TEST_F(DetectorShellTest, InfinitePoseAtTheLastPointCannotStopTheNode)
{
  DetectorShell shell(rclcpp::NodeOptions{});
  mount(shell);
  shell.on_odom(odom(1));
  auto pose = odom(1);
  pose.header.stamp.nanosec = 200000000;
  pose.pose.pose.position.x = std::numeric_limits<double>::infinity();
  shell.on_odom(pose);
  shell.on_cloud(timed_cloud({{4.F, 2.F, .2F}, {3.F, 2.F, .2F}}, {1e9, 1.1e9}));
  EXPECT_NO_THROW(shell.process());
  EXPECT_FALSE(shell.core().last_scan_ns.has_value());
}

TEST_F(DetectorShellTest, DropsACloudWithPointTimesOverOneSecondFromItsStamp)
{
  DetectorShell shell(rclcpp::NodeOptions{});
  mount(shell);
  shell.on_odom(odom(1));
  shell.on_odom(odom(3));
  shell.on_cloud(timed_cloud({{4.F, 2.F, .2F}}, {2.5e9}));
  shell.process();
  EXPECT_EQ(shell.pending_count(), 0U);
  EXPECT_FALSE(shell.core().last_scan_ns.has_value());
}

TEST_F(DetectorShellTest, KeepsCloudOwnershipAndProcessesNewestResolvableScan)
{
  DetectorShell shell(rclcpp::NodeOptions{});
  mount(shell);
  auto first = cloud(1);
  std::weak_ptr<const sensor_msgs::msg::PointCloud2> retained = first;
  shell.on_cloud(first);
  first.reset();
  EXPECT_FALSE(retained.expired());
  shell.on_cloud(cloud(2));
  shell.on_odom(odom(1));
  shell.process();
  EXPECT_TRUE(retained.expired());
  ASSERT_TRUE(shell.core().last_scan_ns.has_value());
  EXPECT_EQ(*shell.core().last_scan_ns, 1000000000LL);
  EXPECT_EQ(shell.pending_count(), 1U);
  shell.on_odom(odom(2));
  shell.process();
  EXPECT_EQ(*shell.core().last_scan_ns, 2000000000LL);
  EXPECT_EQ(shell.pending_count(), 0U);
}

TEST_F(DetectorShellTest, DropsOlderScansAndBoundsPendingQueue)
{
  DetectorShell shell(rclcpp::NodeOptions{});
  mount(shell);
  auto first = cloud(1);
  std::weak_ptr<const sensor_msgs::msg::PointCloud2> retained = first;
  shell.on_cloud(first);
  first.reset();
  for (int second = 2; second <= 6; ++second) {
    shell.on_cloud(cloud(second));
  }
  EXPECT_TRUE(retained.expired());
  EXPECT_EQ(shell.pending_count(), 5U);
  shell.on_odom(odom(6));
  shell.process();
  EXPECT_EQ(*shell.core().last_scan_ns, 6000000000LL);
  EXPECT_EQ(shell.pending_count(), 0U);
}

TEST_F(DetectorShellTest, RejectsMissingTimestampAndFrame)
{
  DetectorShell shell(rclcpp::NodeOptions{});
  mount(shell);
  shell.on_odom(odom(1));
  shell.on_cloud(cloud(0));
  auto no_frame = cloud();
  no_frame->header.frame_id.clear();
  shell.on_cloud(no_frame);
  shell.process();
  EXPECT_EQ(shell.pending_count(), 0U);
  EXPECT_FALSE(shell.core().last_scan_ns.has_value());
}

TEST_F(DetectorShellTest, ExpiresOnlyWhenNoScanResolves)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"use_sim_time", true}, {"transform_wait_sec", 0.5}});
  DetectorShell shell(options);
  ASSERT_EQ(rcl_enable_ros_time_override(shell.get_clock()->get_clock_handle()), RCL_RET_OK);
  set_time(shell, 1000000000LL);
  mount(shell);
  shell.on_cloud(cloud(1));
  set_time(shell, 1500000000LL);
  shell.process();
  EXPECT_EQ(shell.pending_count(), 1U);
  set_time(shell, 2000000000LL);
  shell.on_odom(odom(1));
  shell.process();
  EXPECT_EQ(*shell.core().last_scan_ns, 1000000000LL);
  shell.on_cloud(cloud(3));
  set_time(shell, 2600000000LL);
  shell.process();
  EXPECT_EQ(shell.pending_count(), 0U);
  EXPECT_EQ(*shell.core().last_scan_ns, 1000000000LL);
}

TEST_F(DetectorShellTest, PublishesTheReceiveTimeOfTheScanBehindEachMap)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"use_sim_time", true}});
  DetectorShell shell(options);
  ASSERT_EQ(rcl_enable_ros_time_override(shell.get_clock()->get_clock_handle()), RCL_RET_OK);
  std::vector<std::int64_t> received;
  const auto subscription = shell.create_subscription<std_msgs::msg::Header>(
    "/lhr/sensor/cones_detected/scan_received", rclcpp::QoS(1).reliable().transient_local(),
    [&received](const std_msgs::msg::Header & header) {
      received.push_back(rclcpp::Time(header.stamp).nanoseconds());
    });
  for (int attempt = 0; attempt < 500 && shell.scan_publisher().get_subscription_count() == 0;
       ++attempt) {
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
  }
  ASSERT_EQ(shell.scan_publisher().get_subscription_count(), 1U);
  mount(shell);
  set_time(shell, 1100000000LL);
  shell.on_cloud(cloud(1));
  set_time(shell, 1200000000LL);
  shell.process();  // No pose yet: no map.
  shell.on_odom(odom(1));
  set_time(shell, 1300000000LL);
  shell.process();
  rclcpp::executors::SingleThreadedExecutor executor;
  executor.add_node(shell.get_node_base_interface());
  for (int attempt = 0; attempt < 500 && received.empty(); ++attempt) {
    executor.spin_some();
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
  }
  EXPECT_EQ(received, std::vector<std::int64_t>{1100000000LL});
}

// Two scans whose poses arrive one at a time, then a tick with no scan. Returns the log.
std::string replay_two_scans(bool trace, std::vector<visualization_msgs::msg::MarkerArray> & maps)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"use_sim_time", true}, {"trace_replay_lineage", trace}});
  DetectorShell shell(options);
  EXPECT_EQ(rcl_enable_ros_time_override(shell.get_clock()->get_clock_handle()), RCL_RET_OK);
  const auto subscription = shell.create_subscription<visualization_msgs::msg::MarkerArray>(
    "/lhr/sensor/cones_detected", rclcpp::QoS(1).reliable().transient_local(),
    [&maps](const visualization_msgs::msg::MarkerArray & map) { maps.push_back(map); });
  for (int attempt = 0; attempt < 500 && shell.detected_publisher().get_subscription_count() == 0;
       ++attempt) {
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
  }
  EXPECT_EQ(shell.detected_publisher().get_subscription_count(), 1U);
  rclcpp::executors::SingleThreadedExecutor executor;
  executor.add_node(shell.get_node_base_interface());
  mount(shell);
  set_time(shell, 2'000'000'000LL);
  shell.on_cloud(cloud(1));
  shell.on_cloud(cloud(2));
  ::testing::internal::CaptureStderr();
  for (int tick = 1; tick <= 3; ++tick) {
    if (tick < 3) {
      shell.on_odom(odom(tick));
    }
    set_time(shell, (20 + tick) * 100'000'000LL);
    shell.process();
    const auto expected = static_cast<std::size_t>(std::min(tick, 2));
    for (int attempt = 0; attempt < 500 && maps.size() < expected; ++attempt) {
      executor.spin_some();
      std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }
  }
  return ::testing::internal::GetCapturedStderr();
}

std::size_t count(const std::string & text, const std::string & word)
{
  std::size_t found = 0;
  for (auto at = text.find(word); at != std::string::npos; at = text.find(word, at + 1)) {
    ++found;
  }
  return found;
}

TEST_F(DetectorShellTest, TracesTheProcessedScanAndChangesNoOutput)
{
  std::vector<visualization_msgs::msg::MarkerArray> maps;
  const auto log = replay_two_scans(true, maps);
  // The first tick processes the older scan, because the newer one has no pose yet.
  EXPECT_NE(log.find("LHR_HEADROOM_SCAN scan_ns=1000000000 map_ns=2100000000"), std::string::npos)
    << log;
  EXPECT_NE(log.find("LHR_HEADROOM_SCAN scan_ns=2000000000 map_ns=2200000000"), std::string::npos)
    << log;
  EXPECT_EQ(count(log, "LHR_HEADROOM_SCAN"), 2U) << log;
  ASSERT_EQ(maps.size(), 2U);
  // The report joins on the stamp of the published map.
  EXPECT_EQ(rclcpp::Time(maps[0].markers.at(0).header.stamp).nanoseconds(), 2100000000LL);

  std::vector<visualization_msgs::msg::MarkerArray> untraced;
  EXPECT_EQ(count(replay_two_scans(false, untraced), "LHR_HEADROOM"), 0U);
  EXPECT_EQ(untraced, maps);
}

TEST_F(DetectorShellTest, TracesAScanThatPublishedNoMap)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"trace_replay_lineage", true}});
  DetectorShell shell(options);
  mount(shell);
  auto empty = cloud(1);
  empty->width = 0;
  empty->row_step = 0;
  empty->data.clear();
  shell.on_cloud(empty);
  shell.on_odom(odom(1));
  ::testing::internal::CaptureStderr();
  shell.process();
  const auto log = ::testing::internal::GetCapturedStderr();
  ASSERT_TRUE(shell.core().last_scan_ns.has_value());
  EXPECT_NE(log.find("LHR_HEADROOM_SCAN scan_ns=1000000000 map_ns=0"), std::string::npos) << log;
}

TEST_F(DetectorShellTest, UsesFullScanTimeOdometryPose)
{
  DetectorShell shell(rclcpp::NodeOptions{});
  mount(shell);
  auto pose = odom(1);
  pose.pose.pose.position.x = 10.0;
  pose.pose.pose.position.y = -3.0;
  pose.pose.pose.position.z = 1.0;
  const Eigen::Quaterniond rotation(
    Eigen::AngleAxisd(0.4, Eigen::Vector3d::UnitX()) *
    Eigen::AngleAxisd(0.3, Eigen::Vector3d::UnitY()) *
    Eigen::AngleAxisd(0.2, Eigen::Vector3d::UnitZ()));
  pose.pose.pose.orientation.w = rotation.w();
  pose.pose.pose.orientation.x = rotation.x();
  pose.pose.pose.orientation.y = rotation.y();
  pose.pose.pose.orientation.z = rotation.z();
  shell.on_odom(pose);
  shell.on_odom(odom(2));
  shell.on_cloud(cloud(1));
  shell.process();
  ASSERT_EQ(shell.core().cone_map.size(), 1U);
  const Eigen::Vector3d expected =
    rotation * Eigen::Vector3d(4.05, 2.0, 0.2) + Eigen::Vector3d(10.0, -3.0, 1.0);
  EXPECT_NEAR(shell.core().cone_map[0][0], expected.x(), 1e-6);
  EXPECT_NEAR(shell.core().cone_map[0][1], expected.y(), 1e-6);
}

TEST_F(DetectorShellTest, UsesConfiguredMountWithoutSensorTf)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"sensor_transform_source", "vehicle_config"}});
  DetectorShell shell(options);
  // The expected point below is for this mount: upside down and 7 deg nose down.
  const auto vehicle = lhr_vehicle::load_vehicle();
  ASSERT_EQ(vehicle.lidar_position_m, (std::array<double, 3>{0.609, 0.0, 1.06}));
  ASSERT_EQ(vehicle.lidar_rpy_rad, (std::array<double, 3>{std::numbers::pi, 0.1221730476, 0.0}));
  auto input = cloud();
  for (std::size_t i = 0; i < 3; ++i) {
    // Stored as z, x, y. The sensor's y and z point right and down in base_link.
    const std::array<float, 3> stored{0.4F, 3.4F + static_cast<float>(i) * 0.05F, -2.0F};
    std::memcpy(input->data.data() + i * 16, stored.data(), 12);
  }
  shell.on_odom(odom(1));
  shell.on_cloud(input);
  shell.process();
  ASSERT_EQ(shell.core().cone_map.size(), 1U);
  // x = cos(7 deg) * 3.45 - sin(7 deg) * 0.4 + 0.609 for the middle point.
  EXPECT_NEAR(shell.core().cone_map[0][0], 3.9845365, 1e-6);
  EXPECT_NEAR(shell.core().cone_map[0][1], 2.0, 1e-6);
}

TEST_F(DetectorShellTest, PublishesDebugMarkersToASubscriber)
{
  DetectorShell shell(rclcpp::NodeOptions{});
  mount(shell);
  int received = 0;
  const auto subscription = shell.create_subscription<visualization_msgs::msg::MarkerArray>(
    "/lhr/perception/debug", 10, [&received](const visualization_msgs::msg::MarkerArray & markers) {
      EXPECT_EQ(markers.markers.at(0).ns, "debug_cones");
      ++received;
    });
  // Discovery matches the subscription on its own thread.
  for (int attempt = 0; attempt < 500 && shell.debug_publisher().get_subscription_count() == 0;
       ++attempt) {
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
  }
  ASSERT_EQ(shell.debug_publisher().get_subscription_count(), 1U);
  shell.on_odom(odom(1));
  shell.on_cloud(cloud(1));
  shell.process();
  rclcpp::executors::SingleThreadedExecutor executor;
  executor.add_node(shell.get_node_base_interface());
  for (int attempt = 0; attempt < 500 && received == 0; ++attempt) {
    executor.spin_some();
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
  }
  EXPECT_EQ(received, 1);
}

TEST_F(DetectorShellTest, MalformedCloudCannotReachCore)
{
  DetectorShell shell(rclcpp::NodeOptions{});
  mount(shell);
  shell.on_odom(odom(1));
  auto input = cloud();
  input->data.clear();
  shell.on_cloud(input);
  EXPECT_NO_THROW(shell.process());
  EXPECT_FALSE(shell.core().last_scan_ns.has_value());
}

TEST_F(DetectorShellTest, NonFinitePoseCannotStopTheNodeOrAddACone)
{
  for (const double value :
       {std::numeric_limits<double>::infinity(), std::numeric_limits<double>::quiet_NaN()}) {
    DetectorShell shell(rclcpp::NodeOptions{});
    mount(shell);
    auto pose = odom(1);
    pose.pose.pose.position.x = value;
    shell.on_odom(pose);
    shell.on_cloud(cloud(1));
    EXPECT_NO_THROW(shell.process()) << value;
    EXPECT_FALSE(shell.core().last_scan_ns.has_value()) << value;
    EXPECT_TRUE(shell.core().cone_map.empty()) << value;
  }
}

TEST(Markers, MatchesStylesAndDeletesOldNamespaces)
{
  const std::vector<std::array<double, 3>> cones{{4.0, 2.0, 1.0}, {5.0, -2.0, 1.0}};
  std::vector<std::string> previous;
  builtin_interfaces::msg::Time stamp;
  stamp.sec = 7;
  auto output = make_markers(cones, {0, -1}, previous, stamp, false);
  ASSERT_EQ(output.markers.size(), 2U);
  const auto & unknown = output.markers[0];
  EXPECT_EQ(unknown.ns, "cones");
  EXPECT_EQ(unknown.header.frame_id, "map");
  EXPECT_EQ(unknown.header.stamp, stamp);
  EXPECT_EQ(unknown.type, visualization_msgs::msg::Marker::SPHERE);
  EXPECT_EQ(unknown.action, visualization_msgs::msg::Marker::ADD);
  EXPECT_DOUBLE_EQ(unknown.pose.position.x, 4.0);
  EXPECT_DOUBLE_EQ(unknown.pose.position.y, 2.0);
  EXPECT_DOUBLE_EQ(unknown.pose.position.z, 0.0);
  EXPECT_DOUBLE_EQ(unknown.pose.orientation.w, 1.0);
  EXPECT_DOUBLE_EQ(unknown.scale.x, 0.35);
  EXPECT_DOUBLE_EQ(unknown.scale.y, 0.35);
  EXPECT_DOUBLE_EQ(unknown.scale.z, 0.35);
  EXPECT_FLOAT_EQ(unknown.color.r, 1.0F);
  EXPECT_FLOAT_EQ(unknown.color.g, 0.5F);
  EXPECT_FLOAT_EQ(unknown.color.b, 0.0F);
  EXPECT_FLOAT_EQ(unknown.color.a, 1.0F);
  EXPECT_EQ(output.markers[1].ns, "right_cones");
  EXPECT_FLOAT_EQ(output.markers[1].color.g, 1.0F);
  output = make_markers(cones, {1, -1}, previous, stamp, false);
  ASSERT_EQ(output.markers.size(), 3U);
  EXPECT_EQ(output.markers[0].ns, "cones");
  EXPECT_EQ(output.markers[0].action, visualization_msgs::msg::Marker::DELETE);
  EXPECT_EQ(output.markers[1].ns, "left_cones");
  EXPECT_FLOAT_EQ(output.markers[1].color.r, 0.0F);
  EXPECT_FLOAT_EQ(output.markers[1].color.g, 0.3F);
  EXPECT_FLOAT_EQ(output.markers[1].color.b, 1.0F);
  const auto namespaces = previous;
  output = make_markers(cones, {1, -1}, previous, stamp, true);
  ASSERT_EQ(output.markers.size(), 2U);
  EXPECT_EQ(output.markers[0].ns, "debug_cones");
  EXPECT_DOUBLE_EQ(output.markers[0].scale.x, 0.25);
  EXPECT_FLOAT_EQ(output.markers[0].color.a, 0.5F);
  EXPECT_EQ(previous, namespaces);
  EXPECT_TRUE(make_markers({}, {}, previous, stamp, false).markers.empty());
  EXPECT_EQ(previous, namespaces);
}

}  // namespace
}  // namespace lhr_lidar_cone_detector
