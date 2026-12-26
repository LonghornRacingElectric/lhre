# PDU

Power Distribution Unit firmware (STM32G474VE, rev A board): the car's
low-voltage nervous system. It switches the 24 V LV bus onto ten protected
outputs, measures what each one is doing, runs the cooling system, drives
the TSSI and brake lights, watches the shutdown loop, and reports all of it
on CAN. Everything on the car that isn't tractive-system HV is powered
through it.

## Targets

| Target              | What                                                           |
| ------------------- | -------------------------------------------------------------- |
| `:pdu`              | Firmware ELF (plus `:pdu.elf` / `:pdu.hex` / `:pdu.bin`).      |
| `:openocd` / `:dfu` | `bazel run` — flash over ST-Link / USB DFU.                    |
| `:pdu_app_test`     | Whole app on a simulated car (plant model + CAN traffic), scheduler-less, exact timing. |
| `:pdu_rtos_test`    | The real FreeRTOS tasks under the simulator port; lower-bound asserts. |
| `:power_channel_test`, `:cooling_test`, `:indicators_test`, `:shutdown_monitor_test`, `:sensors_test`, `:pdu_can_test` | Unit tests, one per App/ module. |
| `:pdu_sim`          | Scripted 11 s drive printing outputs and CAN status (`bazel run --config=local`). |
| `:pdu_sil_node`     | Host SIL binary for `pdu::App`, used by [tools/sil](../../tools/sil/README.md). |
| `:release`          | elf/bin/hex bundle.                                            |

## What it decides

Every 10 ms the control step reads all analog inputs (each low-passed),
the CAN mailboxes, and the tach counters, then decides each output:

| Channel       | On when                                                              |
| ------------- | -------------------------------------------------------------------- |
| `boards`      | Always. Driven high by `MX_GPIO_Init()` before the clock even starts. |
| `pumps`       | Car in drive, during the 60 s after-run, or coolant-loop demand > 0.  |
| `rad_fans`    | Coolant-loop demand > 0 (speed = demand, min 30 %).                   |
| `batt_fans_1` | Battery demand > 0 (full speed: no PWM pin on rev A).                 |
| `batt_fans_2` | Battery demand > 0 (speed = demand, min 30 %).                        |
| `linelock`    | The VCU's valve command (`0x1C7` byte 5) is set and its State frame is under 50 ms old. |
| `tssi_green`  | HVC status fresh and no IMD/AMS fault.                                |
| `tssi_red`    | IMD or AMS fault: flashing 2.5 Hz, 50 % duty.                         |
| `brake_light` | BSE 3 ≥ 30 psi (off below 20), or the VCU's brake-light brightness ≥ 0.1. |
| `spare`       | Never, unless overridden from the shell.                              |

- **Cooling** demand is the worst of every valid source mapped through a
  ramp (`pdu_config.hpp`): inverter coolant, hottest IGBT module and motor
  temperature (inverter CAN), the PDU's own coolant sensor once fitted,
  and the HVC's hottest cell for the battery fans. Driving with no usable
  temperature runs everything flat out. Fans and pumps hold on 10 s after
  demand drops so a threshold doesn't cycle them. A powered fan whose tach
  stays under 300 rpm for 5 s is reported stalled.
- **TSSI**: without fresh HVC data both lamps go dark — the PDU can't claim
  "no fault", and dark is never mistaken for green.
- **Fan PWM** lines are pulled low by an NMOS, so the MCU duty is
  `1 - speed`; a released line is full speed. PWM fans soft-start: each
  time a fan is switched on, its speed ramps up from stopped, reaching full
  after `kFanSoftStartMs` (2 s), so the bank doesn't pull its whole start-up
  current at once. Speed increases are rate-limited the same way; decreases
  are immediate. Battery fans 1 has no PWM pin, so it can't soft-start.

## Diagnosing the outputs

Each channel's TPS1HTC30-Q1 limits current and retries after thermal
shutdown on its own. `PowerChannel` adds the slow layer and a diagnosis
built from the switch's FAULT pin, its current sense (1300 A/A into
400 Ω) and the output tap — on, no current, or a blown fuse look the same
from outside:

| State            | Meaning                                                    |
| ---------------- | ---------------------------------------------------------- |
| `on`             | Output live, current in its expected band.                 |
| `on (unverified)`| Inrush window, or nothing to measure it with on rev A.      |
| `open load`      | Powered, drawing less than the load should.                |
| `overcurrent`    | Above 90 % of the channel's limit, below the hard trip.     |
| `switch fault`   | FAULT asserted: current limit, thermal, overvoltage.        |
| `no output`      | No FAULT, dead output: fuse (upstream of each switch) or switch. |
| `no supply`      | The channel's rail is down (USB-only bench power; linelock's 10 V rail runs only with shutdown leg 15 live). |
| `retry wait` / `latched off` | Firmware cut a persistently faulted channel: retries at 1, 2, 3… s, latches after `max_retries`. Dropping the request or `/clear` re-arms it. |
| `on while off`   | Commanded off but live: force-on solder jumper fitted, shorted switch. |

`boards`, the TSSI lamps and the brake light are never cut by firmware
(`max_retries = 0`): the load matters more than the switch.

## CAN (critical bus, 1 Mbit/s)

The contract is [apps/BEVO/schema](../../apps/BEVO/schema/README.md)'s
`can_packets.csv`, this year's authoritative copy of lhre-2026's CSV; the
dash and telemetry decode the bus with it. Every ID it defines keeps its
layout byte for byte.

Received, filtered in hardware to exactly these IDs:

| ID      | From     | Used for                                      | Timeout |
| ------- | -------- | --------------------------------------------- | ------- |
| `0x0A0` | Inverter | hottest IGBT module → coolant-loop demand     | 1 s     |
| `0x0A2` | Inverter | coolant + motor temperature → demand          | 1 s     |
| `0x132` | HVC      | hottest cell → battery fan demand             | 1 s     |
| `0x134` | HVC      | IMD / BMS errors → TSSI                       | 0.8 s   |
| `0x1C3` | VCU      | brake-light brightness (on from 0.1)          | 0.1 s   |
| `0x1C7` | VCU      | drive/park → cooling; byte 5, the line lock valve command after the VCU's hard-brake gate (the dash calls it "regen enabled"). 7 or 8 bytes; byte 7 is ignored. | 0.25 s, the valve 50 ms |

Sent, in the schema's layouts:

| ID      | Rate   | Contents                                                        |
| ------- | ------ | --------------------------------------------------------------- |
| `0x1C8` | 100 Hz | BSE 3 brake pressure, byte-identical to lhre-2026; 0 psi while the sensor is out of range (see `kBseFault` in `0x180`). |
| `0x144` | 10 Hz  | Switch Outputs: bit i = channel i on (the schema's bitfield names are still placeholders). |
| `0x183` | 10 Hz  | LV Battery: bus voltage (highest live output or shutdown tap), current of the sensed channels, temperature `0x7FFF` (none). The dash shows the first two. |

Not sent, although the schema lists them as the PDU's: `0x181` (a battery
coolant loop this car doesn't have) and `0x182` (nothing in it is readable
on rev A as configured, and its Motor field decodes into the same
`motor_temp` the dash shows from the inverter's `0x0A2`, so it would make
that reading jump between the two).

Sent in the free part of the PDU's block, for the schema to adopt
(layouts in `App/pdu_can.hpp`):

| ID      | Rate   | Contents                                                        |
| ------- | ------ | --------------------------------------------------------------- |
| `0x180` | 20 Hz  | Status: PDU state, flags (freshness, brake light, BSE fault, LV bus, last reset was the watchdog), enabled + fault bitfields, vehicle mode, TSSI, cooling state, counter. |
| `0x184` | 10 Hz  | Per-channel diagnosis, one nibble each.                         |
| `0x185` | 10 Hz  | Channels 0–7 current, 0.05 A (`0xFF` = no reading).             |
| `0x186` | 10 Hz  | Channels 0–7 output voltage, 0.2 V.                             |
| `0x187` | 10 Hz  | Channels 8–9 current/voltage, shutdown taps, open segment.      |
| `0x188` | 10 Hz  | Fan tach speeds, rpm.                                           |
| `0x189` | 10 Hz  | Cooling state, outputs, stalls, fan speeds, demands.            |
| `0x18A` | 10 Hz  | Temperatures the PDU measures, 0.01 °C (`0x7FFF` = not fitted or not readable). |

