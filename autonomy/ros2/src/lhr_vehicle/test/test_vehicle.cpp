// The C++ loader on its own, also run under the sanitizers.
// test_cross_language.py checks it against the Python loader case by case.
#include <gtest/gtest.h>

#include <cmath>
#include <filesystem>
#include <fstream>
#include <numbers>
#include <random>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "lhr_vehicle/vehicle.hpp"

namespace lhr_vehicle
{
namespace
{

// A complete, valid vehicle file with made-up numbers. Each key occurs once
// after its section header, which is what Edit relies on.
constexpr const char * kFixture = R"(schema: lhr.vehicle.v2
vehicle:
  name: test_car
geometry:
  wheel_width_m: 0.15
  body_length_m: 2.2
  body_width_m: 1.0
  body_height_m: 0.25
  body_center_x_m: 0.9
  body_center_z_m: 0.3
  chassis_z_m: 0.35
steering:
  max_angle_rad: 0.5
  max_rate_rad_s: 10.0
limits:
  max_speed_mps: 15.0
brakes:
  service_max_decel_mps2: 3.0
  ebs_decel_mps2: 6.0
  ebs_reaction_s: 0.2
sensors:
  imu:
    update_rate_hz: 100.0
    noise_bandwidth_hz: 50.0
    gyro_noise_density_rad_s_sqrt_hz: 0.0001
    accel_noise_density_m_s2_sqrt_hz: 0.001
    gyro_bias_stddev_rad_s: 0.005
    accel_bias_stddev_m_s2: 0.13
  lidar:
    position_m: [0.6, 0.0, 1.0]
    rpy_rad: [3.0, 0.1, 0.0]
    range_noise_std_m: 0.02
  stereo_camera:
    model: zed2i
    lens_focal_length_mm: 2.1
    baseline_m: 0.12
    position_m: [0.6, 0.0, 1.1]
    rpy_rad: [0.0, 0.08, 0.0]
    image_width: 1280
    image_height: 720
    update_rate_hz: 30.0
    horizontal_fov_deg: 90.0
)";

// The vehicle.yml beside it: only the keys the loader reads, with made-up
// numbers. The front axle is at x = 0 and the left wheels have y > 0.
constexpr const char * kDynamics = R"(schema: boblib.vehicle.v1
sprung_mass:
  mass_kg: 160.0
  cg_m: [-0.9, 0.0, 0.3]
  inertia_kg_m2:
  - [10.0, 0.5, 0.0]
  - [0.5, 50.0, 0.0]
  - [0.0, 0.0, 55.0]
front:
  suspension:
    wheel_center_m: [0.0, 0.6, 0.2]
  wheel:
    radius_m: 0.2
  masses:
    unsprung:
      mass_kg: 7.0
    tie_rod:
      mass_kg: 1.5
rear:
  suspension:
    wheel_center_m: [-1.5, 0.6, 0.2]
  wheel:
    radius_m: 0.2
  masses:
    unsprung:
      mass_kg: 8.0
)";

struct Edit
{
  std::string section;
  std::string key;
  std::string value;
};

// The fixture with the first `key:` after `section:` (or from the top, for
// an empty section) set to value.
std::string edited(const std::vector<Edit> & edits)
{
  std::string text = kFixture;
  for (const Edit & edit : edits) {
    const std::size_t from = edit.section.empty() ? 0 : text.find(edit.section + ":");
    const std::size_t at = text.find(edit.key + ":", from);
    const std::size_t end = text.find('\n', at);
    text.replace(at, end - at, edit.key + ": " + edit.value);
  }
  return text;
}

class VehicleFile : public ::testing::Test
{
protected:
  void SetUp() override
  {
    std::random_device device;
    dir_ = std::filesystem::temp_directory_path() /
           ("lhr_vehicle_test_" + std::to_string(device()) + "_" + std::to_string(device()));
    std::filesystem::create_directories(dir_);
    write_dynamics(kDynamics);
  }

