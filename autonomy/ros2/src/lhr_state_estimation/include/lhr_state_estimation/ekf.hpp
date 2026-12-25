// The planar extended Kalman filter (EKF) and its sensor updates, without ROS.
//
// The state is [x, y, yaw, v, yaw_rate]. The IMU's longitudinal acceleration
// drives the prediction. The gyro and the rear wheel speeds correct it.
// Nothing measures the absolute position yet. So the position is dead
// reckoned, and its covariance grows without bound until GNSS is added.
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

// An angle wrapped into [-pi, pi).
double wrap_angle(double angle);
// The body's longitudinal speed (m/s), from the mean of the rear wheel rates.
// Only the rear wheels count: they do not steer, so they roll along the body's
// x axis and no steering angle enters. The sensor message still has all four
// wheels, because the car reports four (USM, one CAN frame for each corner)
// and slip detection will need them.
double body_speed(double rear_left_rad_s, double rear_right_rad_s, double wheel_radius_m);

// The five-state filter.
//
// It does not estimate the gyro bias yet. Two measurements can find the bias
// without GNSS: the yaw rate from the difference of the rear wheel speeds, and
// a zero rate at standstill. Add slip and standstill checks before a bias
// state.
class VehicleEkf
{
public:
  using State = Eigen::Matrix<double, kStateDim, 1>;
  using Covariance = Eigen::Matrix<double, kStateDim, kStateDim>;

  explicit VehicleEkf(double sigma_accel = 1.0, double sigma_yaw_accel = 1.0);

  // Set the pose again and put both velocity states at zero.
  void reset(double x = 0.0, double y = 0.0, double yaw = 0.0);
  // Move the state forward by dt seconds. A dt of zero or less does nothing.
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

// The limit that ekf_node gives to EkfConfig::max_interval_s. safety_node trips
// ODOM_STALE after 0.25 s without odometry or without a tick of its own. So a
// refused interval always comes with a fault, also when the whole computer stood
// still. An interval under the limit is a late tick, and the car did drive it.
inline constexpr double kMaxIntervalS = 0.5;

// The process terms (sigma_accel in m/s^2, sigma_yaw_accel in rad/s^2) say how
// well the model holds between corrections: a larger one trusts it less. The
// measurement terms are the sensors' variances, in (m/s)^2 and (rad/s)^2.
struct EkfConfig
{
  double sigma_accel = 1.0;
  double sigma_yaw_accel = 1.0;
  double speed_variance = 0.01;
  double yaw_rate_variance = 0.0004;
  // The caller supplies the vehicle's wheel radius in metres.
  double wheel_radius = std::numeric_limits<double>::quiet_NaN();
  // The start pose. With await_initial_pose, the first seed_pose replaces it.
  double init_x = 0.0;
  double init_y = 0.0;
  double init_yaw = 0.0;
  bool await_initial_pose = false;
  // The longest interval (s) that one tick predicts over. The default has no
  // limit.
  double max_interval_s = std::numeric_limits<double>::infinity();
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

// Corrects the filter when a sensor message arrives, and predicts on the
// publication clock. Prediction does not wait for the IMU, so a sensor that
// stops makes the estimate worse but does not freeze it.
class EkfCore
{
public:
  // Throws std::invalid_argument for a config that the filter cannot run with.
  EkfCore(EkfConfig config, std::int64_t start_ns);

  // Take the start pose. Returns false if the core has one or needs none, and
  // for a pose that is not finite. The core then waits for the next pose.
  bool seed_pose(double x, double y, double yaw);
  // A value that is not finite would stay in the state for good. So these two
  // drop a sample that has one, and the state does not change.
  void imu(double accel_x, double yaw_rate);
  void wheels(double rear_left_rad_s, double rear_right_rad_s);
  // Predict to stamp_ns. Returns nothing while the core waits for its pose.
  // An interval that is negative or over max_interval_s is not the car's
  // motion: the clock jumped, or the node stood still. Such a tick keeps the
  // whole state, and the next interval starts at stamp_ns.
  std::optional<EkfEstimate> tick(std::int64_t stamp_ns);
  // Whether the last tick refused its interval.
  bool interval_refused() const { return interval_refused_; }

  const VehicleEkf::State & state() const { return filter_.state(); }
  const VehicleEkf::Covariance & covariance() const { return filter_.covariance(); }

private:
  EkfConfig config_;
  VehicleEkf filter_;
  std::int64_t last_predict_ns_;
  double accel_x_ = 0.0;
  bool awaiting_init_;
  bool interval_refused_ = false;
};

}  // namespace lhr_state_estimation
