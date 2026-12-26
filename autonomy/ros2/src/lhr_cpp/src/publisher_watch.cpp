#include "lhr_cpp/publisher_watch.hpp"

#include <chrono>

namespace lhr_cpp
{
namespace
{

constexpr std::chrono::seconds kRepeat{10};

}  // namespace

PublisherWatch::PublisherWatch(rclcpp::Node & node) : node_(node)
{
  // Repeats the warning while the second publisher stays. With a period of kRepeat, a tick
  // that is a little early would wait for one more period.
  timer_ = node.create_wall_timer(std::chrono::seconds{1}, [this]() {
    for (const auto & topic : topics_) {
      warn(*topic);
    }
  });
}

rclcpp::SubscriptionOptions PublisherWatch::watch(const std::string & topic, std::size_t expected)
{
  const auto watched = topics_.emplace_back(std::make_shared<Topic>());
  watched->name = node_.get_node_topics_interface()->resolve_topic_name(topic);
  watched->expected = expected;
  rclcpp::SubscriptionOptions options;
  // An event and not a poll, because "ros2 topic pub --once" is gone in a moment.
  options.event_callbacks.matched_callback = [this, watched](const rclcpp::MatchedInfo & info) {
    watched->publishers = info.current_count;
    warn(*watched);
  };
  return options;
}

void PublisherWatch::warn(Topic & topic)
{
  const auto now = steady_clock_.now();
  if (topic.publishers <= topic.expected || (topic.warned && now - *topic.warned < kRepeat)) {
    return;
  }
  topic.warned = now;
  std::string nodes;
  for (const auto & publisher : node_.get_publishers_info_by_topic(topic.name)) {
    nodes += (nodes.empty() ? "" : ", ") + publisher.node_name();
  }
  RCLCPP_WARN(
    node_.get_logger(),
    "%s has %zu publishers (%s). It must have %zu. Look for another computer or shell in this ROS "
    "domain.",
    topic.name.c_str(), topic.publishers, nodes.c_str(), topic.expected);
}

}  // namespace lhr_cpp
