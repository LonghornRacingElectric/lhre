import io
import math
import struct
import wave

# Orion's ready-to-drive sequence, lights and buzzer, from the lhre-2026 firmware at b513a5a.
FIRMWARE = "lhre-2026 b513a5a"
HVC_BOOT_S = 8.0                 # HVC/firmware/Core/Src/app_freertos.c:265,278
SHUTDOWN_DEBOUNCE_S = 0.3        # hvc_state_machine.c:71-84, 3 reads at 10 Hz
PRECHARGE_S = 5.0                # hvc_state_machine.c:86-107, TS above 0.85 of the pack for 5000 ms
RTD_BRAKE_PSI = 30.0             # VCU default_params.h:30 bse_brake_light_psi, PRNDL.c:17-21
PEDAL_DEADZONE = 0.09            # VCU default_params.h:23 min_travel_deadzone
BUZZER_S = 1.2                   # VCU default_params.h:96 buzzer_duration_ms
BUZZER_HZ = 144e6 / 145 / 501 / 2  # DUI tim.c:97-99, a pin toggle on each TIM3 update: 991 Hz
TSSI_FLASH_HZ = 2.5              # PDU lights.c:76-81, 200 ms on and 200 ms off
BRAKE_LIGHT_PSI = 30.0           # VCU BSE.c:89-91, PDU lights.c:131-156

STATES = ("lv_off", "boot", "ts_off", "precharge", "park", "drive")
# Each row: from, to, the conditions that must all hold. "after" is the time in the from state.
TRANSITIONS = (
    ("boot", "ts_off", {"after": HVC_BOOT_S}),
    ("ts_off", "precharge", {"shutdown_closed_for": SHUTDOWN_DEBOUNCE_S}),
    ("precharge", "ts_off", {"shutdown_open": True}),
    ("precharge", "park", {"after": PRECHARGE_S}),
    ("park", "ts_off", {"shutdown_open": True}),
    ("park", "drive", {"rtd_rising": True, "brake_psi_at_least": RTD_BRAKE_PSI, "pedal_at_most": PEDAL_DEADZONE}),
    ("drive", "ts_off", {"shutdown_open": True}),
    ("drive", "park", {"rtd_off": True}),
)
TORQUE_STATES = ("drive",)


def shutdown_closed(inputs, latched):
    # The TS switch, the e-stops and a latched BMS or IMD fault are all in the shutdown circuit.
    return inputs["ts_switch"] and not inputs["estop"] and not latched


class Sequence:
    """Reference model of the Lua controller. The tests run it, and the Lua copies its rules."""

    def __init__(self, skip=False):
        self.state = "lv_off"
        self.t = 0.0
        self.closed_for = 0.0
        self.prev_rtd = False
        self.faults = {"bms": False, "imd": False}
        self.skip = skip
        self.quiet = False

    def step(self, dt, inputs):
        if not inputs["lv"]:
            self.__init__(self.skip)
            return self.outputs(inputs)
        for kind in self.faults:
            self.faults[kind] = self.faults[kind] or inputs.get(f"{kind}_fault", False)
        latched = any(self.faults.values())
        closed = shutdown_closed(inputs, latched)
        # The HVC holds TS off for its boot time and starts its debounce after it.
        self.closed_for = self.closed_for + dt if closed and self.state not in ("lv_off", "boot") else 0.0
        if self.state == "lv_off":
            # A skipped sequence arms the car with no buzzer. The caller has the TS and RTD switches on.
            if self.skip:
                self._go("drive", quiet=True)
            else:
                self._go("boot")
        else:
            self.t += dt
            for src, dst, cond in TRANSITIONS:
                if src == self.state and self._holds(cond, inputs, closed):
                    self._go(dst)
                    break
        self.prev_rtd = inputs["rtd_switch"]
        return self.outputs(inputs)

    def _go(self, state, quiet=False):
        self.state = state
        self.t = 0.0
        self.quiet = quiet

    def _holds(self, cond, inputs, closed):
        tests = {
            "after": lambda v: self.t >= v,
            "shutdown_closed_for": lambda v: self.closed_for >= v,
            "shutdown_open": lambda v: (not closed) == v,
            "rtd_rising": lambda v: (inputs["rtd_switch"] and not self.prev_rtd) == v,
            "rtd_off": lambda v: (not inputs["rtd_switch"]) == v,
            "brake_psi_at_least": lambda v: inputs["brake_psi"] >= v,
            "pedal_at_most": lambda v: inputs["pedal"] <= v,
        }
        return all(tests[k](v) for k, v in cond.items())

    def outputs(self, inputs):
        on = self.state != "lv_off"
        fault = any(self.faults.values())
        flash = math.fmod(self.t_total(inputs), 1.0 / TSSI_FLASH_HZ) < 0.5 / TSSI_FLASH_HZ
        return {
            "state": self.state,
            "torque": self.state in TORQUE_STATES,
            "buzzer": self.state == "drive" and self.t < BUZZER_S and not self.quiet,
            "tssi_green": on and not fault,
            "tssi_red": on and fault and flash,
            "lamp_bms": on and self.faults["bms"],
            "lamp_imd": on and self.faults["imd"],
            "brake_light": on and inputs["brake_psi"] >= BRAKE_LIGHT_PSI,
            "contactors": self.state in ("park", "drive"),
            "precharge": self.state == "precharge",
        }

    @staticmethod
    def t_total(inputs):
        return inputs.get("clock", 0.0)


def buzzer_wav(seconds=BUZZER_S, hz=BUZZER_HZ, rate=44100, amplitude=0.95):
    # The DUI drives the speaker with a 50 % square wave. 1 ms ramps keep the start and end from clicking.
    n = int(round(seconds * rate))
    ramp = int(0.001 * rate)
    frames = bytearray()
    for i in range(n):
        level = amplitude * min(1.0, i / ramp, (n - 1 - i) / ramp)
        value = level if math.fmod(i * hz / rate, 1.0) < 0.5 else -level
        frames += struct.pack("<h", int(round(value * 32767)))
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return out.getvalue()
