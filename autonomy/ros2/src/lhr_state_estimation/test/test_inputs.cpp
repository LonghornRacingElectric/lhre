#include <gtest/gtest.h>

#include <Eigen/Geometry>
#include <array>
#include <cmath>
#include <limits>
#include <numbers>
#include <optional>
#include <string>
#include <vector>

#include "lhr_state_estimation/ekf.hpp"
#include "lhr_state_estimation/inputs.hpp"

namespace lhr_state_estimation
{
namespace
{

using Axes = std::array<double, 3>;

constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
constexpr double kInf = std::numeric_limits<double>::infinity();
constexpr double kGravity = 9.81;
// The design mount: the LiDAR hangs upside down, with its nose 7 degrees down.
constexpr double kNoseDown = 7.0 * std::numbers::pi / 180.0;
constexpr Axes kDesignMount{std::numbers::pi, kNoseDown, 0.0};

// What the IMU in the LiDAR reads for a vector in the car's axes (x forward, y left, z up). This
// comes from a look at the mount and not from its roll, pitch and yaw. The sensor's x axis points
// forward and a little down. Its y axis points right, and its z axis points down and a little back.
Axes read_by_the_mounted_imu(const Axes & car)
{
  const double cos_nose = std::cos(kNoseDown);
  const double sin_nose = std::sin(kNoseDown);
  return {cos_nose * car[0] - sin_nose * car[2], -car[1], -sin_nose * car[0] - cos_nose * car[2]};
}

ImuSample expect_sample(const std::optional<ImuSample> & sample)
{
  EXPECT_TRUE(sample.has_value());
  return sample.value_or(ImuSample{kNan, kNan});
}

TEST(ImuDecoding, TurnsTheDesignMountIntoTheAxesOfTheCar)
{
  // A level car at rest. The mounted IMU reads 1.2 m/s^2 of gravity along its x axis.
  const Axes rest = read_by_the_mounted_imu({0.0, 0.0, kGravity});
  EXPECT_NEAR(rest[0], -1.196, 0.001);
  EXPECT_NEAR(rest[2], -9.737, 0.001);
  const auto still = expect_sample(imu_sample("livox_frame", rest, {0.0, 0.0, 0.0}, kDesignMount));
  EXPECT_NEAR(still.accel_x, 0.0, 1e-12);
  EXPECT_NEAR(still.yaw_rate, 0.0, 1e-12);

  // The car speeds up in a left turn, and its body rolls and pitches. A left turn is a positive
  // yaw rate, but the sensor's own z axis reads it as a negative one.
  const Axes gyro = read_by_the_mounted_imu({0.2, -0.3, 0.8});
  EXPECT_LT(gyro[2], -0.8);
  const auto turn = expect_sample(
    imu_sample("livox_frame", read_by_the_mounted_imu({3.0, 6.0, kGravity}), gyro, kDesignMount));
  EXPECT_NEAR(turn.accel_x, 3.0, 1e-12);
  EXPECT_NEAR(turn.yaw_rate, 0.8, 1e-12);
}

TEST(ImuDecoding, AgreesWithEigenForAnyMount)
{
  const Eigen::Vector3d accel(1.0, -2.0, 9.0);
  const Eigen::Vector3d gyro(0.3, -0.5, 0.7);
  for (const Axes & rpy : {Axes{0.0, 0.0, 0.0}, Axes{0.4, -0.3, 1.1}, Axes{-2.9, 0.2, -2.0}}) {
    const Eigen::Matrix3d mount = (Eigen::AngleAxisd(rpy[2], Eigen::Vector3d::UnitZ()) *
                                   Eigen::AngleAxisd(rpy[1], Eigen::Vector3d::UnitY()) *
                                   Eigen::AngleAxisd(rpy[0], Eigen::Vector3d::UnitX()))
                                    .toRotationMatrix();
    const auto sample = expect_sample(imu_sample(
      "livox_frame", {accel.x(), accel.y(), accel.z()}, {gyro.x(), gyro.y(), gyro.z()}, rpy));
    EXPECT_NEAR(sample.accel_x, (mount * accel).x(), 1e-12);
    EXPECT_NEAR(sample.yaw_rate, (mount * gyro).z(), 1e-12);
  }
}

TEST(ImuDecoding, DoesNotTurnASimulatedImu)
{
  // inertial_sim, the FMU and the Gazebo sensor, in this order.
  for (const char * frame : {"base_link", "imu", "fsae_vehicle/chassis/imu_sensor"}) {
    SCOPED_TRACE(frame);
    const auto sample =
      expect_sample(imu_sample(frame, {0.7, -1.5, 9.8}, {3.5, -1.2, 0.4}, kDesignMount));
    EXPECT_EQ(sample.accel_x, 0.7);
    EXPECT_EQ(sample.yaw_rate, 0.4);
  }
}

TEST(ImuDecoding, RefusesAFrameThatIsNotKnown)
{
  for (const char * frame : {"", "imu_link", "zed_imu_link", "livox", "livox_frame2"}) {
    SCOPED_TRACE(frame);
    EXPECT_FALSE(imu_sample(frame, {0.0, 0.0, kGravity}, {0.0, 0.0, 0.0}, kDesignMount));
  }
}

TEST(ImuDecoding, RefusesAValueThatIsNotFinite)
{
  for (const double bad : {kNan, kInf, -kInf}) {
    SCOPED_TRACE(bad);
    EXPECT_FALSE(imu_sample("base_link", {bad, 0.0, 9.8}, {0.0, 0.0, 0.1}, kDesignMount));
    EXPECT_FALSE(imu_sample("base_link", {0.1, 0.0, 9.8}, {0.0, 0.0, bad}, kDesignMount));
    // Each axis of the mounted IMU is part of the result.
    for (std::size_t axis = 0; axis < 3; ++axis) {
      SCOPED_TRACE(axis);
      Axes values{0.1, 0.2, 0.3};
      values.at(axis) = bad;
      EXPECT_FALSE(imu_sample("livox_frame", values, {0.1, 0.2, 0.3}, kDesignMount));
      EXPECT_FALSE(imu_sample("livox_frame", {0.1, 0.2, 0.3}, values, kDesignMount));
    }
  }
}

TEST(WheelDecoding, UsesOrderedNamesAndTheFirstOccurrence)
{
  const std::array<double, 2> expected{-8.0, -12.0};
  EXPECT_EQ(
    rear_wheel_rates({"rr", "rl", "rr", "fl"}, {-12.0, -8.0, 100.0, 20.0}, {"rl", "rr", "fl"}),
    expected);
}

TEST(WheelDecoding, RefusesIncompleteMessages)
{
  const std::vector<std::string> names{"rr", "rl"};
  EXPECT_FALSE(rear_wheel_rates(names, {10.0}, {"rl", "rr"}));
  EXPECT_FALSE(rear_wheel_rates(names, {10.0, 20.0}, {"rl", "rr", "fl"}));
  EXPECT_FALSE(rear_wheel_rates(names, {10.0, 20.0}, {"rl"}));
  EXPECT_FALSE(rear_wheel_rates({}, {10.0, 20.0}, {"rl", "rr"}));
}

TEST(WheelDecoding, RefusesARearRateThatIsNotFinite)
{
  const std::vector<std::string> names{"fl", "fr", "rl", "rr"};
  for (const double bad : {kNan, kInf, -kInf}) {
    SCOPED_TRACE(bad);
    EXPECT_FALSE(rear_wheel_rates(names, {1.0, 2.0, bad, 4.0}, {"rl", "rr"}));
    EXPECT_FALSE(rear_wheel_rates(names, {1.0, 2.0, 3.0, bad}, {"rl", "rr"}));
    // The front wheels do not count.
    const std::array<double, 2> rear{3.0, 4.0};
    EXPECT_EQ(rear_wheel_rates(names, {bad, bad, 3.0, 4.0}, {"rl", "rr"}), rear);
  }
}

}  // namespace
}  // namespace lhr_state_estimation
