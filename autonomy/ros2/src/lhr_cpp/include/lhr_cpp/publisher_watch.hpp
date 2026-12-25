// Warns when a topic that commands the car has more than one publisher (#612).
#pragma once

#include <cstddef>
#include <memory>
#include <optional>
#include <rclcpp/rclcpp.hpp>
#include <string>
#include <vector>

namespace lhr_cpp
{

// Each command topic of the car has one publisher. A second one is often another
// computer or shell in the car's ROS graph, and the reader obeys both.
//
// This is a warning and not a fault. DDS keeps a killed node for up to 20 s, so a
// node that restarts looks like two publishers and must not stop the car.
class PublisherWatch
{
public:
  explicit PublisherWatch(rclcpp::Node & node);
  ~PublisherWatch() = default;
  // The subscriptions hold a pointer to this object. Destroy them before it.
  PublisherWatch(const PublisherWatch &) = delete;
  PublisherWatch(PublisherWatch &&) = delete;
  PublisherWatch & operator=(const PublisherWatch &) = delete;
  PublisherWatch & operator=(PublisherWatch &&) = delete;

  // Watches the topic of the subscription that you create with these options.
  rclcpp::SubscriptionOptions watch(const std::string & topic);

private:
  struct Topic
  {
    std::string name;
    std::size_t publishers{0};
    std::optional<rclcpp::Time> warned;
  };

  void warn(Topic & topic);

  rclcpp::Node & node_;
  // Limits the warnings on the steady clock, not on sim time.
  rclcpp::Clock steady_clock_{RCL_STEADY_TIME};
  std::vector<std::shared_ptr<Topic>> topics_;
  rclcpp::TimerBase::SharedPtr timer_;
};

}  // namespace lhr_cpp