  void TearDown() override { std::filesystem::remove_all(dir_); }

  void write_dynamics(const std::string & text) const
  {
    std::ofstream(dir_ / "vehicle.yml", std::ios::binary) << text;
  }

  std::filesystem::path write(const std::string & text) const
  {
    const std::filesystem::path path = dir_ / "autonomy.yml";
    std::ofstream(path, std::ios::binary) << text;
    return path;
  }

  Vehicle load(const std::vector<Edit> & edits) const { return load_vehicle(write(edited(edits))); }

  // The invalid_argument message for the file, or why there wasn't one.
  std::string refusal(const std::string & text) const
  {
    const std::filesystem::path path = write(text);
    try {
      load_vehicle(path);
    } catch (const std::invalid_argument & e) {
      return e.what();
    } catch (const std::exception & e) {
      return std::string("not invalid_argument: ") + e.what();
    }
    return "loaded";
  }

  std::string refusal(const std::vector<Edit> & edits) const { return refusal(edited(edits)); }

  // What the schema error says after the path.
  std::string schema_refusal(const std::string & schema) const
  {
    const std::string message = refusal({{"", "schema", schema}});
    const std::string prefix = (dir_ / "autonomy.yml").string() + ": ";
    return message.starts_with(prefix) ? message.substr(prefix.size()) : message;
  }

  std::filesystem::path dir_;
};

TEST_F(VehicleFile, LoadsEveryField)
{
  const Vehicle v = load({});
  EXPECT_EQ(v.name, "test_car");
  EXPECT_EQ(v.wheelbase_m, 1.5);
  EXPECT_EQ(v.chassis_z_m, 0.35);
  EXPECT_EQ(v.body_center_x_m, 0.9);
  EXPECT_EQ(v.body_center_z_m, 0.3);
  EXPECT_EQ(v.track_m, 1.2);
  EXPECT_EQ(v.wheel_radius_m, 0.2);
  EXPECT_EQ(v.wheel_width_m, 0.15);
  EXPECT_EQ(v.chassis_mass_kg, 160.0);
  EXPECT_EQ(v.chassis_inertia_kg_m2, (Vec3{10.0, 50.0, 55.0}));
  // 0.9 m behind the front axle is 0.6 m ahead of the rear axle.
  EXPECT_NEAR(v.chassis_cg_m[0], 0.6, 1e-12);
  EXPECT_EQ(v.chassis_cg_m[1], 0.0);
  EXPECT_EQ(v.chassis_cg_m[2], 0.3);
  EXPECT_EQ(v.front_wheel_mass_kg, 8.5);
  EXPECT_EQ(v.rear_wheel_mass_kg, 8.0);
  EXPECT_EQ(v.max_steer_rate_rad_s, 10.0);
  EXPECT_EQ(v.max_speed_mps, 15.0);
  EXPECT_EQ(v.lidar_position_m, (Vec3{0.6, 0.0, 1.0}));
  EXPECT_EQ(v.lidar_rpy_rad, (Vec3{3.0, 0.1, 0.0}));
  EXPECT_EQ(v.lidar_range_noise_std_m, 0.02);
  EXPECT_EQ(v.stereo_camera.model, "zed2i");
  EXPECT_EQ(v.stereo_camera.image_width, 1280);
  EXPECT_EQ(v.stereo_camera.image_height, 720);
  EXPECT_EQ(v.stereo_camera.position_m, (Vec3{0.6, 0.0, 1.1}));
  EXPECT_EQ(v.stereo_camera.horizontal_fov_rad, 90.0 * (std::numbers::pi / 180.0));
  EXPECT_EQ(v.imu.accel_bias_stddev_m_s2, 0.13);
  EXPECT_EQ(v.brakes.ebs_reaction_s, 0.2);
}

