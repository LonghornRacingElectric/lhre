#include <gtest/gtest.h>

#include <Eigen/Geometry>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <functional>
#include <limits>
#include <numbers>
#include <random>
#include <span>
#include <utility>
#include <vector>

#include "lhr_lidar_cone_detector/detector.hpp"
#include "lhr_lidar_cone_detector/ground_relief.hpp"

using lhr_lidar_cone_detector::CarBox;
using lhr_lidar_cone_detector::DetectorConfig;
using lhr_lidar_cone_detector::DetectorCore;
using lhr_lidar_cone_detector::GroundFitReason;
using lhr_lidar_cone_detector::GroundRelief;
using Point = std::array<double, 3>;
using Profile = std::function<double(double, double)>;

namespace
{
// x > 0 and x < 0 at once: no point is on this car.
constexpr CarBox kNoCar{0.0, 0.0, 0.0};
constexpr double kSensorHeight = 1.0;

struct Shape
{
  const char * name;
  Profile height;
};

double rise(double x, double from, double slope) { return slope * std::max(x - from, 0.0); }

const std::vector<Shape> kShapes{
  {"flat", [](double, double) { return 0.0; }},
  {"2 % from 5 m", [](double x, double) { return rise(x, 5.0, 0.02); }},
  {"3 % from 5 m", [](double x, double) { return rise(x, 5.0, 0.03); }},
  {"5 % from 5 m", [](double x, double) { return rise(x, 5.0, 0.05); }},
  {"2 % from 10 m", [](double x, double) { return rise(x, 10.0, 0.02); }},
  {"3 % from 10 m", [](double x, double) { return rise(x, 10.0, 0.03); }},
  {"5 % from 10 m", [](double x, double) { return rise(x, 10.0, 0.05); }},
  {"5 % down from 5 m", [](double x, double) { return rise(x, 5.0, -0.05); }},
  {"crest", [](double x, double) { return x > 0.0 ? -0.0015 * x * x : 0.0; }},
  {"dip", [](double x, double) { return rise(x, 5.0, -0.05) + rise(x, 10.0, 0.1); }},
  {"side slope", [](double, double y) { return rise(y, 3.0, 0.05); }},
  {"crown", [](double, double y) { return -0.02 * std::abs(y); }},
};

// Returns on rings about the sensor. The rings are farther apart far away, as those of a LiDAR.
std::vector<Point> ground(const Profile & height, double last_ring = 20.0)
{
  std::vector<Point> out;
  for (double radius = 1.5; radius < last_ring; radius *= 1.08) {
    for (int step = 0; step < 120; ++step) {
      const double angle = step * std::numbers::pi / 60.0;
      const double x = radius * std::cos(angle);
      const double y = radius * std::sin(angle);
      out.push_back({x, y, height(x, y)});
    }
  }
  return out;
}

// Returns on the front of a small cone.
void add_cone(std::vector<Point> & points, double x, double y, double base)
{
  for (int row = 0; row < 8; ++row) {
    for (const double side : {-0.05, 0.0, 0.05}) {
      points.push_back({x - 0.05, y + side, base + 0.04 + 0.035 * row});
    }
  }
}

GroundRelief fit(
  const std::vector<Point> & points, const CarBox & car = kNoCar, double sensor_x = 0.0,
  double sensor_y = 0.0)
{
  std::vector<double> heights;
  heights.reserve(points.size());
  for (const Point & point : points) {
    heights.push_back(point[2]);
  }
  GroundRelief relief;
  relief.fit(points, heights, sensor_x, sensor_y, car);
  return relief;
}

// The parameters of the Gazebo launch: one return can make a cone.
DetectorConfig one_return_cones()
{
  DetectorConfig config;
  config.ground_z_min = 0.15;
  config.ground_z_max = 1.05;
  config.min_cluster_points = 1;
  config.max_cluster_points = 50;
  config.cluster_radius = 0.5;
  config.dedup_radius = 1.5;
  config.stack_window_sec = 0.0;
  config.classify_sides = false;
  return config;
}

void scan(
  DetectorCore & core, const std::vector<Point> & base, int count,
  const Eigen::Isometry3d & base_to_map = Eigen::Isometry3d::Identity())
{
  Eigen::Isometry3d mount = Eigen::Isometry3d::Identity();
  mount.translation().z() = kSensorHeight;
  std::vector<float> xyz;
  for (const Point & point : base) {
    xyz.push_back(static_cast<float>(point[0]));
    xyz.push_back(static_cast<float>(point[1]));
    xyz.push_back(static_cast<float>(point[2] - kSensorHeight));
  }
  for (int i = 0; i < count; ++i) {
    const std::int64_t stamp_ns = core.last_scan_ns.value_or(0) + 100'000'000;
    core.process(xyz, stamp_ns, mount, base_to_map);
  }
}

bool has_cone(const DetectorCore & core, double x, double y)
{
  return std::any_of(core.cone_map.begin(), core.cone_map.end(), [x, y](const auto & cone) {
    return std::hypot(cone[0] - x, cone[1] - y) < 0.3;
  });
}
}  // namespace

