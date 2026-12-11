"""Orion's drivetrain sound, from the team's 12/08 COTA GoPro clip GX010162, as a BeamNG part.

The clip's audio, synced to the car's telemetry, has three sources. The README section "Drivetrain sound" gives the
measurements.

- The chain whine at order 13 of motor speed (the 13-tooth drive sprocket), with orders 26 and 39.
- A tone series on 914 Hz that spins up after ready to drive: the cooling pumps and fans.
- A broadband hiss at 2.5 to 8 kHz that rises with motor torque.

The pump loop is cut from the parked car in the clip (sound/orion_1208/pumps.wav, made with derive_pump_loop). The
whine and the hiss are synthesized to the measured spectra. In the clip, wind noise lies under them, and the game
adds its own wind. With this part on, the stock electric motor sound is silent.

    python -m beamng.generator.sound <clip audio.wav> <pumps.wav>   # cut the pump loop again from the clip
"""
import io
import sys
import wave
from pathlib import Path

import numpy as np

from beamng.paths import BEAMNG, VEHICLE

PART = "lhr_orion_sound"
CONTROLLER = "lhr_orion/sound"
SOUND_DIR = BEAMNG / "sound" / "orion_1208"
PUMP_SOURCE = SOUND_DIR / "pumps.wav"
FILES = {key: f"vehicles/{VEHICLE}/sounds/lhr_orion_{key}.wav" for key in ("whine", "pumps", "hiss")}
SYNTH_RATE = 48000

# Chain whine. Orders per motor revolution and levels in dB against order 13, from the clip at 600 to 1800 rpm.
# Above 2400 rpm the wind in the clip hides the orders.
WHINE_ORDERS = ((13, 0.0), (26, -9.5), (39, -13.3))
# The loop is made at this motor speed. The controller sets the pitch to rpm / WHINE_RPM.
WHINE_RPM = 2000.0
WHINE_REVS = 40                  # loop length in motor revolutions: 1.2 s at WHINE_RPM
# A small once-per-revolution swell, for sprocket runout. It is an assumption, not a measurement.
WHINE_AM_DEPTH = 0.15
# The whine fades in between these motor speeds. Below 600 rpm the clip has no clear order 13.
WHINE_FADE_RPM = (150.0, 600.0)

# Torque hiss: the power that torque adds, torque above 60 N m against torque near 0, at 1200 to 2400 rpm, in
# 500 Hz bands, in dB against the strongest band. Its level does not change with motor speed.
HISS_SHAPE_DB = ((2250, -20.5), (2750, -4.0), (3250, 0.0), (3750, -2.1), (4250, -6.4), (4750, -12.8),
                 (5250, -10.7), (5750, -12.0), (6250, -15.3), (6750, -16.0), (7250, -18.9), (7750, -24.3),
                 (8250, -33.9))
HISS_S = 1.0
HISS_SEED = 1208
# The hiss power is floor + (1 - floor) * h, with h = 1 - exp(-(torque - HISS_OFF_NM) / HISS_TORQUE_NM) above
# HISS_OFF_NM and 0 below it. The floor is HISS_FLOOR_DB while the car rolls and fades in with the whine. Against
# coasting, the clip's band rises by 2.5, 4.4, 4.8 and 5.2 dB at 5-30, 30-60, 60-100 and 100-200 N m. This curve gives
# 2.5, 4.4, 5.0 and 5.2 dB at their mid values.
HISS_OFF_NM = 5.0
HISS_FLOOR_DB = -5.2
HISS_TORQUE_NM = 30.0

