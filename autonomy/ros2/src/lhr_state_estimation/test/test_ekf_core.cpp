#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <numbers>
#include <random>
#include <stdexcept>

#include "lhr_state_estimation/ekf.hpp"

namespace lhr_state_estimation
{
namespace
{

constexpr double kTightVariance = 1e-6;
constexpr double kPi = std::numbers::pi;

VehicleEkf converged_filter(double speed, double yaw_rate)
{
  VehicleEkf filter;
  for (int i = 0; i < 20; ++i) {
    filter.update_speed(speed, kTightVariance);
    filter.update_yaw_rate(yaw_rate, kTightVariance);
  }
  return filter;
}

TEST(VehicleEkf, WrapsAnglesIntoHalfOpenInterval)
{
  EXPECT_DOUBLE_EQ(wrap_angle(0.0), 0.0);
  EXPECT_DOUBLE_EQ(wrap_angle(kPi), -kPi);
  EXPECT_DOUBLE_EQ(wrap_angle(-kPi), -kPi);
  EXPECT_NEAR(wrap_angle(3.0 * kPi), -kPi, 1e-9);
  EXPECT_NEAR(wrap_angle(-3.0 * kPi), -kPi, 1e-9);
  EXPECT_GE(wrap_angle(100.0), -kPi);
  EXPECT_LT(wrap_angle(100.0), kPi);
}

TEST(VehicleEkf, IntegratesStraightTravel)
{
  auto filter = converged_filter(5.0, 0.0);
  for (int i = 0; i < 100; ++i) {
    filter.predict(0.01);
    filter.update_speed(5.0, kTightVariance);
    filter.update_yaw_rate(0.0, kTightVariance);
  }
  EXPECT_NEAR(filter.state()(kX), 5.0, 0.02);
  EXPECT_NEAR(filter.state()(kY), 0.0, 1e-6);
  EXPECT_NEAR(filter.state()(kYaw), 0.0, 1e-9);
}

TEST(VehicleEkf, ReturnsToItsStartAfterOneCircle)
{
  constexpr double kSpeed = 5.0;
  constexpr double kRate = 0.5;
  constexpr double kDt = 0.01;
  const auto steps = std::lround(2.0 * kPi / (kRate * kDt));
  auto filter = converged_filter(kSpeed, kRate);
  for (long i = 0; i < steps; ++i) {
    filter.predict(kDt);
    filter.update_speed(kSpeed, kTightVariance);
    filter.update_yaw_rate(kRate, kTightVariance);
  }
  EXPECT_LT(std::hypot(filter.state()(kX), filter.state()(kY)), 0.5);
}

TEST(VehicleEkf, CorrectsSpeedAndReducesItsVariance)
{
  VehicleEkf filter;
  const double initial_variance = filter.covariance()(kV, kV);
  filter.update_speed(4.0, 0.01);
  EXPECT_GT(filter.state()(kV), 3.0);
  EXPECT_LT(filter.covariance()(kV, kV), initial_variance);
}

TEST(VehicleEkf, PositionVarianceGrowsWithoutPositionMeasurements)
{
  auto filter = converged_filter(5.0, 0.0);
  const double initial_variance = filter.covariance()(kX, kX);
  for (int i = 0; i < 200; ++i) {
    filter.predict(0.01);
    filter.update_speed(5.0, kTightVariance);
    filter.update_yaw_rate(0.0, kTightVariance);
  }
  EXPECT_GT(filter.covariance()(kX, kX), initial_variance);
}

TEST(VehicleEkf, CovarianceRemainsFiniteAndSymmetric)
{
  auto filter = converged_filter(3.0, 0.2);
  for (int i = 0; i < 500; ++i) {
    filter.predict(0.02, 0.1);
    filter.update_speed(3.0, 0.04);
    filter.update_yaw_rate(0.2, 0.01);
  }
  EXPECT_TRUE(filter.covariance().allFinite());
  EXPECT_TRUE(filter.covariance().isApprox(filter.covariance().transpose(), 1e-9));
}

TEST(VehicleEkf, TracksACircleWithNoisyMeasurements)
{
  constexpr double kSpeed = 6.0;
  constexpr double kRate = 0.4;
  constexpr double kDt = 0.02;
  constexpr double kGyroSigma = 0.01;
  constexpr double kAccelSigma = 0.15;
  constexpr double kSpeedSigma = 0.02;
  auto filter = converged_filter(kSpeed, kRate);
  std::mt19937 random(7);
  std::normal_distribution<> gyro_noise(0.0, kGyroSigma);
  std::normal_distribution<> accel_noise(0.0, kAccelSigma);
  std::normal_distribution<> speed_noise(0.0, kSpeedSigma);
  double true_x = 0.0;
  double true_y = 0.0;
  double true_yaw = 0.0;
  for (int i = 0; i < 3000; ++i) {
    true_x += kSpeed * std::cos(true_yaw) * kDt;
    true_y += kSpeed * std::sin(true_yaw) * kDt;
    true_yaw = wrap_angle(true_yaw + kRate * kDt);
    filter.predict(kDt, accel_noise(random));
    filter.update_speed(kSpeed + speed_noise(random), kSpeedSigma * kSpeedSigma);
    filter.update_yaw_rate(kRate + gyro_noise(random), kGyroSigma * kGyroSigma);
  }
  EXPECT_LT(std::hypot(filter.state()(kX) - true_x, filter.state()(kY) - true_y), 3.0);
}

TEST(VehicleEkf, IgnoresNonPositivePredictionIntervals)
{
  auto filter = converged_filter(5.0, 0.1);
  const auto state = filter.state();
  const auto covariance = filter.covariance();
  filter.predict(0.0, 3.0);
  filter.predict(-1.0, 3.0);
  EXPECT_EQ(filter.state(), state);
  EXPECT_EQ(filter.covariance(), covariance);
}

TEST(WheelOdometry, AveragesRearWheelRatesAndPreservesDirection)
{
  EXPECT_DOUBLE_EQ(body_speed(10.0, 10.0, 0.2), 2.0);
  EXPECT_DOUBLE_EQ(body_speed(8.0, 12.0, 0.25), 2.5);
  EXPECT_DOUBLE_EQ(body_speed(-10.0, -10.0, 0.2), -2.0);
  EXPECT_DOUBLE_EQ(body_speed(-10.0, 10.0, 0.2), 0.0);
}

TEST(EkfCore, UsesConfiguredStartPoseWithoutASeedMessage)
{
  EkfCore core({.wheel_radius = 0.25, .init_x = 4.0, .init_y = -2.0, .init_yaw = 3.0 * kPi}, 0);
  EXPECT_FALSE(core.seed_pose(0.0, 0.0, 0.0));
  const auto estimate = core.tick(0);
  if (!estimate.has_value()) {
    FAIL() << "Expected an estimate at the configured start pose.";
  }
  EXPECT_DOUBLE_EQ(estimate->x, 4.0);
  EXPECT_DOUBLE_EQ(estimate->y, -2.0);
  EXPECT_NEAR(estimate->yaw, -kPi, 1e-9);
}

TEST(EkfCore, FirstSeedResetsCorrectionsAndKeepsLatestAcceleration)
{
  EkfCore core({.wheel_radius = 0.25, .await_initial_pose = true}, 0);
  core.imu(3.0, 0.5);
  core.wheels(8.0, 12.0);
  EXPECT_FALSE(core.tick(1'000'000'000).has_value());

  EXPECT_TRUE(core.seed_pose(4.0, -2.0, -0.25));
  EXPECT_FALSE(core.seed_pose(0.0, 0.0, 0.0));
  const auto estimate = core.tick(1'020'000'000);
  if (!estimate.has_value()) {
    FAIL() << "Expected an estimate after the initial pose.";
  }
  EXPECT_DOUBLE_EQ(estimate->x, 4.0);
  EXPECT_DOUBLE_EQ(estimate->y, -2.0);
  EXPECT_DOUBLE_EQ(estimate->yaw, -0.25);
  EXPECT_DOUBLE_EQ(estimate->v, 0.06);
  EXPECT_DOUBLE_EQ(estimate->yaw_rate, 0.0);
  EXPECT_GE(estimate->variance[kV], 0.1);
}

TEST(EkfCore, ContinuesPredictionWithoutNewSensorsAndAfterClockRewind)
{
  EkfCore core({.wheel_radius = 0.25}, 0);
  core.imu(2.0, 0.0);
  const auto first = core.tick(1'000'000'000);
  if (!first.has_value()) {
    FAIL() << "Expected an estimate on the first tick.";
  }
  EXPECT_DOUBLE_EQ(first->v, 2.0);

  const auto rewound = core.tick(0);
  if (!rewound.has_value()) {
    FAIL() << "Expected an estimate after a clock rewind.";
  }
  EXPECT_DOUBLE_EQ(rewound->v, first->v);
  EXPECT_EQ(rewound->variance, first->variance);

  const auto next = core.tick(1'000'000'000);
  if (!next.has_value()) {
    FAIL() << "Expected an estimate when the clock advances.";
  }
  EXPECT_DOUBLE_EQ(next->v, 4.0);
  EXPECT_DOUBLE_EQ(next->x, 2.0);
}

// A core with the limit of ekf_node, 4 s into a turn, or at standstill.
EkfCore core_at_speed(double speed)
{
  EkfCore core({.wheel_radius = 0.25, .max_interval_s = kMaxIntervalS}, 0);
  for (int i = 1; i <= 200; ++i) {
    core.imu(0.0, 0.1 * speed);
    core.wheels(speed / 0.25, speed / 0.25);
    EXPECT_TRUE(core.tick(i * 20'000'000LL).has_value());
    EXPECT_FALSE(core.interval_refused());
  }
  return core;
}

TEST(EkfCore, AClockStepMovesNothing)
{
  for (const double speed : {0.0, 5.0}) {
    for (const std::int64_t step : {5'000'000'000LL, -5'000'000'000LL, -150'000'000LL}) {
      SCOPED_TRACE(speed);
      SCOPED_TRACE(step);
      EkfCore core = core_at_speed(speed);
      const auto state = core.state();
      const auto covariance = core.covariance();
      const std::int64_t stepped = 4'020'000'000LL + step;
      const auto held = core.tick(stepped);
      EXPECT_TRUE(core.interval_refused());
      EXPECT_EQ(core.state(), state);
      EXPECT_EQ(core.covariance(), covariance);
      ASSERT_TRUE(held.has_value());
      EXPECT_EQ(held.value_or(EkfEstimate{}).x, state(kX));

      // The next interval starts at the step, at the speed from before it.
      EXPECT_TRUE(core.tick(stepped + 20'000'000LL).has_value());
      EXPECT_FALSE(core.interval_refused());
      EXPECT_NEAR(
        std::hypot(core.state()(kX) - state(kX), core.state()(kY) - state(kY)), 0.02 * speed, 1e-3);
      EXPECT_TRUE(core.state().allFinite());
      EXPECT_TRUE(core.covariance().allFinite());
    }
  }
}

TEST(EkfCore, PredictsOverALateTickUpToTheLimit)
{
  EkfCore late = core_at_speed(5.0);
  const auto state = late.state();
  EXPECT_TRUE(late.tick(4'500'000'000LL).has_value());
  EXPECT_FALSE(late.interval_refused());
  EXPECT_NEAR(std::hypot(late.state()(kX) - state(kX), late.state()(kY) - state(kY)), 2.5, 0.05);

  EkfCore skipped = core_at_speed(5.0);
  EXPECT_TRUE(skipped.tick(4'500'000'001LL).has_value());
  EXPECT_TRUE(skipped.interval_refused());
  EXPECT_EQ(skipped.state(), state);
}

TEST(EkfCore, RequiresAPositiveFiniteWheelRadius)
{
  EXPECT_THROW(EkfCore(EkfConfig{}, 0), std::invalid_argument);
  EXPECT_THROW(EkfCore(EkfConfig{.wheel_radius = 0.0}, 0), std::invalid_argument);
  EXPECT_THROW(EkfCore(EkfConfig{.wheel_radius = -0.25}, 0), std::invalid_argument);
  EXPECT_THROW(
    EkfCore(EkfConfig{.wheel_radius = std::numeric_limits<double>::infinity()}, 0),
    std::invalid_argument);
}

}  // namespace
}  // namespace lhr_state_estimation
