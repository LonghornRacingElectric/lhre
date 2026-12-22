#include "core.hpp"

namespace fixture
{

void Core::start()
{
  worker_ = std::thread([] {});
}

}  // namespace fixture
