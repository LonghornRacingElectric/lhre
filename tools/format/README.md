# Formatting

```bash
bazel run //tools/format          # rewrite all tracked C/C++ files in place
bazel run //tools/format:check    # fail if anything needs formatting (CI runs this)
```

Both use clang-format from the hermetic `@llvm` toolchain with the repo-root
`.clang-format`, so every machine (and CI) formats identically — no system
clang-format involved.

Scope is `git ls-files` minus CubeMX-generated directories (`boards/*/Core/`,
`boards/*/Middlewares/`, `boards/*/USB_DEVICE/`, `boards/*/USB_Device/`;
regeneration would fight the formatter), and minus `autonomy/`, whose C++
follows ROS 2's style and is checked in `colcon test` instead (see
[`lhr_cpp`](../../autonomy/ros2/src/lhr_cpp/README.md#lint) and
[ADR-020](../../docs/architecture/020-cpp-node-packages.md)). Hand-written
board code in `boards/*/Board/` is formatted like everything else.
