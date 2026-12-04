// Loads the installed vehicle file through the exported target, as a shell
// would at startup.
#include <iostream>

#include "lhr_vehicle/vehicle.hpp"

int main()
{
  const lhr_vehicle::Vehicle vehicle = lhr_vehicle::load_vehicle();
  std::cout << "loaded " << vehicle.name << " from " << lhr_vehicle::config_path().string() << "\n";
  return vehicle.wheelbase_m > 0.0 ? 0 : 1;
}
