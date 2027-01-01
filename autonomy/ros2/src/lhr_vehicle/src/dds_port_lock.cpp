// Repairs three faults of Fast DDS in each process that loads this library with LD_PRELOAD
// (README.md, "DDS port locks"). In all of them, a process that dies blocks the others.
//
// The lock with a name, for example fastrtps_port7411_mutex (eProsima/Fast-DDS#6569):
// It protects the input port of a process. Fast DDS deletes the name when it deletes the port. A
// process that already waits for the lock keeps the old one, and the next process makes a new
// one. Then two processes work on the port at the same time. So the name stays here. Fast DDS
// also deletes it after a wait of 2 s, because the owner of the lock died. That must go through,
// or nobody can open the port again.
//
// The locks in the memory of the port:
// - The owner died (eProsima/Fast-DDS#6727). The others wait for 1 s. A robust lock fails at
//   once, and Fast DDS makes a new port, as after the wait.
// - The reader died during a message (eProsima/Fast-DDS#6485). The sender that cleans the port
//   takes the same lock two times. It waits for itself, and starts again without an end. A
//   recursive lock allows this.

#include <dlfcn.h>
#include <pthread.h>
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

// Fast DDS calls this for each lock that it makes in shared memory.
extern "C" int pthread_mutexattr_setpshared(pthread_mutexattr_t * attr, int pshared) noexcept
{
  static auto * const set =
    next_function<int(pthread_mutexattr_t *, int)>("pthread_mutexattr_setpshared");
  if (pshared == PTHREAD_PROCESS_SHARED) {
    pthread_mutexattr_settype(attr, PTHREAD_MUTEX_RECURSIVE);
    pthread_mutexattr_setrobust(attr, PTHREAD_MUTEX_ROBUST);
  }
  return set(attr, pshared);
}

extern "C" int pthread_mutex_timedlock(pthread_mutex_t * mutex, const timespec * abstime) noexcept
{
  static auto * const lock =
    next_function<int(pthread_mutex_t *, const timespec *)>("pthread_mutex_timedlock");
  const int result = lock(mutex, abstime);
  if (result == EOWNERDEAD) {
    // This process has the lock now. Without a repair of the lock before this call, nobody can
    // take it again, and each try fails at once.
    pthread_mutex_unlock(mutex);
  }
  return result;
}
