#include "lhr_vehicle/vehicle.hpp"

// PackageNotFoundError is declared here, not in the share-directory header.
#include <ament_index_cpp/get_package_prefix.hpp>
#include <ament_index_cpp/get_package_share_directory.hpp>
#include <filesystem>
#include <stdexcept>
#include <string>

namespace lhr_vehicle
{

std::filesystem::path config_path()
{
  const std::string config_name = "autonomy.yml";
  std::filesystem::path share;
  try {
    share = ament_index_cpp::get_package_share_directory("lhr_vehicle");
  } catch (const ament_index_cpp::PackageNotFoundError & error) {
    throw std::runtime_error(config_name + " not found; " + error.what());
  }
  std::filesystem::path candidate = share / "config" / config_name;
  if (!std::filesystem::exists(candidate)) {
    throw std::runtime_error(config_name + " not found; looked in: " + candidate.string());
  }
  return candidate;
}

Vehicle load_vehicle() { return load_vehicle(config_path()); }

}  // namespace lhr_vehicle
