// Must fail at line 9: a multi-threaded executor runs callbacks in parallel.
#include <rclcpp/rclcpp.hpp>

namespace fixture
{

void spin(const rclcpp::Node::SharedPtr & node)
{
  rclcpp::executors::MultiThreadedExecutor executor;
  executor.add_node(node);
  executor.spin();
}

}  // namespace fixture
