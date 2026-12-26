#include "lhr_camera_lidar_fusion/fusion_shell.hpp"

#include <chrono>
#include <cmath>
#include <rclcpp_components/register_node_macro.hpp>
#include <span>
#include <stdexcept>
#include <string>
#include <tf2/exceptions.hpp>
#include <tf2/time.hpp>
#include <utility>

#include "lhr_perception_common/transforms.hpp"

namespace lhr_camera_lidar_fusion
{
namespace
{

std::int64_t stamp_ns(const std_msgs::msg::Header & header)
{
  return static_cast<std::int64_t>(header.stamp.sec) * 1'000'000'000 + header.stamp.nanosec;
}

FusionConfig declare_config(rclcpp::Node & node)
{
  FusionConfig config;
  config.process_hz = node.declare_parameter("process_hz", config.process_hz);
  config.map_max_age_sec = node.declare_parameter("map_max_age_sec", config.map_max_age_sec);
  config.camera_max_age_sec =
    node.declare_parameter("camera_max_age_sec", config.camera_max_age_sec);
  config.sample_height_m = node.declare_parameter("sample_height_m", config.sample_height_m);
  config.max_color_range_m = node.declare_parameter("max_color_range_m", config.max_color_range_m);
  config.pixel_margin = node.declare_parameter("pixel_margin", config.pixel_margin);
  config.vote_window = node.declare_parameter("vote_window", config.vote_window);
  config.min_color_votes = node.declare_parameter("min_color_votes", config.min_color_votes);
  config.min_color_fraction =
    node.declare_parameter("min_color_fraction", config.min_color_fraction);
  config.id_reset_distance_m =
    node.declare_parameter("id_reset_distance_m", config.id_reset_distance_m);
  // A bad fusion setting stops the node before it declares the color parameters.
  validate_settings(config);
  config.min_region_area = node.declare_parameter("min_region_area", config.min_region_area);
  std::vector<std::pair<std::string, std::vector<std::int64_t>>> bounds;
  for (const auto & [color, defaults] : config.thresholds) {
    bounds.emplace_back(
      color, node.declare_parameter(
               color + "_hsv", std::vector<std::int64_t>(defaults.begin(), defaults.end())));
  }
  config.thresholds = lhr_perception_common::color_thresholds(bounds, config.min_region_area);
  return config;
}

}  // namespace

std::vector<MapMarker> map_markers(const visualization_msgs::msg::MarkerArray & msg)
{
  std::vector<MapMarker> markers;
  markers.reserve(msg.markers.size());
  for (const auto & marker : msg.markers) {
    const auto & p = marker.pose.position;
    markers.push_back(
      {marker.id,
       marker.ns,
       marker.action,
       stamp_ns(marker.header),
       marker.header.frame_id,
       {p.x, p.y, p.z}});
  }
  return markers;
}

CameraImage camera_image(const sensor_msgs::msg::Image::ConstSharedPtr & msg)
{
  return {
    stamp_ns(msg->header), msg->header.frame_id,
    lhr_perception_common::ImageView{
      std::span<const std::uint8_t>(msg->data), msg->width, msg->height, msg->step, msg->encoding},
    msg};
}

CameraInfo camera_info(const sensor_msgs::msg::CameraInfo & msg)
{
  const auto & roi = msg.roi;
  return {
    stamp_ns(msg.header), msg.header.frame_id,
    CameraCalibration{
      msg.width,
      msg.height,
      {msg.p.begin(), msg.p.end()},
      {msg.r.begin(), msg.r.end()},
      msg.d,
      msg.binning_x,
      msg.binning_y,
      {roi.x_offset, roi.y_offset, roi.width, roi.height, roi.do_rectify}}};
}

visualization_msgs::msg::MarkerArray to_message(
  const Snapshot & snapshot, const visualization_msgs::msg::MarkerArray * source,
  std::int64_t now_ns)
{
  using visualization_msgs::msg::Marker;
  const builtin_interfaces::msg::Time stamp =
    snapshot.adds.empty() ? builtin_interfaces::msg::Time(rclcpp::Time(now_ns, RCL_ROS_TIME))
                          : source->markers.at(snapshot.adds.front().source_index).header.stamp;
  visualization_msgs::msg::MarkerArray output;
  output.markers.reserve(1U + snapshot.deletions.size() + snapshot.adds.size());
  // Depth-one subscribers can miss a one-off namespace deletion.
  auto & clear = output.markers.emplace_back();
  clear.action = Marker::DELETEALL;
  clear.header.frame_id = "map";
  if (!snapshot.deletions.empty() || !snapshot.adds.empty()) {
    clear.header.stamp = stamp;
  }
  for (const auto & [ns, id] : snapshot.deletions) {
    auto & marker = output.markers.emplace_back();
    marker.header.frame_id = "map";
    marker.header.stamp = stamp;
    marker.ns = ns;
    marker.id = id;
    marker.action = Marker::DELETE;
  }
  for (const auto & add : snapshot.adds) {
    auto & marker = output.markers.emplace_back(source->markers.at(add.source_index));
    marker.ns = add.ns;
    const auto rgb = marker_color(add.ns);
    marker.color.r = static_cast<float>(rgb[0]);
    marker.color.g = static_cast<float>(rgb[1]);
    marker.color.b = static_cast<float>(rgb[2]);
    marker.color.a = 1.0F;
    marker.lifetime = builtin_interfaces::msg::Duration();
  }
  return output;
}

FusionShell::FusionShell(const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock)
: rclcpp::Node("camera_lidar_fusion", options),
  clock_(*this, std::move(steady_clock)),
  core_(declare_config(*this), get_clock()->now().nanoseconds()),
  tf_buffer_(std::make_unique<tf2_ros::Buffer>(get_clock(), tf2::durationFromSec(2.0))),
  tf_listener_(std::make_unique<tf2_ros::TransformListener>(*tf_buffer_, this, false))
{
  const auto map_qos = rclcpp::QoS(1).reliable().transient_local();
  fused_pub_ =
    create_publisher<visualization_msgs::msg::MarkerArray>("/lhr/perception/cones_fused", map_qos);
  classified_pub_ = create_publisher<visualization_msgs::msg::MarkerArray>(
    "/lhr/perception/cones_classified", map_qos);
  map_sub_ = create_subscription<visualization_msgs::msg::MarkerArray>(
    "/lhr/sensor/cones_detected", map_qos,
    [this](visualization_msgs::msg::MarkerArray::ConstSharedPtr msg) { on_map(std::move(msg)); });
  image_sub_ = create_subscription<sensor_msgs::msg::Image>(
    "/lhr/sensor/zed2i/left/image_rect", rclcpp::SensorDataQoS(),
    [this](const sensor_msgs::msg::Image::ConstSharedPtr & msg) { on_image(msg); });
  info_sub_ = create_subscription<sensor_msgs::msg::CameraInfo>(
    "/lhr/sensor/zed2i/left/camera_info", rclcpp::SensorDataQoS(),
    [this](const sensor_msgs::msg::CameraInfo::ConstSharedPtr & msg) { on_info(*msg); });
  const double period_ns = 1.0 / core_.config().process_hz * 1e9;
  // Check the period before the conversion, because an integer cannot hold a larger one.
  if (!std::isfinite(period_ns) || period_ns >= 0x1p63) {
    throw std::invalid_argument("process_hz must produce a finite timer period below 2^63 ns");
  }
  timer_ = clock_.create_timer(
    std::chrono::nanoseconds(static_cast<std::int64_t>(period_ns)), [this]() { process(); });
}

// The core compares this with the stamps of the map and the images, so it is the stamps' clock.
// The core starts again when it goes back.
std::int64_t FusionShell::now_ns() { return clock_.now().stamp.nanoseconds(); }

void FusionShell::on_map(visualization_msgs::msg::MarkerArray::ConstSharedPtr msg)
{
  const auto equal = [&msg](std::size_t a, std::size_t b) {
    return msg->markers[a] == msg->markers[b];
  };
  const auto now = now_ns();
  const auto outputs = core_.on_map(map_markers(*msg), equal, now);
  if (outputs.accepted_map) {
    source_ = std::move(msg);
  }
  apply(outputs, now);
}

// The core keeps the newest stamp and drops what is older, so one stamp in the future would drop
// every good image until the clock reaches it (#611).
bool FusionShell::ahead_of_clock(const std_msgs::msg::Header & header, std::int64_t now)
{
  const auto lead = stamp_ns(header) - now;
  // Simulated time is 0 until the first /clock message. Then a stamp has nothing to compare with.
  if (now == 0 || lead <= kMaxCameraLeadNs) {
    return false;
  }
  RCLCPP_WARN_THROTTLE(
    get_logger(), log_clock_, 5000,
    "Dropped a camera message with a stamp %.3f s ahead of the clock.",
    static_cast<double>(lead) * 1e-9);
  return true;
}

void FusionShell::on_image(const sensor_msgs::msg::Image::ConstSharedPtr & msg)
{
  const auto now = now_ns();
  if (!ahead_of_clock(msg->header, now)) {
    apply(core_.on_image(camera_image(msg)), now);
  }
}

void FusionShell::on_info(const sensor_msgs::msg::CameraInfo & msg)
{
  if (!ahead_of_clock(msg.header, now_ns())) {
    core_.on_info(camera_info(msg));
  }
}

void FusionShell::process()
{
  const auto lookup = [this](const std::string & optical_frame, std::int64_t stamp) {
    geometry_msgs::msg::TransformStamped transform;
    try {
      transform = tf_buffer_->lookupTransform(
        optical_frame, "map", tf2::TimePoint(std::chrono::nanoseconds(stamp)));
    } catch (const tf2::TransformException & error) {
      throw TransformUnavailable(error.what());
    }
    const auto & q = transform.transform.rotation;
    const auto & t = transform.transform.translation;
    return lhr_perception_common::rigid_transform_matrix({q.x, q.y, q.z, q.w}, {t.x, t.y, t.z});
  };
  const auto now = now_ns();
  apply(core_.process(now, lookup), now);
}

void FusionShell::apply(const Outputs & outputs, std::int64_t now)
{
  if (outputs.reset) {
    // clear() keeps the static rig chain.
    tf_buffer_->clear();
  }
  for (const auto & warning : outputs.warnings) {
    // One throttle for every warning. It is on the system clock, so sim time does not change it.
    RCLCPP_WARN_THROTTLE(get_logger(), log_clock_, 5000, "%s", warning.c_str());
  }
  if (outputs.dropped_cones > 0) {
    RCLCPP_WARN_THROTTLE(
      get_logger(), log_clock_, 5000, "Dropped %zu cones with a NaN or an infinite position.",
      outputs.dropped_cones);
  }
  for (const auto & publication : outputs.publications) {
    (publication.classified ? classified_pub_ : fused_pub_)
      ->publish(to_message(publication.snapshot, source_.get(), now));
  }
}

}  // namespace lhr_camera_lidar_fusion

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_camera_lidar_fusion::FusionShell)