TEST(Derived, MatchThePythonProperties)
{
  const Imu imu{
    .noise_bandwidth_hz = 50.0,
    .gyro_noise_density_rad_s_sqrt_hz = 2.0,
    .accel_noise_density_m_s2_sqrt_hz = 3.0};
  EXPECT_EQ(imu.gyro_stddev_rad_s(), 2.0 * std::sqrt(50.0));
  EXPECT_EQ(imu.accel_stddev_m_s2(), 3.0 * std::sqrt(50.0));

  StereoCamera camera;
  camera.image_width = 1280;
  camera.image_height = 720;
  camera.horizontal_fov_rad = std::numbers::pi / 2.0;
  // Not exact: the compiler may fold this tan and round it differently from
  // libm. The cross-language test compares the real value exactly.
  EXPECT_DOUBLE_EQ(camera.fx_px(), 1280.0 / (2.0 * std::tan(std::numbers::pi / 4.0)));
  EXPECT_EQ(camera.fy_px(), camera.fx_px());
  EXPECT_EQ(camera.cx_px(), 640.0);
  EXPECT_EQ(camera.cy_px(), 360.0);

  Vehicle vehicle;
  vehicle.wheelbase_m = 1.5;
  vehicle.track_m = 1.25;
  EXPECT_EQ(vehicle.chassis_center_x_m(), 0.75);
  EXPECT_EQ(vehicle.half_track_m(), 0.625);
  vehicle.body_center_x_m = 1.0;
  vehicle.body_length_m = 3.0;
  EXPECT_EQ(vehicle.body_front_x_m(), 2.5);
  EXPECT_EQ(vehicle.body_rear_x_m(), -0.5);
}

TEST(SourceFile, LoadsOrion)
{
  // The numbers themselves are pinned against Python in
  // test_cross_language.py, not repeated here.
  const Vehicle v = load_vehicle(LHR_VEHICLE_YAML);
  EXPECT_FALSE(v.name.empty());
  EXPECT_GT(v.wheelbase_m, 0.0);
  EXPECT_EQ(v.stereo_camera.model, "zed2i");
  EXPECT_GT(v.stereo_camera.fx_px(), 0.0);
}

TEST_F(VehicleFile, ReadsPyYamlNumberSpellings)
{
  const std::vector<std::pair<std::string, double>> cases{
    {"2", 2.0},  {"0x1F", 31.0},      {"010", 8.0},     {"0b11", 3.0},      {"1_000", 1000.0},
    {"-0", 0.0}, {"1_000.5", 1000.5}, {"1:30", 90.0},   {"-1:30.5", -90.5}, {".5", 0.5},
    {"1.", 1.0}, {"+1.5", 1.5},       {"1.5E+1", 15.0}, {"-1.5", -1.5},     {"1.0e+2", 100.0}};
  for (const auto & [text, expected] : cases) {
    EXPECT_EQ(load({{"geometry", "wheel_width_m", text}}).wheel_width_m, expected) << text;
  }
}

TEST_F(VehicleFile, RefusesWhatIsNotAPlainFiniteNumber)
{
  // Strings to PyYAML (quoted, 1e5 with no dot, an unsigned exponent, a
  // signed leading dot), booleans, null, non-finite, collections, dates and
  // explicit tags. Python reads !!float 1.5 as a number; the C++ loader
  // doesn't mirror explicit tags and refuses it.
  for (const std::string text :
       {"\"1.5\"", "'2'",    "1e5",        "1.0e5", "+.5",       "yes",        "true",
        "Off",     "~",      "null",       "",      ".inf",      "-.inf",      ".nan",
        "[1]",     "{a: 1}", "2026-12-03", "=",     "!!str 1.5", "!!float 1.5"}) {
    EXPECT_EQ(
      refusal({{"geometry", "wheel_width_m", text}}),
      "geometry.wheel_width_m: require a finite number")
      << text;
  }
}

