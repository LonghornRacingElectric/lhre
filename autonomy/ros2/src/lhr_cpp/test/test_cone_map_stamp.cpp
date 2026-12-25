// The stamp of a planner's cone map: which stamp it is, and who gets it. The nodes
// share one process, so nothing waits for discovery.
#include <gtest/gtest.h>

#include <chrono>
#include <cstdint>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <vector>

#include "lhr_cpp/cone_map_stamp.hpp"

namespace lhr_cpp
{
namespace
{

using std_msgs::msg::Header;
using visualization_msgs::msg::Marker;
using visualization_msgs::msg::MarkerArray;

Marker marker(std::int32_t action, std::int32_t sec, std::uint32_t nanosec = 0)
{
  Marker cone;
  cone.action = action;
  cone.header.stamp.sec = sec;
  cone.header.stamp.nanosec = nanosec;
  return cone;
}

TEST(NewestConeStamp, TakesTheNewestAddMarkerOnly)
{
  MarkerArray map;
  EXPECT_FALSE(newest_cone_stamp(map));
  map.markers.push_back(marker(Marker::DELETEALL, 9));
  map.markers.push_back(marker(Marker::DELETE, 9));
  EXPECT_FALSE(newest_cone_stamp(map));
  // In this order, a comparison of only the seconds or only the nanoseconds gives another stamp.
  map.markers.push_back(marker(Marker::ADD, 1, 500000000));
  map.markers.push_back(marker(Marker::ADD, 2, 0));
  map.markers.push_back(marker(Marker::ADD, 2, 250000000));
  map.markers.push_back(marker(Marker::ADD, 1, 750000000));
  const auto newest = newest_cone_stamp(map);
  ASSERT_TRUE(newest);
  EXPECT_EQ(newest->sec, 2);
  EXPECT_EQ(newest->nanosec, 250000000U);
}

TEST(ConeMapStamp, IsLatchedAndZeroForAMapWithoutCones)
{
  setenv("ROS_AUTOMATIC_DISCOVERY_RANGE", "OFF", 1);
  rclcpp::init(0, nullptr);
  {
    const auto options =
      rclcpp::NodeOptions{}.use_global_arguments(false).use_intra_process_comms(true);
    const auto planner = std::make_shared<rclcpp::Node>("planner", options);
    const auto safety = std::make_shared<rclcpp::Node>("safety", options);
    const ConeMapStamp stamp(*planner);
    MarkerArray map;
    map.markers = {marker(Marker::DELETEALL, 7), marker(Marker::ADD, 5, 6)};
    stamp.publish(map);

    // The reader starts after the map, as a safety_node that starts again does.
    std::vector<Header> got;
    const auto subscription = safety->create_subscription<Header>(
      "/lhr/track/centerline/cone_map", rclcpp::QoS(1).reliable().transient_local(),
      [&got](const Header & msg) { got.push_back(msg); });
    rclcpp::executors::SingleThreadedExecutor executor;
    executor.add_node(safety);
    executor.spin_all(std::chrono::nanoseconds{0});
    ASSERT_EQ(got.size(), 1U);
    EXPECT_EQ(got[0].stamp, map.markers[1].header.stamp);

    map.markers.pop_back();
    for (const MarkerArray & empty : {map, MarkerArray{}}) {
      got.clear();
      stamp.publish(empty);
      executor.spin_all(std::chrono::nanoseconds{0});
      ASSERT_EQ(got.size(), 1U);
      EXPECT_EQ(got[0].stamp, builtin_interfaces::msg::Time());
    }
  }
  rclcpp::shutdown();
}

}  // namespace
}  // namespace lhr_cpp
