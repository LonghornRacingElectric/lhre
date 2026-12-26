// Teleop, where a person drives through teleop_bridge (#438, #439), and
// inspection, where the car stands on supports (#655): which checks end, which
// ones stay, and the speed cap that this node checks on its own.
#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <ostream>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "lhr_safety/monitors.hpp"

namespace lhr_safety
{

void PrintTo(Fault fault, std::ostream * os) { *os << fault_name(fault); }

namespace
{

constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
constexpr double kInf = std::numeric_limits<double>::infinity();
constexpr SafetyConfig kConfig{.wheelbase_m = 1.5494, .max_speed_mps = 15.0};

// What a car in teleop sends in one tick. The planner and the LiDAR send
// nothing.
struct Car
{
  double command_speed = 1.0;
  double command_angle = 0.0;
  double speed = 1.0;
  double x = 0.0;
  double y = 0.0;
  std::string_view silent = "";
};

class TeleopSafety : public ::testing::Test
{
protected:
  Fault tick(const Car & car = {})
  {
    now += 0.05;
    if (car.silent != "mission") {
      monitor.on_mission(now, armed, armed);
    }
    if (car.silent != "command") {
      monitor.on_command(now, car.command_angle, car.command_speed);
    }
    if (car.silent != "odom") {
      monitor.on_odom(now, car.x, car.y, car.speed, 0.0, 0.0, 0.01, 0.01);
    }
    if (car.silent != "imu") {
      monitor.on_imu(now, 0.0);
    }
    if (car.silent != "wheels") {
      monitor.on_wheels(now);
    }
    if (car.silent != "steering") {
      monitor.on_steering(now, 0.0);
    }
    return monitor.check(now);
  }

  // The fault after 2 s, which is more than each timeout.
  Fault after_2_s(const Car & car = {})
  {
    Fault fault = Fault::NONE;
    for (int i = 0; i < 40; ++i) {
      fault = tick(car);
    }
    return fault;
  }

  void drive()
  {
    monitor.on_selected(mission);
    armed = true;
    ASSERT_EQ(after_2_s(), Fault::NONE);
  }

