#include <gtest/gtest.h>

#include <Eigen/LU>
#include <algorithm>
#include <cmath>
#include <cstdint>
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

// The same filter from other formulas. The Jacobian is a finite difference of the motion. A
// correction adds its information to the inverse of the covariance. The yaw is not wrapped.
struct ReferenceFilter
{
  VehicleEkf::State state;
  VehicleEkf::Covariance covariance;

  void predict(double dt, double accel_x, const EkfConfig & config)
  {
    // The state, then a random acceleration and yaw acceleration that are constant during dt.
    using Input = Eigen::Matrix<double, 7, 1>;
    const auto move = [dt, accel_x](const Input & in) {
      const double distance = (in(kV) + 0.5 * in(5) * dt) * dt;
      return VehicleEkf::State{
        in(kX) + distance * std::cos(in(kYaw)), in(kY) + distance * std::sin(in(kYaw)),
        in(kYaw) + (in(kYawRate) + 0.5 * in(6) * dt) * dt, in(kV) + (accel_x + in(5)) * dt,
        in(kYawRate) + in(6) * dt};
    };
    Input input = Input::Zero();
    input.head<kStateDim>() = state;
    Eigen::Matrix<double, 7, 7> variance = Eigen::Matrix<double, 7, 7>::Zero();
    variance.topLeftCorner<kStateDim, kStateDim>() = covariance;
    variance(5, 5) = config.sigma_accel * config.sigma_accel;
    variance(6, 6) = config.sigma_yaw_accel * config.sigma_yaw_accel;
    Eigen::Matrix<double, kStateDim, 7> jacobian;
    constexpr double kStep = 1e-4;
    for (Eigen::Index i = 0; i < 7; ++i) {
      const Input step = kStep * Input::Unit(i);
      jacobian.col(i) = (move(input + step) - move(input - step)) / (2.0 * kStep);
    }
    state = move(input);
    covariance = jacobian * variance * jacobian.transpose();
  }

  void correct(Eigen::Index index, double measurement, double variance)
  {
    VehicleEkf::Covariance information = covariance.inverse();
    information(index, index) += 1.0 / variance;
    covariance = information.inverse();
    state += covariance.col(index) * (measurement - state(index)) / variance;
  }
};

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

TEST(EkfCore, AgreesWithAnIndependentFilterThroughALeftAndARightTurn)
{
  const EkfConfig config{
    .sigma_accel = 1.5,
    .sigma_yaw_accel = 0.6,
    .speed_variance = 0.04,
    .yaw_rate_variance = 0.02,
    .wheel_radius = 0.25,
    .await_initial_pose = true};
  std::int64_t stamp_ns = 1'000'000'000;
  EkfCore core(config, stamp_ns);
  // The seed must give the covariance of a new filter. Only this acceleration must stay.
  double accel_x = 1.0;
  core.imu(accel_x, 0.5);
  core.wheels(8.0, 12.0);
  stamp_ns += 50'000'000;
  ASSERT_FALSE(core.tick(stamp_ns).has_value());
  // So near to pi that the first gyro correction crosses it.
  const double seed_yaw = kPi - 0.001;
  ASSERT_TRUE(core.seed_pose(3.0, -2.0, seed_yaw));
  // The safety node reads the variances of x and y.
  const VehicleEkf::State start_variance{1.0, 1.0, 0.1, 0.1, 0.1};
  ReferenceFilter reference{{3.0, -2.0, seed_yaw, 0.0, 0.0}, start_variance.asDiagonal()};

  constexpr int kStopTick = 360;
  for (int i = 0; i < 400; ++i) {
    SCOPED_TRACE(i);
    // Not a whole number of milliseconds, as on the car.
    const std::int64_t interval_ns = 10'000'000 * (1 + i % 5) + 654'321;
    stamp_ns += interval_ns;
    const auto estimate = core.tick(stamp_ns);
    reference.predict(static_cast<double>(interval_ns) * 1e-9, accel_x, config);
    if (!estimate.has_value()) {
      FAIL() << "Expected an estimate after the initial pose.";
    }
    VehicleEkf::State error{
      estimate->x, estimate->y, estimate->yaw, estimate->v, estimate->yaw_rate};
    error -= reference.state;
    error(kYaw) = std::remainder(error(kYaw), 2.0 * kPi);
    ASSERT_LT(error.norm(), 1e-7) << error.transpose();
    ASSERT_GE(estimate->yaw, -kPi);
    ASSERT_LT(estimate->yaw, kPi);
    const VehicleEkf::State variance(estimate->variance.data());
    // The finite differences give an error of 7e-8. The covariance grows to 18.
    ASSERT_LT((variance - reference.covariance.diagonal()).norm(), 1e-6);
    ASSERT_LT((core.covariance() - reference.covariance).norm(), 1e-6);

    // The left turn takes the yaw past pi. The right turn takes it back.
    if (i == 150) {
      ASSERT_GT(reference.state(kYaw), kPi + 0.5);
    }
    // The car drives forward, in reverse and forward again. Then it stops, and the gyro has a small
    // offset.
    accel_x = 0.0;
    double yaw_rate = 0.01;
    double speed = 0.0;
    double wheel_difference = 0.0;
    if (i < kStopTick) {
      accel_x = 2.0 * std::sin(0.05 * i);
      yaw_rate = (i < 150 ? 1.0 : -1.0) * (0.6 + 0.4 * std::sin(0.03 * i));
      speed = 2.0 + 4.0 * std::sin(0.04 * i);
      wheel_difference = 1.0;
    }
    core.imu(accel_x, yaw_rate);
    reference.correct(kYawRate, yaw_rate, config.yaw_rate_variance);
    ASSERT_GE(core.state()(kYaw), -kPi);
    ASSERT_LT(core.state()(kYaw), kPi);
    if (i % 3 == 0) {
      core.wheels(
        (speed - 0.5 * wheel_difference) / config.wheel_radius,
        (speed + 0.5 * wheel_difference) / config.wheel_radius);
      reference.correct(kV, speed, config.speed_variance);
    }
  }
  EXPECT_LT(reference.state(kYaw), kPi - 0.5);
  EXPECT_NEAR(core.state()(kV), 0.0, 0.05);
}

