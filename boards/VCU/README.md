# VCU

Vehicle Control Unit firmware for the 2026-27 car: VCU Rev B (STM32G474VET6,
schematic in `lhre-hardware/vehicle-control-unit`). Also the reference
board layout for the repo.

The VCU owns the driver-facing safety decisions: pedal plausibility, the
ready-to-drive sequence and sound, the torque request to the Cascadia
inverter, and the BMS/IMD lamps. It is the *second* safety path. The BSPD
on this board is pure hardware (comparators, RC timer, NOR latch, relay in
the shutdown loop), and nothing in firmware can clear, disarm or bypass it.
The DUI is a plain CAN peripheral this year.

## Targets

| Target                    | What                                                    |
| ------------------------- | ------------------------------------------------------- |
| `:vcu`                    | Vehicle firmware (`vcu::App`), plus `.elf`/`.hex`/`.bin`. |
| `:openocd`                | `bazel run`: flash over ST-Link.                        |
| `:dfu`                    | `bazel run`: flash over USB DFU (sends `update.`, then dfu-util). |
| `:<module>_test`          | One host test per module, under `App/test/`: `pedals_test`, `torque_test`, `state_machine_test`, and so on. |
| `:params_test`            | Vehicle event limits: torque rises with demand and falls with speed under the inverter limit. Checks throttle thresholds, the 80 kW power limit and rule timings. `torque_test` checks motor-spin torque and speed limits. |
| `:vcu_app_test`           | Vehicle app end to end through `Step()` with LHAL fakes. |
| `:vcu_rtos_test`          | Real FreeRTOS tasks under the simulator port.           |
| `:control_stall_rtos_test` / `:telemetry_stall_rtos_test` | The same tasks with one stuck: the supervisor stops feeding the watchdog. |
| `:vcu_sim`                | Scripted drive under the simulator (`bazel run --config=local`). |
| `:telemetry_can_fixture`  | Deterministic CAN output from the vehicle app for BEVO integration tests. |
| `:release`                | Vehicle elf/bin/hex for CI artifacts.              |