# Pumps. Ready to drive starts the buzzer at clip time 106.85 s. The tone series starts to rise about 1.4 s later,
# under the buzzer, and reaches 95 % of its speed about 1.9 s after that, as a first-order rise.
PUMP_DELAY_S = 1.4
PUMP_TAU_S = 0.65
# Coast-down after the car leaves drive. The clip has no coast-down. This is an assumption.
PUMP_STOP_TAU_S = 1.5
PUMP_CLIP_S = (111.75, 113.40)   # the parked car with the pumps at speed, before the next transient at 113.45 s
PUMP_LOOP_S = 1.5
PUMP_FADE_S = 0.15
PUMP_HIGHPASS_HZ = (400.0, 700.0)  # cosine ramp of the high-pass that takes out the pit lane rumble
PUMP_RATE = 24000                # the 7th pump harmonic is at 6.4 kHz
# The cut keeps only its lines: bins 10 dB above the median of the 400 Hz around them, and 2 bins each side. That
# drops the broadband pit lane noise and keeps the pump tones with their own wander.
PUMP_LINE_DB = 10.0
PUMP_LINE_WINDOW_HZ = 200.0
PUMP_LINE_GROW = 2

# Mean power of each loop against order 13 of the whine, in dB, from the clip at 1200 to 1800 rpm. Order 13 is at
# -31.6 dB FS there. The whine is its three orders together. The hiss is the power that torque above 60 N m adds,
# -24.6 dB FS. The pumps are the lines of the parked cut, -37.9 dB FS.
LEVEL_DB = {"whine": 0.7, "hiss": 7.0, "pumps": -6.3}
# The game mix. In BeamNG.drive 0.38 the source volume is a linear gain, and it amplifies above 1 (6 dB for each
# doubling, measured to 16). With this gain, recorded at the driver camera, the part plays a full-throttle pull at
# about -35 dB FS, against -28 to -31 dB FS for the stock electric motor sound in the same run. The parked pumps play
# at about -59 dB FS.
GAME_GAIN_DB = 16.0
# The loudest source plays at this volume. The others follow LEVEL_DB.
MAX_VOLUME = 0.9 * 10 ** (GAME_GAIN_DB / 20)
LOOP_RMS = 0.1


def wav_bytes(samples, rate):
    x = np.clip(np.asarray(samples, float), -1.0, 1.0)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.round(x * 32767).astype("<i2").tobytes())
    return out.getvalue()


def read_wav(data):
    with wave.open(io.BytesIO(data)) as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise ValueError("expected mono 16-bit PCM")
        rate = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(float) / 32768.0
    return x, rate


def _normalize(x):
    return x * (LOOP_RMS / np.sqrt(np.mean(x ** 2)))


def whine_samples(rate=SYNTH_RATE):
    """One loop of the chain whine at WHINE_RPM. Every part has a whole number of cycles in the loop, so it loops
    without a click at any pitch."""
    rev_hz = WHINE_RPM / 60.0
    n = int(round(WHINE_REVS / rev_hz * rate))
    t = np.arange(n) / rate
    x = np.zeros(n)
    for order, db in WHINE_ORDERS:
        x += 10 ** (db / 20) * np.sin(2 * np.pi * order * rev_hz * t)
    x *= 1 + WHINE_AM_DEPTH * np.sin(2 * np.pi * rev_hz * t)
    return _normalize(x)


def hiss_samples(rate=SYNTH_RATE, seed=HISS_SEED):
    """One loop of noise with the measured torque hiss spectrum. The random phases are seeded, and the inverse FFT
    makes the noise periodic in the loop."""
    n = int(round(HISS_S * rate))
    f = np.fft.rfftfreq(n, 1 / rate)
    centres, db = np.array(HISS_SHAPE_DB, float).T
    # Band power to amplitude per bin: the bands are of equal width, so the amplitude follows 10^(dB/20).
    amp = np.interp(f, centres, 10 ** (db / 20), left=0.0, right=0.0)
    phase = np.random.default_rng(seed).uniform(0, 2 * np.pi, len(f))
    return _normalize(np.fft.irfft(amp * np.exp(1j * phase), n))


def _highpass(x, rate, ramp=PUMP_HIGHPASS_HZ):
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / rate)
    gain = np.clip((f - ramp[0]) / (ramp[1] - ramp[0]), 0.0, 1.0)
    return np.fft.irfft(spec * (0.5 - 0.5 * np.cos(np.pi * gain)), len(x))


