#include <gtest/gtest.h>

#include <algorithm>
#include <cstdint>
#include <memory>
#include <optional>
#include <rclcpp/rclcpp.hpp>
#include <string>
#include <vector>

#include "lhr_cpp/fixed_parameters.hpp"
#include "lhr_cpp/test_parameters.hpp"

namespace lhr_cpp
{
namespace
{

class FixedParametersTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() { rclcpp::init(0, nullptr); }
  static void TearDownTestSuite() { rclcpp::shutdown(); }

  const std::shared_ptr<rclcpp::Node> node_ =
    std::make_shared<rclcpp::Node>("fixed_parameters_test");
};

TEST_F(FixedParametersTest, RefusesANewValueOfEachTypeAndSaysWhy)
{
  const FixedParameters fixed(*node_);
  // The declarations come after the guard, as in a shell.
  node_->declare_parameter("flag", true);
  node_->declare_parameter("count", 3);
  node_->declare_parameter("speed", 5.0);
  node_->declare_parameter("name", "orion");
  node_->declare_parameter("counts", std::vector<std::int64_t>{1, 2});
  node_->declare_parameter("speeds", std::vector<double>{1.0, 2.0});
  node_->declare_parameter("names", std::vector<std::string>{"a"});
  EXPECT_EQ(changeable_parameters(*node_), std::vector<std::string>{});
  EXPECT_DOUBLE_EQ(node_->get_parameter("speed").as_double(), 5.0);

  const auto change = node_->set_parameter({"speed", 8.0});
  EXPECT_FALSE(change.successful);
  EXPECT_NE(change.reason.find("speed"), std::string::npos) << change.reason;
  EXPECT_NE(change.reason.find("restart the node"), std::string::npos) << change.reason;
}

TEST_F(FixedParametersTest, TheTestHelperSeesAParameterThatCanChange)
{
  std::optional<FixedParameters> fixed(*node_);
  node_->declare_parameter("speed", 5.0);
  fixed.reset();
  const auto changed = changeable_parameters(*node_);
  EXPECT_NE(std::find(changed.begin(), changed.end(), "speed"), changed.end());
}

TEST_F(FixedParametersTest, OneNewValueRefusesTheWholeRequest)
{
  const FixedParameters fixed(*node_);
  node_->declare_parameter("speed", 5.0);
  node_->declare_parameter("radius", 60.0);
  EXPECT_FALSE(node_->set_parameters_atomically({{"speed", 5.0}, {"radius", 90.0}}).successful);
  EXPECT_FALSE(node_->set_parameters_atomically({{"radius", 90.0}, {"speed", 5.0}}).successful);
  EXPECT_DOUBLE_EQ(node_->get_parameter("radius").as_double(), 60.0);
}

TEST_F(FixedParametersTest, TheSameValueAndADeclarationPass)
{
  const FixedParameters fixed(*node_);
  node_->declare_parameter("speed", 5.0);
  EXPECT_TRUE(node_->set_parameter({"speed", 5.0}).successful);
  EXPECT_NO_THROW(node_->declare_parameter("later", 1.0));
}

}  // namespace
}  // namespace lhr_cpp