  SafetyMonitor monitor{kConfig, 0.0};
  std::string_view mission = "teleop";
  double now = 0.0;
  bool armed = false;
};

TEST_F(TeleopSafety, NeedsNoLidarNoMapAndNoPath)
{
  drive();
  // Their messages change nothing, also when they stop again.
  monitor.on_lidar(now, 0.0, false);
  monitor.on_cone_map(now, now);
  monitor.on_path(now);
  EXPECT_EQ(after_2_s(), Fault::NONE);
}

TEST_F(TeleopSafety, KeepsEachOtherCheck)
{
  const std::vector<std::pair<Car, Fault>> cases = {
    {{.silent = "odom"}, Fault::ODOM_STALE},
    {{.silent = "imu"}, Fault::IMU_STALE},
    {{.silent = "wheels"}, Fault::WHEEL_STALE},
    {{.silent = "mission"}, Fault::MISSION_STALE},
    {{.silent = "command"}, Fault::CMD_STALE},
    {{.silent = "steering"}, Fault::STEER_TRACKING},
    // The wheels stay straight. The measured angle counts at each speed.
    {{.command_angle = 0.3}, Fault::STEER_TRACKING},
    {{.command_angle = kNan}, Fault::CMD_INVALID},
    {{.x = kNan}, Fault::EKF_DIVERGED},
    {{.x = 301.0}, Fault::GEOFENCE}};
  for (const auto & [car, fault] : cases) {
    SCOPED_TRACE(std::string(fault_name(fault)));
    monitor = SafetyMonitor(kConfig, now);
    armed = false;
    drive();
    EXPECT_EQ(after_2_s(car), fault);
  }
}

TEST_F(TeleopSafety, TheLastModeBeforeTheStartCounts)
{
  drive();
  // Another mission in the run would need the LiDAR, which is silent.
  monitor.on_selected("autocross");
  EXPECT_EQ(after_2_s(), Fault::NONE);
  EXPECT_EQ(tick({.command_speed = 2.0}), Fault::SPEED_CAP);
  // The next run is not in teleop.
  armed = false;
  monitor.on_mission(now, false, false);
  monitor.on_selected("autocross");
  armed = true;
  EXPECT_EQ(after_2_s(), Fault::LIDAR_STALE);
}

TEST_F(TeleopSafety, NoSelectionInARunSwitchesACheckOff)
{
  armed = true;
  ASSERT_EQ(after_2_s(), Fault::LIDAR_STALE);
  monitor.on_selected("teleop");
  EXPECT_EQ(after_2_s(), Fault::LIDAR_STALE);
}

TEST_F(TeleopSafety, ACommandAboveTheCapTrips)
{
  drive();
  // The message has a 32-bit speed. teleop_bridge sends the cap itself.
  const float cap = 1.4F;
  EXPECT_GT(static_cast<double>(cap), 1.399);
  EXPECT_EQ(tick({.command_speed = static_cast<double>(cap)}), Fault::NONE);
  EXPECT_EQ(tick({.command_speed = 0.0}), Fault::NONE);
  EXPECT_EQ(
    tick({.command_speed = static_cast<double>(std::nextafter(cap, 2.0F))}), Fault::SPEED_CAP);
  EXPECT_EQ(tick({.command_speed = 15.0}), Fault::SPEED_CAP);
  EXPECT_EQ(tick(), Fault::NONE);
  // A speed that is not a number is a bad command, as in each other mission.
  for (const double speed : {kInf, kNan}) {
    EXPECT_EQ(tick({.command_speed = speed}), Fault::CMD_INVALID) << speed;
    EXPECT_EQ(tick(), Fault::NONE);
  }
}

TEST_F(TeleopSafety, ACapThatA32BitNumberRoundsUpIsNoFault)
{
  // 1.3 m/s is 1.29999995 in the message, and 1.1 m/s is 1.10000002.
  for (const double cap : {1.1, 1.3}) {
    SafetyConfig config = kConfig;
    config.teleop_max_speed_mps = cap;
    monitor = SafetyMonitor(config, now);
    armed = false;
    monitor.on_selected("teleop");
    armed = true;
    EXPECT_EQ(
      after_2_s({.command_speed = static_cast<double>(static_cast<float>(cap))}), Fault::NONE)
      << cap;
  }
}

TEST_F(TeleopSafety, ACarFasterThanOneAndAHalfTimesTheCapTrips)
{
  drive();
  const double limit = kConfig.max_speed_factor * kConfig.teleop_max_speed_mps;
  EXPECT_EQ(tick({.speed = limit}), Fault::NONE);
  EXPECT_EQ(tick({.speed = std::nextafter(limit, 3.0)}), Fault::SPEED_CAP);
  EXPECT_EQ(tick(), Fault::NONE);
  EXPECT_EQ(tick({.speed = std::nextafter(-limit, -3.0)}), Fault::SPEED_CAP);
}

// On supports, the car sees no course (DO.1.3).
TEST_F(TeleopSafety, InspectionHasTheSameRulesWithItsOwnCap)
{
  mission = "inspection";
  drive();
  EXPECT_EQ(tick({.command_speed = kInspectionMaxSpeedMps}), Fault::NONE);
  EXPECT_EQ(
    tick({.command_speed = static_cast<double>(std::nextafter(1.0F, 2.0F))}), Fault::SPEED_CAP);
  const double limit = kConfig.max_speed_factor * kInspectionMaxSpeedMps;
  EXPECT_EQ(tick({.speed = limit}), Fault::NONE);
  EXPECT_EQ(tick({.speed = std::nextafter(limit, 3.0)}), Fault::SPEED_CAP);
  // The next mission has no cap, and it needs the LiDAR again.
  armed = false;
  tick();
  monitor.on_selected("autocross");
  armed = true;
  EXPECT_EQ(after_2_s({.command_speed = 12.0, .speed = 12.0}), Fault::LIDAR_STALE);
}

TEST_F(TeleopSafety, OneSampleBetweenTwoTicksCounts)
{
  drive();
  monitor.on_command(now, 0.0, 5.0);
  EXPECT_EQ(tick(), Fault::SPEED_CAP);
  monitor.on_odom(now, 0.0, 0.0, 5.0, 0.0, 0.0, 0.01, 0.01);
  EXPECT_EQ(tick(), Fault::SPEED_CAP);
  EXPECT_EQ(tick(), Fault::NONE);
}

TEST_F(TeleopSafety, AnotherMissionHasNoCap)
{
  armed = true;
  for (int i = 0; i < 40; ++i) {
    now += 0.05;
    monitor.on_lidar(now);
    monitor.on_path(now);
    monitor.on_cone_map(now, now);
    ASSERT_EQ(tick({.command_speed = 12.0, .speed = 12.0}), Fault::NONE);
  }
}

}  // namespace
}  // namespace lhr_safety