TEST_F(VehicleFile, KeepsTheLastOfDuplicateKeys)
{
  // As PyYAML does; yaml-cpp's own lookup would find the first.
  EXPECT_EQ(load({{"geometry", "wheel_width_m", "0.15\n  wheel_width_m: 0.2"}}).wheel_width_m, 0.2);
}

TEST_F(VehicleFile, QuotesTheSchemaLikePythonRepr)
{
  const std::string expected = "expected schema 'lhr.vehicle.v2', got ";
  const std::vector<std::pair<std::string, std::string>> cases{
    {"lhr.vehicle.v0", "'lhr.vehicle.v0'"},
    {"", "None"},
    {"2", "2"},
    {"-0", "0"},
    {"0x10", "16"},
    {"1:30", "90"},
    {"1.5", "1.5"},
    {"123.0", "123.0"},
    {"0.0001", "0.0001"},
    {"0.00001", "1e-05"},
    {"1000000000000000.0", "1000000000000000.0"},
    {"1.0e+16", "1e+16"},
    {"123456789012345678.0", "1.2345678901234568e+17"},
    {"-0.0", "-0.0"},
    {"-.inf", "-inf"},
    {".nan", "nan"},
    {"yes", "True"},
    {"off", "False"},
    {"[a, 1, [~]]", "['a', 1, [None]]"},
    {"{a: b, 1: 2.5}", "{'a': 'b', 1: 2.5}"},
    {"\"it's\"", "\"it's\""},
    {"'it''s \"x\"'", "'it\\'s \"x\"'"},
    {"\"tab\\there\\\\\"", "'tab\\there\\\\'"},
    {"\"\\x01\"", "'\\x01'"}};
  for (const auto & [schema, repr] : cases) {
    EXPECT_EQ(schema_refusal(schema), expected + repr) << schema;
  }
}

TEST_F(VehicleFile, RefusesEachCheckWithThePythonMessage)
{
  const std::vector<std::pair<std::vector<Edit>, std::string>> cases{
    {{{"vehicle", "name", "123"}}, "vehicle.name: require a string"},
    {{{"vehicle", "name", "2026-12-03"}}, "vehicle.name: require a string"},
    {{{"lidar", "position_m", "[1, 2]"}}, "lidar.position_m: require three finite numbers"},
    {{{"lidar", "rpy_rad", "[0, .nan, 0]"}}, "lidar.rpy_rad: require three finite numbers"},
    {{{"lidar", "range_noise_std_m", "-0.01"}},
     "lidar.range_noise_std_m: require a finite non-negative number"},
    {{{"imu", "gyro_noise_density_rad_s_sqrt_hz", "-0.0001"}},
     "imu.gyro_noise_density_rad_s_sqrt_hz: require a finite non-negative number"},
    {{{"imu", "update_rate_hz", "0"}}, "imu.update_rate_hz: require a positive rate"},
    {{{"imu", "noise_bandwidth_hz", "50.000001"}},
     "imu.noise_bandwidth_hz: cannot exceed Nyquist frequency"},
    {{{"stereo_camera", "model", "zedm"}}, "stereo_camera.model: require zed2i"},
    {{{"stereo_camera", "lens_focal_length_mm", "4.6"}},
     "stereo_camera.lens_focal_length_mm: require 2.1"},
    {{{"stereo_camera", "baseline_m", "0"}}, "stereo_camera.baseline_m: require a positive value"},
    {{{"stereo_camera", "update_rate_hz", "-1"}},
     "stereo_camera.update_rate_hz: require a positive value"},
    {{{"stereo_camera", "horizontal_fov_deg", "180"}},
     "stereo_camera.horizontal_fov_deg: require 0 < FOV < 180"},
    {{{"stereo_camera", "image_width", "1280.0"}},
     "stereo_camera.image_width: require a positive integer"},
    {{{"stereo_camera", "image_height", "-0"}},
     "stereo_camera.image_height: require a positive integer"},
    {{{"stereo_camera", "rpy_rad", "[0, null, 0]"}},
     "stereo_camera.rpy_rad: require three finite numbers"},
    {{{"brakes", "ebs_decel_mps2", "0"}}, "brakes.ebs_decel_mps2: require a positive deceleration"},
    {{{"brakes", "ebs_reaction_s", "true"}},
     "brakes.ebs_reaction_s: require a finite non-negative number"}};
  for (const auto & [edits, message] : cases) {
    EXPECT_EQ(refusal(edits), message) << message;
  }
}

