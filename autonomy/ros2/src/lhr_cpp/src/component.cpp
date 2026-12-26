// Makes one registered component in this process and reports what it declared,
// for lhr_cpp.component. No executor runs and nothing waits for discovery.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <class_loader/class_loader.hpp>
#include <cstdint>
#include <map>
#include <memory>
#include <rclcpp/rclcpp.hpp>
#include <rclcpp_components/node_factory.hpp>
#include <stdexcept>
#include <string>
#include <variant>
#include <vector>

namespace py = pybind11;

namespace
{

// pybind11 tries these in order and converts nothing at first, so a Python int
// stays an integer parameter and a float a double.
using Value = std::variant<
  bool, std::int64_t, double, std::string, std::vector<bool>, std::vector<std::int64_t>,
  std::vector<double>, std::vector<std::string>>;

rclcpp::ParameterValue to_ros(const Value & value)
{
  return std::visit([](const auto & held) { return rclcpp::ParameterValue(held); }, value);
}

py::object from_ros(const rclcpp::Parameter & parameter)
{
  switch (parameter.get_type()) {
    case rclcpp::ParameterType::PARAMETER_BOOL:
      return py::cast(parameter.as_bool());
    case rclcpp::ParameterType::PARAMETER_INTEGER:
      return py::cast(parameter.as_int());
    case rclcpp::ParameterType::PARAMETER_DOUBLE:
      return py::cast(parameter.as_double());
    case rclcpp::ParameterType::PARAMETER_STRING:
      return py::cast(parameter.as_string());
    case rclcpp::ParameterType::PARAMETER_BYTE_ARRAY:
      return py::cast(parameter.as_byte_array());
    case rclcpp::ParameterType::PARAMETER_BOOL_ARRAY:
      return py::cast(parameter.as_bool_array());
    case rclcpp::ParameterType::PARAMETER_INTEGER_ARRAY:
      return py::cast(parameter.as_integer_array());
    case rclcpp::ParameterType::PARAMETER_DOUBLE_ARRAY:
      return py::cast(parameter.as_double_array());
    case rclcpp::ParameterType::PARAMETER_STRING_ARRAY:
      return py::cast(parameter.as_string_array());
    case rclcpp::ParameterType::PARAMETER_NOT_SET:
      break;
  }
  return py::none();
}

class_loader::ClassLoader & loader_for(const std::string & library)
{
  // Never destroyed: a library must outlive every node made from it, and
  // class_loader's own statics may be gone before ours at exit.
  static auto * const loaders =
    new std::map<std::string, std::unique_ptr<class_loader::ClassLoader>>;
  auto & loader = (*loaders)[library];
  if (!loader) {
    loader = std::make_unique<class_loader::ClassLoader>(library);
  }
  return *loader;
}

// Shuts its context down on every path, also when the node's constructor throws.
class Context
{
public:
  Context()
  {
    rclcpp::InitOptions options;
    // rclpy may own this process's logging.
    options.auto_initialize_logging(false);
    context_->init(0, nullptr, options);
  }
  ~Context() { context_->shutdown("component closed"); }
  Context(const Context &) = delete;
  Context & operator=(const Context &) = delete;
  Context(Context &&) = delete;
  Context & operator=(Context &&) = delete;
  const rclcpp::Context::SharedPtr & get() const { return context_; }

private:
  rclcpp::Context::SharedPtr context_ = std::make_shared<rclcpp::Context>();
};

py::dict start(
  const std::string & library, const std::string & plugin,
  const std::map<std::string, Value> & parameters, const std::vector<std::string> & ros_arguments)
{
  const Context context;
  rclcpp::NodeOptions options;
  std::vector<std::string> arguments{"--ros-args"};
  arguments.insert(arguments.end(), ros_arguments.begin(), ros_arguments.end());
  options.context(context.get()).use_global_arguments(false).arguments(arguments);
  for (const auto & [name, value] : parameters) {
    options.append_parameter_override(name, to_ros(value));
  }
  const auto factory = loader_for(library).createInstance<rclcpp_components::NodeFactory>(
    "rclcpp_components::NodeFactoryTemplate<" + plugin + ">");
  const auto wrapper = factory->create_node_instance(options);
  // The factory erases the type. Every lhr shell derives from rclcpp::Node
  // first and from nothing virtual, so the two addresses are the same.
  const auto node = std::static_pointer_cast<rclcpp::Node>(wrapper.get_node_instance());

  py::dict declared;
  for (const auto & name : node->list_parameters({}, 0).names) {
    declared[py::str(name)] = from_ros(node->get_parameter(name));
  }
  // A node sees its own endpoints as soon as they exist.
  std::vector<std::string> subscriptions;
  std::vector<std::string> publishers;
  const auto graph = node->get_node_graph_interface();
  for (const auto & entry :
       graph->get_subscriber_names_and_types_by_node(node->get_name(), node->get_namespace())) {
    subscriptions.push_back(entry.first);
  }
  for (const auto & entry :
       graph->get_publisher_names_and_types_by_node(node->get_name(), node->get_namespace())) {
    publishers.push_back(entry.first);
  }
  py::dict result;
  result["name"] = node->get_fully_qualified_name();
  result["parameters"] = declared;
  result["subscriptions"] = subscriptions;
  result["publishers"] = publishers;
  return result;
}

}  // namespace

PYBIND11_MODULE(lhr_cpp_component, module)
{
  module.doc() = "Makes a registered component in this process. Use lhr_cpp.component.";
  module.def(
    "start", &start, py::arg("library"), py::arg("plugin"), py::arg("parameters"),
    py::arg("ros_arguments"));
}