// Wide limits that a useful tuning keeps, not the gains of the present one. The launch files set
// no variance, so the car uses these defaults.
TEST(EkfCore, DefaultTuningSmoothsTheWheelsAndFollowsTheGyro)
{
  constexpr double kWheelRadius = 0.25;
  EkfCore core({.wheel_radius = kWheelRadius}, 0);
  std::int64_t stamp_ns = 0;
  const auto step = [&core, &stamp_ns](double speed, double yaw_rate) {
    core.imu(0.0, yaw_rate);
    core.wheels(speed / kWheelRadius, speed / kWheelRadius);
    stamp_ns += 20'000'000;
    core.tick(stamp_ns);
  };
  // The wheels read 0.1 m/s too high and too low in turn.
  double largest_error = 0.0;
  for (int i = 0; i < 200; ++i) {
    step(i % 2 == 0 ? 3.1 : 2.9, 0.0);
    if (i >= 100) {
      largest_error = std::max(largest_error, std::abs(core.state()(kV) - 3.0));
    }
  }
  EXPECT_LT(largest_error, 0.03);
  // The car starts a turn.
  for (int i = 0; i < 5; ++i) {
    step(3.0, 0.5);
  }
  EXPECT_NEAR(core.state()(kYawRate), 0.5, 0.05);
}

// Also a wide limit. An accelerometer reads 0.5 m/s^2 too much on a slope of 3 degrees.
TEST(EkfCore, DefaultTuningHoldsTheWheelSpeedAgainstAnAccelerometerError)
{
  constexpr double kWheelRadius = 0.25;
  EkfCore core({.wheel_radius = kWheelRadius}, 0);
  for (std::int64_t i = 1; i <= 500; ++i) {
    core.imu(0.5, 0.0);
    core.wheels(3.0 / kWheelRadius, 3.0 / kWheelRadius);
    core.tick(i * 20'000'000);
  }
  EXPECT_NEAR(core.state()(kV), 3.0, 0.1);
}

