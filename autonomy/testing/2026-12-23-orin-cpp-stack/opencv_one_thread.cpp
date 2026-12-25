// Preload this library to make OpenCV run each parallel loop on the calling thread, in the
// camera nodes only. The C++ nodes use JetPack's OpenCV 4.8 and the Python nodes use Ubuntu's
// 4.6. So open the library that the node opens later, and do not add its symbols to the global
// scope. Otherwise one node runs a mixture of both versions.
//
//   g++ -shared -fPIC -O2 -o opencv_one_thread.so opencv_one_thread.cpp -ldl
//   export LD_PRELOAD=$PWD/opencv_one_thread.so CLASSIFIER=true
//   SEGMENTS=32mb BAGS=autocross_s1_r1 ./stack.sh MAXN "$OUT/one-thread"
#include <dlfcn.h>

#include <cstdio>
#include <fstream>
#include <iterator>
#include <string>

__attribute__((constructor)) static void one_thread()
{
  std::ifstream file("/proc/self/cmdline", std::ios::binary);
  const std::string line((std::istreambuf_iterator<char>(file)), {});
  if (
    line.find("/camera_lidar_fusion") == std::string::npos &&
    line.find("/camera_color_classifier") == std::string::npos) {
    return;
  }
  const bool cpp = line.find("_cpp") != std::string::npos;
  const char * path =
    cpp ? "/usr/lib/libopencv_core.so.408" : "/usr/lib/aarch64-linux-gnu/libopencv_core.so.406";
  void * core = dlopen(path, RTLD_NOW | RTLD_LOCAL);
  auto set =
    core ? reinterpret_cast<void (*)(int)>(dlsym(core, "_ZN2cv13setNumThreadsEi")) : nullptr;
  auto get = core ? reinterpret_cast<int (*)()>(dlsym(core, "_ZN2cv13getNumThreadsEv")) : nullptr;
  if (!set || !get) {
    std::fprintf(stderr, "opencv_one_thread: FAILED %s\n", path);
    return;
  }
  const int before = get();
  set(1);
  std::fprintf(stderr, "opencv_one_thread: %s threads %d -> %d\n", path, before, get());
}
