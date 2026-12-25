#include "lhr_cpp/node_clock.hpp"

#include <memory>
#include <utility>
#include <vector>

namespace lhr_cpp
{

NodeClock::NodeClock(rclcpp::Node & node, rclcpp::Clock::SharedPtr steady)
: node_base_(node.get_node_base_interface()),
  node_timers_(node.get_node_timers_interface()),
  stamp_clock_(node.get_clock())
{
  const bool sim_time = node.get_parameter("use_sim_time").as_bool();
  if (sim_time) {
    elapsed_clock_ = stamp_clock_;
  } else if (steady) {
    elapsed_clock_ = std::move(steady);
  } else {
    elapsed_clock_ = std::make_shared<rclcpp::Clock>(RCL_STEADY_TIME);
  }
  use_sim_time_guard_ = node.add_on_set_parameters_callback(
    [sim_time](const std::vector<rclcpp::Parameter> & parameters) {
      rcl_interfaces::msg::SetParametersResult result;
      result.successful = true;
      for (const auto & parameter : parameters) {
        if (
          parameter.get_name() == "use_sim_time" &&
          parameter.get_type() == rclcpp::ParameterType::PARAMETER_BOOL &&
          parameter.as_bool() != sim_time) {
          result.successful = false;
          result.reason =
            "use_sim_time sets the clock of the timers: restart the node to change it";
        }
      }
      return result;
    });
}

ClockReading NodeClock::now() const
{
  const rclcpp::Time elapsed = elapsed_clock_->now();
  // One read in sim time, so that the stamp and the elapsed time are equal.
  return {elapsed_clock_ == stamp_clock_ ? elapsed : stamp_clock_->now(), elapsed.nanoseconds()};
}

rclcpp::TimerBase::SharedPtr NodeClock::create_timer(
  std::chrono::nanoseconds period, std::function<void()> callback) const
{
  return rclcpp::create_timer(
    elapsed_clock_, period, std::move(callback), nullptr, node_base_.get(), node_timers_.get());
}

}  // namespace lhr_cpp
