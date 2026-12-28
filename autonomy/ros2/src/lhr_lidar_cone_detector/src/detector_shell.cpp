#include "lhr_lidar_cone_detector/detector_shell.hpp"

#include <algorithm>
#include <bit>
#include <chrono>
#include <cinttypes>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <numbers>
#include <optional>
#include <rclcpp_components/register_node_macro.hpp>
#include <stdexcept>
#include <utility>

#include "lhr_vehicle/vehicle.hpp"

namespace lhr_lidar_cone_detector
{
namespace
{
// The ground is not one plane when a part of it is this far from the plane, in m.
constexpr double kUnevenGround = 0.1;

DetectorConfig declare_config(rclcpp::Node & node, Eigen::Isometry3d & configured_mount)
{
  DetectorConfig config;
  config.sensor_transform_source =
    node.declare_parameter("sensor_transform_source", config.sensor_transform_source);
  config.height_filter_frame =
    node.declare_parameter("height_filter_frame", config.height_filter_frame);
  config.max_range = node.declare_parameter("max_range", config.max_range);
  config.min_range = node.declare_parameter("min_range", config.min_range);
  config.ground_z_min = node.declare_parameter("ground_z_min", config.ground_z_min);
  config.ground_z_max = node.declare_parameter("ground_z_max", config.ground_z_max);
  config.ground_model = node.declare_parameter("ground_model", config.ground_model);
  auto & fit = config.ground_fit;
  fit.max_points = node.declare_parameter("ground_fit_max_points", fit.max_points);
  fit.min_range = node.declare_parameter("ground_fit_min_range", fit.min_range);
  fit.max_range = node.declare_parameter("ground_fit_max_range", fit.max_range);
  fit.window = node.declare_parameter("ground_fit_window", fit.window);
  fit.inlier_threshold =
    node.declare_parameter("ground_fit_inlier_threshold", fit.inlier_threshold);
  fit.trim_passes = node.declare_parameter("ground_fit_trim_passes", fit.trim_passes);
  fit.min_inliers = node.declare_parameter("ground_fit_min_inliers", fit.min_inliers);
  fit.min_spread = node.declare_parameter("ground_fit_min_spread", fit.min_spread);
  fit.max_tilt_deg = node.declare_parameter("ground_fit_max_tilt_deg", fit.max_tilt_deg);
  fit.max_offset = node.declare_parameter("ground_fit_max_offset", fit.max_offset);
  config.stack_window_sec = node.declare_parameter("stack_window_sec", config.stack_window_sec);
  config.stack_max_frames = node.declare_parameter("stack_max_frames", config.stack_max_frames);
  config.transform_wait_sec =
    node.declare_parameter("transform_wait_sec", config.transform_wait_sec);
  config.cluster_radius = node.declare_parameter("cluster_radius", config.cluster_radius);
  config.min_cluster_points =
    node.declare_parameter("min_cluster_points", config.min_cluster_points);
  config.max_cluster_extent =
    node.declare_parameter("max_cluster_extent", config.max_cluster_extent);
  config.max_cluster_points =
    node.declare_parameter("max_cluster_points", config.max_cluster_points);
  config.dedup_radius = node.declare_parameter("dedup_radius", config.dedup_radius);
  config.min_cone_sightings =
    node.declare_parameter("min_cone_sightings", config.min_cone_sightings);
  config.max_empty_scans = node.declare_parameter("max_empty_scans", config.max_empty_scans);
  config.publish_hz = node.declare_parameter("publish_hz", config.publish_hz);
  config.classify_sides = node.declare_parameter("classify_sides", config.classify_sides);
  config.side_vote_max_range =
    node.declare_parameter("side_vote_max_range", config.side_vote_max_range);
  config.side_vote_max_forward =
    node.declare_parameter("side_vote_max_forward", config.side_vote_max_forward);
  config.side_vote_max_lateral =
    node.declare_parameter("side_vote_max_lateral", config.side_vote_max_lateral);
  config.side_vote_deadband =
    node.declare_parameter("side_vote_deadband", config.side_vote_deadband);
  config.side_update_distance =
    node.declare_parameter("side_update_distance", config.side_update_distance);
  config.side_confirmations =
    node.declare_parameter("side_confirmations", config.side_confirmations);
  config.boundary_link_distance =
    node.declare_parameter("boundary_link_distance", config.boundary_link_distance);
  config.boundary_gap_distance =
    node.declare_parameter("boundary_gap_distance", config.boundary_gap_distance);
  config.boundary_gap_angle_deg =
    node.declare_parameter("boundary_gap_angle_deg", config.boundary_gap_angle_deg);
  const auto vehicle = lhr_vehicle::load_vehicle();
  const auto box = car_box(
    vehicle.wheel_radius_m, vehicle.body_front_x_m(), vehicle.half_track_m(),
    vehicle.wheel_width_m);
  config.car_x_min = box.x_min;
  config.car_x_max = box.x_max;
  config.car_half_width = box.half_width;
  configured_mount.translation() = Eigen::Vector3d(
    vehicle.lidar_position_m[0], vehicle.lidar_position_m[1], vehicle.lidar_position_m[2]);
  configured_mount.linear() =
    (Eigen::AngleAxisd(vehicle.lidar_rpy_rad[2], Eigen::Vector3d::UnitZ()) *
     Eigen::AngleAxisd(vehicle.lidar_rpy_rad[1], Eigen::Vector3d::UnitY()) *
     Eigen::AngleAxisd(vehicle.lidar_rpy_rad[0], Eigen::Vector3d::UnitX()))
      .toRotationMatrix();
  return config;
}

}  // namespace

Eigen::Isometry3d transform_matrix(const geometry_msgs::msg::Transform & transform)
{
  const auto & rotation = transform.rotation;
  Eigen::Quaterniond quaternion(rotation.w, rotation.x, rotation.y, rotation.z);
  const double norm = quaternion.norm();
  if (!std::isfinite(norm) || norm == 0.0) {
    throw std::invalid_argument("Transform quaternion must be finite and nonzero");
  }
  quaternion.coeffs() /= norm;
  Eigen::Isometry3d result = Eigen::Isometry3d::Identity();
  result.linear() = quaternion.toRotationMatrix();
  const auto & position = transform.translation;
  result.translation() = Eigen::Vector3d(position.x, position.y, position.z);
  if (!result.matrix().allFinite()) {
    throw std::invalid_argument("Transform translation must be finite");
  }
  return result;
}

void cloud_to_xyz(
  const sensor_msgs::msg::PointCloud2 & cloud, std::vector<float> & out,
  std::vector<double> * times)
{
  // The offset of a field of one value inside the point, or none if the cloud lacks it.
  const auto find_field = [&cloud](
                            const std::string & name, std::uint8_t datatype,
                            std::size_t size) -> std::optional<std::uint32_t> {
    const auto field = std::find_if(
      cloud.fields.begin(), cloud.fields.end(),
      [&](const auto & candidate) { return candidate.name == name; });
    if (field == cloud.fields.end()) {
      return std::nullopt;
    }
    if (
      field->datatype != datatype || field->count != 1 || cloud.point_step < size ||
      field->offset > cloud.point_step - size) {
      throw std::runtime_error(
        "Cloud field " + name + " must contain one " + (size == 4 ? "float32" : "float64") +
        " inside the point");
    }
    return field->offset;
  };
  std::array<std::uint32_t, 3> offsets{};
  const std::array<std::string, 3> names{"x", "y", "z"};
  for (std::size_t axis = 0; axis < names.size(); ++axis) {
    const auto offset = find_field(names[axis], sensor_msgs::msg::PointField::FLOAT32, 4);
    if (!offset) {
      throw std::runtime_error("Cloud has no " + names[axis] + " field");
    }
    offsets[axis] = *offset;
  }
  const auto time_field =
    times ? find_field("timestamp", sensor_msgs::msg::PointField::FLOAT64, 8) : std::nullopt;
  const bool timed = time_field.has_value();
  const std::uint32_t time_offset = time_field.value_or(0);
  const auto row_bytes = static_cast<std::uint64_t>(cloud.width) * cloud.point_step;
  const auto total_bytes = static_cast<std::uint64_t>(cloud.row_step) * cloud.height;
  if (row_bytes > cloud.row_step || total_bytes != cloud.data.size()) {
    throw std::runtime_error("Cloud data does not match its width and height");
  }
  out.clear();
  if (times) {
    times->clear();
  }
  if (cloud.data.empty()) {
    return;
  }
  out.reserve(static_cast<std::size_t>(cloud.width) * cloud.height * 3U);
  // By hand: PointCloud2Iterator ignores is_bigendian.
  const bool swap = cloud.is_bigendian != (std::endian::native == std::endian::big);
  const auto read = [&cloud, swap]<typename T>(std::size_t offset, T & value) {
    std::array<std::uint8_t, sizeof(T)> bytes{};
    std::memcpy(bytes.data(), cloud.data.data() + offset, bytes.size());
    if (swap) {
      std::reverse(bytes.begin(), bytes.end());
    }
    std::memcpy(&value, bytes.data(), bytes.size());
  };
  for (std::size_t row = 0; row < cloud.height; ++row) {
    for (std::size_t column = 0; column < cloud.width; ++column) {
      const auto point_offset = row * cloud.row_step + column * cloud.point_step;
      std::array<float, 3> point{};
      for (std::size_t axis = 0; axis < point.size(); ++axis) {
        read(point_offset + offsets[axis], point[axis]);
      }
      double time = 0.0;
      if (timed) {
        read(point_offset + time_offset, time);
      }
      if (
        std::all_of(point.begin(), point.end(), [](float value) { return std::isfinite(value); }) &&
        std::isfinite(time)) {
        out.insert(out.end(), point.begin(), point.end());
        if (timed) {
          times->push_back(time);
        }
      }
    }
  }
}

visualization_msgs::msg::MarkerArray make_markers(
  const std::vector<std::array<double, 3>> & cones, const std::vector<std::int32_t> & ids,
  const std::vector<int> & sides, std::map<std::int32_t, std::string> & published,
  const builtin_interfaces::msg::Time & stamp, bool debug)
{
  visualization_msgs::msg::MarkerArray result;
  if (cones.empty() || debug) {
    auto & clear = result.markers.emplace_back();
    clear.header.frame_id = "map";
    clear.header.stamp = stamp;
    clear.action = visualization_msgs::msg::Marker::DELETEALL;
  }
  std::map<std::int32_t, std::string> namespaces;
  for (std::size_t index = 0; index < std::min({cones.size(), ids.size(), sides.size()}); ++index) {
    visualization_msgs::msg::Marker marker;
    marker.header.frame_id = "map";
    marker.header.stamp = stamp;
    marker.id = ids[index];
    std_msgs::msg::ColorRGBA color;
    switch (sides[index]) {
      case 1:
        marker.ns = "left_cones";
        color.r = 0.0F;
        color.g = 0.3F;
        color.b = 1.0F;
        break;
      case -1:
        marker.ns = "right_cones";
        color.r = 1.0F;
        color.g = 1.0F;
        color.b = 0.0F;
        break;
      default:
        marker.ns = "cones";
        color.r = 1.0F;
        color.g = 0.5F;
        color.b = 0.0F;
        break;
    }
    namespaces.emplace(marker.id, marker.ns);
    marker.type = visualization_msgs::msg::Marker::SPHERE;
    marker.action = visualization_msgs::msg::Marker::ADD;
    marker.pose.position.x = cones[index][0];
    marker.pose.position.y = cones[index][1];
    marker.pose.orientation.w = 1.0;
    marker.scale.x = debug ? 0.25 : 0.35;
    marker.scale.y = marker.scale.x;
    marker.scale.z = marker.scale.x;
    marker.color = color;
    marker.color.a = debug ? 0.5F : 1.0F;
    if (debug) {
      marker.ns = "debug_cones";
    }
    result.markers.push_back(marker);
  }
  if (!debug) {
    for (const auto & [id, ns] : published) {
      const auto now = namespaces.find(id);
      if (!cones.empty() && (now == namespaces.end() || now->second != ns)) {
        auto & removed = result.markers.emplace_back();
        removed.header.frame_id = "map";
        removed.header.stamp = stamp;
        removed.ns = ns;
        removed.id = id;
        removed.action = visualization_msgs::msg::Marker::DELETE;
      }
    }
    published = std::move(namespaces);
  }
  return result;
}

DetectorShell::DetectorShell(
  const rclcpp::NodeOptions & options, rclcpp::Clock::SharedPtr steady_clock)
: rclcpp::Node("lidar_cone_detector", options),
  clock_(*this, std::move(steady_clock)),
  core_(declare_config(*this, configured_mount_)),
  trace_replay_lineage_(declare_parameter("trace_replay_lineage", false)),
  tf_buffer_(std::make_unique<tf2_ros::Buffer>(get_clock())),
  tf_listener_(std::make_unique<tf2_ros::TransformListener>(*tf_buffer_, this, false))
{
  detected_pub_ = create_publisher<visualization_msgs::msg::MarkerArray>(
    "/lhr/sensor/cones_detected", rclcpp::QoS(1).reliable().transient_local());
  // Which scan each map came from, on this node's clock, for scan-to-map latency (#417).
  scan_pub_ = create_publisher<std_msgs::msg::Header>(
    "/lhr/sensor/cones_detected/scan_received", rclcpp::QoS(1).reliable().transient_local());
  debug_pub_ = create_publisher<visualization_msgs::msg::MarkerArray>("/lhr/perception/debug", 10);
  // One JSON record per scan, for gate bags and Foxglove. Band mode fits nothing, so it
  // publishes nothing.
  if (core_.config().ground_model == "plane") {
    ground_pub_ = create_publisher<std_msgs::msg::String>("/lhr/perception/ground_plane", 100);
  }
  cloud_sub_ = create_subscription<sensor_msgs::msg::PointCloud2>(
    "/lhr/lidar/points", rclcpp::SensorDataQoS(),
    [this](sensor_msgs::msg::PointCloud2::ConstSharedPtr cloud) { on_cloud(std::move(cloud)); });
  odom_sub_ = create_subscription<nav_msgs::msg::Odometry>(
    "/lhr/vehicle/odom", 10,
    [this](const nav_msgs::msg::Odometry::ConstSharedPtr & odom) { on_odom(*odom); });
  mission_sub_ = create_subscription<std_msgs::msg::String>(
    "/lhr/mission/status", 10,
    [this](const std_msgs::msg::String::ConstSharedPtr & status) { on_mission(*status); });
  selected_sub_ = create_subscription<std_msgs::msg::String>(
    "/lhr/mission/selected", 10,
    [this](const std_msgs::msg::String::ConstSharedPtr & mission) { on_selected(*mission); });
  // The core checked the rate, so the period fits.
  const auto period =
    std::chrono::nanoseconds(static_cast<std::int64_t>(1.0 / core_.config().publish_hz * 1e9));
  timer_ = clock_.create_timer(period, [this]() { process(); });
}

void DetectorShell::on_cloud(sensor_msgs::msg::PointCloud2::ConstSharedPtr cloud)
{
  // Five scans last the default transform_wait_sec of 0.5 s at the Mid-360's 10 Hz.
  // Older ones expire before this bound matters.
  constexpr std::size_t kPendingScans = 5;
  pending_.push_back({std::move(cloud), clock_.now()});
  if (pending_.size() > kPendingScans) {
    pending_.pop_front();
  }
}

void DetectorShell::on_mission(const std_msgs::msg::String & status)
{
  if (core_.observe_mission(status.data)) {
    announce_clear("Mission reset");
  }
}

void DetectorShell::on_selected(const std_msgs::msg::String & mission)
{
  if (core_.observe_selection(mission.data)) {
    announce_clear("Mission selected");
  }
}

void DetectorShell::announce_clear(const char * reason)
{
  RCLCPP_INFO(get_logger(), "%s: cleared the cone map", reason);
  pending_.clear();
  publish_map();
}

std::int64_t DetectorShell::publish_map()
{
  // An empty map goes out once, when the last cone leaves it.
  if (core_.cone_map.empty() && published_.empty()) {
    return 0;
  }
  const auto stamp = now();
  detected_pub_->publish(
    make_markers(core_.cone_map, core_.cone_ids, core_.cone_sides, published_, stamp, false));
  // Nothing reads the volatile debug topic without a subscriber, so do not build it.
  if (debug_pub_->get_subscription_count() > 0) {
    debug_pub_->publish(
      make_markers(core_.cone_map, core_.cone_ids, core_.cone_sides, published_, stamp, true));
  }
  return stamp.nanoseconds();
}

void DetectorShell::on_odom(const nav_msgs::msg::Odometry & odom)
{
  // The clock went back. The poses from before are in the new clock's future, and a lookup
  // would take one of them for a pose of now. clear() keeps the static mount.
  const auto stamp_ns =
    static_cast<std::int64_t>(odom.header.stamp.sec) * 1'000'000'000 + odom.header.stamp.nanosec;
  if (stamp_ns < last_odom_ns_) {
    tf_buffer_->clear();
  }
  last_odom_ns_ = stamp_ns;
  const auto & pose = odom.pose.pose;
  const auto & q = pose.orientation;
  const auto & twist = odom.twist.twist;
  if (core_.observe_odometry(
        {stamp_ns, pose.position.x, pose.position.y,
         std::atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z)),
         std::hypot(twist.linear.x, twist.linear.y), twist.angular.z})) {
    // The buffered poses are from the old origin.
    tf_buffer_->clear();
    announce_clear("The odometry jumped");
  }
  // Buffer the stamped full pose, with roll and pitch. Then Gazebo's odometry bridge need
  // not also publish a map to base_link transform.
  geometry_msgs::msg::TransformStamped transform;
  transform.header = odom.header;
  transform.child_frame_id = odom.child_frame_id;
  transform.transform.translation.x = odom.pose.pose.position.x;
  transform.transform.translation.y = odom.pose.pose.position.y;
  transform.transform.translation.z = odom.pose.pose.position.z;
  transform.transform.rotation = odom.pose.pose.orientation;
  tf_buffer_->setTransform(transform, "vehicle_odometry");
}