TEST_F(VehicleFile, RefusesASectionThatIsNotAMapping)
{
  // A repeated key at the end replaces the section, since the last wins.
  const std::vector<std::pair<std::string, std::string>> cases{
    {"vehicle: ~\n", "vehicle: require a configuration mapping"},
    {"geometry: [1]\n", "geometry: require a configuration mapping"},
    {"steering:\n", "steering: require a configuration mapping"},
    {"limits: '15'\n", "limits: require a configuration mapping"},
    {"brakes: ~\n", "brakes: require a configuration mapping"},
    {"sensors: ~\n", "sensors: require a configuration mapping"},
    {"  lidar: 1\n", "lidar: require a configuration mapping"},
    {"  imu: []\n", "imu: require a configuration mapping"},
    {"  stereo_camera: zed2i\n", "stereo_camera: require a configuration mapping"}};
  for (const auto & [tail, message] : cases) {
    EXPECT_EQ(refusal(std::string(kFixture) + tail), message) << tail;
  }
}

TEST_F(VehicleFile, TakesTheEdgesPythonTakes)
{
  // Bandwidth exactly at Nyquist, a hex image width and an int where a
  // float is usual.
  const Vehicle v = load(
    {{"imu", "noise_bandwidth_hz", "50"},
     {"stereo_camera", "image_width", "0x500"},
     {"brakes", "ebs_reaction_s", "0"}});
  EXPECT_EQ(v.imu.noise_bandwidth_hz, 50.0);
  EXPECT_EQ(v.stereo_camera.image_width, 1280);
  EXPECT_EQ(v.brakes.ebs_reaction_s, 0.0);
  // Past INT_MAX, which Python would take.
  EXPECT_EQ(
    refusal({{"stereo_camera", "image_width", "4294967296"}}),
    "stereo_camera.image_width: require a positive integer");
}

TEST_F(VehicleFile, RefusesAFileThatIsNotOneMapping)
{
  const std::string path = (dir_ / "autonomy.yml").string();
  EXPECT_EQ(
    refusal(std::string("# nothing here\n")), path + ": expected a mapping at the top level");
  EXPECT_EQ(refusal(std::string("- a\n- b\n")), path + ": expected a mapping at the top level");
  EXPECT_EQ(
    refusal(std::string(kFixture) + "---\nschema: lhr.vehicle.v2\n"),
    path + ": expected a single document in the stream");
  EXPECT_TRUE(refusal(std::string("geometry: [1\n")).starts_with(path + ": yaml-cpp: "));
}

