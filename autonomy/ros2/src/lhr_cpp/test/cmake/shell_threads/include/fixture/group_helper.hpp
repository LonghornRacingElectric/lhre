// Reached from group_shell.cpp through group_shell.hpp, by an angle include.
#pragma once

#include <rclcpp/rclcpp.hpp>

namespace fixture
{

inline rclcpp::CallbackGroup::SharedPtr make_group(rclcpp::Node & node)
{
  return node.create_callback_group(rclcpp::CallbackGroupType::Reentrant);
}

}  // namespace fixture
