# Longhorn library

Shared board services. Everything here is
written against [LHAL](../lhal/README.md) interfaces without ST headers
so each module builds unchanged for the MCU and the host.

Each module is its own target so boards pull in only what they use:

- `//drivers/longhorn:led` — `longhorn::RgbLed`, the RGB status LED
  (boot-white, `Set`, rainbow animation, `Disable` for error latching).
- `//drivers/longhorn:console` — `longhorn::Console`, printf-style line
  output over any `lhal::Uart` stream (debug UART or USB VCP via
  `lhal::stm32::UsbCdc`). Sends raw, un-prefixed lines with CRLF for command
  responses and text streams. Silently drops writes when the stream reports
  disconnected (USB CDC with no host port open; a raw UART always reports
  connected). Not thread-safe on its own; serialize behind a mutex or use
  `Logger` when printing from multiple RTOS tasks.
- `//drivers/longhorn:shell` — `longhorn::Shell`, a line-oriented debug
  shell on top of `Console`: type `/help`, `/version` (build provenance,
  the same banner boards print at boot), `/uptime`, plus whatever the
  board registers with `AddCommand`. Poll it from one loop or task. Lines
  without the leading `/` go to an optional `SetPlainLineHandler` hook —
  that's how a board answers [tools/dfu](../../tools/dfu/README.md)'s
  `update.` bootloader request.
  [tools/monitor](../../tools/monitor/README.md) is the laptop-side
  counterpart, and parses `/version` to catch stale firmware.
- `//drivers/longhorn:logger` — `longhorn::Logger`, thread-safe non-blocking
  logging: producers enqueue timestamped (`[<ms>]`), level-tagged lines
  (`[INFO]`, `[WARNING]`, `[ERROR]`, `[SUCCESS]`) without blocking (drop-on-full,
  counted), and a low-priority FreeRTOS drain task owns the stream. Drops
  logging immediately when disconnected to avoid queue/formatting overhead.
  Header only, so the kernel comes from the consumer's build; on the MCU
  construct it statically and `StartTask()` before `vTaskStartScheduler()`.
- `//drivers/longhorn:rainbow_task` — `longhorn::RainbowTask`, the single
  writer for an `RgbLed`: a 33 ms rainbow task with a cross-task color
  override.
- `//drivers/longhorn:dfu` — `longhorn::DfuCommand`, a byte-stream matcher
  for the tools/dfu `update.` token. No newline is needed, and partial
  tokens survive packet boundaries.
- `//drivers/longhorn:dfu_console` — `longhorn::DfuConsole`, which watches
  one console for that token through the stream's RX observer or the
  shell's byte hook, and raises a bootloader request flag.
- `//drivers/longhorn:can_inbox` — `longhorn::CanInbox`, an ISR-to-task
  queue for classic CAN frames. `CanInbox::Attach` takes an optional
  `AcceptFn` predicate (`bool (*)(uint32_t)`) that discards unsubscribed
  and extended frames before queueing without incrementing `dropped()`.
  `longhorn::RxSlot<Message>` holds the latest decoded message with its age.
- `//drivers/longhorn:period` — `longhorn::PeriodMs<Message>()`, a spec
  message's transmit period in ms.
- `//drivers/longhorn:debounce` — `Debouncer`, `EdgeButton` (no press edge
  until first released) and `PersistenceTimer`.
- `//drivers/longhorn:math` — `Clamp`, `Lookup1D`, `Normalize` and `Ema`.
- `//drivers/longhorn:rate_gate` — `longhorn::RateGate`, a drift-free
  fixed-rate trigger inside a faster loop.
- `//drivers/longhorn:rtos_lock` — `longhorn::SchedulerLock`, a scoped
  mutex lock that is a no-op before the scheduler starts.

## Using a module on a board

The board owns peripheral bring-up, then hands LHAL backend instances to the
driver at construction (same pattern as `boards/VCU`'s `Peripherals`):

```cpp
static lhal::stm32::Pwm led_r(&htim2, TIM_CHANNEL_1);
static lhal::stm32::Pwm led_g(&htim2, TIM_CHANNEL_2);
static lhal::stm32::Pwm led_b(&htim2, TIM_CHANNEL_3);
led_r.Start();
led_g.Start();
led_b.Start();
static longhorn::RgbLed led(&led_r, &led_g, &led_b);
```

In tests, construct the same driver with `lhal::host::*` fakes instead.

Task/RTOS wiring stays in the board app (see `boards/VCU/App`): drive
`RgbLed::Rainbow(dt)` from a periodic task or a `Step()` loop. Pure,
LHAL-free logic (CRC, pack/unpack, ring buffers) belongs in `lib/`, not here.

`Shell::SetByteHandler` observes each byte before line parsing. Returning
true consumes the byte and clears the partial line, supporting newline-free
recovery tokens across polls. The hook runs in the polling task.

RX slots live here because arrival timestamps, freshness policy and LHAL
frame validation are board services rather than wire packing. A slot times
out after twice the message period; aperiodic messages can be seen but are
never fresh by age.

`period` provides `PeriodMs<Message>()`: fractional Hz are converted before
truncation, periods are at least 1 ms, and aperiodic or unrepresentable
periods fail at compile time instead of dividing by zero.