void DetectorShell::process()
{
  // The timer runs apart from the scans. With one pending slot, a timer that fired just
  // after each scan, before that scan's pose, let every new scan replace one whose pose was
  // about to arrive, and the detector stopped (#402). So older scans wait too: the newest
  // one that resolves is processed, and it and everything older leave the queue.
  std::string error;
  for (std::size_t remaining = pending_.size(); remaining > 0; --remaining) {
    const auto index = remaining - 1;
    const auto [cloud, received] = pending_[index];
    // rclcpp::Time refuses a negative stamp with an exception, which would stop the node (#611).
    if (
      cloud->header.frame_id.empty() || cloud->header.stamp.sec < 0 ||
      (cloud->header.stamp.sec == 0 && cloud->header.stamp.nanosec == 0)) {
      RCLCPP_WARN(get_logger(), "Dropping cloud with missing frame or timestamp");
      pending_.erase(pending_.begin() + static_cast<std::ptrdiff_t>(index));
      continue;
    }
    const rclcpp::Time stamp(cloud->header.stamp);
    Eigen::Isometry3d sensor_to_base;
    Eigen::Isometry3d base_to_map;
    try {
      sensor_to_base =
        core_.config().sensor_transform_source == "vehicle_config"
          ? configured_mount_
          : transform_matrix(
              tf_buffer_->lookupTransform("base_link", cloud->header.frame_id, stamp).transform);
      base_to_map =
        transform_matrix(tf_buffer_->lookupTransform("map", "base_link", stamp).transform);
    } catch (const tf2::TransformException & caught) {
      error = caught.what();
      continue;
    } catch (const std::invalid_argument & caught) {
      // tf2 refuses a NaN pose but stores an infinite one, which transform_matrix refuses.
      // Uncaught, it would stop the node from its timer (#564).
      error = caught.what();
      continue;
    }
    try {
      cloud_to_xyz(*cloud, xyz_, &times_);
    } catch (const std::runtime_error & caught) {
      pending_.erase(pending_.begin(), pending_.begin() + static_cast<std::ptrdiff_t>(remaining));
      RCLCPP_WARN_THROTTLE(get_logger(), *get_clock(), 5000, "Skipping a cloud: %s", caught.what());
      return;
    }
    // A cloud with point times also waits for the poses at its first and last point time.
    std::optional<Deskew> deskew;
    if (!times_.empty()) {
      const auto [low, high] = std::minmax_element(times_.begin(), times_.end());
      const double first = std::floor(*low);
      const double last = std::ceil(*high);
      // A frame is 100 ms. Point times farther from the stamp are a clock fault.
      constexpr std::int64_t kMaxPointTimeOffsetNs = 1000000000;
      if (
        first < 0.0 || last >= 0x1p63 ||
        stamp.nanoseconds() - static_cast<std::int64_t>(first) > kMaxPointTimeOffsetNs ||
        static_cast<std::int64_t>(last) - stamp.nanoseconds() > kMaxPointTimeOffsetNs) {
        RCLCPP_WARN(get_logger(), "Dropping cloud with point times over 1 s from its stamp");
        pending_.erase(pending_.begin() + static_cast<std::ptrdiff_t>(index));
        continue;
      }
      const auto first_ns = static_cast<std::int64_t>(first);
      const auto last_ns = static_cast<std::int64_t>(last);
      try {
        deskew = Deskew{
          times_, first_ns,
          transform_matrix(
            tf_buffer_->lookupTransform("map", "base_link", rclcpp::Time(first_ns, RCL_ROS_TIME))
              .transform),
          last_ns,
          transform_matrix(
            tf_buffer_->lookupTransform("map", "base_link", rclcpp::Time(last_ns, RCL_ROS_TIME))
              .transform)};
      } catch (const tf2::TransformException & caught) {
        error = caught.what();
        continue;
      } catch (const std::invalid_argument & caught) {
        error = caught.what();
        continue;
      }
    }
    pending_.erase(pending_.begin(), pending_.begin() + static_cast<std::ptrdiff_t>(remaining));
    const std::size_t old_cones = core_.cone_map.size();
    const auto new_cones = static_cast<std::size_t>(
      core_.process(xyz_, stamp.nanoseconds(), sensor_to_base, base_to_map, deskew));
    if (ground_pub_ && core_.last_ground) {
      publish_ground(*core_.last_ground, stamp.nanoseconds());
    }
    if (core_.cone_map.size() != old_cones || new_cones > 0) {
      RCLCPP_INFO(
        get_logger(), "+%zu -%zu cones (total: %zu)", new_cones,
        old_cones + new_cones - core_.cone_map.size(), core_.cone_map.size());
    }
    const std::int64_t map_stamp_ns = publish_map();
    if (map_stamp_ns != 0) {
      std_msgs::msg::Header scan;
      scan.stamp = received.stamp;
      scan_pub_->publish(scan);
    }
    if (trace_replay_lineage_) {
      RCLCPP_INFO(
        get_logger(), "LHR_HEADROOM_SCAN scan_ns=%" PRId64 " map_ns=%" PRId64, stamp.nanoseconds(),
        map_stamp_ns);
    }
    return;
  }
  if (!error.empty()) {
    RCLCPP_WARN_THROTTLE(
      get_logger(), *get_clock(), 5000, "Waiting for scan-time TF: %s", error.c_str());
  }
  // Never use a newer pose, and never keep a scan that no pose fits.
  const auto elapsed_ns = clock_.now().elapsed_ns;
  while (!pending_.empty() &&
         static_cast<double>(elapsed_ns - pending_.front().received.elapsed_ns) * 1e-9 >
           core_.config().transform_wait_sec) {
    pending_.pop_front();
    RCLCPP_WARN(get_logger(), "Dropping cloud without scan-time TF: %s", error.c_str());
  }
}