Channel bits/bytes follow `pdu::Channel` order: boards, pumps, rad_fans,
batt_fans_1, batt_fans_2, linelock, tssi_red, tssi_green, brake_light,
spare. The FDCAN TX FIFO holds 3 frames, so sends queue and retry; a
bus-off is detected and the controller restarted within 100 ms.

The energy-meter bus (FDCAN2) runs in bus-monitoring mode: the PDU listens
and reports traffic, and never transmits, acknowledges, or error-frames on
it. Its protocol isn't decoded yet, and its bit timing (1 Mbit/s, same as
the critical bus) is an assumption to check against the meter. Monitoring
can't disturb the meter even at the wrong bitrate. But if the PDU turns out
to be the meter's only receiver, nothing ACKs its frames and it will resend
the first one forever (the `/can` drop count climbs). Then switch FDCAN2 to
normal mode in `PDU.ioc` once the bitrate is confirmed; the PDU still
never transmits.

The structs are hand-written in the shape of
[lib/spec](../../lib/spec/README.md)'s generated API, so moving them there
once the schema's messages migrate is a type swap.

## Layout

- `App/` — the application, LHAL + raw FreeRTOS only, so it builds and runs
  on the host. `pdu_app.*` orchestrates; `power_channel.*`, `cooling.*`,
  `indicators.*` (TSSI, brake light), `shutdown_monitor.*` and `sensors.*`
  are the decisions and conversions; `pdu_can.*` the CAN contract;
  `can_io.hpp` the ISR→task RX ring and the TX retry queue; `console.*`
  tees the shell over both serial ports and spots `update.`;
  `pdu_config.hpp` holds every tunable number with its source.
  `pdu_io.hpp` defines what LHAL doesn't cover yet (ADC, tach, CAN
  bus-off) — promote them to [LHAL](../../drivers/lhal/README.md) if
  another board needs them.
- `Board/` — bring-up: `main.cpp` (init order, pin tables, CAN filters,
  bootloader entry), `stm32_analog.*` (five ADCs scanning into circular
  DMA, scaled by the VDDA measured from VREFINT, restarted if one ever
  overruns), `stm32_tach.*` (EXTI edge counters), `stm32_can_health.hpp`
  (bus-off restart), `stm32_watchdog.*` (the IWDG, by register).
