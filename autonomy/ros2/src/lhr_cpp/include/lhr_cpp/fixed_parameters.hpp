// Keeps the parameters of a node as they were at its start (#620).
#pragma once

#include <rclcpp/rclcpp.hpp>

namespace lhr_cpp
{

// The shells read their parameters only in the constructor. Without this
// class, "ros2 param set" reports success and "param get" gives the new value,
// but the node keeps the old one. So a person can believe that the speed limit
// or the geofence changed.
//
// It refuses each change of a value while it lives. The node can still declare
// a parameter, and rclcpp declares some for its publishers.
class FixedParameters
{
public:
  explicit FixedParameters(rclcpp::Node & node);

private:
  rclcpp::node_interfaces::OnSetParametersCallbackHandle::SharedPtr guard_;
};

}  // namespace lhr_cpp