TEST(GroundRelief, FollowsEachShapeOfTheGround)
{
  for (const auto & [name, height] : kShapes) {
    SCOPED_TRACE(name);
    const auto relief = fit(ground(height));
    for (double x = -10.0; x <= 18.0; x += 1.0) {
      for (double y = -8.0; y <= 8.0; y += 1.0) {
        if (std::hypot(x, y) > 1.5 && std::hypot(x, y) < 18.0) {
          // Half of the least cut above the ground, which is 0.05 m in the node's defaults. A
          // bend between two knots of the grid is the worst place.
          ASSERT_NEAR(relief.at(x, y), height(x, y), 0.03) << x << ", " << y;
        }
      }
    }
  }
}

TEST(GroundRelief, DoesNotClimbTheConesThatStandOnTheGround)
{
  for (const auto & [name, height] : kShapes) {
    SCOPED_TRACE(name);
    auto points = ground(height);
    for (double x = 4.0; x < 18.0; x += 2.0) {
      add_cone(points, x, 1.75, height(x, 1.75));
      add_cone(points, x, -1.75, height(x, -1.75));
    }
    const auto relief = fit(points);
    for (double x = 4.0; x < 18.0; x += 2.0) {
      EXPECT_NEAR(relief.at(x, 1.75), height(x, 1.75), 0.04) << x;
      EXPECT_NEAR(relief.at(x, -1.75), height(x, -1.75), 0.04) << x;
    }
  }
}

TEST(GroundRelief, FindsTheGroundWhereMostReturnsAreAboveIt)
{
  // From 8 m ahead, cones or grass give most returns. In the first case they are in the squares of
  // the ground returns, and in the second they have two of three squares for themselves.
  for (const bool same_square : {true, false}) {
    SCOPED_TRACE(same_square);
    std::vector<Point> points;
    int index = 0;
    for (double x = -15.75; x < 18.0; x += 0.5) {
      for (double y = -9.75; y < 10.0; y += 0.5) {
        const bool only_above = !same_square && index++ % 3 != 0;
        if (x < 8.0 || !only_above) {
          points.push_back({x, y, 0.0});
        }
        if (x > 8.0 && (same_square || only_above)) {
          points.insert(points.end(), 4, {x + 0.1, y, 0.15});
        }
      }
    }
    const auto relief = fit(points);
    for (double y = -8.0; y <= 8.0; y += 1.0) {
      EXPECT_NEAR(relief.at(13.0, y), 0.0, 0.01) << y;
    }
  }
}

