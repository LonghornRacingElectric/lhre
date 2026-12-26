// The component that test_component.py starts.
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <rclcpp_components/register_node_macro.hpp>
#include <std_msgs/msg/bool.hpp>
#include <stdexcept>
#include <string>
#include <vector>

namespace lhr_cpp_test
{

class Fixture : public rclcpp::Node
{
public:
  explicit Fixture(const rclcpp::NodeOptions & options) : rclcpp::Node("fixture", options)
  {
    if (declare_parameter("rate_hz", 20.0) <= 0.0) {
      throw std::invalid_argument("rate_hz must be positive");
    }
    declare_parameter("count", 3);
    declare_parameter("enabled", true);
    declare_parameter("mode", "tf");
    declare_parameter("gains", std::vector<double>{1.0, 2.0});
    subscription_ = create_subscription<std_msgs::msg::Bool>(
      "/fixture/in", 10, [](const std_msgs::msg::Bool & /*message*/) {});
    publisher_ = create_publisher<std_msgs::msg::Bool>("/fixture/out", 10);
  }

private:
  rclcpp::Subscription<std_msgs::msg::Bool>::SharedPtr subscription_;
  rclcpp::Publisher<std_msgs::msg::Bool>::SharedPtr publisher_;
};

}  // namespace lhr_cpp_test

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_cpp_test::Fixture)
