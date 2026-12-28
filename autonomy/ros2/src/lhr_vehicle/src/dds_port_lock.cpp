// Repairs a fault of Fast DDS (eProsima/Fast-DDS#6569) in each process that loads this library
// with LD_PRELOAD (README.md, "DDS port locks").
//
// Fast DDS protects the input port of a process with a named lock, and deletes the name when it
// deletes the port. A process that already waits for the lock keeps the old one, and the next
// process makes a new one. Then two processes work on the port at the same time.
//
// So the name stays here. Fast DDS also deletes it after a wait of 2 s, because the owner of the
// lock died. That must go through, or nobody can open the port again.

#include <dlfcn.h>
#include <semaphore.h>

#include <cerrno>
#include <ctime>
#include <string_view>

namespace
{
bool & last_wait_timed_out()
{
  thread_local bool timed_out = false;
  return timed_out;
}

template <typename Function>
Function * next_function(const char * name)
{
  return reinterpret_cast<Function *>(dlsym(RTLD_NEXT, name));
}
}  // namespace

extern "C" int sem_timedwait(sem_t * sem, const timespec * abstime)
{
  static auto * const wait = next_function<int(sem_t *, const timespec *)>("sem_timedwait");
  const int result = wait(sem, abstime);
  last_wait_timed_out() = result != 0 && errno == ETIMEDOUT;
  return result;
}

extern "C" int sem_unlink(const char * name) noexcept
{
  static auto * const unlink = next_function<int(const char *)>("sem_unlink");
  const std::string_view lock = name;
  const bool port = lock.starts_with("/fastrtps_port") && lock.ends_with("_mutex");
  return port && !last_wait_timed_out() ? 0 : unlink(name);
}