TEST(GroundRelief, NoiseDoesNotPushTheGroundDown)
{
  // Returns in a square of 8 m. Near the car, the sensor's noise of 0.02 m along a steep beam is
  // about 0.012 m of height, and a square of 0.5 m has about 100 returns. The lowest of them is
  // about 0.03 m too low. Farther away it has about one return, with more noise on real asphalt.
  for (const auto & [count, sigma] : {std::pair{25000, 0.012}, std::pair{300, 0.02}}) {
    SCOPED_TRACE(count);
    std::mt19937 random(1);
    std::uniform_real_distribution<double> place(-4.0, 4.0);
    std::normal_distribution<double> noise(0.0, sigma);
    std::vector<Point> points;
    for (int i = 0; i < count; ++i) {
      points.push_back({place(random), place(random), noise(random)});
    }
    const auto relief = fit(points);
    double sum = 0.0;
    for (int i = 0; i < 12; ++i) {
      sum += relief.at(2.5 * std::cos(0.5 * i), 2.5 * std::sin(0.5 * i));
    }
    EXPECT_NEAR(sum / 12.0, 0.0, 0.005);
  }
}

TEST(GroundRelief, GoesOnStraightWhereNoGroundIsSeen)
{
  // Wet or dark ground gives no return far away.
  auto ahead = ground([](double x, double) { return rise(x, 4.0, 0.03); }, 12.0);
  EXPECT_NEAR(fit(ahead).at(16.0, 0.0), 0.36, 0.05);
  const auto aside = ground([](double, double y) { return rise(y, 4.0, 0.03); }, 12.0);
  EXPECT_NEAR(fit(aside).at(0.0, 16.0), 0.36, 0.05);
  // But the cones there do.
  add_cone(ahead, 16.0, 1.75, 0.36);
  EXPECT_NEAR(fit(ahead).at(16.0, 1.75), 0.36, 0.08);
  EXPECT_NEAR(fit(ahead).at(16.0, -1.75), 0.36, 0.08);
}

TEST(GroundRelief, TakesTheGroundAboutTheSensorOnly)
{
  // One return each: the square's lowest, near enough to the plane, off the car and from 1 m.
  const auto seen = [](const Point & point, const CarBox & car = kNoCar) {
    return fit({point}, car, 3.0, 1.0).peak().has_value();
  };
  EXPECT_TRUE(seen({4.0, 1.0, 0.0}));
  EXPECT_FALSE(seen({3.99, 1.0, 0.0}));
  EXPECT_FALSE(seen({4.0, 1.0, 0.0}, {2.0, 5.0, 2.0}));
  EXPECT_TRUE(seen({5.0, 1.0, 0.0}, {2.0, 5.0, 2.0}));
  EXPECT_TRUE(seen({4.0, 2.0, 0.0}, {2.0, 5.0, 2.0}));
  EXPECT_TRUE(seen({22.99, 1.0, 0.0}));
  EXPECT_FALSE(seen({23.0, 1.0, 0.0}));
  EXPECT_TRUE(seen({-17.0, 1.0, 0.0}));
  EXPECT_FALSE(seen({-17.01, 1.0, 0.0}));
  EXPECT_FALSE(seen({3.0, 21.0, 0.0}));
  EXPECT_FALSE(seen({3.0, -19.01, 0.0}));
}

TEST(GroundRelief, LeavesOutWhatIsTooHighOrTooLowForGround)
{
  // 10 m from the sensor, ground is at most 1.1 m from the plane.
  for (const double sign : {-1.0, 1.0}) {
    auto points = ground([](double, double) { return 0.0; });
    for (int i = -20; i <= 20; ++i) {
      points.push_back({10.0 * std::cos(0.01 * i), 10.0 * std::sin(0.01 * i), sign * 1.11});
    }
    EXPECT_NEAR(fit(points).at(10.0, 0.0), 0.0, 1e-9);
  }
  // A lone return shows the limit: it is the only sample, so the ground goes to it.
  EXPECT_GT(fit({{10.0, 0.0, 1.09}}).at(10.0, 0.0), 0.5);
  EXPECT_EQ(fit({{10.0, 0.0, 1.11}}).at(10.0, 0.0), 0.0);
}

