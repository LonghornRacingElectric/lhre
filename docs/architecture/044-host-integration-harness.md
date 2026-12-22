# ADR-044: Multi-process loopback TCP harness for host integration tests

- **Status:** Accepted
- **Date:** 2026-12

## Context

Each board application uses Longhorn Hardware Abstraction Layer (LHAL)
interfaces ([ADR-003](003-lhal.md)) and builds on the host for unit tests and
simulations. Unit tests check one board in isolation. Teams also need
integration tests that run multiple board binaries together, exchange
Controller Area Network (CAN) frames across named buses, and assert on General
Purpose Input/Output (GPIO) and Analog-to-Digital Converter (ADC) effects
without flashing hardware.

Every board package exports `includes = ["App"]` from `firmware_project`, so
linking two boards into one C++ binary risks header name collisions and allows
only one FreeRTOS scheduler instance per process. Bazel runs tests without
external network access, but loopback (`127.0.0.1`) remains enabled.

## Decision

Run each board as its own host binary under `//tools/sil`. The Python
orchestrator (`SilHarness`) binds `127.0.0.1:0`, launches each board binary
with `--sil-addr=127.0.0.1:<port> --sil-name=<name>`, and exchanges
newline-delimited UTF-8 JSON (NDJSON) over TCP with `TCP_NODELAY` enabled.

Advance time with a deterministic lockstep 1 ms virtual clock backed by
`lhal::host::TestClock` and `App::Step()`. Do not use real-time threads in the
default integration suite. Decode and encode CAN messages in Python directly
from `//lib/spec:ir`.

Board wrappers live outside `App/` and end in `_sim.cpp` (for example,
`boards/VCU/sil/vcu_node_sim.cpp`) so `firmware_project` does not compile them
into firmware and coverage excludes them as simulation code.

## Alternatives considered

- **Stdio pipes between orchestrator and board binaries.** Any `printf`, board
  logger line, or sanitizer message on `stdout` corrupts wire framing, and
  pipes prevent attaching a debugger or external listener to one board.
- **One combined C++ test binary with in-process LHAL fakes.** Faster and
  compile-time typed, but board `App/` include paths collide when multiple
  boards link together, and non-C++ nodes (such as Rust BEVO daemons or Python
  mocks) cannot connect directly.
- **Unix domain sockets.** Keeps `stdout` and `stderr` clean, but Bazel temp
  paths can exceed the 108-byte `sun_path` limit, and Windows support is
  brittle.
- **Shared memory ring buffers.** Lowest latency, but requires platform-specific
  synchronization and mapping code that an MVP does not need.
- **C++ protobuf or gRPC over TCP.** Pulls C++ protobuf and abseil back into
  the build, which `MODULE.bazel` intentionally avoids for Windows MinGW
  compatibility.
- **Real-time FreeRTOS scheduling in each binary.** Introduces OS scheduling
  jitter into CI assertions. Unit tests in `*_rtos_test.cpp` already cover task
  wiring.

## Consequences

- Separate board binaries stay isolated with zero changes to `boards/*/App/`.
- `stdout` and `stderr` remain available for logs, ASan, and UBSan diagnostics.
- The same loopback broker can host C++, Rust, and Python participants.
- Adding a new board requires a thin `_sim.cpp` wrapper registering its LHAL
  fakes on `lhre::sil::HostNode`.
- The harness adds a small cross-platform TCP and JSON layer in `tools/sil/`
  and uses string names for buses, pins, and ADCs instead of C++ pointers.
