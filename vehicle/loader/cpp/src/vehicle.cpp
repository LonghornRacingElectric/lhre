#include "vehicle_loader/vehicle.hpp"

#include <yaml-cpp/yaml.h>

#include <algorithm>
#include <array>
#include <cctype>
#include <charconv>
#include <climits>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <fstream>
#include <limits>
#include <numbers>
#include <optional>
#include <ranges>
#include <regex>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>
#include <vector>

namespace vehicle_loader {

double Imu::gyro_stddev_rad_s() const {
  return gyro_noise_density_rad_s_sqrt_hz * std::sqrt(noise_bandwidth_hz);
}

double Imu::accel_stddev_m_s2() const {
  return accel_noise_density_m_s2_sqrt_hz * std::sqrt(noise_bandwidth_hz);
}

double StereoCamera::fx_px() const {
  return static_cast<double>(image_width) /
         (2.0 * std::tan(horizontal_fov_rad / 2.0));
}

double StereoCamera::fy_px() const { return fx_px(); }

double StereoCamera::cx_px() const {
  return static_cast<double>(image_width) / 2.0;
}

double StereoCamera::cy_px() const {
  return static_cast<double>(image_height) / 2.0;
}

double Vehicle::chassis_center_x_m() const { return wheelbase_m / 2.0; }

double Vehicle::half_track_m() const { return track_m / 2.0; }

double Vehicle::body_front_x_m() const {
  return body_center_x_m + body_length_m / 2.0;
}

double Vehicle::body_rear_x_m() const {
  return body_center_x_m - body_length_m / 2.0;
}

namespace {

constexpr std::string_view kDynamicsName = "vehicle.yml";
constexpr std::string_view kSchema = "lhr.vehicle.v2";
constexpr std::string_view kDynamicsSchema = "boblib.vehicle.v1";
// The Python loader's SAME_AXLE_TOLERANCE_M.
constexpr double kSameAxleToleranceM = 1e-3;
// CPython's math.radians multiplies by this, so the two loaders round alike.
constexpr double kDegToRad = std::numbers::pi / 180.0;

[[noreturn]] void fail(const std::string& message) {
  throw std::invalid_argument(message);
}

std::string str(std::string_view text) { return std::string(text); }

// yaml-cpp hands back every scalar as text, but the Python loader's checks
// depend on the type PyYAML's safe_load gives it under YAML 1.1: 1e5 and
// "1.5" are strings, 010 is eight, yes is true and 1:30 is ninety. Kind and
// the functions below reproduce that typing.
enum class Kind : std::uint8_t {
  kNone,
  kBool,
  kInt,
  kFloat,
  kStr,
  kList,
  kDict,
  kOther
};

// PyYAML's implicit resolvers (resolver.py), tried in its order. A
// timestamp, merge key or "=" becomes kOther: Python makes something other
// than a number or a string of it, so every check here refuses it.
Kind resolve_plain(const std::string& text) {
  static const std::regex bool_pattern(
      "^(?:yes|Yes|YES|no|No|NO|true|True|TRUE|false|False|FALSE|on|On|ON|off|"
      "Off|OFF)$");
  static const std::regex float_pattern(
      R"(^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+][0-9]+)?)"
      R"(|\.[0-9][0-9_]*(?:[eE][-+][0-9]+)?)"
      R"(|[-+]?[0-9][0-9_]*(?::[0-5]?[0-9])+\.[0-9_]*)"
      R"(|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN))$)");
  static const std::regex int_pattern(
      R"(^(?:[-+]?0b[0-1_]+|[-+]?0[0-7_]+|[-+]?(?:0|[1-9][0-9_]*))"
      R"(|[-+]?0x[0-9a-fA-F_]+|[-+]?[1-9][0-9_]*(?::[0-5]?[0-9])+)$)");
  static const std::regex null_pattern("^(?:~|null|Null|NULL|)$");
  static const std::regex timestamp_pattern(
      R"(^(?:[0-9]{4}-[0-9]{2}-[0-9]{2})"
      R"(|[0-9]{4}-[0-9][0-9]?-[0-9][0-9]?(?:[Tt]|[ \t]+)[0-9][0-9]?:[0-9]{2}:[0-9]{2})"
      R"((?:\.[0-9]*)?(?:[ \t]*(?:Z|[-+][0-9][0-9]?(?::[0-9]{2})?))?)$)");
  if (std::regex_match(text, bool_pattern)) {
    return Kind::kBool;
  }
  if (std::regex_match(text, float_pattern)) {
    return Kind::kFloat;
  }
  if (std::regex_match(text, int_pattern)) {
    return Kind::kInt;
  }
  if (text == "<<") {
    return Kind::kOther;
  }
  if (std::regex_match(text, null_pattern)) {
    return Kind::kNone;
  }
  if (std::regex_match(text, timestamp_pattern) || text == "=") {
    return Kind::kOther;
  }
  return Kind::kStr;
}

Kind kind_of(const YAML::Node& node) {
  switch (node.Type()) {
    case YAML::NodeType::Undefined:
    case YAML::NodeType::Null:
      return Kind::kNone;
    case YAML::NodeType::Sequence:
      return Kind::kList;
    case YAML::NodeType::Map:
      return Kind::kDict;
    case YAML::NodeType::Scalar:
      break;
  }
  const std::string& tag = node.Tag();
  // Plain scalars carry "?"; quoted ones "!".
  if (tag == "?") {
    return resolve_plain(node.Scalar());
  }
  if (tag == "!" || tag == "tag:yaml.org,2002:str") {
    return Kind::kStr;
  }
  // Other explicit tags (!!float 1.5) aren't mirrored, so they're refused.
  return Kind::kOther;
}

std::string without_underscores(std::string_view text) {
  std::string out;
  for (const char c : text) {
    if (c != '_') {
      out += c;
    }
  }
  return out;
}

// A YAML int as PyYAML's construct_yaml_int reads it. Python's int is
// unbounded, so the magnitude is exact only up to 64 bits; base-10 digits
// are also kept as written, which converts to double exactly as Python does
// at any length.
struct IntValue {
  bool negative = false;
  bool fits = true;
  std::uint64_t magnitude = 0;
  std::string decimal;
};

void accumulate(IntValue& value, std::uint64_t base, std::uint64_t digit) {
  if (value.magnitude >
      (std::numeric_limits<std::uint64_t>::max() - digit) / base) {
    value.fits = false;
    return;
  }
  value.magnitude = value.magnitude * base + digit;
}

// The int regex has already allowed only digits of the number's base.
std::uint64_t digit_value(char c) {
  constexpr std::string_view kDigits = "0123456789abcdef";
  return kDigits.find(
      static_cast<char>(std::tolower(static_cast<unsigned char>(c))));
}

IntValue int_value(std::string_view text) {
  std::string digits = without_underscores(text);
  IntValue value;
  if (!digits.empty() && (digits.front() == '-' || digits.front() == '+')) {
    value.negative = digits.front() == '-';
    digits.erase(0, 1);
  }
  if (digits == "0") {
    // Python's 0 has no sign, so -0 is 0.
    value.negative = false;
    value.decimal = digits;
    return value;
  }
  if (digits.find(':') != std::string::npos) {
    // Base 60, most significant part first: 1:30 is 90.
    IntValue part;
    for (const char c : digits + ":") {
      if (c != ':') {
        accumulate(part, 10, digit_value(c));
      } else if (part.fits) {
        accumulate(value, 60, part.magnitude);
        part = IntValue{};
      } else {
        value.fits = false;
      }
    }
    return value;
  }
  std::uint64_t base = 10;
  std::string_view body = digits;
  if (digits.starts_with("0b")) {
    base = 2;
    body.remove_prefix(2);
  } else if (digits.starts_with("0x")) {
    base = 16;
    body.remove_prefix(2);
  } else if (digits.starts_with('0')) {
    base = 8;
  } else {
    value.decimal = digits;
  }
  for (const char c : body) {
    accumulate(value, base, digit_value(c));
  }
  return value;
}

double parse_decimal(const std::string& text) {
  double out = 0.0;
  const auto [end, error] =
      std::from_chars(text.data(), text.data() + text.size(), out);
  if (error == std::errc::result_out_of_range) {
    // Python reads an overflow as inf, which every check refuses, and an
    // underflow as zero. Treating both as inf refuses a number too small
    // for a double that Python would take as zero; no vehicle has one.
    const double inf = std::numeric_limits<double>::infinity();
    return text.starts_with('-') ? -inf : inf;
  }
  if (error != std::errc{} || end != text.data() + text.size()) {
    fail("cannot parse number " + text);
  }
  return out;
}

double to_double(const IntValue& value) {
  if (!value.decimal.empty()) {
    return parse_decimal((value.negative ? "-" : "") + value.decimal);
  }
  if (!value.fits) {
    return value.negative ? -std::numeric_limits<double>::infinity()
                          : std::numeric_limits<double>::infinity();
  }
  // Round to nearest, as Python's float(int) does.
  const auto magnitude = static_cast<double>(value.magnitude);
  return value.negative && value.magnitude != 0 ? -magnitude : magnitude;
}

// PyYAML's construct_yaml_float.
double float_value(std::string_view text) {
  std::string digits = without_underscores(text);
  for (char& c : digits) {
    c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
  }
  bool negative = false;
  if (!digits.empty() && (digits.front() == '-' || digits.front() == '+')) {
    negative = digits.front() == '-';
    digits.erase(0, 1);
  }
  double value = 0.0;
  if (digits == ".inf") {
    value = std::numeric_limits<double>::infinity();
  } else if (digits == ".nan") {
    return std::numeric_limits<double>::quiet_NaN();
  } else if (digits.find(':') != std::string::npos) {
    // Base 60, summed from the least significant part like PyYAML's loop.
    std::vector<double> parts;
    std::size_t start = 0;
    while (true) {
      const std::size_t colon = digits.find(':', start);
      parts.push_back(parse_decimal(digits.substr(start, colon - start)));
      if (colon == std::string::npos) {
        break;
      }
      start = colon + 1;
    }
    double place = 1.0;
    for (const double part : std::views::reverse(parts)) {
      value += part * place;
      place *= 60.0;
    }
  } else {
    value = parse_decimal(digits);
  }
  return negative ? -value : value;
}

bool bool_value(std::string_view text) {
  return text == "yes" || text == "Yes" || text == "YES" || text == "true" ||
         text == "True" || text == "TRUE" || text == "on" || text == "On" ||
         text == "ON";
}

// An int or a float, not a bool, as `type(value) in (int, float)` reads it.
std::optional<double> number(const YAML::Node& node) {
  switch (kind_of(node)) {
    case Kind::kInt:
      return to_double(int_value(node.Scalar()));
    case Kind::kFloat:
      return float_value(node.Scalar());
    default:
      return std::nullopt;
  }
}

std::optional<double> finite_number(const YAML::Node& node) {
  const std::optional<double> value = number(node);
  if (value && std::isfinite(*value)) {
    return value;
  }
  return std::nullopt;
}

// Python's repr() of what PyYAML loads, for the schema error. Strings keep
// non-ASCII bytes as they are, which Python does for printable characters.
std::string py_repr(const YAML::Node& node);

std::string str_repr(const std::string& text) {
  const bool double_quote = text.find('\'') != std::string::npos &&
                            text.find('"') == std::string::npos;
  const char quote = double_quote ? '"' : '\'';
  std::string out(1, quote);
  for (const char c : text) {
    const auto byte = static_cast<unsigned char>(c);
    if (c == quote || c == '\\') {
      out += '\\';
      out += c;
    } else if (c == '\t') {
      out += "\\t";
    } else if (c == '\n') {
      out += "\\n";
    } else if (c == '\r') {
      out += "\\r";
    } else if (byte < 0x20 || byte == 0x7f) {
      constexpr std::string_view kHex = "0123456789abcdef";
      out += "\\x";
      out += kHex[static_cast<std::size_t>(byte / 16)];
      out += kHex[static_cast<std::size_t>(byte % 16)];
    } else {
      out += c;
    }
  }
  out += quote;
  return out;
}

std::string int_repr(const std::string& text) {
  const IntValue value = int_value(text);
  if (!value.decimal.empty()) {
    return (value.negative ? "-" : "") + value.decimal;
  }
  if (!value.fits) {
    return text;
  }
  return (value.negative && value.magnitude != 0 ? "-" : "") +
         std::to_string(value.magnitude);
}

// CPython's float repr: the shortest digits that round-trip, in exponent
// form below 1e-4 or from 1e16, otherwise positional with at least ".0".
std::string float_repr(double value) {
  if (std::isnan(value)) {
    return "nan";
  }
  if (std::isinf(value)) {
    return value < 0 ? "-inf" : "inf";
  }
  std::array<char, 64> buffer{};
  const auto result =
      std::to_chars(buffer.data(), buffer.data() + buffer.size(), value,
                    std::chars_format::scientific);
  const std::string_view scientific(
      buffer.data(), static_cast<std::size_t>(result.ptr - buffer.data()));
  const std::size_t e = scientific.find('e');
  std::string_view mantissa = scientific.substr(0, e);
  std::string sign;
  if (mantissa.starts_with('-')) {
    sign = "-";
    mantissa.remove_prefix(1);
  }
  std::string digits;
  for (const char c : mantissa) {
    if (c != '.') {
      digits += c;
    }
  }
  const int exponent = std::stoi(std::string(scientific.substr(e + 1)));
  const int point = exponent + 1;
  const auto count = static_cast<int>(digits.size());
  if (point <= -4 || point > 16) {
    std::string out = sign + digits.substr(0, 1);
    if (count > 1) {
      out += "." + digits.substr(1);
    }
    const int magnitude = std::abs(exponent);
    out += exponent < 0 ? "e-" : "e+";
    out += (magnitude < 10 ? "0" : "") + std::to_string(magnitude);
    return out;
  }
  if (point <= 0) {
    return sign + "0." + std::string(static_cast<std::size_t>(-point), '0') +
           digits;
  }
  if (point < count) {
    const auto split = static_cast<std::size_t>(point);
    return sign + digits.substr(0, split) + "." + digits.substr(split);
  }
  return sign + digits +
         std::string(static_cast<std::size_t>(point - count), '0') + ".0";
}

std::string py_repr(const YAML::Node& node) {
  switch (kind_of(node)) {
    case Kind::kNone:
      return "None";
    case Kind::kBool:
      return bool_value(node.Scalar()) ? "True" : "False";
    case Kind::kInt:
      return int_repr(node.Scalar());
    case Kind::kFloat:
      return float_repr(float_value(node.Scalar()));
    case Kind::kStr:
    case Kind::kOther:
      return str_repr(node.Scalar());
    case Kind::kList: {
      std::string out = "[";
      bool first = true;
      for (const auto& item : node) {
        out += (first ? "" : ", ") + py_repr(item);
        first = false;
      }
      return out + "]";
    }
    case Kind::kDict: {
      std::string out = "{";
      bool first = true;
      for (const auto& item : node) {
        out += (first ? "" : ", ") + py_repr(item.first) + ": " +
               py_repr(item.second);
        first = false;
      }
      return out + "}";
    }
  }
  return "";
}

// What dict.get(key) returns: the last of duplicate keys, as PyYAML keeps
// (yaml-cpp's operator[] finds the first), or a null node for None.
YAML::Node get(const YAML::Node& map, std::string_view key) {
  std::optional<YAML::Node> found;
  if (map.IsMap()) {
    for (const auto& item : map) {
      if (item.first.IsScalar() && item.first.Scalar() == key) {
        found.emplace(item.second);
      }
    }
  }
  return found ? *found : YAML::Node();
}

YAML::Node section(const YAML::Node& parent, std::string_view key) {
  YAML::Node value = get(parent, key);
  if (!value.IsMap()) {
    fail(str(key) + ": require a configuration mapping");
  }
  return value;
}

double finite_field(const YAML::Node& raw, std::string_view name,
                    std::string_view field) {
  const std::optional<double> value = finite_number(get(raw, field));
  if (!value) {
    fail(str(name) + "." + str(field) + ": require a finite number");
  }
  return *value;
}

double non_negative_field(const YAML::Node& raw, std::string_view name,
                          std::string_view field) {
  const std::optional<double> value = finite_number(get(raw, field));
  if (!value || *value < 0) {
    fail(str(name) + "." + str(field) +
         ": require a finite non-negative number");
  }
  return *value;
}

Vec3 three_numbers(const YAML::Node& raw, std::string_view name,
                   std::string_view field) {
  const YAML::Node values = get(raw, field);
  Vec3 out{};
  bool valid = values.IsSequence() && values.size() == out.size();
  for (std::size_t i = 0; valid && i < out.size(); ++i) {
    const std::optional<double> value = finite_number(values[i]);
    valid = value.has_value();
    out.at(i) = value.value_or(0.0);
  }
  if (!valid) {
    fail(str(name) + "." + str(field) + ": require three finite numbers");
  }
  return out;
}

// Python takes any positive int; past INT_MAX this refuses what it would
// take, an image over two billion pixels wide.
int image_size(const YAML::Node& raw, std::string_view field) {
  const YAML::Node node = get(raw, field);
  if (kind_of(node) == Kind::kInt) {
    const IntValue value = int_value(node.Scalar());
    if (!value.negative && value.fits && value.magnitude > 0 &&
        value.magnitude <= INT_MAX) {
      return static_cast<int>(value.magnitude);
    }
  }
  fail("stereo_camera." + str(field) + ": require a positive integer");
}

Imu load_imu(const YAML::Node& raw) {
  if (!raw.IsMap()) {
    fail("imu: require a configuration mapping");
  }
  Imu imu;
  imu.update_rate_hz = non_negative_field(raw, "imu", "update_rate_hz");
  imu.noise_bandwidth_hz = non_negative_field(raw, "imu", "noise_bandwidth_hz");
  imu.gyro_noise_density_rad_s_sqrt_hz =
      non_negative_field(raw, "imu", "gyro_noise_density_rad_s_sqrt_hz");
  imu.accel_noise_density_m_s2_sqrt_hz =
      non_negative_field(raw, "imu", "accel_noise_density_m_s2_sqrt_hz");
  imu.gyro_bias_stddev_rad_s =
      non_negative_field(raw, "imu", "gyro_bias_stddev_rad_s");
  imu.accel_bias_stddev_m_s2 =
      non_negative_field(raw, "imu", "accel_bias_stddev_m_s2");
  if (imu.update_rate_hz <= 0) {
    fail("imu.update_rate_hz: require a positive rate");
  }
  if (imu.noise_bandwidth_hz > imu.update_rate_hz / 2) {
    fail("imu.noise_bandwidth_hz: cannot exceed Nyquist frequency");
  }
  return imu;
}

Brakes load_brakes(const YAML::Node& raw) {
  if (!raw.IsMap()) {
    fail("brakes: require a configuration mapping");
  }
  Brakes brakes;
  brakes.service_max_decel_mps2 =
      non_negative_field(raw, "brakes", "service_max_decel_mps2");
  brakes.ebs_decel_mps2 = non_negative_field(raw, "brakes", "ebs_decel_mps2");
  brakes.ebs_reaction_s = non_negative_field(raw, "brakes", "ebs_reaction_s");
  if (brakes.service_max_decel_mps2 <= 0) {
    fail("brakes.service_max_decel_mps2: require a positive deceleration");
  }
  if (brakes.ebs_decel_mps2 <= 0) {
    fail("brakes.ebs_decel_mps2: require a positive deceleration");
  }
  return brakes;
}

StereoCamera load_stereo_camera(const YAML::Node& raw) {
  if (!raw.IsMap()) {
    fail("stereo_camera: require a configuration mapping");
  }
  const YAML::Node model = get(raw, "model");
  if (kind_of(model) != Kind::kStr || model.Scalar() != "zed2i") {
    fail("stereo_camera.model: require zed2i");
  }
  StereoCamera camera;
  camera.model = "zed2i";
  camera.lens_focal_length_mm =
      finite_field(raw, "stereo_camera", "lens_focal_length_mm");
  if (camera.lens_focal_length_mm != 2.1) {
    fail("stereo_camera.lens_focal_length_mm: require 2.1");
  }
  camera.baseline_m = finite_field(raw, "stereo_camera", "baseline_m");
  camera.update_rate_hz = finite_field(raw, "stereo_camera", "update_rate_hz");
  const double fov_deg =
      finite_field(raw, "stereo_camera", "horizontal_fov_deg");
  if (camera.baseline_m <= 0) {
    fail("stereo_camera.baseline_m: require a positive value");
  }
  if (camera.update_rate_hz <= 0) {
    fail("stereo_camera.update_rate_hz: require a positive value");
  }
  if (fov_deg <= 0 || fov_deg >= 180) {
    fail("stereo_camera.horizontal_fov_deg: require 0 < FOV < 180");
  }
  camera.image_width = image_size(raw, "image_width");
  camera.image_height = image_size(raw, "image_height");
  camera.position_m = three_numbers(raw, "stereo_camera", "position_m");
  camera.rpy_rad = three_numbers(raw, "stereo_camera", "rpy_rad");
  camera.horizontal_fov_rad = fov_deg * kDegToRad;
  return camera;
}

// The numbers that load_vehicle() takes from vehicle.yml.
struct Dynamics {
  double wheelbase_m = 0.0;
  double track_m = 0.0;
  double wheel_radius_m = 0.0;
  double chassis_mass_kg = 0.0;
  Vec3 chassis_inertia_kg_m2{};
  Vec3 chassis_cg_m{};
  double front_wheel_mass_kg = 0.0;
  double rear_wheel_mass_kg = 0.0;
};

[[noreturn]] void dynamics_fail(const std::string& label,
                                std::string_view message) {
  fail(str(kDynamicsName) + ": " + label + ": " + str(message));
}

// The last part of a dotted label is the key, as the Python loader reads it.
std::string_view last_key(std::string_view label) {
  const std::size_t dot = label.rfind('.');
  return dot == std::string_view::npos ? label : label.substr(dot + 1);
}

YAML::Node dynamics_section(const YAML::Node& raw, const std::string& label) {
  YAML::Node value = get(raw, last_key(label));
  if (!value.IsMap()) {
    dynamics_fail(label, "require a configuration mapping");
  }
  return value;
}

double dynamics_number(const YAML::Node& raw, const std::string& label) {
  const std::optional<double> value = finite_number(get(raw, last_key(label)));
  if (!value) {
    dynamics_fail(label, "require a finite number");
  }
  return *value;
}

Vec3 dynamics_point(const YAML::Node& raw, const std::string& label) {
  const YAML::Node values = get(raw, last_key(label));
  Vec3 out{};
  bool valid = values.IsSequence() && values.size() == out.size();
  for (std::size_t i = 0; valid && i < out.size(); ++i) {
    const std::optional<double> value = finite_number(values[i]);
    valid = value.has_value();
    out.at(i) = value.value_or(0.0);
  }
  if (!valid) {
    dynamics_fail(label, "require three finite numbers");
  }
  return out;
}

Vec3 dynamics_principal_inertia(const YAML::Node& raw,
                                const std::string& label) {
  const YAML::Node rows = get(raw, last_key(label));
  Vec3 out{};
  bool valid = rows.IsSequence() && rows.size() == out.size();
  for (std::size_t i = 0; valid && i < out.size(); ++i) {
    const YAML::Node row = rows[i];
    valid = row.IsSequence() && row.size() == out.size();
    for (std::size_t j = 0; valid && j < out.size(); ++j) {
      const std::optional<double> value = finite_number(row[j]);
      valid = value.has_value();
      if (valid && i == j) {
        out.at(i) = *value;
      }
    }
  }
  if (!valid) {
    dynamics_fail(label, "require a 3 by 3 matrix of finite numbers");
  }
  return out;
}

// Sums the axle's unsprung parts on one side, in file order. A repeated
// part name counts once, with its last value, as a Python dict keeps it.
double dynamics_wheel_mass(const YAML::Node& axle, const std::string& side) {
  const YAML::Node masses = dynamics_section(axle, side + ".masses");
  std::vector<std::string> seen;
  double total = 0.0;
  for (const auto& item : masses) {
    if (kind_of(item.first) != Kind::kStr) {
      dynamics_fail(side + ".masses", "require part names that are strings");
    }
    const std::string& part = item.first.Scalar();
    if (std::ranges::find(seen, part) != seen.end()) {
      continue;
    }
    seen.push_back(part);
    std::string label = side;
    label += ".masses.";
    label += part;
    const YAML::Node values = get(masses, part);
    if (!values.IsMap()) {
      dynamics_fail(label, "require a configuration mapping");
    }
    label += ".mass_kg";
    total += dynamics_number(values, label);
  }
  if (!(total > 0)) {
    dynamics_fail(side + ".masses", "require a positive total mass");
  }
  return total;
}

YAML::Node parse(const std::filesystem::path& path);

Dynamics load_dynamics(const std::filesystem::path& path) {
  const YAML::Node raw = parse(path);
  const std::string source = path.string();
  if (!raw.IsMap()) {
    fail(source + ": expected a mapping at the top level");
  }
  const YAML::Node schema = get(raw, "schema");
  if (kind_of(schema) != Kind::kStr || schema.Scalar() != kDynamicsSchema) {
    fail(source + ": expected schema 'boblib.vehicle.v1', got " +
         py_repr(schema));
  }
  Dynamics dynamics;
  const YAML::Node sprung = dynamics_section(raw, "sprung_mass");
  dynamics.chassis_mass_kg = dynamics_number(sprung, "sprung_mass.mass_kg");
  dynamics.chassis_inertia_kg_m2 =
      dynamics_principal_inertia(sprung, "sprung_mass.inertia_kg_m2");
  const Vec3 cg = dynamics_point(sprung, "sprung_mass.cg_m");
  std::array<Vec3, 2> centers{};
  std::array<double, 2> radii{};
  std::array<double, 2> wheel_masses{};
  const std::array<std::string, 2> sides{"front", "rear"};
  for (std::size_t i = 0; i < sides.size(); ++i) {
    const std::string& side = sides.at(i);
    const YAML::Node axle = dynamics_section(raw, side);
    const YAML::Node suspension = dynamics_section(axle, side + ".suspension");
    centers.at(i) =
        dynamics_point(suspension, side + ".suspension.wheel_center_m");
    radii.at(i) = dynamics_number(dynamics_section(axle, side + ".wheel"),
                                  side + ".wheel.radius_m");
    wheel_masses.at(i) = dynamics_wheel_mass(axle, side);
  }
  // vehicle.yml stores the left wheels (y > 0), with x = 0 at the front axle.
  dynamics.wheelbase_m = centers[0][0] - centers[1][0];
  if (!(dynamics.wheelbase_m > 0)) {
    dynamics_fail("rear.suspension.wheel_center_m",
                  "require the rear axle behind the front axle");
  }
  if (!(centers[0][1] > 0)) {
    dynamics_fail("front.suspension.wheel_center_m",
                  "require the left wheel centre (y > 0)");
  }
  if (!(std::abs(centers[0][1] - centers[1][1]) <= kSameAxleToleranceM / 2.0)) {
    dynamics_fail("rear.suspension.wheel_center_m",
                  "require the front track within 1 mm");
  }
  if (!(radii[0] > 0)) {
    dynamics_fail("front.wheel.radius_m", "require a positive radius");
  }
  if (!(std::abs(radii[0] - radii[1]) <= kSameAxleToleranceM)) {
    dynamics_fail("rear.wheel.radius_m",
                  "require the front radius within 1 mm");
  }
  // From the rear axle on the ground, as autonomy measures (z = 0 is the
  // ground in vehicle.yml too).
  dynamics.chassis_cg_m = Vec3{cg[0] - centers[1][0], cg[1], cg[2]};
  if (!(dynamics.chassis_cg_m[0] > 0)) {
    dynamics_fail("sprung_mass.cg_m",
                  "require the centre of mass between the axles");
  }
  if (!(dynamics.chassis_cg_m[0] < dynamics.wheelbase_m)) {
    dynamics_fail("sprung_mass.cg_m",
                  "require the centre of mass between the axles");
  }
  if (!(dynamics.chassis_cg_m[2] > 0)) {
    dynamics_fail("sprung_mass.cg_m",
                  "require the centre of mass above the ground");
  }
  dynamics.track_m = 2.0 * centers[0][1];
  dynamics.wheel_radius_m = radii[0];
  dynamics.front_wheel_mass_kg = wheel_masses[0];
  dynamics.rear_wheel_mass_kg = wheel_masses[1];
  return dynamics;
}

YAML::Node parse(const std::filesystem::path& path) {
  std::ifstream file(path, std::ios::binary);
  if (!file) {
    throw std::runtime_error(path.string() + ": cannot open the file");
  }
  // Read in blocks: `text << file.rdbuf()` hides a read error, such as
  // EISDIR for a directory, in the output stream's failbit. Only a read
  // that stops at end of file is a successful one.
  std::string text;
  std::array<char, 4096> block{};
  while (file.read(block.data(), block.size()) || file.gcount() > 0) {
    text.append(block.data(), static_cast<std::size_t>(file.gcount()));
  }
  if (file.bad() || !file.eof()) {
    throw std::runtime_error(path.string() + ": cannot read the file");
  }
  std::vector<YAML::Node> documents;
  try {
    documents = YAML::LoadAll(text);
  } catch (const YAML::Exception& error) {
    fail(path.string() + ": " + error.what());
  }
  // safe_load refuses a second document rather than ignore it.
  if (documents.size() > 1) {
    fail(path.string() + ": expected a single document in the stream");
  }
  return documents.empty() ? YAML::Node() : documents.front();
}

}  // namespace

Vehicle load_vehicle(const std::filesystem::path& path) {
  const YAML::Node raw = parse(path);
  const std::string source = path.string();
  if (!raw.IsMap()) {
    fail(source + ": expected a mapping at the top level");
  }
  const YAML::Node schema = get(raw, "schema");
  if (kind_of(schema) != Kind::kStr || schema.Scalar() != kSchema) {
    fail(source + ": expected schema 'lhr.vehicle.v2', got " + py_repr(schema));
  }
  const Dynamics dynamics = load_dynamics(path.parent_path() / kDynamicsName);
  const YAML::Node name = get(section(raw, "vehicle"), "name");
  if (kind_of(name) != Kind::kStr) {
    fail("vehicle.name: require a string");
  }
  const YAML::Node geometry = section(raw, "geometry");
  const YAML::Node steering = section(raw, "steering");
  const YAML::Node limits = section(raw, "limits");
  const YAML::Node sensors = section(raw, "sensors");
  const YAML::Node lidar = section(sensors, "lidar");

  Vehicle vehicle;
  vehicle.name = name.Scalar();
  vehicle.wheelbase_m = dynamics.wheelbase_m;
  vehicle.track_m = dynamics.track_m;
  vehicle.wheel_radius_m = dynamics.wheel_radius_m;
  vehicle.wheel_width_m = finite_field(geometry, "geometry", "wheel_width_m");
  vehicle.body_length_m = finite_field(geometry, "geometry", "body_length_m");
  vehicle.body_width_m = finite_field(geometry, "geometry", "body_width_m");
  vehicle.body_height_m = finite_field(geometry, "geometry", "body_height_m");
  vehicle.body_center_x_m =
      finite_field(geometry, "geometry", "body_center_x_m");
  vehicle.body_center_z_m =
      finite_field(geometry, "geometry", "body_center_z_m");
  vehicle.chassis_z_m = finite_field(geometry, "geometry", "chassis_z_m");
  vehicle.chassis_mass_kg = dynamics.chassis_mass_kg;
  vehicle.chassis_inertia_kg_m2 = dynamics.chassis_inertia_kg_m2;
  vehicle.chassis_cg_m = dynamics.chassis_cg_m;
  vehicle.front_wheel_mass_kg = dynamics.front_wheel_mass_kg;
  vehicle.rear_wheel_mass_kg = dynamics.rear_wheel_mass_kg;
  vehicle.max_steer_rad = finite_field(steering, "steering", "max_angle_rad");
  vehicle.max_steer_rate_rad_s =
      finite_field(steering, "steering", "max_rate_rad_s");
  vehicle.max_speed_mps = finite_field(limits, "limits", "max_speed_mps");
  vehicle.lidar_position_m = three_numbers(lidar, "lidar", "position_m");
  vehicle.lidar_rpy_rad = three_numbers(lidar, "lidar", "rpy_rad");
  vehicle.lidar_range_noise_std_m =
      non_negative_field(lidar, "lidar", "range_noise_std_m");
  vehicle.stereo_camera = load_stereo_camera(get(sensors, "stereo_camera"));
  vehicle.imu = load_imu(get(sensors, "imu"));
  vehicle.brakes = load_brakes(get(raw, "brakes"));
  return vehicle;
}

}  // namespace vehicle_loader