TEST(GroundRelief, IsFlatWithoutGround)
{
  GroundRelief relief;
  EXPECT_EQ(relief.at(5.0, 5.0), 0.0);
  EXPECT_FALSE(relief.peak().has_value());
  constexpr double kNan = std::numeric_limits<double>::quiet_NaN();
  relief.fit({}, {}, 0.0, 0.0, kNoCar);
  EXPECT_FALSE(relief.peak().has_value());
  EXPECT_FALSE(fit({{kNan, 1.0, 0.0}, {1.0, kNan, 0.0}, {2.0, 2.0, kNan}}).peak().has_value());
}

TEST(GroundRelief, IsFlatWithReturnsInTooFewCells)
{
  // One return in each cell of 2.5 m, on ground that is 0.1 m high.
  std::vector<Point> points;
  for (int i = 0; i < 11; ++i) {
    points.push_back({3.7 + 2.5 * (i % 4), 2.5 * (i / 4) - 1.3, 0.1});
  }
  // More returns in one of these cells do not count, also when they are in other squares.
  points.push_back({3.0, -2.0, 0.1});
  points.push_back({4.5, -0.5, 0.1});
  const std::vector<double> heights(points.size() + 1, 0.1);
  GroundRelief relief;
  relief.fit(points, std::span(heights).first(points.size()), 0.0, 0.0, kNoCar, 12);
  EXPECT_FALSE(relief.peak().has_value());
  EXPECT_EQ(relief.at(5.0, 0.0), 0.0);
  points.push_back({11.2, 3.7, 0.1});
  relief.fit(points, heights, 0.0, 0.0, kNoCar, 12);
  ASSERT_TRUE(relief.peak().has_value());
  EXPECT_NEAR(relief.at(5.0, 0.0), 0.1, 0.005);
}

TEST(GroundRelief, ForgetsTheLastScan)
{
  const auto height = [](double x, double) { return rise(x, 5.0, 0.05); };
  const auto points = ground(height);
  std::vector<double> heights;
  for (const Point & point : points) {
    heights.push_back(point[2]);
  }
  GroundRelief relief;
  relief.fit(points, heights, 0.0, 0.0, kNoCar);
  const double first = relief.at(15.0, 0.0);
  EXPECT_NEAR(first, 0.5, 0.03);
  const std::vector<double> level(points.size(), 0.0);
  relief.fit(points, level, 0.0, 0.0, kNoCar);
  EXPECT_NEAR(relief.at(15.0, 0.0), 0.0, 1e-9);
  // The same scan gives the same ground, whatever came before it.
  relief.fit(points, heights, 0.0, 0.0, kNoCar);
  EXPECT_EQ(relief.at(15.0, 0.0), first);
  relief.clear();
  EXPECT_EQ(relief.at(15.0, 0.0), 0.0);
  EXPECT_FALSE(relief.peak().has_value());
}

TEST(GroundRelief, PeakIsTheGroundFarthestFromThePlane)
{
  const auto up = fit(ground([](double x, double) { return rise(x, 5.0, 0.05); })).peak();
  ASSERT_TRUE(up.has_value());
  EXPECT_NEAR(up->height, 0.7, 0.05);
  EXPECT_NEAR(up->x, 19.0, 1.0);
  const auto down = fit(ground([](double, double y) { return rise(y, 5.0, -0.05); })).peak();
  ASSERT_TRUE(down.has_value());
  EXPECT_NEAR(down->height, -0.7, 0.05);
  EXPECT_NEAR(down->y, 19.0, 1.0);
  // Nothing on the ground is a peak of the ground.
  auto points = ground([](double, double) { return 0.0; });
  add_cone(points, 8.0, 1.75, 0.0);
  EXPECT_LT(std::abs(fit(points).peak()->height), 0.02);
  // A peak is where the scan sees ground, not at an object behind the last of it.
  auto rising = ground([](double x, double) { return rise(x, 4.0, 0.03); }, 12.0);
  rising.push_back({16.0, 0.0, 1.0});
  EXPECT_LT(fit(rising).peak()->x, 12.0);
}

