#include "lhr_state_estimation/ekf.hpp"

#include <cmath>
#include <numbers>
#include <stdexcept>
#include <string>
#include <utility>

namespace lhr_state_estimation
{

double wrap_angle(double angle)
{
  constexpr double kPi = std::numbers::pi;
  constexpr double kFullTurn = 2.0 * kPi;
  double wrapped = std::fmod(angle + kPi, kFullTurn);
  if (wrapped < 0.0) {
    wrapped += kFullTurn;
  }
  return wrapped - kPi;
}

double body_speed(double rear_left_rad_s, double rear_right_rad_s, double wheel_radius_m)
{
  return 0.5 * (rear_left_rad_s + rear_right_rad_s) * wheel_radius_m;
}

VehicleEkf::VehicleEkf(double sigma_accel, double sigma_yaw_accel)
: process_variance_(sigma_accel * sigma_accel, sigma_yaw_accel * sigma_yaw_accel)
{
  reset();
}

void VehicleEkf::reset(double x, double y, double yaw)
{
  state_ << x, y, wrap_angle(yaw), 0.0, 0.0;
  const State initial_variance{1.0, 1.0, 0.1, 0.1, 0.1};
  covariance_ = initial_variance.asDiagonal();
}

void VehicleEkf::predict(double dt, double accel_x)
{
  if (dt <= 0.0) {
    return;
  }

  const double yaw = state_(kYaw);
  const double v = state_(kV);
  const double cos_yaw = std::cos(yaw);
  const double sin_yaw = std::sin(yaw);

  state_(kX) += v * cos_yaw * dt;
  state_(kY) += v * sin_yaw * dt;
  state_(kYaw) = wrap_angle(yaw + state_(kYawRate) * dt);
  state_(kV) += accel_x * dt;

  Covariance transition = Covariance::Identity();
  transition(kX, kYaw) = -v * sin_yaw * dt;
  transition(kX, kV) = cos_yaw * dt;
  transition(kY, kYaw) = v * cos_yaw * dt;
  transition(kY, kV) = sin_yaw * dt;
  transition(kYaw, kYawRate) = dt;

  // White acceleration noise, mapped into every state that it moves over dt.
  using NoiseMap = Eigen::Matrix<double, kStateDim, 2>;
  NoiseMap noise_map = NoiseMap::Zero();
  noise_map(kX, 0) = 0.5 * cos_yaw * dt * dt;
  noise_map(kY, 0) = 0.5 * sin_yaw * dt * dt;
  noise_map(kV, 0) = dt;
  noise_map(kYaw, 1) = 0.5 * dt * dt;
  noise_map(kYawRate, 1) = dt;
  covariance_ = (transition * covariance_ * transition.transpose() +
                 noise_map * process_variance_.asDiagonal() * noise_map.transpose())
                  .eval();
}

void VehicleEkf::update_speed(double speed, double variance) { update_scalar(kV, speed, variance); }

void VehicleEkf::update_yaw_rate(double yaw_rate, double variance)
{
  update_scalar(kYawRate, yaw_rate, variance);
}

void VehicleEkf::update_scalar(Eigen::Index index, double measurement, double variance)
{
  State selector = State::Zero();
  selector(index) = 1.0;
  const State cross_covariance = covariance_ * selector;
  const double innovation_variance = selector.dot(cross_covariance) + variance;
  const State gain = cross_covariance / innovation_variance;

  state_ += gain * (measurement - state_(index));
  state_(kYaw) = wrap_angle(state_(kYaw));

  // The Joseph form keeps the covariance symmetric and positive definite, also
  // with rounding errors and bad tuning.
  const Covariance residual = Covariance::Identity() - gain * selector.transpose();
  const Covariance corrected =
    residual * covariance_ * residual.transpose() + gain * gain.transpose() * variance;
  covariance_ = 0.5 * (corrected + corrected.transpose());
}

EkfCore::EkfCore(EkfConfig config, std::int64_t start_ns)
: config_(config),
  filter_(config.sigma_accel, config.sigma_yaw_accel),
  last_predict_ns_(start_ns),
  awaiting_init_(config.await_initial_pose)
{
  if (!std::isfinite(config.wheel_radius) || config.wheel_radius <= 0.0) {
    throw std::invalid_argument("Set wheel_radius to a finite positive radius in metres.");
  }
  for (const auto & [name, sigma] :
       {std::pair{"sigma_accel", config.sigma_accel},
        std::pair{"sigma_yaw_accel", config.sigma_yaw_accel}}) {
    if (!std::isfinite(sigma) || sigma < 0.0) {
      throw std::invalid_argument(std::string("Set ") + name + " to a finite value of 0 or more.");
    }
  }
  // With a variance of 0, two corrections with no prediction between them divide
  // zero by zero.
  for (const auto & [name, variance] :
       {std::pair{"speed_variance", config.speed_variance},
        std::pair{"yaw_rate_variance", config.yaw_rate_variance}}) {
    if (!std::isfinite(variance) || variance <= 0.0) {
      throw std::invalid_argument(std::string("Set ") + name + " to a finite value above 0.");
    }
  }
  for (const auto & [name, start] :
       {std::pair{"init_x", config.init_x}, std::pair{"init_y", config.init_y},
        std::pair{"init_yaw", config.init_yaw}}) {
    if (!std::isfinite(start)) {
      throw std::invalid_argument(std::string("Set ") + name + " to a finite value.");
    }
  }
  filter_.reset(config.init_x, config.init_y, config.init_yaw);
}

bool EkfCore::seed_pose(double x, double y, double yaw)
{
  if (!awaiting_init_ || !std::isfinite(x) || !std::isfinite(y) || !std::isfinite(yaw)) {
    return false;
  }
  filter_.reset(x, y, yaw);
  awaiting_init_ = false;
  return true;
}

void EkfCore::imu(double accel_x, double yaw_rate)
{
  if (!std::isfinite(accel_x) || !std::isfinite(yaw_rate)) {
    return;
  }
  accel_x_ = accel_x;
  filter_.update_yaw_rate(yaw_rate, config_.yaw_rate_variance);
}

void EkfCore::wheels(double rear_left_rad_s, double rear_right_rad_s)
{
  const double speed = body_speed(rear_left_rad_s, rear_right_rad_s, config_.wheel_radius);
  if (std::isfinite(speed)) {
    filter_.update_speed(speed, config_.speed_variance);
  }
}

std::optional<EkfEstimate> EkfCore::tick(std::int64_t stamp_ns)
{
  // Measure the next interval from this tick, also after a refused one.
  const auto elapsed_ns =
    stamp_ns > last_predict_ns_
      ? static_cast<std::uint64_t>(stamp_ns) - static_cast<std::uint64_t>(last_predict_ns_)
      : 0;
  const double interval_s = static_cast<double>(elapsed_ns) * 1e-9;
  interval_refused_ = stamp_ns < last_predict_ns_ || interval_s > config_.max_interval_s;
  last_predict_ns_ = stamp_ns;
  if (awaiting_init_) {
    return std::nullopt;
  }

  if (!interval_refused_) {
    filter_.predict(interval_s, accel_x_);
  }
  const auto & state = filter_.state();
  const auto & covariance = filter_.covariance();
  return EkfEstimate{
    .x = state(kX),
    .y = state(kY),
    .yaw = state(kYaw),
    .v = state(kV),
    .yaw_rate = state(kYawRate),
    .variance = {
      covariance(kX, kX), covariance(kY, kY), covariance(kYaw, kYaw), covariance(kV, kV),
      covariance(kYawRate, kYawRate)}};
}

}  // namespace lhr_state_estimation
