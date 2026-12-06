# HVC

High Voltage Controller firmware (STM32G474, FreeRTOS). The HVC decides
when the tractive system may go live, watches the pack while it is, and
reports system state.

The hardware does the safety-critical shutting off. A BMS or IMD error
latches the shutdown circuit open with no firmware involved, and the
precharge and discharge relays follow SD15 in hardware. The firmware
*follows* the shutdown circuit. It never shuts the car down on its own
initiative: a held fault drives the BMS error line, the latch opens, SD15
drops, and the state machine reacts to that.

## Targets

| Target            | What                                                        |
| ----------------- | ----------------------------------------------------------- |
| `:hvc`            | Firmware image, plus `.elf`/`.hex`/`.bin`.                  |
| `:dfu`            | `bazel run`: flash over USB DFU (BOOT0 on, then reset).     |
| `:openocd`        | `bazel run`: flash over ST-Link.                            |
| `:battery_test`   | Cell validation, fault hold, and state machine rules.       |
| `:hvc_app_test`   | The app end to end through `Step()` with LHAL fakes.        |
| `:<module>_test`  | `asm330lhb_test`, `imu_filter_test`, `shutdown_sense_test`. |
| `:hvc_sim`        | LED animation under the FreeRTOS simulator.                 |
| `:release`        | elf/bin/hex for CI artifacts.                               |

## Layout

- `App/`: LHAL-only application code, host-testable.
  - `battery.*`: the battery logic (cells, fault hold, state machine).
    It's pure, with no peripherals or RTOS.
  - `hvc_app.*`: tasks, the safety pass, the report line, and the shell.
  - `analog_sense.hpp`: the TS and current ADC interface and calibration.
  - `bms_chain.hpp`: the BMB chain interface the app sees.
- `Board/`: ST HAL adapters (`adbms_chain`, `diff_adc`, `spi_register_bus`)
  and `main.cpp`.
- `adbms6830/`: Analog Devices' ADBMS6830 driver, vendored. Small local
  edits: `gpo` all high (the BMBs have no indicator LED),
  `CELLS_USED = 14` for `printVoltages`, and `Delay_ms` yields
  (`vTaskDelay`) once FreeRTOS runs. The library wakes the chain on every
  register read, about 40 ms of delays per wake for 10 BMBs, so
  `HAL_Delay`'s spinning starved every lower-priority task. Those wakes
  still cap the safety loop at a few Hz (see `bmb_ms`).
- `Core/`, `USB_Device/`: CubeMX-generated, never hand-edited.

## State machine

| From          | To            | When                                          |
| ------------- | ------------- | --------------------------------------------- |
| (boot)        | Not energized | —                                             |
| Not energized | Precharging   | SD15 present                                  |
| Precharging   | Energized     | TS ≥ 85% of pack for 3 passes in a row        |
| any           | Not energized | SD15 lost and TS < 60 V                       |
| any           | Discharging   | SD15 lost and TS ≥ 60 V (or unknown once live) |

- **AIR−** is the one output the firmware switches. It is closed only in
  Energized. AIR- is always closed.
- **No precharge timeout.** Precharging waits as long as it takes.
- **No return to Precharging from Discharging** while SD15 stays present.
- **Pack voltage** is the sum of the 140 cells. **TS** is the divider/amplifier
  reading (`analog_sense.hpp`).

## Faults

The safety loop runs every 20 ms. It reads all 140 cells (10 BMBs × 14),
TS, current, and the shutdown legs.

**Bad readings:**
- a cell outside 3.0–4.2 V
- a cell reading below 2.5 V or above 4.5 V (treated as not a real cell,
  skipped in the pack sum; not a fault while `kIgnoreImplausibleCells` is
  on)
- a BMB that doesn't answer or fails a PEC (all of its cells count as
  missing)
- no fresh TS reading

**The hold rule:**
- The first bad pass starts a 5 s hold timer, and any fully good pass
  resets it.
- If the timer expires, the fault fires and the BMS error line goes high.
- The line goes low again once the readings are good. The hardware latch
  stays open until someone presses reset.
- The cause and source stay in `last_cause`/`last_src` after the fault
  clears.

**Startup grace period:** no fault timing for the first 2 s after boot.

**Temporarily ignored cells:** `App::kIgnoreImplausibleCells` is
currently `true`, for the current pack, which has a few dead cells.
- A cell reading below 2.5 V or above 4.5 V is skipped. It's left out of
  the pack sum and min/max, it never faults, and the Cells line shows
  `ignoring N outside 2.5-4.5 V`.
- Every other fault still applies: counted cells outside 3.0–4.2 V, a BMB
  not answering, and the TS sensor.
