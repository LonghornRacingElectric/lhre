// Planar extended Kalman filter and sensor update logic.
#pragma once

#include <Eigen/Core>
#include <array>
#include <cstdint>
#include <limits>
#include <optional>

namespace lhr_state_estimation
{

inline constexpr Eigen::Index kX = 0;
inline constexpr Eigen::Index kY = 1;
inline constexpr Eigen::Index kYaw = 2;
inline constexpr Eigen::Index kV = 3;
inline constexpr Eigen::Index kYawRate = 4;
inline constexpr Eigen::Index kStateDim = 5;

double wrap_angle(double angle);
double body_speed(double rear_left_rad_s, double rear_right_rad_s, double wheel_radius_m);

class VehicleEkf
{
public:
  using State = Eigen::Matrix<double, kStateDim, 1>;
  using Covariance = Eigen::Matrix<double, kStateDim, kStateDim>;

  explicit VehicleEkf(double sigma_accel = 1.0, double sigma_yaw_accel = 1.0);

  void reset(double x = 0.0, double y = 0.0, double yaw = 0.0);
  void predict(double dt, double accel_x = 0.0);
  void update_speed(double speed, double variance);
  void update_yaw_rate(double yaw_rate, double variance);

  const State & state() const { return state_; }
  const Covariance & covariance() const { return covariance_; }

private:
  void update_scalar(Eigen::Index index, double measurement, double variance);

  Eigen::Vector2d process_variance_;
  State state_;
  Covariance covariance_;
};

struct EkfConfig
{
  double sigma_accel = 1.0;
  double sigma_yaw_accel = 1.0;
  double speed_variance = 0.01;
  double yaw_rate_variance = 0.0004;
  // The caller supplies the vehicle's wheel radius in metres.
  double wheel_radius = std::numeric_limits<double>::quiet_NaN();
  double init_x = 0.0;
  double init_y = 0.0;
  double init_yaw = 0.0;
  bool await_initial_pose = false;
};

struct EkfEstimate
{
  double x;
  double y;
  double yaw;
  double v;
  double yaw_rate;
  // One entry per state in the order above.
  std::array<double, kStateDim> variance;
};

class EkfCore
{
public:
  EkfCore(EkfConfig config, std::int64_t start_ns);

  bool seed_pose(double x, double y, double yaw);
  void imu(double accel_x, double yaw_rate);
  void wheels(double rear_left_rad_s, double rear_right_rad_s);
  std::optional<EkfEstimate> tick(std::int64_t stamp_ns);

  const VehicleEkf::State & state() const { return filter_.state(); }
  const VehicleEkf::Covariance & covariance() const { return filter_.covariance(); }

private:
  EkfConfig config_;
  VehicleEkf filter_;
  std::int64_t last_predict_ns_;
  double accel_x_ = 0.0;
  bool awaiting_init_;
};

}  // namespace lhr_state_estimation