`telemetry_can_fixture` runs `App::Step()` with the host bench for 900 ms.
It releases the brake, presses the pedal halfway, then opens the shutdown loop.
Each output row contains `time_ms,bus_index,can_id,payload_hex` from an actual VCU transmission.
Bus index 0 means Critical. Bus index 1 means Data Acq.
The [native BEVO test](../../apps/telemetry/stack/tests/README.md#artemis-native-bevo-integration) replays these frames through acquisition, publishing and storage.
This fixture uses no hardware or real-time task scheduler.

## Layout

- `App/`: application logic against `//drivers/lhal` plus the raw FreeRTOS
  API, so the same code links into the firmware, the host tests, and the
  sim. Includes are relative to `App/` (`#include "control/pedals.hpp"`).
  Tests mirror the tree under `test/`, for example
  `test/control/pedals_test.cpp`.
  - `app/`: the vehicle app. `vcu_app.*` owns the tasks and `Step()`.
    The task bodies are in `control_loop.cpp`, `critical_tx.cpp`,
    `telemetry.cpp`, `supervisor.cpp` and `shell_commands.cpp`.
    `control_snapshot.hpp` is the state that the control task publishes.
    `serial_report` formats the USB status report.
    `vcu_sim.cpp` is the scripted drive.
  - `io/`: the Board/App contract. `peripherals.hpp` holds the ADC ranks,
    pins, `Peripherals` and `BoardServices`. `digital_io.hpp` applies pin
    polarity. `analog` converts counts to volts with VREFINT correction.
  - `control/`: `pedals` (APPS/BSE plausibility, brake-over-throttle,
    hard-brake cross-check), `steering`, `brake_bias`, `torque` (pedal
    function, power limit, motor-acceleration limiter), `wheel_slip`,
    `regen`, `launch`, `battery` (SoE, energy).
  - `safety/`: `faults` (fault bits, brake comparator soft latch, BMS/IMD
    lamp policy), `shutdown_loop`, `state_machine`.
  - `can/`: `vehicle_rx.hpp` (received messages), `critical_frames`
    (Critical-bus frame packing), `diag_frames` (Data-bus diagnostics),
    `field_ranges.hpp`, `send.hpp`.
  - `hmi/`: driver feedback. `buzzer` is the RTD sound. `status_led` is the
    status RGB color policy.
  - `config/params.*`: every tunable, with per-event sets.
  - `test/`: one `<module>_test.cpp` per module, plus `bench.hpp` (host
    fakes and a scripted car, for tests and the sim).
- Shared code the VCU uses: `//drivers/longhorn` (shell, logger, RGB LED and
  rainbow task, DFU console hook, debounce, math, CAN inbox, period, rate
  gate, RTOS lock) and `//drivers/lhal` (peripheral interfaces, STM32 adapters, host
  fakes).
- `Board/`: hand-written bring-up at ST HAL level.
  - `main.cpp`: reset cause, clocks, safe outputs, the `MX_*_Init` calls,
    LHAL adapters, and the app.
  - `analog_setup.cpp`: what the `.ioc` doesn't express yet (see [IOC gaps](#ioc-gaps)).
  - `bootloader.cpp`: bootloader entry.
  - `board_safe_state.cpp`: the safe output levels, also used from
    `Error_Handler` and the fault handlers.
  - `rtos_hooks.cpp`, `irq_handlers.cpp`.
- `Core/`: CubeMX-generated from `VCU.ioc`; change through regeneration,
  not hand edits.
- `STM32G474XX_FLASH.ld` / `startup_stm32g474xx.s`: linker script and
  startup. The linker script stops 2 KB short of the end of flash: that last
  page of bank 2 used to hold the brake fault latch and is now unused.

## Tasks and timing

| Task       | Period | Priority | Job |
| ---------- | ------ | -------- | --- |
| supervisor | 20 ms  | idle+6   | Feeds the IWDG (100 ms) only if control and telemetry both made progress; otherwise forces safe outputs and lets the IWDG reset. |
| control    | 3 ms   | idle+5   | Inputs, plausibility, state machine, torque, outputs, Critical-bus TX (333 Hz, as on the 2026 car). |
| telemetry  | 10 ms  | idle+3   | Data-bus diagnostics. |
| LED status | 33 ms | idle+2 | Applies the state/fault color selected by control. |
| shell ×2, logger | — | idle+1 | Debug consoles on the STDC14 VCP (USART3) and USB CDC. |

Every periodic frame goes out at the rate the CAN spec gives it (slower
frames on rate gates inside the control and telemetry ticks), since the
Pi and the MoTeC export read those rates from the spec.
`critical_tx_test` and `telemetry_test` count each frame over three
seconds and fail on a mismatch, and on any frame on the wrong bus.

## Pin map (Rev B netlist)

| Signal | Pin | Notes |
| --- | --- | --- |
| BSE1 / APPS2 / BSE2 / APPS1 (_Filtered) | PC0-PC3 (ADC1 IN6-9) | 5.1k/10k divider + TLV900x follower: sensor V × 0.662 |
| Steering_Filtered | PA3 (ADC1 IN4) | same front end |
| Shutdown_out_S / Shutdown_in_S | PC4 (ADC2 IN5) / PC5 (ADC2 IN11) | 100k/13.7k: loop V × 0.1205; taps downstream/upstream of the BSPD relay; both sampled for 92.5 cycles |
| Shutdown_Mid | PB0 (ADC1 IN15, last scan rank) | 100k/13.7k + 100 nF off the loop wire between the dash e-stop and the inertia switch: loop V × 0.1205, sampled for 92.5 cycles. Sense only: not in series with the loop and not touching the BSPD relay. Same hysteresis (2.31 V / 2.00 V at the pin) and 10 ms debounce as the other taps. Loop order: 24 V, e-stop, **mid**, inertia, **in**, BSPD relay, **out**. With in and out both dead, mid high reports `INERTIA_OPEN` and mid low reports `UPSTREAM_OPEN` (e-stop open or loop supply lost). `closed()` still depends only on in and out, so mid never changes whether the car may drive; mid low while in or out is live shows as `Mid: low (implausible)` in the serial report and is not a fault. Rev A boards leave PB0 unconnected, so mid is noise there and only picks between those two names |
| B1/B2_Disconnect, B1/B2_Overvoltage | PE5, PE2, PE4, PE3 | comparator flags, high = asserted |
| Hard_braking / any_fault / fault_confirmed / latch_state (_mcu) | PE9, PE8, PE7, PE10 | shutdown-latch readbacks, high = asserted (latch high = relay open). `any_fault` ORs B1/B2 disconnect and overvoltage, motor_disconnect, and hard braking AND motor power; the latch trips on any of them |
| linelock_out | PC7 | `Linelock_Ctrl AND NOT Hard_braking` |
| motor_power / motor_disconnect | PC13 / PE6 | Inverting Schmitt buffers (high = asserted); pull-downs on the cable side, so an unplugged cable reads asserted |
| Ready_to_Drive_SW | PE11 | pulled up, **low = pressed** |
| Linelock_Ctrl / Amp_Shutdown_SW | PA5 / PE14 | high = request / amp on |
| BMS_Error_SW / IMD_Error_SW | PE12 / PE13 | high = lamp on; the board pull-up lights them if the MCU is dead |
| Crit_STB / Data_STB | PA10 / PA9 | TJA1462 standby when high; held low (normal) |
| LED green / red / blue | PA0 / PA1 / PA2 (TIM2 CH1-3) | D2; common anode, PWM active low |
| Audio_DAC | PA4 (DAC1 OUT1) | to the PAM8302 |
| Critical CAN | PD0/PD1 (FDCAN1) | 1 Mbit/s classic |
| Data CAN | PB12/PB13 (FDCAN2) | 1 Mbit/s classic |
| VCP | PC10/PC11 (USART3) | STDC14 virtual COM port, 115200 |
| BOOT0trig | PB7 | high + reset → ROM bootloader (USB DFU) |

## Behavior worth knowing

- **Boot**: the reset cause is read before anything else (reported in
  `VCU_DIAG`, the boot log, and `/state`). Outputs are safe before any
  peripheral starts. The state starts at INIT, then IDLE, and torque is 0.
  The board-local `vcu::RgbLed` starts white, then the existing LED task
  displays `StatusColor` at 33 ms intervals. The control task publishes
  color requests atomically; only the LED task writes PWM. Tasks are never
  created/destroyed on state changes.
- **ADC progress**: each completed DMA scan increments a counter. Either
  bank without progress for 10 ms raises `ADC_STALE` (fault code 21), cuts
  torque, disables the inverter command and leaves DRIVE. Constant sensor
  values are healthy if conversions keep running. This is independent of
  the task-progress watchdog.
- **Inverter feedback**: status, faults, current, voltage and either speed
  frame must be fresh. Losing any required measurement cuts torque and
  requires a new RTD sequence; continued status messages cannot mask it.
  Timeouts remain twice the spec period, including 200 ms for 10 Hz current.
- **Motor disconnect**: PE6 high for 15 ms raises `MOTOR_DISCONNECT`, cuts
  torque, disables the inverter command and leaves DRIVE. Clearing it does
  not restart the car: a new RTD press is required. On Rev B an unplugged
  cable reads asserted, so an open wire raises this fault too.
- **States**: IDLE (LV on) → PRECHARGE → TS_ACTIVE → RTD_WAIT → DRIVE, with
  FAULT and a terminal BSPD_TRIPPED. RTD_WAIT needs:
  - the HVC energized, with both AIRs reading closed;
  - the loop closed per the VCU's taps;
  - no torque-cut fault;
  - the inverter fresh and fault-free;
  - the PDU fresh.

  DRIVE needs a debounced RTD press edge (a switch held at boot doesn't
  count), brake ≥ 30 psi, and the pedal released. Leaving DRIVE for any of
  those reasons goes to FAULT, and getting back needs a fresh RTD
  sequence. The table and its rationale are in `App/safety/state_machine.cpp`.
- **Shutdown latch**: `latch_state_mcu` zeroes torque the same tick and
  enters BSPD_TRIPPED. The hardware latch trips on `any_fault`: a brake sensor
  disconnect or overvoltage, motor disconnect, or hard braking AND motor
  power. Only a power cycle clears it, in hardware and in firmware.
- **Brake comparator flags**: B1 disconnect, B2 disconnect, B1 overvoltage
  and B2 overvoltage each cut torque, disable the inverter and exit DRIVE
  after the 10 ms input debounce. They share a soft latch that only a power
  cycle clears, and only if no flag is still active at boot. There is no
  in-session reset, and nothing is written to flash. On Rev B the same flags
  also feed `any_fault`, so the hardware latch trips about 0.43 s later and
  opens the shutdown loop; the state then ends in BSPD_TRIPPED.
- **RTD sound**: a 1 kHz sine from the DAC for 1.2 s on entering DRIVE.
  There is a local 1.5 s ceiling, and the amp is cut immediately if the
  shutdown loop opens.
- **BMS/IMD lamps**: firmware only ever adds indication. A flag in
  `HVC_INDICATORS` latches the lamp until power cycle, and a silent HVC
  lights both lamps.
- **Line lock**: controlled over CAN to the PDU. There is no driver button;
  the VCU requests it from conditions (`control/linelock`, `LineLockParams`):
  in DRIVE, state of charge at or above `min_soc_pct`, motor speed at or above
  `min_motor_rpm`, no hard braking, and the rear brake line under
  `engage_max_psi` on both sides to start. Once requested it holds through
  braking until a condition drops. Off by default (`enabled = false`), and
  the SOC threshold is a placeholder to tune. Regen can also request it, and
  both are off in the default configuration. `VCU_DRIVE_STATE` carries the gated
  `linelock_out` (byte 5, which the PDU acts on) and the request (byte 7).
- **Event modes**: `VCU_MODE_COMMAND` (0x029) or `/mode` selects the
  acceleration, skidpad, autocross, endurance or motor spin parameters. The
  change applies only outside DRIVE and is echoed in
  `VCU_DRIVE_STATE.event_mode`. The board boots in endurance unless the caller
  selects another mode, and the choice is not kept across a reset.
- **Bootloader**: raw `update.` over USB works with or without a newline,
  across USB packet boundaries, with no vehicle CAN or sensor prerequisite,
  as in last year's shared DFU helper. USB reception detects the token
  before buffering; the high-priority supervisor drives outputs safe,
  sends a zero/disabled inverter request and enters ROM DFU independently
  of the control task. The debug VCP accepts the same token via its shell.
  Each console has its own matcher so partial tokens cannot join across
  ports. The vehicle image supports standalone USB flashing.
  The board selects flash bank 1 if needed (the old `ota_set_bank1` behavior),
  holds PB7 BOOT0trig high for a measured 50 ms, then resets. USB flashing
  still writes 0x08000000 with `tools/dfu`; no dual-bank OTA implementation
  was copied. Physical BOOT0/reset and ST-Link remain recovery paths.

## Control commissioning

### Pedal to torque

One function replaces the 2026 pedal-map and torque-vs-rpm tables:

```
torque = peak_torque_nm * demand^touchiness * fade(rpm),
         then capped at limit_w / (dc_power_ratio * omega)
demand = 0 below throttle_start, 1 above throttle_full, linear between
```

The three driver knobs are `AppsParams::throttle_start` (9%) and
`throttle_full` (74%), on filtered, calibrated pedal travel, and
`TorqueParams::touchiness` (1.5). `peak_torque_nm` is 210 Nm. Each event
mode can set its own; skidpad is linear to 70% of peak, full at 32% travel,
which stays within 10 Nm of the 2026 skidpad map. Travel at or below
`throttle_start` is also what RTD, regen and launch treat as a released
pedal; brake-over-throttle uses raw travel instead (see below).

The 2026 rpm table only approximated a power limit: 103 Nm at 6000 rpm is
about 65 kW at the motor, so full pedal never reached the 70 kW cap. Now the
power cap below is what shapes torque at speed. Above 2400 rpm, where the
table started falling, full pedal now gets more torque than it did: the
full 210 Nm to about 3350 rpm, then whatever the 70 kW estimate allows.
Part pedal changes more: the table scaled it down with speed, and the bare
function holds it until the cap.

Endurance keeps the 2026 behavior, because 2026 finished endurance with 2%
energy left. It sets `TorqueParams::pedal_power_w` to 65 kW, so demand
scales the torque that 65 kW allows at the current speed, up to peak. That
is within 17 Nm of the 2026 table up to 6500 rpm, at every pedal position.
Acceleration, autocross and skidpad leave it at 0.

`fade_start_rpm`/`zero_torque_rpm` add a linear fade to zero
torque with speed; it is off on the car, which leaves overspeed to the
inverter, and on in motor spin mode.

Pedal sensor endpoints are still the inherited placeholders. Read the real
volts with `/analog` before trusting the knob values.

### Motor spin

`/mode 5` (or `VCU_MODE_COMMAND` 5) selects bench parameters for spinning
the motor unloaded: 5 Nm peak and a 1 kW power cap (temporary, minimal power), also sent to the inverter as its torque
limit, fading to zero between 1200 and 1500 rpm, after which the motor
coasts. With no load, the car's 210 Nm would reach the motor's top speed in
well under a second. Select it before RTD, and check `/state` shows
`mode=MOTOR_SPIN`: the mode is not kept across a reset.

The bench needs:

- the HVC on the Critical bus reporting energized with both AIRs closed;
- the BSPD latch clear;
- the inverter's status, fault, current and voltage frames, and either
  speed frame;
- both APPS and both BSE sensors connected and in range, with the brake
  pressed for the RTD press;
- the RTD switch (PE11, low = pressed).

Motor spin is the one mode that doesn't need the rest of the car
(`DriveParams`): no PDU (`require_pdu`), no shutdown loop (`require_loop`,
so RTD_WAIT and DRIVE don't wait for the loop taps), and it ignores the
faults of sensors that aren't wired (`ignored_faults`: shutdown open and
implausible, steering range, motor-cable sense, hard-brake mismatch). The
dash and wheel speeds aren't needed either. Every other mode still needs
all of it, and the APPS, BSE, inverter, HVC and BSPD faults still apply in
motor spin. The hardware latch is not bypassed: `motor_disconnect` is an
`any_fault` input, so an unplugged motor cable trips it whatever
`ignored_faults` says. A latched brake comparator flag (`/faults`)
clears on a power cycle with all four flags low. The 5 Nm, 1 kW and 1500 rpm are first-spin
values, not the motor's limits.

Four independent wheel speeds are subscribed on the **Data** CAN bus,
not GPIO: `0x402` FL, `0x403` FR, `0x404` RL and `0x405` RR. This matches
last year's USM sender and generated packer: bytes 6–7 are signed
little-endian counts at 0.01 rad/s. The actual sender period is 3 ms;
legacy `FREQ=3` means milliseconds, not 3 Hz. Each corner expires after two
periods. The older 0x130 packet cannot supply four independent speeds.
`/state` reports wheel validity and drive/braking slip.

The power limit caps torque at `(limit_w - trim) / (dc_power_ratio * omega)`.
Motor speed is fresh every tick, so the cap has no feedback delay. A slow
integral trim, in watts, corrects `dc_power_ratio` from inverter V x I. It
updates once per new current sample, only while the cap is limiting, and is
clamped to 0-`trim_max_w`. It is kept across pulls. Below
`min_omega_rad_s` the cap is off. The ratio comes from drive logs and is not
validated against the official energy meter, so keep the 70 kW margin.

`WheelControlParams::enabled` enables rear-drive slip control. It uses the
faster undriven front wheel as speed reference, the faster rear wheel to
detect one-wheel spin, and a bounded PI torque reduction. Reductions act
immediately; only recovery after a slip cut is rate-limited. Ordinary
no-slip pedal applications and increases pass through immediately. Pedal
release, disabled control or invalid feedback clear the recovery state.
Missing/negative wheel feedback
cuts positive torque while this feature is enabled. Near-zero speed uses a
bounded denominator. Both tire radii match `vehicle/vehicle.yml` (0.2045 m).
The 10% slip targets and controller gains are commissioning values; defaults
remain off pending tire/vehicle tuning. Front/rear geometry differences in
corners and front-wheel locking can bias this reference; it is not an ABS
or a validated vehicle-speed observer.

The inherited `TractionParams` motor-acceleration limiter remains available
as a fallback, disabled as last year. It uses CAN sample intervals, filtered
acceleration, held trim and a bounded integral. Enabling wheel-slip control
bypasses that fallback so two traction limiters do not fight each other.

`LaunchParams::enabled` defaults false. `/launch arm` requires acceleration
mode, DRIVE, the brake pressed, released accelerator, near-zero motor speed
and fresh stationary wheel feedback. Releasing the brake and applying
throttle starts a torque cap ramp; the pedal, power and wheel-slip limits
still win. Brake application, lost wheel data, faults, invalid timing or
timeout abort it; an abort holds zero torque until pedal release. The
initial 30 Nm / 100 Nm/s values require vehicle tuning. Tests exercise the
feature enabled through the app's optional immutable parameter set.

The pack is **132s3p Reliance INR21700-RS50**, confirmed by Rishi; the
VCU regen settings use this configuration without changing the shared vehicle model. RS50 end-of-charge
voltage is 4.2 V/cell, so the cell-based pack ceiling is 554.4 V. The inherited
4.05 V max-cell regen cutoff remains more conservative.

The [RS50 manufacturer product page](https://www.reliance-battery.com/products-en.html)
lists 5 Ah capacity and 3C charging performance; the manufacturer-authored
[datasheet](https://www.nkon.nl/amfile/file/download/file/504/product/5764/)
lists 15 A maximum continuous charging per cell. Multiplying by three parallel
cells gives a 45 A cell-based ceiling, not a verified pack/BMS permission.
The existing HVC charger setting of 9.5 A is a charger command, not a regen
charge-limit broadcast.

`RegenParams::enabled` remains false. The unverified charging-current limit,
hard-cut threshold and DC pack resistance default to zero, which prevents
isolation/regen even if only the enable flag is switched on. Set these from
validated pack/BMS limits and measured DC resistance before commissioning.
Do not reuse last year's 130s5p resistance or substitute datasheet 1 kHz AC
impedance for the DC model. Battery-temperature/charge-acceptance feedback
still needs connecting. Tests supply explicitly synthetic limits to exercise
the enabled algorithm without treating them as real pack settings.

The inherited pressure mapping remains 67 Nm per 500 psi, with a 200 ms
valve-command delay; both still require hydraulic/actuator validation.

Regen pre-requests isolation only while both rear pressures are at most
10 psi, the accelerator is released, speed/voltage/cell/BSE3 feedback is
fresh (including all four Data-bus wheel speeds), and neither hardware nor
firmware reports hard braking. It waits
for the VCU's gated output and the 200 ms command delay, then requests
negative torque proportional to pre-lock pressure minus post-lock pressure.
That subtraction compensates estimated remaining hydraulic rear braking.
Pack voltage/current and motor speed further limit torque. Hard braking,
stale feedback, rear braking slip above the configured threshold, low speed,
accelerator demand or a current cut releases
the request and removes negative torque. After fallback it cannot close
again under existing brake pressure. Positive torque is suppressed during
a regen braking demand, even if regen becomes unavailable.

`linelock_out` is the VCU logic gate, not physical valve acknowledgement.
The PDU still owns actuation over CAN; validate its response and stale-CAN
release behavior. Brake equivalence, transitions and rear-wheel stability
need bench/vehicle measurements before enabling regen. The slower rear wheel
is checked for locking relative to the front reference; this suppresses regen
and opens isolation, but cannot modulate hydraulic brake pressure like ABS.

CAN IDs, layouts, and buses are defined in [lib/spec](../../lib/spec/README.md)
(see the [CAN matrix](../../docs/can-matrix.md)). Critical-bus content keeps
the 2026 IDs and layouts. New diagnostics (`VCU_ADC_*`, `VCU_DIGITAL_IO`,
`VCU_DIAG`, `VCU_CALIBRATED_*`) are on the Data bus.

## Build, flash and check

There is one firmware image: `:vcu`. It starts the vehicle app, ADC/DAC,
both CAN buses, the RTOS tasks, watchdog supervision, both consoles and the
status LED. There are no other firmware variants.

```bash
bazel build --config=local //boards/VCU:vcu
bazel run --config=local //boards/VCU:dfu
# Or, with an ST-Link attached:
bazel run --config=local //boards/VCU:openocd
bazel run --config=local //tools/monitor
```

After a manual BOOT0 flash, return the switch to normal boot and reset.
Verify `/version` says `Vehicle Control Unit`, `/uptime` increases, and
`/state`, `/faults`,
`/io`, `/analog` respond. USB-only operation without the car produces
missing-feedback/input faults; zero torque and disabled inverter commands
are expected. The vehicle image sends CAN traffic, including inverter
commands; use an isolated bench setup before connecting the drivetrain.
The vehicle shell deliberately has no manual output overrides.

Pedal plausibility, ADC progress, CAN freshness, shutdown-loop checks and
the watchdog remain enabled. Regen, launch ramp and traction/slip-control
features remain disabled until commissioning, as documented above; restoring
the full app does not bypass their unverified limits or enable them.

## IOC gaps

Optional `.ioc` cleanups. Everything here already works: `Board/` (or a
`USER CODE` block) sets it up at runtime, and each workaround can go once
CubeMX generates the equivalent. Item 5 is cosmetic (`main.cpp` drives the
lamps high right after `MX_GPIO_Init`).

1. `ProjectManager.NoMain=true`. Today `Core/Src/main.c` renames its own
   `main()` away in `USER CODE BEGIN PFP`.
2. ADC1/ADC2 configuration:
   - TIM6 TRGO trigger;
   - DMA continuous requests;
   - 16× oversampling;
   - ADC1 ranks for IN4 and VREFINT, and ADC2 rank IN11 with DMA on
     DMA1_Ch2;
   - drop the unused AWD3.
3. DAC1 CH1 triggered by TIM7 TRGO, with DMA on DMA1_Ch3 (memory
   halfword, peripheral **word**: see `lhal::stm32::DmaDac`). TIM6/TIM7 as
   basic timers with TRGO on update.
4. IWDG. Today the LHAL adapter drives it at register level.
5. GPIO user labels, and initial level high on PE12/PE13 (BMS/IMD lamps
   on).
9. FreeRTOS stack-overflow and malloc-failed hooks. Today they are set in
   the `FreeRTOSConfig.h` USER CODE.

The clock tree is unchanged from the 2026 VCU: 16 MHz HSE → 96 MHz SYSCLK,
FDCAN on PCLK1, ADC on HCLK/2 = 48 MHz, USB on PLLQ.

## Open items (verify on hardware)

- RTD switch type. The firmware leaves DRIVE when the switch opens, as the
  2026 toggle did (`DriveParams::rtd_release_exits_drive`).
- APPS and BSE sensor ranges and pedal endpoints. Defaults assume 0.5-4.5 V
  sensors; capture the real values with `/cal`.
- Steering mapping constants (carried from the 2026 sensor), and the
  hard-brake trimmer set point (`BseParams::hard_brake_pin_v`). The
  hard-brake mismatch fault only fires when firmware and the BSPD comparator
  disagree by more than `hard_brake_margin_v` (0.2 V at the pin, spanning the
  trimmer's range), so a moving trimmer doesn't raise it.
- Unplugged motor cables. Both inputs are inverting Schmitt buffers (high =
  asserted) with pull-downs on the cable side, so an unplugged cable reads
  asserted: `motor_disconnect` high and `motor_power` high. `motor_power`
  remains diagnostic in firmware; `motor_disconnect` cuts torque when high
  after debounce, and also trips the hardware latch.
- RTD sound level. EV.10.7.2 (2027 rules) requires 80 dBA minimum for
  1-3 s. The duration is set, but the level needs measuring on the car.
- APPS transfer functions. T.4.2.3 requires the two sensors to have
  different gradients or offsets. The `AppsParams` endpoints are
  placeholders until `/cal` captures them.
- Brake threshold for brake-over-throttle (EV.4.7). It uses
  `BseParams::pressed_on_psi` (300 psi). Inspection may test with a lighter
  press.

## USB serial monitor

USB enumerates as **Vehicle Control Unit** (manufacturer **LHRe**), with
unchanged VID:PID and hardware serial number. The port path is assigned by
the host OS; its friendly USB product name is separate. These strings come
from `VCU.ioc` and CubeMX regeneration of `USB_Device/App/usbd_desc.c`.
The ROM bootloader retains ST's own DFU name.

Opening the USB serial port prints the `Vehicle Control Unit` firmware
banner, reset cause and command hint, even when the monitor connects after
boot. Every second the default compact report shows state, all seven ADC channels
(raw counts/pin mV), VREFINT/VDDA and all digital inputs/output commands.
Inputs are reported after the application's polarity/debounce processing;
outputs are commanded pin levels, not independent electrical readbacks.

The full sectioned report remains available: set `kDetailedSerialReport`
to `true` in `App/app/serial_report.hpp` and rebuild. It adds fault names,
CAN health, control/task progress, pedal processing, torque and battery
estimates. Both formats are append-only ASCII for standard serial monitors.
Status output is always enabled while the USB port is open; no stream
command or setup is needed. The banner and status return on reconnect.
`/state`, `/faults`, `/io` and `/analog` still give detailed on-demand output.
Serial writes run only in the low-priority USB shell task, using a published
snapshot; the control loop does not wait for the monitor. Existing event
logging remains on the debug USART3 console.

On macOS select `/dev/cu.usbmodem…` in external serial monitors. The friendly
USB name does not rename this device path. Only one monitor should own the
port at a time; close an existing monitor before opening another. The repo
monitor selects the `cu` port automatically:

```bash
bazel run --config=local //tools/monitor
```

## Status LED

The vehicle image uses state/fault colors instead of a continuous rainbow.
Last year's VCU used rainbow in DRIVE and mixed brake/drive-switch/pedal
flags outside DRIVE. This image uses the existing state machine directly:

| Indication | Meaning |
| --- | --- |
| White | Boot / INIT |
| Solid blue | IDLE, no active faults |
| Blinking amber | PRECHARGE, no active faults |
| Solid amber | TS_ACTIVE, no active faults |
| Blinking green | RTD_WAIT: ready, waiting for the driver's RTD action |
| Solid green | DRIVE |
| Red flashes followed by a pause | Active fault outside DRIVE; number of flashes is the primary `VcuFaultCode` number |
| Solid red | FAULT state with no numbered primary fault |
| Solid magenta | BSPD_TRIPPED; highest-priority indication, latched until power cycle |

Active faults override the normal non-DRIVE state color. Thus an isolated
USB bench without vehicle feedback normally flashes red even while the
state reports IDLE. `/faults` gives the names and `/state` gives the primary
fault; use these instead of counting long codes. PRECHARGE/RTD_WAIT blink
at 1 Hz; fault pulses use 250 ms on/off with a 1.5 s inter-code pause.
The host bench harness retains its rainbow/manual-color behavior for tests.

## Pedal safety thresholds

Brake-over-throttle uses the unfiltered average of the two calibrated,
normalized APPS positions, before the EMA and torque-demand deadzone.
With the brake-pressed condition active, travel strictly above 25% latches
BOT; release requires travel strictly below 5%, even after the brake is
released. Exactly 5% remains latched. These are mechanical-travel thresholds,
not percentages of filtered torque demand, per
[2026 rules EV.4.7, page 94](https://www.formulaknightsracing.com/_files/ugd/742c10_60e00afcfde64f9cae59db562c356c9c.pdf#page=94).
Correct sensor endpoints remain a commissioning prerequisite. Brake-pressure
filtering/hysteresis and the normal pedal-demand filter are unchanged.
