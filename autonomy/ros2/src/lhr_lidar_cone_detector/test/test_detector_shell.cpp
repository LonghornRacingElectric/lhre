#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <bit>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <map>
#include <memory>
#include <numbers>
#include <optional>
#include <rclcpp/rclcpp.hpp>
#include <set>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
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

// Any number of points as (x, y, z).
sensor_msgs::msg::PointCloud2::SharedPtr cloud_of(
  const std::vector<std::array<float, 3>> & points, int seconds)
{
  auto result = cloud(seconds);
  result->width = static_cast<std::uint32_t>(points.size());
  result->row_step = result->point_step * result->width;
  result->data.assign(result->row_step, 0);
  for (std::size_t i = 0; i < points.size(); ++i) {
    const std::array<float, 3> stored{points[i][2], points[i][0], points[i][1]};
    std::memcpy(result->data.data() + i * result->point_step, stored.data(), 12);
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

void mount(DetectorShell & shell, double height = 0.0)
{
  geometry_msgs::msg::TransformStamped transform;
  transform.header.frame_id = "base_link";
  transform.child_frame_id = "lidar";
  transform.transform.translation.z = height;
  transform.transform.rotation.w = 1.0;
  ASSERT_TRUE(shell.tf_buffer().setTransform(transform, "test", true));
}

// Options for a test whose subject is one scan: the map takes a cone with its first sighting.
rclcpp::NodeOptions one_sighting(std::vector<rclcpp::Parameter> overrides = {})
{
  overrides.emplace_back("min_cone_sightings", 1);
  return rclcpp::NodeOptions{}.parameter_overrides(overrides);
}

std_msgs::msg::String mission(const std::string & state)
{
  std_msgs::msg::String result;
  result.data = state;
  return result;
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

TEST_F(DetectorShellTest, DeclaresItsParametersAndNoOthers)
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
    {"min_cone_sightings", 2},
    {"max_empty_scans", 10},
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
  std::set<std::string> names;
  for (const auto & parameter : expected) {
    EXPECT_EQ(shell.get_parameter(parameter.get_name()), parameter);
    names.insert(parameter.get_name());
  }
  std::set<std::string> declared;
  for (const auto & name : shell.list_parameters({}, 0).names) {
    // Every rclcpp node declares these.
    if (
      name != "use_sim_time" && name != "start_type_description_service" &&
      name.rfind("qos_overrides.", 0) != 0) {
      declared.insert(name);
    }
  }
  EXPECT_EQ(declared, names);
  // test_binding.py checks the values of car_box().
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
  const auto & status = shell.mission_subscription();
  EXPECT_EQ(std::string(status.get_topic_name()), "/lhr/mission/status");
  EXPECT_EQ(status.get_actual_qos().reliability(), rclcpp::ReliabilityPolicy::Reliable);
  EXPECT_EQ(status.get_actual_qos().depth(), 10U);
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
  DetectorShell shell(one_sighting());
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

TEST_F(DetectorShellTest, EveryParameterReachesTheCore)
{
  rclcpp::NodeOptions options;
  // Not one of these is a default, so a parameter that the node drops shows.
  options.parameter_overrides(
    {{"sensor_transform_source", "vehicle_config"},
     {"height_filter_frame", "sensor"},
     {"max_range", 21.5},
     {"min_range", 1.5},
     {"ground_z_min", 0.15},
     {"ground_z_max", 0.65},
     {"ground_model", "band"},
     {"ground_fit_max_points", 6000},
     {"ground_fit_min_range", 1.25},
     {"ground_fit_max_range", 16.5},
     {"ground_fit_window", 0.4},
     {"ground_fit_inlier_threshold", 0.09},
     {"ground_fit_trim_passes", 3},
     {"ground_fit_min_inliers", 150},
     {"ground_fit_min_spread", 1.75},
     {"ground_fit_max_tilt_deg", 6.5},
     {"ground_fit_max_offset", 0.25},
     {"stack_window_sec", 0.75},
     {"stack_max_frames", 7},
     {"transform_wait_sec", 0.625},
     {"cluster_radius", 0.45},
     {"min_cluster_points", 4},
     {"max_cluster_extent", 0.55},
     {"max_cluster_points", 400},
     {"dedup_radius", 0.7},
     {"min_cone_sightings", 3},
     {"max_empty_scans", 25},
     {"publish_hz", 12.5},
     {"classify_sides", false},
     {"side_vote_max_range", 8.5},
     {"side_vote_max_forward", 3.5},
     {"side_vote_max_lateral", 5.5},
     {"side_vote_deadband", 0.6},
     {"side_update_distance", 1.125},
     {"side_confirmations", 5},
     {"boundary_link_distance", 3.25},
     {"boundary_gap_distance", 3.375},
     {"boundary_gap_angle_deg", 41.5}});
  DetectorShell shell(options);
  const auto & config = shell.core().config();
  EXPECT_EQ(config.sensor_transform_source, "vehicle_config");
  EXPECT_EQ(config.height_filter_frame, "sensor");
  EXPECT_EQ(config.max_range, 21.5);
  EXPECT_EQ(config.min_range, 1.5);
  EXPECT_EQ(config.ground_z_min, 0.15);
  EXPECT_EQ(config.ground_z_max, 0.65);
  EXPECT_EQ(config.ground_model, "band");
  EXPECT_EQ(config.ground_fit.max_points, 6000);
  EXPECT_EQ(config.ground_fit.min_range, 1.25);
  EXPECT_EQ(config.ground_fit.max_range, 16.5);
  EXPECT_EQ(config.ground_fit.window, 0.4);
  EXPECT_EQ(config.ground_fit.inlier_threshold, 0.09);
  EXPECT_EQ(config.ground_fit.trim_passes, 3);
  EXPECT_EQ(config.ground_fit.min_inliers, 150);
  EXPECT_EQ(config.ground_fit.min_spread, 1.75);
  EXPECT_EQ(config.ground_fit.max_tilt_deg, 6.5);
  EXPECT_EQ(config.ground_fit.max_offset, 0.25);
  EXPECT_EQ(config.stack_window_sec, 0.75);
  EXPECT_EQ(config.stack_max_frames, 7);
  EXPECT_EQ(config.transform_wait_sec, 0.625);
  EXPECT_EQ(config.cluster_radius, 0.45);
  EXPECT_EQ(config.min_cluster_points, 4);
  EXPECT_EQ(config.max_cluster_extent, 0.55);
  EXPECT_EQ(config.max_cluster_points, 400);
  EXPECT_EQ(config.dedup_radius, 0.7);
  EXPECT_EQ(config.min_cone_sightings, 3);
  EXPECT_EQ(config.max_empty_scans, 25);
  EXPECT_EQ(config.publish_hz, 12.5);
  EXPECT_FALSE(config.classify_sides);
  EXPECT_EQ(config.side_vote_max_range, 8.5);
  EXPECT_EQ(config.side_vote_max_forward, 3.5);
  EXPECT_EQ(config.side_vote_max_lateral, 5.5);
  EXPECT_EQ(config.side_vote_deadband, 0.6);
  EXPECT_EQ(config.side_update_distance, 1.125);
  EXPECT_EQ(config.side_confirmations, 5);
  EXPECT_EQ(config.boundary_link_distance, 3.25);
  EXPECT_EQ(config.boundary_gap_distance, 3.375);
  EXPECT_EQ(config.boundary_gap_angle_deg, 41.5);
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

TEST(TransformMatrix, RotatesByRollThenPitchThenYawAboutFixedAxes)
{
  // Roll 0.15, pitch 0.3 and yaw -0.2 rad, and the point (1, 2, 3) turned by them, worked
  // out apart from Eigen.
  geometry_msgs::msg::Transform input;
  input.rotation.x = 0.08859517393715687;
  input.rotation.y = 0.14087707436934202;
  input.rotation.z = -0.1095763118791432;
  input.rotation.w = 0.9799477419470615;
  input.translation.x = 0.5;
  input.translation.y = -0.25;
  input.translation.z = 1.0;
  const Eigen::Vector3d transformed = transform_matrix(input) * Eigen::Vector3d(1.0, 2.0, 3.0);
  EXPECT_NEAR(transformed.x(), 0.5 + 2.185799147861772, 1e-12);
  EXPECT_NEAR(transformed.y(), -0.25 + 1.1172470618323094, 1e-12);
  EXPECT_NEAR(transformed.z(), 1.0 + 2.8238344654093703, 1e-12);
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
    DetectorShell shell(one_sighting());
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
    pose.twist.twist.linear.x = 10.0;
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

TEST_F(DetectorShellTest, InfinitePoseAtTheFirstPointCannotStopTheNode)
{
  DetectorShell shell(rclcpp::NodeOptions{});
  mount(shell);
  // tf2 interpolates, so the good poses next to the stamp keep the pose at the stamp finite.
  for (const std::uint32_t nanosec : {0U, 50000000U, 100000000U, 150000000U}) {
    auto pose = odom(1);
    pose.header.stamp.nanosec = nanosec;
    if (nanosec == 0U) {
      pose.pose.pose.position.x = std::numeric_limits<double>::infinity();
    }
    shell.on_odom(pose);
  }
  auto input = timed_cloud({{4.F, 2.F, .2F}, {4.F, 2.F, .2F}}, {1e9, 1.1e9});
  input->header.stamp.nanosec = 100000000;
  ASSERT_TRUE(
    std::isfinite(shell.tf_buffer()
                    .lookupTransform("map", "base_link", rclcpp::Time(input->header.stamp))
                    .transform.translation.x));
  shell.on_cloud(input);
  EXPECT_NO_THROW(shell.process());
  EXPECT_EQ(shell.pending_count(), 1U);
  EXPECT_FALSE(shell.core().last_scan_ns.has_value());
  EXPECT_TRUE(shell.core().cone_map.empty());
}

TEST_F(DetectorShellTest, TimedCloudExpiresWithoutThePoseAtItsLastPoint)
{
  rclcpp::NodeOptions options;
  options.parameter_overrides({{"use_sim_time", true}, {"transform_wait_sec", 0.5}});
  DetectorShell shell(options);
  ASSERT_EQ(rcl_enable_ros_time_override(shell.get_clock()->get_clock_handle()), RCL_RET_OK);
  set_time(shell, 1000000000LL);
  mount(shell);
  // The pose at the stamp is here. The pose at the last point never comes, and none stands in.
  shell.on_odom(odom(1));
  shell.on_cloud(timed_cloud({{4.F, 2.F, .2F}, {4.F, 2.F, .2F}}, {1e9, 1.1e9}));
  set_time(shell, 1500000000LL);
  shell.process();
  EXPECT_EQ(shell.pending_count(), 1U);
  set_time(shell, 1600000000LL);
  shell.process();
  EXPECT_EQ(shell.pending_count(), 0U);
  EXPECT_FALSE(shell.core().last_scan_ns.has_value());
  EXPECT_TRUE(shell.core().cone_map.empty());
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

TEST_F(DetectorShellTest, ProcessesEachScanOneTickLateWhenItsPoseComesAfterTheTick)
{
  // Every tick lands after its scan but before that scan's pose (#402). With one pending
  // slot, each new scan replaced the one whose pose had just arrived, and none was processed.
  DetectorShell shell(one_sighting());
  mount(shell);
  shell.on_odom(odom(1));
  std::vector<std::optional<std::int64_t>> processed;
  for (std::uint32_t scan = 1; scan <= 5; ++scan) {
    auto input = cloud(1);
    input->header.stamp.nanosec = scan * 100000000U;
    shell.on_cloud(input);
    shell.process();
    processed.push_back(shell.core().last_scan_ns);
    auto pose = odom(1);
    pose.header.stamp.nanosec = scan * 100000000U + 20000000U;
    shell.on_odom(pose);
  }
  const std::vector<std::optional<std::int64_t>> expected{
    std::nullopt, 1100000000LL, 1200000000LL, 1300000000LL, 1400000000LL};
  EXPECT_EQ(processed, expected);
  EXPECT_EQ(shell.core().cone_map.size(), 1U);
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
  DetectorShell shell(one_sighting({{"use_sim_time", true}}));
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
  DetectorShell shell(one_sighting({{"use_sim_time", true}, {"trace_replay_lineage", trace}}));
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

TEST_F(DetectorShellTest, UsesTheMountAtTheScanTime)
{
  DetectorShell shell(one_sighting());
  for (int second = 1; second <= 2; ++second) {
    geometry_msgs::msg::TransformStamped transform;
    transform.header.frame_id = "base_link";
    transform.header.stamp.sec = second;
    transform.child_frame_id = "lidar";
    transform.transform.rotation.w = 1.0;
    transform.transform.translation.x = second == 1 ? 1.0 : 50.0;
    ASSERT_TRUE(shell.tf_buffer().setTransform(transform, "test", false));
  }
  shell.on_odom(odom(1));
  shell.on_odom(odom(2));
  shell.on_cloud(cloud(1));
  shell.process();
  ASSERT_EQ(shell.core().cone_map.size(), 1U);
  EXPECT_NEAR(shell.core().cone_map[0][0], 5.05, 1e-6);
  EXPECT_NEAR(shell.core().cone_map[0][1], 2.0, 1e-6);
}

TEST_F(DetectorShellTest, UsesFullScanTimeOdometryPose)
{
  DetectorShell shell(one_sighting());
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
  // The speed explains the way to the next pose, so this is no jump.
  pose.twist.twist.linear.x = 50.0;
  pose.twist.twist.angular.z = 2.0;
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
  DetectorShell shell(one_sighting({{"sensor_transform_source", "vehicle_config"}}));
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
  DetectorShell shell(one_sighting());
  mount(shell);
  int received = 0;
  const auto subscription = shell.create_subscription<visualization_msgs::msg::MarkerArray>(
    "/lhr/perception/debug", 10, [&received](const visualization_msgs::msg::MarkerArray & markers) {
      // Each message replaces the last, so no old cone stays in the viewer.
      EXPECT_EQ(markers.markers.at(0).action, visualization_msgs::msg::Marker::DELETEALL);
      EXPECT_EQ(markers.markers.at(1).ns, "debug_cones");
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
  for (const bool in_position : {true, false}) {
    for (const double value :
         {std::numeric_limits<double>::infinity(), -std::numeric_limits<double>::infinity(),
          std::numeric_limits<double>::quiet_NaN()}) {
      SCOPED_TRACE((in_position ? "position " : "orientation ") + std::to_string(value));
      DetectorShell shell(one_sighting());
      mount(shell);
      auto pose = odom(1);
      (in_position ? pose.pose.pose.position.x : pose.pose.pose.orientation.x) = value;
      shell.on_odom(pose);
      shell.on_cloud(cloud(1));
      EXPECT_NO_THROW(shell.process());
      EXPECT_FALSE(shell.core().last_scan_ns.has_value());
      EXPECT_TRUE(shell.core().cone_map.empty());
      // The next scan with a finite pose is processed as usual.
      shell.on_odom(odom(2));
      shell.on_cloud(cloud(2));
      shell.process();
      EXPECT_EQ(shell.core().last_scan_ns, 2000000000LL);
      ASSERT_EQ(shell.core().cone_map.size(), 1U);
      EXPECT_NEAR(shell.core().cone_map[0][0], 4.05, 1e-6);
    }
  }
}

TEST_F(DetectorShellTest, PublishesOneGroundRecordForEachScan)
{
  // Within the process, delivery needs no discovery.
  DetectorShell shell(rclcpp::NodeOptions{}.use_intra_process_comms(true));
  std::vector<std::string> records;
  const auto subscription = shell.create_subscription<std_msgs::msg::String>(
    "/lhr/perception/ground_plane", 100,
    [&records](const std_msgs::msg::String & record) { records.push_back(record.data); });
  mount(shell);
  // One return is too few to fit, and it gives no cone. The second scan is level ground
  // 6.25 cm below base_link.
  shell.on_odom(odom(1));
  shell.on_cloud(cloud_of({{8.0F, 0.0F, -0.0625F}}, 1));
  shell.process();
  ASSERT_TRUE(shell.core().cone_map.empty());
  std::vector<std::array<float, 3>> ground;
  for (int x = -10; x <= 10; ++x) {
    for (int y = -10; y <= 10; ++y) {
      ground.push_back({static_cast<float>(x), static_cast<float>(y), -0.0625F});
    }
  }
  shell.on_odom(odom(2));
  shell.on_cloud(cloud_of(ground, 2));
  shell.process();
  rclcpp::executors::SingleThreadedExecutor executor;
  executor.add_node(shell.get_node_base_interface());
  executor.spin_all(std::chrono::seconds(1));
  ASSERT_EQ(records.size(), 2U);
  EXPECT_EQ(
    records[0],
    R"({"stamp_ns": 1000000000, "reason": "too_few_points", "roll_rad": null, )"
    R"("pitch_rad": null, "offset_m": null, "candidates": 1, "inliers": 0, "frames": 1, )"
    R"("fallbacks": 1})");
  EXPECT_EQ(records[1], ground_record_json(*shell.core().last_ground, 2000000000LL, 2, 1));
  EXPECT_EQ(shell.core().last_ground->reason, GroundFitReason::ok);
  EXPECT_NEAR(shell.core().last_ground->offset(), -0.0625, 1e-9);
}

TEST(Markers, MatchesStylesAndDeletesOldNamespaces)
{
  const std::vector<std::array<double, 3>> cones{{4.0, 2.0, 1.0}, {5.0, -2.0, 1.0}};
  const std::vector<std::int32_t> ids{4, 9};
  std::map<std::int32_t, std::string> previous;
  builtin_interfaces::msg::Time stamp;
  stamp.sec = 7;
  EXPECT_TRUE(previous.empty());
  auto output = make_markers(cones, ids, {0, -1}, previous, stamp, false);
  ASSERT_EQ(output.markers.size(), 2U);
  const auto & unknown = output.markers[0];
  EXPECT_EQ(unknown.ns, "cones");
  EXPECT_EQ(unknown.id, 4);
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
  EXPECT_EQ(output.markers[1].id, 9);
  EXPECT_FLOAT_EQ(output.markers[1].color.g, 1.0F);
  output = make_markers(cones, ids, {1, -1}, previous, stamp, false);
  ASSERT_EQ(output.markers.size(), 3U);
  EXPECT_EQ(output.markers[0].ns, "left_cones");
  EXPECT_FLOAT_EQ(output.markers[0].color.r, 0.0F);
  EXPECT_FLOAT_EQ(output.markers[0].color.g, 0.3F);
  EXPECT_FLOAT_EQ(output.markers[0].color.b, 1.0F);
  EXPECT_EQ(output.markers[2].ns, "cones");
  EXPECT_EQ(output.markers[2].id, 4);
  EXPECT_EQ(output.markers[2].action, visualization_msgs::msg::Marker::DELETE);
  const auto published = previous;
  output = make_markers(cones, ids, {1, -1}, previous, stamp, true);
  ASSERT_EQ(output.markers.size(), 3U);
  EXPECT_EQ(output.markers[0].action, visualization_msgs::msg::Marker::DELETEALL);
  EXPECT_EQ(output.markers[1].ns, "debug_cones");
  EXPECT_DOUBLE_EQ(output.markers[1].scale.x, 0.25);
  EXPECT_FLOAT_EQ(output.markers[1].color.a, 0.5F);
  EXPECT_EQ(previous, published);
}

// The (namespace, id) pairs of one action in a marker message.
std::set<std::pair<std::string, int>> marked(
  const visualization_msgs::msg::MarkerArray & message, std::int32_t action)
{
  std::set<std::pair<std::string, int>> found;
  for (const auto & marker : message.markers) {
    if (marker.action == action) {
      found.emplace(marker.ns, marker.id);
    }
  }
  return found;
}

TEST(Markers, AConeThatLeftTheMapLeavesNoMarker)
{
  std::map<std::int32_t, std::string> previous;
  const builtin_interfaces::msg::Time stamp;
  make_markers({{{4., 2., 1.}, {6., 2., 1.}}}, {0, 1}, {0, 1}, previous, stamp, false);
  auto output = make_markers({{{6., 2., 1.}}}, {1}, {1}, previous, stamp, false);
  using Marked = std::set<std::pair<std::string, int>>;
  EXPECT_EQ(marked(output, visualization_msgs::msg::Marker::ADD), (Marked{{"left_cones", 1}}));
  EXPECT_EQ(marked(output, visualization_msgs::msg::Marker::DELETE), (Marked{{"cones", 0}}));
  // The next map does not delete it again.
  output = make_markers({{{6., 2., 1.}}}, {1}, {1}, previous, stamp, false);
  EXPECT_EQ(output.markers.size(), 1U);
  // An empty map deletes everything. Fusion takes this marker as a new, empty map.
  output = make_markers({}, {}, {}, previous, stamp, false);
  ASSERT_EQ(output.markers.size(), 1U);
  EXPECT_EQ(output.markers[0].action, visualization_msgs::msg::Marker::DELETEALL);
  EXPECT_EQ(output.markers[0].header.frame_id, "map");
  EXPECT_TRUE(previous.empty());
}

TEST(Markers, ACorrectedSideLeavesNoStaleMarker)
{
  // Seen from outside the track, the left cones look like right ones. From inside it, the
  // votes turn, and each marker of the wrong side must go.
  DetectorCore core(DetectorConfig{});
  core.cone_map = {{4., 1.5, 1.},  {6., 1.5, 1.},  {8., 1.5, 1.},
                   {4., -1.5, 1.}, {6., -1.5, 1.}, {8., -1.5, 1.}};
  const std::vector<std::int32_t> ids{0, 1, 2, 3, 4, 5};
  std::map<std::int32_t, std::string> previous;
  const builtin_interfaces::msg::Time stamp;
  std::int64_t stamp_ns = 1;
  for (const double x : {0., 1., 2.}) {
    core.update_side_classification({stamp_ns++, x, 3., 0.});
  }
  ASSERT_EQ(core.cone_sides[0], -1);
  make_markers(core.cone_map, ids, core.cone_sides, previous, stamp, false);
  for (const double x : {3., 4., 5., 6.}) {
    core.update_side_classification({stamp_ns++, x, 0., 0.});
  }
  EXPECT_EQ(core.cone_sides, (std::vector<int>{1, 1, 1, -1, -1, -1}));
  const auto message = make_markers(core.cone_map, ids, core.cone_sides, previous, stamp, false);
  using Marked = std::set<std::pair<std::string, int>>;
  EXPECT_EQ(
    marked(message, visualization_msgs::msg::Marker::DELETE),
    (Marked{{"right_cones", 0}, {"right_cones", 1}, {"right_cones", 2}}));
  EXPECT_EQ(
    marked(message, visualization_msgs::msg::Marker::ADD), (Marked{
                                                             {"left_cones", 0},
                                                             {"left_cones", 1},
                                                             {"left_cones", 2},
                                                             {"right_cones", 3},
                                                             {"right_cones", 4},
                                                             {"right_cones", 5}}));
}

TEST_F(DetectorShellTest, UnclassifiedScansDeduplicateAndKeepTheirMarkers)
{
  DetectorShell shell(one_sighting(
    {{"classify_sides", false}, {"min_cluster_points", 1}, {"stack_window_sec", 0.0}}));
  mount(shell);
  std::map<std::int32_t, std::string> previous;
  const builtin_interfaces::msg::Time stamp;
  visualization_msgs::msg::MarkerArray message;
  for (int second = 1; second <= 2; ++second) {
    const float x = second == 1 ? 5.F : 5.04F;
    shell.on_odom(odom(second));
    shell.on_cloud(cloud_of({{x, 2.F, .25F}, {x, -2.F, .25F}}, second));
    shell.process();
    ASSERT_EQ(shell.core().cone_map.size(), 2U);
    EXPECT_EQ(shell.core().cone_map[0][2], static_cast<double>(second));
    message = make_markers(
      shell.core().cone_map, shell.core().cone_ids, shell.core().cone_sides, previous, stamp,
      false);
  }
  EXPECT_GT(shell.core().cone_map[0][0], 5.0);
  EXPECT_EQ(shell.core().cone_sides, (std::vector<int>{0, 0}));
  EXPECT_TRUE(shell.core().side_votes.empty());
  ASSERT_EQ(message.markers.size(), 2U);
  for (int id = 0; id < 2; ++id) {
    EXPECT_EQ(message.markers[static_cast<std::size_t>(id)].ns, "cones");
    EXPECT_EQ(message.markers[static_cast<std::size_t>(id)].id, id);
  }
}

// A shell with its sensor 1 m up that maps a cone at (5, 2) with the scan at 1 s, and the maps
// that it publishes.
class ClearedMapTest : public DetectorShellTest
{
protected:
  void SetUp() override
  {
    // Within the process, delivery needs no discovery.
    shell = std::make_shared<DetectorShell>(
      one_sighting({{"min_cluster_points", 1}, {"stack_window_sec", 0.0}})
        .use_intra_process_comms(true));
    subscription = shell->create_subscription<visualization_msgs::msg::MarkerArray>(
      "/lhr/sensor/cones_detected", rclcpp::QoS(10).reliable(),
      [this](const visualization_msgs::msg::MarkerArray & map) { maps.push_back(map); });
    mount(*shell, 1.0);
    shell->on_odom(odom(1));
    scan(1);
  }

  void scan(int second, const std::array<float, 3> & point = {5.F, 2.F, -.75F})
  {
    shell->on_cloud(cloud_of({point}, second));
    shell->process();
  }

  std::vector<visualization_msgs::msg::MarkerArray> & received()
  {
    rclcpp::executors::SingleThreadedExecutor executor;
    executor.add_node(shell->get_node_base_interface());
    executor.spin_all(std::chrono::seconds(1));
    return maps;
  }

  std::shared_ptr<DetectorShell> shell;
  rclcpp::SubscriptionBase::SharedPtr subscription;
  std::vector<visualization_msgs::msg::MarkerArray> maps;
};

TEST_F(ClearedMapTest, AMissionResetPublishesOneEmptyMap)
{
  for (const auto * state : {"OFF", "READY", "DRIVING", "EMERGENCY", "OFF", "OFF"}) {
    shell->on_mission(mission(state));
  }
  EXPECT_TRUE(shell->core().cone_map.empty());
  ASSERT_EQ(received().size(), 2U);
  EXPECT_EQ(maps[0].markers.at(0).id, 0);
  ASSERT_EQ(maps[1].markers.size(), 1U);
  EXPECT_EQ(maps[1].markers[0].action, visualization_msgs::msg::Marker::DELETEALL);
  // The odometry goes on, so the next scan starts a new map. Its cone has a new id.
  shell->on_odom(odom(2));
  scan(2);
  ASSERT_EQ(received().size(), 3U);
  ASSERT_EQ(maps[2].markers.size(), 1U);
  EXPECT_EQ(maps[2].markers[0].id, 1);
}

TEST_F(ClearedMapTest, AResetOfAnEmptyMapPublishesNothing)
{
  shell->on_mission(mission("EMERGENCY"));
  shell->on_mission(mission("OFF"));
  shell->on_mission(mission("EMERGENCY"));
  shell->on_mission(mission("OFF"));
  EXPECT_EQ(received().size(), 2U);
}

TEST_F(ClearedMapTest, AJumpOfTheOdometryDropsTheScansAndPosesBeforeIt)
{
  // This scan waits for its pose. The filter starts again at another origin before it comes.
  shell->on_cloud(cloud_of({{5.F, 2.F, -.75F}}, 2));
  ASSERT_EQ(shell->pending_count(), 1U);
  auto pose = odom(3);
  pose.pose.pose.position.x = -40.0;
  shell->on_odom(pose);
  EXPECT_TRUE(shell->core().cone_map.empty());
  EXPECT_EQ(shell->pending_count(), 0U);
  // Without the clear, tf2 would find a pose at 2 s between the two origins.
  EXPECT_FALSE(shell->tf_buffer().canTransform(
    "map", "base_link", tf2::TimePoint(std::chrono::seconds(2)), tf2::Duration(0)));
  ASSERT_EQ(received().size(), 2U);
  EXPECT_EQ(maps[1].markers.at(0).action, visualization_msgs::msg::Marker::DELETEALL);
  // The mount is static, so the next scan needs only its pose.
  scan(3);
  ASSERT_EQ(shell->core().cone_map.size(), 1U);
  EXPECT_NEAR(shell->core().cone_map[0][0], -35.0, 1e-6);
}

TEST_F(ClearedMapTest, TheLastConeThatLeavesPublishesAnEmptyMap)
{
  // The floor behind the place shows it empty in ten scans.
  for (int second = 2; second <= 11; ++second) {
    EXPECT_EQ(shell->core().cone_map.size(), 1U);
    shell->on_odom(odom(second));
    scan(second, {6.F, 2.4F, -1.F});
  }
  EXPECT_TRUE(shell->core().cone_map.empty());
  const auto last = received().back();
  ASSERT_EQ(last.markers.size(), 1U);
  EXPECT_EQ(last.markers[0].action, visualization_msgs::msg::Marker::DELETEALL);
}

}  // namespace
}  // namespace lhr_lidar_cone_detector
