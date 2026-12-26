# Host Integration Harness (SIL)

Software-in-the-Loop (SIL) runs multiple host board binaries together without
flashing hardware. A Python orchestrator connects the binaries over loopback
TCP (`127.0.0.1:0`), steps them with a shared 1 ms virtual clock, routes
Controller Area Network (CAN) frames across named buses, and checks General
Purpose Input/Output (GPIO) and Analog-to-Digital Converter (ADC) behavior.

[ADR-044](../../docs/architecture/044-host-integration-harness.md) records why
the harness uses separate processes and loopback TCP instead of stdio pipes or
one combined C++ binary.

## Run the tests

```bash
bazel test --config=local //tools/sil/...
```

The package builds these targets:

| Target | Purpose |
| ------ | ------- |
| `:protocol` | Zero-dependency C++ newline-delimited JSON (NDJSON) codec. |
| `:protocol_test` | Unit tests for protocol encoding, parsing, and invalid input checks. |
| `:node` | Cross-platform `lhre::sil::HostNode` that exposes Longhorn Hardware Abstraction Layer (LHAL) fakes. |
| `:test_peer_node` | Example peer board binary that sends echo requests and simulated vehicle frames. |
| `:can_codec` | Spec-driven Python CAN encoder and decoder backed by `//lib/spec:ir`. |
| `:can_codec_test` | Unit tests for CAN bit packing, scaling, enums, bitfields, and bus isolation. |
| `:orchestrator` | Python `SilHarness` test controller. |
| `:integration_test` | Multi-board tests against `//boards/VCU:vcu_sil_node`, `//boards/VCU:vcu_bringup_sil_node`, and `:test_peer_node`. |
| `:vcu_pdu_integration_test` | Multi-board tests with real `//boards/VCU:vcu_sil_node`, real `//boards/PDU:pdu_sil_node`, and `:test_peer_node`. |

## Wire protocol

Each message is one UTF-8 JSON object followed by `\n`. Both the C++ client and
the Python server disable Nagle's algorithm (`TCP_NODELAY`) so 1 ms lockstep
steps do not stall on delayed acknowledgements.

1. The orchestrator binds `127.0.0.1:0` and launches each binary with
   `--sil-addr=127.0.0.1:<port> --sil-name=<name>`.
2. The board builds its `App`, connects, and sends `hello` with its bus names,
   initial GPIO levels, and ADC sizes.
3. The orchestrator checks for duplicate names and replies `welcome`.
4. Before a step, the orchestrator sends `can_rx`, `set_gpio`, `set_adc`, or
   `set_adc_alive` commands.
5. On each `step` command (`dt_ms`), the board completes scans on alive ADCs,
   calls `step_fn(clock_.Millis())`, advances `TestClock`, sends `can_tx` and
   changed `gpio` events, and ends with `step_done`.
6. After all boards finish the tick, the orchestrator runs CAN hooks (return
   `None` to drop a frame), records surviving frames, and delivers `can_rx` to
   every other board on that bus.
7. The orchestrator sends `shutdown` to close each process cleanly.

## Wrap a board

Create a host wrapper file ending in `_sim.cpp` outside `App/` (for example,
`boards/VCU/sil/vcu_node_sim.cpp`) so `firmware_project` does not include it in
the microcontroller image and coverage excludes it as a simulation file.

1. Construct `lhre::sil::HostNode("<board>")`.
2. Register buses, GPIO inputs, GPIO outputs, and ADCs with `AddCan`,
   `AddGpioInput`, `AddGpioOutput`, and `AddAdc`.
3. Construct the board `App` on the heap (`std::make_unique`) because host
   FreeRTOS static task stacks can exceed the Windows 1 MB thread stack.
4. Pass `[&](uint32_t) { app->Step(); }` to `node.Run(argc, argv, ...)`.

## Write an integration test

Use `SilHarness` with `CanCodec` inside a `py_test` that passes binary paths
through `$(rlocationpath ...)` and spec files through
`$(rlocationpaths //lib/spec:files)` in `env` (so `--test_arg` flags pass
through to `unittest`).

```python
with SilHarness(codec) as sim:
    sim.add_board("vcu_bringup", vcu_bringup_bin)
    sim.add_board("peer", peer_bin)
    mark = sim.can_mark()
    sim.set_gpio("peer", "send_echo", True)
    ack = sim.wait_for_can(
        message_name="VCU_ECHO_REPLY_CRITICAL",
        sender="vcu_bringup",
        since_index=mark,
        timeout_ms=100,
    )
    assert sim.wait_for_gpio("peer", "echo_ack_led", True, timeout_ms=50)
```

Use `sim.add_can_hook(...)` to inspect, rewrite, or drop frames during a test.
Use `sim.set_adc(..., volts=...)` or `counts=...` to drive analog sensors, and
`sim.set_adc_alive(..., False)` to simulate a stalled Direct Memory Access
(DMA) scan.
