// Shows a test which parameters a running node lets a person change.
#pragma once

#include <cstdint>
#include <rclcpp/rclcpp.hpp>
#include <string>
#include <vector>

namespace lhr_cpp
{

// Another value of the same type.
inline rclcpp::Parameter other_value(const rclcpp::Parameter & parameter)
{
  const auto & name = parameter.get_name();
  switch (parameter.get_type()) {
    case rclcpp::ParameterType::PARAMETER_BOOL:
      return {name, !parameter.as_bool()};
    case rclcpp::ParameterType::PARAMETER_INTEGER:
      return {name, parameter.as_int() + 1};
    case rclcpp::ParameterType::PARAMETER_DOUBLE:
      return {name, parameter.as_double() == 0.5 ? 0.25 : 0.5};
    case rclcpp::ParameterType::PARAMETER_STRING:
      return {name, parameter.as_string() + "x"};
    case rclcpp::ParameterType::PARAMETER_INTEGER_ARRAY: {
      auto values = parameter.as_integer_array();
      values.push_back(1);
      return {name, values};
    }
    case rclcpp::ParameterType::PARAMETER_DOUBLE_ARRAY: {
      auto values = parameter.as_double_array();
      values.push_back(1.0);
      return {name, values};
    }
    default:
      // Another type is a change too.
      return {name, "x"};
  }
}

// Tries to change each parameter of the node. Returns the names of those that changed.
inline std::vector<std::string> changeable_parameters(rclcpp::Node & node)
{
  std::vector<std::string> changed;
  for (const auto & name : node.list_parameters({}, 0).names) {
    if (node.set_parameter(other_value(node.get_parameter(name))).successful) {
      changed.push_back(name);
    }
  }
  return changed;
}

}  // namespace lhr_cpp