def _resample(x, rate, new_rate):
    n = int(round(len(x) * new_rate / rate))
    spec = np.fft.rfft(x)[: n // 2 + 1]
    return np.fft.irfft(spec, n) * n / len(x)


def _lines_only(y, rate):
    spec = np.fft.rfft(y)
    power = np.abs(spec) ** 2
    half = max(1, int(round(PUMP_LINE_WINDOW_HZ * len(y) / rate)))
    floor = np.array([np.median(power[max(0, i - half): i + half + 1]) for i in range(len(power))])
    keep = power > 10 ** (PUMP_LINE_DB / 10) * floor
    for _ in range(PUMP_LINE_GROW):
        keep[1:] |= keep[:-1].copy()
        keep[:-1] |= keep[1:].copy()
    return np.fft.irfft(np.where(keep, spec, 0), len(y))


def derive_pump_loop(x, rate, clip_s=PUMP_CLIP_S, loop_s=PUMP_LOOP_S, fade_s=PUMP_FADE_S, new_rate=PUMP_RATE):
    """The pump loop from the clip's audio: high-pass, resample, keep the lines, then a cross-fade at the loop point.

    The loop is the first loop_s of the cut. Its first fade_s blends from the audio just past the loop's end into its
    own start, so the end runs on into the start as in the clip.
    """
    seg = x[int(round(clip_s[0] * rate)): int(round(clip_s[1] * rate))]
    if len(seg) < (loop_s + fade_s) * rate:
        raise ValueError(f"the cut {clip_s} is shorter than the loop and its fade")
    y = _lines_only(_resample(_highpass(seg, rate), rate, new_rate), new_rate)
    n, k = int(round(loop_s * new_rate)), int(round(fade_s * new_rate))
    loop = y[:n].copy()
    w = np.sin(0.5 * np.pi * np.arange(k) / k) ** 2
    loop[:k] = y[:k] * w + y[n:n + k] * (1 - w)
    return _normalize(loop)


def volumes():
    """The volume of each loop at full level. Each loop has RMS LOOP_RMS, so the volumes carry the measured levels."""
    top = max(LEVEL_DB.values())
    return {k: MAX_VOLUME * 10 ** ((db - top) / 20) for k, db in LEVEL_DB.items()}


def config():
    v = volumes()
    return {
        "motorName": "mainMotor", "node": "rdiff",
        "whineFile": FILES["whine"], "pumpsFile": FILES["pumps"], "hissFile": FILES["hiss"],
        "whineRpm": WHINE_RPM, "whineFadeStartRpm": WHINE_FADE_RPM[0], "whineFadeEndRpm": WHINE_FADE_RPM[1],
        "whineVolume": v["whine"], "hissVolume": v["hiss"], "pumpsVolume": v["pumps"],
        "hissTorque": HISS_TORQUE_NM, "hissOffTorque": HISS_OFF_NM, "hissFloor": 10 ** (HISS_FLOOR_DB / 10), "pumpDelay": PUMP_DELAY_S, "pumpTau": PUMP_TAU_S,
        "pumpStopTau": PUMP_STOP_TAU_S,
    }


def slots():
    return [[PART, PART, "Drivetrain sound"]]


def part():
    return {
        "information": {"authors": "Longhorn Racing Electric", "name": "Orion drivetrain sound (12/08 GoPro clip)",
                        "value": 0},
        "slotType": PART,
        "controller": [["fileName"], [CONTROLLER, {"name": PART}]],
        PART: config(),
    }


def files():
    from beamng.generator.jbeam_doc import dumps
    return {
        f"vehicles/{VEHICLE}/{PART}.jbeam": dumps({PART: part()}),
        FILES["whine"]: wav_bytes(whine_samples(), SYNTH_RATE),
        FILES["hiss"]: wav_bytes(hiss_samples(), SYNTH_RATE),
        FILES["pumps"]: PUMP_SOURCE.read_bytes(),
    }


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        raise SystemExit(__doc__.strip().splitlines()[-1].strip())
    x, rate = read_wav(Path(argv[0]).read_bytes())
    Path(argv[1]).write_bytes(wav_bytes(derive_pump_loop(x, rate), PUMP_RATE))
    print(f"wrote {argv[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