void DetectorShell::publish_ground(const GroundPlane & plane, std::int64_t stamp_ns)
{
  std_msgs::msg::String record;
  record.data = ground_record_json(
    plane, core_.last_relief, stamp_ns, core_.ground_frames, core_.ground_fallbacks);
  ground_pub_->publish(record);
  const double degrees = 180.0 / std::numbers::pi;
  // One line every 5 s for each kind, on the steady clock.
  if (plane.valid()) {
    RCLCPP_INFO_THROTTLE(
      get_logger(), steady_clock_, 5000,
      "Ground plane: roll %.2f deg, pitch %.2f deg, offset %.3f m, %ld of %ld inliers, %ld of %ld "
      "fits rejected",
      plane.roll() * degrees, plane.pitch() * degrees, plane.offset(), plane.inliers,
      plane.candidates, core_.ground_fallbacks, core_.ground_frames);
  } else {
    RCLCPP_WARN_THROTTLE(
      get_logger(), steady_clock_, 5000,
      "Ground fit rejected (%s), finding the ground without it: roll %.2f deg, pitch %.2f deg, "
      "offset %.3f m, %ld of %ld inliers, %ld of %ld fits rejected",
      reason_name(plane.reason), plane.roll() * degrees, plane.pitch() * degrees, plane.offset(),
      plane.inliers, plane.candidates, core_.ground_fallbacks, core_.ground_frames);
  }
  // Without a plane, the relief of a tilted car is large on flat ground too.
  if (plane.valid() && core_.last_relief && std::abs(core_.last_relief->height) > kUnevenGround) {
    const ReliefPeak & peak = *core_.last_relief;
    RCLCPP_WARN_THROTTLE(
      get_logger(), steady_clock_, 5000,
      "The ground is not one plane: at x %.1f m, y %.1f m in base_link it is %+.2f m from the "
      "plane",
      peak.x, peak.y, peak.height);
  }
}

}  // namespace lhr_lidar_cone_detector

RCLCPP_COMPONENTS_REGISTER_NODE(lhr_lidar_cone_detector::DetectorShell)