TEST_F(VehicleFile, RefusesADynamicsFileThatBreaksAnAxleCheck)
{
  const std::string text = kDynamics;
  const auto with = [&text](const std::string & from, const std::string & to) {
    std::string edited_text = text;
    edited_text.replace(edited_text.find(from), from.size(), to);
    return edited_text;
  };
  const std::vector<std::pair<std::string, std::string>> cases{
    {with("schema: boblib.vehicle.v1", "schema: lhr.vehicle.v2"),
     "vehicle.yml: expected schema 'boblib.vehicle.v1', got 'lhr.vehicle.v2'"},
    {with("[-1.5, 0.6, 0.2]", "[0.5, 0.6, 0.2]"),
     "vehicle.yml: rear.suspension.wheel_center_m: require the rear axle behind the front axle"},
    {with("[-1.5, 0.6, 0.2]", "[-1.5, 0.602, 0.2]"),
     "vehicle.yml: rear.suspension.wheel_center_m: require the front track within 1 mm"},
    {with("[0.0, 0.6, 0.2]", "[0.0, -0.6, 0.2]"),
     "vehicle.yml: front.suspension.wheel_center_m: require the left wheel centre (y > 0)"},
    {with("  - [0.0, 0.0, 55.0]\n", "  - [0.0, 0.0]\n"),
     "vehicle.yml: sprung_mass.inertia_kg_m2: require a 3 by 3 matrix of finite numbers"},
    {with("cg_m: [-0.9, 0.0, 0.3]", "cg_m: [-0.9, 0.0]"),
     "vehicle.yml: sprung_mass.cg_m: require three finite numbers"},
    {with("cg_m: [-0.9, 0.0, 0.3]", "cg_m: [-1.6, 0.0, 0.3]"),
     "vehicle.yml: sprung_mass.cg_m: require the centre of mass between the axles"},
    {with("cg_m: [-0.9, 0.0, 0.3]", "cg_m: [0.1, 0.0, 0.3]"),
     "vehicle.yml: sprung_mass.cg_m: require the centre of mass between the axles"},
    {with("cg_m: [-0.9, 0.0, 0.3]", "cg_m: [-0.9, 0.0, 0.0]"),
     "vehicle.yml: sprung_mass.cg_m: require the centre of mass above the ground"},
    {with("    unsprung:\n      mass_kg: 8.0", "    unsprung:\n      mass_kg: 0"),
     "vehicle.yml: rear.masses: require a positive total mass"}};
  for (const auto & [dynamics, message] : cases) {
    write_dynamics(dynamics);
    const std::string got = refusal(std::vector<Edit>{});
    EXPECT_TRUE(got.ends_with(message)) << got;
  }
}

TEST_F(VehicleFile, AMissingDynamicsFileIsAnIoError)
{
  std::filesystem::remove(dir_ / "vehicle.yml");
  const std::string got = refusal(std::vector<Edit>{});
  EXPECT_EQ(
    got, "not invalid_argument: " + (dir_ / "vehicle.yml").string() + ": cannot open the file");
}

TEST_F(VehicleFile, ADirectoryDynamicsFileIsAnIoError)
{
  std::filesystem::remove(dir_ / "vehicle.yml");
  std::filesystem::create_directory(dir_ / "vehicle.yml");
  const std::string got = refusal(std::vector<Edit>{});
  EXPECT_EQ(
    got, "not invalid_argument: " + (dir_ / "vehicle.yml").string() + ": cannot read the file");
}

TEST_F(VehicleFile, ADirectoryIsAnIoError)
{
  const std::filesystem::path path = dir_ / "folder.yaml";
  std::filesystem::create_directory(path);
  try {
    load_vehicle(path);
    FAIL() << "loaded a directory";
  } catch (const std::invalid_argument & e) {
    FAIL() << "an unreadable file is not a malformed one: " << e.what();
  } catch (const std::runtime_error & e) {
    EXPECT_EQ(std::string(e.what()), path.string() + ": cannot read the file");
  }
}

TEST_F(VehicleFile, AnEmptyFileIsMalformedNotAnIoError)
{
  EXPECT_EQ(
    refusal(""), (dir_ / "autonomy.yml").string() + ": expected a mapping at the top level");
}

TEST_F(VehicleFile, AMissingFileIsAnIoError)
{
  const std::filesystem::path path = dir_ / "absent.yaml";
  try {
    load_vehicle(path);
    FAIL() << "loaded a file that doesn't exist";
  } catch (const std::invalid_argument & e) {
    FAIL() << "a missing file is not a malformed one: " << e.what();
  } catch (const std::runtime_error & e) {
    EXPECT_EQ(std::string(e.what()), path.string() + ": cannot open the file");
  }
}

}  // namespace
}  // namespace lhr_vehicle
