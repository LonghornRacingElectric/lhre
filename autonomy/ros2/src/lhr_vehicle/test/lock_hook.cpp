// Lets a test choose what a thread does at its next lock of Fast DDS (test_dds_port_lock.py).
// The process loads this library with LD_PRELOAD.

#include <dlfcn.h>
#include <pthread.h>

#include <chrono>
#include <csignal>
#include <ctime>
#include <thread>
#include <utility>

namespace
{
enum class Action
{
  none,
  wait,
  die
};

Action & next_lock()
{
  thread_local Action action = Action::none;
  return action;
}
}  // namespace

// This thread waits for 2 s before its next lock.
extern "C" void wait_before_lock() { next_lock() = Action::wait; }

// The process dies when this thread gets its next lock, so it dies with the lock.
extern "C" void die_with_lock() { next_lock() = Action::die; }

extern "C" int pthread_mutex_timedlock(pthread_mutex_t * mutex, const timespec * abstime) noexcept
{
  static auto * const lock = reinterpret_cast<int (*)(pthread_mutex_t *, const timespec *)>(
    dlsym(RTLD_NEXT, "pthread_mutex_timedlock"));
  const Action action = std::exchange(next_lock(), Action::none);
  timespec end = *abstime;
  if (action == Action::wait) {
    std::this_thread::sleep_for(std::chrono::seconds(2));
    end.tv_sec += 2;
  }
  const int result = lock(mutex, &end);
  if (action == Action::die) {
    static_cast<void>(std::raise(SIGKILL));
  }
  return result;
}
