#include "lhr_cpp/fixed_parameters.hpp"

#include <vector>

namespace lhr_cpp
{

FixedParameters::FixedParameters(rclcpp::Node & node)
{
  // The node keeps only a weak pointer to the callback, so the callback never
  // outlives the node's parameters.
  const auto * current = node.get_node_parameters_interface().get();
  guard_ = node.add_on_set_parameters_callback(
    [current](const std::vector<rclcpp::Parameter> & parameters) {
      rcl_interfaces::msg::SetParametersResult result;
      result.successful = true;
      for (const auto & parameter : parameters) {
        // A declaration comes here too, before the node has the parameter.
        if (
          current->has_parameter(parameter.get_name()) &&
          current->get_parameter(parameter.get_name()) != parameter) {
          result.successful = false;
          result.reason = parameter.get_name() +
                          " has an effect only at the start: restart the node to change it";
        }
      }
      return result;
    });
}

}  // namespace lhr_cpp
