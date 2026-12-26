#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <fcntl.h>
/* Log each sleep from 10 ms to 900 ms of libfastrtps, with the real length, to $SLEEPLOG. */
static void note(double want, double t0, double took, void *ra) {
  const char *f = getenv("SLEEPLOG"); if (!f) return;
  Dl_info i; if (!dladdr(ra, &i) || !strstr(i.dli_fname, "fastrtps")) return;
  char c[32] = "?", b[256]; int fd = open("/proc/self/comm", O_RDONLY); if (fd >= 0) { int n = read(fd, c, 31); close(fd); if (n > 0) c[n-1] = 0; }
  int n = snprintf(b, 256, "  SLEEP %s pid %d tid %d mono %.3f want %.3f took %.3f\n", c, getpid(), gettid(), t0, want, took);
  fd = open(f, O_WRONLY|O_APPEND|O_CREAT, 0666); if (fd >= 0) { if (write(fd, b, n)) {} close(fd); }
}
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec * 1e-9; }
int clock_nanosleep(clockid_t c, int fl, const struct timespec *r, struct timespec *m) {
  static int (*real)(clockid_t, int, const struct timespec *, struct timespec *);
  if (!real) real = dlsym(RTLD_NEXT, "clock_nanosleep");
  double w = r->tv_sec + r->tv_nsec * 1e-9, t0 = now(); int rc = real(c, fl, r, m);
  if (!fl && w >= 0.01 && w <= 0.9) note(w, t0, now() - t0, __builtin_return_address(0));
  return rc;
}
int nanosleep(const struct timespec *r, struct timespec *m) {
  static int (*real)(const struct timespec *, struct timespec *);
  if (!real) real = dlsym(RTLD_NEXT, "nanosleep");
  double w = r->tv_sec + r->tv_nsec * 1e-9, t0 = now(); int rc = real(r, m);
  if (w >= 0.01 && w <= 0.9) note(w, t0, now() - t0, __builtin_return_address(0));
  return rc;
}