TEST(EkfCore, FollowsAFastTurnInEachDirection)
{
  constexpr double kWheelRadius = 0.25;
  constexpr double kSpeed = 12.0;
  for (const double yaw_rate : {1.3, -1.3}) {
    SCOPED_TRACE(yaw_rate);
    EkfCore core(
      {.speed_variance = kTightVariance,
       .yaw_rate_variance = kTightVariance,
       .wheel_radius = kWheelRadius},
      0);
    std::int64_t stamp_ns = 0;
    const auto drive_one_second = [&] {
      for (int i = 0; i < 100; ++i) {
        core.imu(0.0, yaw_rate);
        core.wheels(kSpeed / kWheelRadius, kSpeed / kWheelRadius);
        stamp_ns += 10'000'000;
        core.tick(stamp_ns);
      }
      return core.state();
    };
    const auto start = drive_one_second();
    const auto end = drive_one_second();
    EXPECT_NEAR(end(kV), kSpeed, 0.01);
    EXPECT_NEAR(end(kYawRate), yaw_rate, 0.001);
    EXPECT_NEAR(wrap_angle(end(kYaw) - start(kYaw) - yaw_rate), 0.0, 0.005);
    // The chord of the arc that the car drives in one second.
    const double chord = 2.0 * kSpeed / yaw_rate * std::sin(yaw_rate / 2.0);
    const double direction = start(kYaw) + yaw_rate / 2.0;
    EXPECT_NEAR(end(kX) - start(kX), chord * std::cos(direction), 0.1);
    EXPECT_NEAR(end(kY) - start(kY), chord * std::sin(direction), 0.1);
  }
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

constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
constexpr double kInf = std::numeric_limits<double>::infinity();

TEST(EkfCore, RefusesAFilterParameterThatIsNotFiniteOrTooSmall)
{
  const EkfConfig good{.wheel_radius = 0.25};
  EXPECT_NO_THROW(EkfCore(good, 0));
  const auto refuses = [&good](double EkfConfig::*field, double value) {
    EkfConfig config = good;
    config.*field = value;
    EXPECT_THROW(EkfCore(config, 0), std::invalid_argument) << value;
  };
  for (const auto sigma : {&EkfConfig::sigma_accel, &EkfConfig::sigma_yaw_accel}) {
    for (const double value : {kNan, kInf, -1.0}) {
      refuses(sigma, value);
    }
    // A process without noise is a model that is exact.
    EkfConfig config = good;
    config.*sigma = 0.0;
    EXPECT_NO_THROW(EkfCore(config, 0));
  }
  for (const auto variance : {&EkfConfig::speed_variance, &EkfConfig::yaw_rate_variance}) {
    for (const double value : {kNan, kInf, -0.01, 0.0}) {
      refuses(variance, value);
    }
  }
  for (const auto start : {&EkfConfig::init_x, &EkfConfig::init_y, &EkfConfig::init_yaw}) {
    for (const double value : {kNan, kInf, -kInf}) {
      refuses(start, value);
    }
  }
}

// Why the core refuses a variance of 0: the first correction makes the state
// exact, and the second one divides zero by zero.
TEST(VehicleEkf, ASecondCorrectionWithoutNoiseGivesNan)
{
  VehicleEkf filter;
  filter.update_speed(3.0, 0.0);
  EXPECT_TRUE(filter.state().allFinite());
  filter.update_speed(3.0, 0.0);
  EXPECT_FALSE(filter.state().allFinite());
}

TEST(EkfCore, DropsASampleThatIsNotFiniteAndKeepsItsState)
{
  for (const double bad : {kNan, kInf, -kInf}) {
    SCOPED_TRACE(bad);
    EkfCore core = core_at_speed(5.0);
    EkfCore clean = core_at_speed(5.0);
    core.imu(bad, 0.5);
    core.imu(9.0, bad);
    core.imu(bad, bad);
    core.wheels(bad, 20.0);
    core.wheels(20.0, bad);
    EXPECT_EQ(core.state(), clean.state());
    EXPECT_EQ(core.covariance(), clean.covariance());
    // Also the acceleration of the last good sample stays, and good samples count again.
    for (int i = 1; i <= 50; ++i) {
      for (EkfCore * each : {&core, &clean}) {
        each->tick(4'000'000'000LL + i * 20'000'000LL);
        each->imu(0.3, 0.4);
        each->wheels(21.0, 22.0);
      }
    }
    EXPECT_TRUE(core.state().allFinite());
    EXPECT_EQ(core.state(), clean.state());
    EXPECT_EQ(core.covariance(), clean.covariance());
  }
  // Two finite rates whose sum is not finite.
  EkfCore core = core_at_speed(5.0);
  const auto state = core.state();
  core.wheels(std::numeric_limits<double>::max(), std::numeric_limits<double>::max());
  EXPECT_EQ(core.state(), state);
}

TEST(EkfCore, AfterAStartPoseThatIsNotFiniteTheNextGoodOneCounts)
{
  EkfCore core({.wheel_radius = 0.25, .await_initial_pose = true}, 0);
  for (const double bad : {kNan, kInf, -kInf}) {
    SCOPED_TRACE(bad);
    EXPECT_FALSE(core.seed_pose(bad, -2.0, 0.5));
    EXPECT_FALSE(core.seed_pose(4.0, bad, 0.5));
    EXPECT_FALSE(core.seed_pose(4.0, -2.0, bad));
    EXPECT_FALSE(core.tick(1'000'000).has_value());
  }
  EXPECT_TRUE(core.seed_pose(4.0, -2.0, 0.5));
  const auto estimate = core.tick(2'000'000).value_or(EkfEstimate{});
  EXPECT_DOUBLE_EQ(estimate.x, 4.0);
  EXPECT_DOUBLE_EQ(estimate.y, -2.0);
  EXPECT_DOUBLE_EQ(estimate.yaw, 0.5);
}

// The README tells the crew about this one. The wheel speed on the car has no
// sign, so a push backward looks like a drive forward to the filter.
TEST(EkfCore, APushBackwardMovesThePoseForward)
{
  EkfCore core({.wheel_radius = 0.25}, 0);
  for (int i = 1; i <= 700; ++i) {
    // The push speeds up from 1 s to 2 s, stays at 1 m/s and slows down from 6 s to 7 s.
    const double t = 0.01 * i;
    const double speed = std::clamp(std::min(t - 1.0, 7.0 - t), 0.0, 1.0);
    double accel = 0.0;
    if (speed > 0.0 && speed < 1.0) {
      accel = t < 2.0 ? -1.0 : 1.0;
    }
    core.imu(accel, 0.0);
    core.wheels(speed / 0.25, speed / 0.25);
    core.tick(i * 10'000'000LL);
  }
  // The car is 5 m behind its start, and the pose is as far in front of it.
  EXPECT_NEAR(core.state()(kX), 5.0, 0.3);
  EXPECT_NEAR(core.state()(kYaw), 0.0, 1e-9);
}

}  // namespace
}  // namespace lhr_state_estimation
