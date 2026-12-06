// Must fail at line 9: the shell starts a thread of its own.
#include "core.hpp"

namespace fixture
{

void on_message()
{
  std::thread worker([] {});
  worker.join();
}

}  // namespace fixture