- `Core/`, `USB_Device/`, startup and linker script — CubeMX-generated from
  `PDU.ioc` (HSE 16 MHz → 96 MHz, USB from PLLQ, `NoMain=true`). Never
  hand-edit; regenerate (see the [VCU README](../VCU/README.md) and
  [CONTRIBUTING](../../CONTRIBUTING.md#regenerating-cubemx-code-safely)).

## Console

Shell and logger run on the board's USB port and the ST-LINK VCP on the
debug header (USART3, 115200) at once, so
[tools/monitor](../../tools/monitor/README.md) works on either. Beyond
`/help`, `/version`, `/uptime`: `/status`, `/channels`, `/sensors`,
`/cooling`, `/can`, `/ch <name> on|off|auto` (bench override; `boards`
refuses; `/ch all …` sets every other output on the same tick, for load
tests), `/clear` (re-arm latched outputs), `/dfu`, `/wdtest` (see
[Watchdog](#watchdog)). The `update.` command
[tools/dfu](../../tools/dfu/README.md) sends reboots into the ST
bootloader through the BOOT0 trigger circuit — every output drops while
flashing.

The RGB status LED: white while booting, then the smooth rainbow every
lhre board shows (`longhorn::RgbLed::Rainbow`, a 5 s cycle) while
running. A colour frozen for more than a moment means a hung board that
the watchdog didn't reset (see below). A channel fault (any red
state in the diagnosis table) replaces it with red breathing; warnings and
missing CAN traffic show in `/status` and on CAN instead. Per-colour
brightness is `kStatusLed*Scale` in `pdu_config.hpp`.

## Watchdog

The independent watchdog (IWDG, on the LSI) resets the MCU if the control
task stops feeding it for `kWatchdogTimeoutMs` (250 ms; 235–271 ms across
the LSI's tolerance). The control task feeds it after every 2 ms tick, but
only while the 10 ms control step keeps running, so a stalled clock counts
as a hang too. A HardFault, `Error_Handler()` or a stack overflow all end in
a reset the same way.

Why a reset instead of a frozen board: a hang leaves every output in its
last state, a closed line lock valve and a green TSSI included. A reset drops
every output, `boards` too, for the few milliseconds until `MX_GPIO_Init()`
drives `BOARDS_EN` high again. Whether the control boards ride through that
depends on their input capacitance.

- It starts last in `main()`, just before the scheduler, so bring-up never
  has to feed it. It's programmed through its registers
  (`Board/stm32_watchdog.*`) rather than `PDU.ioc`, which would start it in
  `MX_IWDG_Init()` long before anything feeds it.
- It's frozen while a debugger halts the core, so breakpoints are safe.
- `NVIC_SystemReset()` stops it, so `/dfu` and `update.` still reach the ST
  bootloader and can take as long as they need.
- After a watchdog reset the PDU says so until its next reset: an error in
  the log at boot, `LAST RESET: WATCHDOG` in `/status`, and bit 7 of the
  `0x180` flags.
- `/wdtest` stops the feeding on purpose, to prove on the bench that the
  hardware resets: the board should reboot within 250 ms and come back
  reporting the watchdog reset.

## Rev A hardware notes

- **No ADC channel** on PF2 (`boards` current), PC15 (`tssi_red`
  current), PE2/PE3 (`linelock` current and output), PD15 (`pumps`
  output), PA15 (inverter coolant temp), PD2 (radiator temp), PD3 (flow).
  Those measurements are simply absent (`AnalogId::kNone`, `0xFF`/`0x7FFF`
  on CAN). **PE7** (battery fans 1 PWM) has no timer channel, so that bank
  only runs full speed.
- **Temperature inputs have no pull-up.** The motor-loop and ambient
  inputs are configured not fitted until the wiring is decided
  (`NtcWiring` in `pdu_config.hpp`); cooling runs off the inverter's own
  temperatures meanwhile.
- **RGB LED** (D2, Würth 150505M173300): the schematic symbol's pinout
  doesn't match the part, which has its cathodes on pins 1/3/5 and anodes
  on 2/4/6. It works only when fitted with its anodes on the 3.3 V pads
  (pads 1–3), i.e. rotated 180° from the footprint's pin-1 mark. Then it's
  common-anode, lit while a pin is low: PA0 green, PA1 red, PA2 blue,
  matching the net labels. TIM2 is configured active-low in `PDU.ioc`.

## Not done here

Changes outside this directory that the board still needs: add
`//boards/PDU:release` to `//boards:all_firmware`; add the PDU's own
messages (`0x180`, `0x184`–`0x18A`) to the BEVO schema, name the bits of
its `switch_output` bitfield, and resolve `0x181`/`0x182` (retire them, or
give `0x182`'s Motor field its own name); move the contract into
`lib/spec/messages/pdu.textproto` once the spec migration lands; add this
page to `mkdocs.yml`; and run
`bazel run //tools:new_board -- boards/PDU/PDU.ioc --vscode-only` for the
debug launch configs. Open decisions: a BSE 3 fault value agreed with the
VCU (the PDU sends 0 psi while the sensor is out of range, which the VCU
can't tell from a released brake), CAN-based OTA (lhre-2026 had it), and
decoding the energy meter (no protocol document yet).
