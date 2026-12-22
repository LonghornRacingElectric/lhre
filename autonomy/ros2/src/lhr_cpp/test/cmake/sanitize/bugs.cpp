#include "bugs.hpp"

#include <mutex>
#include <thread>
#include <vector>

namespace sanitize_case
{

int read_element(int index)
{
  const std::vector<int> values(4, 1);
  return values.data()[index];
}

int add_one(int value) { return value + 1; }

int count_from_two_threads(int per_thread, bool racy)
{
  int count = 0;
  std::mutex lock;
  auto work = [&] {
    for (int i = 0; i < per_thread; ++i) {
      if (racy) {
        ++count;
      } else {
        const std::lock_guard<std::mutex> guard(lock);
        ++count;
      }
    }
  };
  std::thread first(work);
  std::thread second(work);
  first.join();
  second.join();
  return count;
}

}  // namespace sanitize_case