- Pack voltage for precharge is the sum of the counted cells, shown as
  `pack ... V (sum of N)`. It needs every BMB answering.
- If a skipped channel is really an open sense wire with a good cell behind
  it, that sum is low, so AIR+ closes a bit before TS truly reaches 85%.

Set it to `false` once the pack is healthy.

## Report

The reporting loop prints one block at 10 Hz, one line per group. It also
prints a block immediately on any state change or fault change:

```
==== t=12.340 s  PRECHARGING for 1.20 s ====
Fault    : CELL_UNDER @ B3C5, held 3.40 s of 5 s | last: BMB_COMM @ B6
Cells    : 140/140 valid | min 2.950 V @ B3C5 | max 3.712 V @ B4C9 | pack 518.0 V
HV       : TS 312.4 V | I 0.00 A | precharge 60.3% of pack
Shutdown : SD2=1 SD3=1 SD4=1 SD5=1 SD15=1 | IMD=0
Outputs  : AIR+ open | BMS error off
Temps    : not read yet
Timing   : BMB read 280 ms
```

- The header shows the state and how long it has been in it, plus
  `(DRIVING|CHARGING|IDLE)` when Energized.
- `Fault` shows one of three things: `none`; the cause being timed and how
  long it has held; or `ACTIVE`, once BMS error is driven. The last fault
  that fired stays after `last:`.
- Sources are `B3C5` for a cell, `B3` for a whole BMB, or `TS`.
- Invalid values print as `--`.
- `Timing` shows the BMB read time. Use it to tune the safety loop rate.
- `/cells` dumps all 140 voltages, and `/stream off` pauses the report.

## CAN

The HVC sends on the Critical bus: FDCAN1 (PD0/PD1), 1 Mbit/s classic CAN,
standard IDs. It uses the generated `//lib/codegen/cpp:can_hvc` from
`lib/spec/messages/hvc.textproto`. The CAN task runs every 10 ms at the
highest priority, from the latest safety snapshot.

| Message | ID | DLC | Rate | Contents |
| --- | --- | --- | --- | --- |
| `CONTACTOR_STATUS` | 0x131 | 4 | 100 Hz | state (0/1/2), AIR+, AIR-, precharge |
| `INDICATORS_SHUTDOWN_STATUS` | 0x134 | 6 | 10 Hz | BMS error, IMD error, SD2, SD3, SD4, SD15 |
| `BATTERY_CELL_LIMITS` | 0x136 | 4 | 10 Hz | min/max counted cell, 0.0001 V |

- **State byte:** Discharging has no code on the wire and goes out as `0`.
  The VCU goes TS_ACTIVE only on state `2` with both contactor bytes `1`.
- **AIR+** = the firmware's command (no feedback wired).
- **AIR-** and **precharge** = SD15. AIR- is always closed while the shutdown
  circuit is live, and the hardware closes the precharge relay with SD15.
- **SD5** is sensed but not sent: the message only has four leg bytes.
- **Values refresh with the safety loop**, currently every ~286 ms because
  of the BMB read. The frame rate is unaffected.

**CubeMX settings this needs (FDCAN1, 144 MHz kernel clock):**
- Nominal prescaler 12, time seg1 8, time seg2 3, sync jump width 1. That's
  12 tq per bit at 1 Mbit/s with a 75% sample point, matching the VCU.
- Auto retransmission enabled.
- NVIC: FDCAN1 interrupt 0 enabled at priority 5, so it's allowed to call
  FreeRTOS (`configLIBRARY_MAX_SYSCALL_INTERRUPT_PRIORITY`).

Without the regenerated Core, FDCAN1 runs at CubeMX's 3 Mbit/s default with
no TX interrupt, so the VCU sees nothing.

## Shell

`/help` lists the commands.
- `/legs`, `/imd` and `/imu` read their inputs.
- `/air` and `/bmserr` only report. The safety loop rewrites those outputs
  on every pass.
- `/bms` reads the BMB serial IDs and reconfigures the chain.

## Gotchas

- **TS/current ADC.** ADC2 uses the hardware oversampler: 256 samples at a
  640.5-cycle sample time, shifted right by 4, which is the app's 1/16-count
  scale. The two channels alternate without blocking, and the app averages
  the last 8 results per channel. `Board/diff_adc.cpp` overrides CubeMX's
  ADC2 settings at runtime.
- **Calibration** is in `analog_sense.hpp`. It was measured with the old
  software-averaged reads, so re-check the zero after a hardware change.
- **Faults trip on the bench.** On a bench chain with dead sense channels,
  the 5 s hold fires and latches BMS error, as designed.
- **Not done yet:** thermistor temperatures (`temps=na`) and CAN.