TEST(DetectorRelief, MapsTheConesOfUnevenGroundAndNotTheGround)
{
  for (const auto & [name, height] : kShapes) {
    SCOPED_TRACE(name);
    auto points = ground(height);
    std::vector<Point> cones;
    for (double x = 4.0; x < 18.0; x += 3.0) {
      cones.push_back({x, 1.75, height(x, 1.75)});
      cones.push_back({x, -1.75, height(x, -1.75)});
    }
    for (const Point & cone : cones) {
      add_cone(points, cone[0], cone[1], cone[2]);
    }
    for (const auto & config : {one_return_cones(), DetectorConfig{}}) {
      SCOPED_TRACE(config.min_cluster_points);
      auto settings = config;
      settings.classify_sides = false;
      DetectorCore core(settings);
      // More scans than a place that the scans show empty stays in the map.
      scan(core, points, 25);
      EXPECT_EQ(core.cone_map.size(), cones.size());
      for (const Point & cone : cones) {
        EXPECT_TRUE(has_cone(core, cone[0], cone[1])) << cone[0] << ", " << cone[1];
      }
    }
  }
}

TEST(DetectorRelief, ConeThatIsGoneLeavesTheMapOnARise)
{
  // The car is not at the origin of the map, and it looks along the map's y axis.
  Eigen::Isometry3d car = Eigen::Isometry3d::Identity();
  car.translation() = Eigen::Vector3d(-40.0, 25.0, 0.0);
  car.rotate(Eigen::AngleAxisd(std::numbers::pi / 2.0, Eigen::Vector3d::UnitZ()));
  const auto height = [](double x, double) { return rise(x, 4.0, 0.05); };
  auto with_cone = ground(height);
  add_cone(with_cone, 10.0, 1.75, height(10.0, 1.75));
  DetectorCore core(one_return_cones());
  scan(core, with_cone, 3, car);
  ASSERT_TRUE(has_cone(core, -41.75, 35.0));
  // The beam to this return is 0.13 m above the ground at the place.
  auto without = ground(height);
  without.push_back({11.62, 2.03, height(11.62, 0.0)});
  scan(core, without, 30, car);
  EXPECT_FALSE(has_cone(core, -41.75, 35.0));
}

TEST(DetectorRelief, BeamsStartAtTheSensorsHeightAboveTheGround)
{
  // The body is 0.1 m low, so the sensor is 0.9 m above the ground and not 1 m.
  const auto height = [](double, double) { return 0.1; };
  auto with_cone = ground(height);
  add_cone(with_cone, 10.0, 1.75, 0.1);
  DetectorCore core(one_return_cones());
  scan(core, with_cone, 3);
  ASSERT_TRUE(has_cone(core, 10.0, 1.75));
  // The beam to this return is 0.19 m above the ground at the place. From 1 m it would be at
  // 0.21 m, which is above a small cone's part that always gives returns.
  auto without = ground(height);
  without.push_back({12.68, 2.22, 0.1});
  scan(core, without, 30);
  EXPECT_FALSE(has_cone(core, 10.0, 1.75));
}

TEST(DetectorRelief, RejectedFitForgetsTheRelief)
{
  DetectorCore core(one_return_cones());
  scan(core, ground([](double x, double) { return rise(x, 5.0, 0.05); }), 1);
  ASSERT_TRUE(core.last_relief.has_value());
  // Too few returns for a plane and for a relief. The ground is then at 0 m, not on the last rise.
  std::vector<Point> points;
  add_cone(points, 15.0, 1.75, 0.0);
  scan(core, points, 1);
  EXPECT_EQ(core.last_ground->reason, GroundFitReason::too_few_points);
  EXPECT_FALSE(core.last_relief.has_value());
  EXPECT_EQ(core.last_scan->positions.size(), 1U);
}

TEST(DetectorRelief, BandHasNoRelief)
{
  auto config = one_return_cones();
  config.ground_model = "band";
  DetectorCore core(config);
  scan(core, ground([](double x, double) { return rise(x, 5.0, 0.05); }), 3);
  EXPECT_FALSE(core.last_relief.has_value());
  // The band has no ground to follow, so the rise makes false cones. This shows that the rises
  // of these tests are high enough.
  EXPECT_FALSE(core.cone_map.empty());
}
