// The warning about a second publisher on a command topic. The publishers and the
// reader share one process, so nothing waits for discovery.
#include <gtest/gtest.h>
#include <rcutils/time.h>
#include <unistd.h>

#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <std_msgs/msg/bool.hpp>
#include <string>
#include <vector>

#include "lhr_cpp/publisher_watch.hpp"

// The watch reads the steady clock through a function of librcutils. The definition in the test
// program replaces it, so a test can move the clock on and does not have to wait.
namespace
{
std::atomic<std::int64_t> skipped_ns{0};
void skip(std::chrono::nanoseconds time) { skipped_ns += time.count(); }
}  // namespace
rcutils_ret_t rcutils_steady_time_now(rcutils_time_point_value_t * now)
{
  *now = std::chrono::nanoseconds(std::chrono::steady_clock::now().time_since_epoch()).count();
  *now += skipped_ns;
  return RCUTILS_RET_OK;
}

namespace lhr_cpp
{
namespace
{

using std_msgs::msg::Bool;

class PublisherWatchTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() { rclcpp::init(0, nullptr); }
  static void TearDownTestSuite() { rclcpp::shutdown(); }

  PublisherWatchTest()
  : reader_(std::make_shared<rclcpp::Node>("reader")),
    writer_(std::make_shared<rclcpp::Node>("writer"))
  {
    executor_.add_node(reader_);
  }

  // Another run of this test on this machine must not add a publisher.
  static std::string topic(const std::string & name)
  {
    return "/watch_" + std::to_string(getpid()) + name;
  }

  rclcpp::Publisher<Bool>::SharedPtr publisher(const std::string & name) const
  {
    return writer_->create_publisher<Bool>(topic(name), 10);
  }

  rclcpp::Subscription<Bool>::SharedPtr watched(
    PublisherWatch & watch, const std::string & name, std::size_t expected = 1)
  {
    return reader_->create_subscription<Bool>(
      topic(name), 10, [](const Bool &) {}, watch.watch(topic(name), expected));
  }

  // What the reader logs while it handles its events.
  std::string log()
  {
    testing::internal::CaptureStderr();
    executor_.spin_all(std::chrono::nanoseconds{0});
    return testing::internal::GetCapturedStderr();
  }

  // Does something each second for 35 s, and returns the seconds that have a warning.
  std::vector<int> warned_in_35_s(const std::function<void()> & each_second)
  {
    std::vector<int> warned;
    for (int time_s = 1; time_s <= 35; ++time_s) {
      skip(std::chrono::seconds{1});
      each_second();
      if (!log().empty()) {
        warned.push_back(time_s);
      }
    }
    return warned;
  }

  rclcpp::Node::SharedPtr reader_;
  rclcpp::Node::SharedPtr writer_;
  rclcpp::executors::SingleThreadedExecutor executor_;
};

TEST_F(PublisherWatchTest, WarnsForASecondPublisherAndNotForOne)
{
  PublisherWatch watch(*reader_);
  const auto subscription = watched(watch, "/go");
  EXPECT_EQ(log(), "");
  const auto first = publisher("/go");
  EXPECT_EQ(log(), "");
  const auto second = publisher("/go");
  const auto warning = log();
  EXPECT_NE(warning.find("[WARN]"), std::string::npos) << warning;
  EXPECT_NE(warning.find(topic("/go") + " has 2 publishers (writer, writer)"), std::string::npos)
    << warning;
}

TEST_F(PublisherWatchTest, WarnsOnlyAboveTheExpectedNumber)
{
  PublisherWatch watch(*reader_);
  const auto subscription = watched(watch, "/cmd", 2);
  const auto first = publisher("/cmd");
  const auto second = publisher("/cmd");
  EXPECT_EQ(log(), "");
  const auto third = publisher("/cmd");
  const auto warning = log();
  EXPECT_NE(warning.find("has 3 publishers"), std::string::npos) << warning;
  EXPECT_NE(warning.find("It must have 2."), std::string::npos) << warning;
}

TEST_F(PublisherWatchTest, RepeatsEachTenSecondsWhileTheSecondPublisherStays)
{
  PublisherWatch watch(*reader_);
  const auto subscription = watched(watch, "/go");
  const auto first = publisher("/go");
  EXPECT_EQ(log(), "");
  // The 10 s count from the first warning, not from the start of the node.
  skip(std::chrono::seconds{5});
  const auto second = publisher("/go");
  EXPECT_NE(log(), "");
  EXPECT_EQ(warned_in_35_s([] {}), (std::vector<int>{10, 20, 30}));
}

TEST_F(PublisherWatchTest, APublisherThatComesAndGoesDoesNotFillTheLog)
{
  PublisherWatch watch(*reader_);
  const auto subscription = watched(watch, "/go");
  const auto first = publisher("/go");
  const auto second = publisher("/go");
  EXPECT_NE(log(), "");
  EXPECT_EQ(warned_in_35_s([this] { publisher("/go").reset(); }), (std::vector<int>{10, 20, 30}));
}

TEST_F(PublisherWatchTest, StopsWhenOnePublisherRemains)
{
  PublisherWatch watch(*reader_);
  const auto subscription = watched(watch, "/go");
  const auto first = publisher("/go");
  auto second = publisher("/go");
  EXPECT_NE(log(), "");
  second.reset();
  EXPECT_EQ(log(), "");
  skip(std::chrono::seconds{11});
  EXPECT_EQ(log(), "");
}

TEST_F(PublisherWatchTest, OneTopicDoesNotHideAnother)
{
  PublisherWatch watch(*reader_);
  const auto go = watched(watch, "/go");
  const auto reset = watched(watch, "/reset");
  const auto go_1 = publisher("/go");
  const auto reset_1 = publisher("/reset");
  const auto go_2 = publisher("/go");
  const auto warning = log();
  EXPECT_NE(warning.find(topic("/go")), std::string::npos) << warning;
  EXPECT_EQ(warning.find(topic("/reset")), std::string::npos) << warning;
  const auto reset_2 = publisher("/reset");
  EXPECT_NE(log().find(topic("/reset")), std::string::npos);
}

}  // namespace
}  // namespace lhr_cpp
