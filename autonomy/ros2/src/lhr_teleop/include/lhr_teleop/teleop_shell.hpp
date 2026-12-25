// teleop_bridge: topics, parameters and the timer around TeleopCore (ADR-020).
#pragma once

#include <ackermann_msgs/msg/ackermann_drive_stamped.hpp>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <std_msgs/msg/bool.hpp>
#include <std_msgs/msg/string.hpp>
#include <vector>

#include "lhr_cpp/fixed_parameters.hpp"
#include "lhr_cpp/node_clock.hpp"
#include "lhr_cpp/publisher_watch.hpp"
#include "lhr_teleop/teleop.hpp"

namespace lhr_teleop
{

class TeleopShell : public rclcpp::Node
{
public:
  // A test gives its own clock in place of the steady clock (lhr_cpp/node_clock.hpp).
  explicit TeleopShell(
    const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock = nullptr);

  [[nodiscard]] const TeleopConfig & config() const { return core_.config(); }

private:
  void on_timer();

  lhr_cpp::NodeClock clock_;
  lhr_cpp::FixedParameters fixed_parameters_{*this};
  TeleopCore core_;
  TeleopState logged_state_ = TeleopState::IDLE;
  rclcpp::Publisher<ackermann_msgs::msg::AckermannDriveStamped>::SharedPtr cmd_pub_;
  rclcpp::Publisher<std_msgs::msg::Bool>::SharedPtr ready_pub_;
  rclcpp::Publisher<std_msgs::msg::String>::SharedPtr state_pub_;
  lhr_cpp::PublisherWatch publisher_watch_{*this};
  std::vector<rclcpp::SubscriptionBase::SharedPtr> subscriptions_;
  rclcpp::TimerBase::SharedPtr timer_;
};

}  // namespace lhr_teleop
