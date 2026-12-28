"""Rebuild the December 8 replay from the day CSV and the raw snapshot."""

import datetime as dt
import gzip
import json
from pathlib import Path
import shutil
import zipfile
import numpy as np
import pandas as pd


def stamp(milliseconds):
    cst = dt.timezone(dt.timedelta(hours=-6))
    return dt.datetime.fromtimestamp(milliseconds / 1000, cst).strftime("%H:%M:%S")


def run_spans(group):
    # Short stops and reversals can belong to the same run.
    i = np.where(group.motor_speed_rpm.abs().values > 100)[0]
    if not len(i):
        return
    ts = group.time_ms.values
    breaks = []
    for j in np.where(np.diff(ts[i]) > 10000)[0]:
        left, right = i[j : j + 2]
        if ts[right] - ts[left] > 20000 or (
            not group.enable.iloc[left:right].all()
            and group.motor_speed_rpm.iloc[left] > 0
        ):
            breaks.append(j + 1)
    for seg in np.split(i, breaks):
        start, end = ts[seg[0]], ts[seg[-1]]
        if end - start >= 15000:
            yield int(start), int(end)


def build():
    root = Path("viewer")
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    for name in ["app.js", "index.html", "style.css"]:
        shutil.copyfile(Path(__file__).with_name(name), root / name)
    shutil.copyfile("orion-raw.zip", data / "orion-raw.zip")
    a = pd.read_csv("orion.csv.gz")
    a["power_kw"] = a.dc_bus_v * a.dc_bus_current / 1000
    a["speed_display"] = a.speed_kmh.where(
        a.speed_kmh.between(0, 110) & a.gps_fix_time_s.notna()
    )
    a["steering_deg"] = a.steering_deg.where(a.steering_status == "ok")
    a["steer_code"] = a.steering_status.map(
        {"ok": 0, "clamp": 1, "glitch": 2, "missing": 3}
    )
    a["enable"] = a.enable.astype(int)
    cols = {
        "speed_display": ("GPS speed", "km/h", 1),
        "pedal_pct": ("Accelerator", "%", 1),
        "brake_front_psi": ("Front brake", "psi", 0),
        "steering_deg": ("Steering", "°", 1),
        "motor_speed_rpm": ("Motor speed", "rpm", 0),
        "motor_torque_nm": ("Motor torque", "N·m", 1),
        "brake_rear_psi": ("Rear brake", "psi", 0),
        "torque_request_nm": ("Torque request", "N·m", 1),
        "power_kw": ("DC power", "kW", 2),
        "dc_bus_v": ("Bus voltage", "V", 1),
        "dc_bus_current": ("Bus current", "A", 1),
        "hv_pack_v": ("Pack voltage", "V", 1),
        "hv_soc": ("HV SOC", "%", 1),
        "soc_estimate": ("SOC estimate", "%", 1),
        "motor_temp": ("Motor temp", "°C", 1),
        "coolant_temp": ("Coolant", "°C", 1),
        "inverter_hotspot_temp": ("Inverter hot spot", "°C", 1),
        "module_a_temp": ("Module A", "°C", 1),
        "apps1_frac": ("APPS 1", "frac", 3),
        "apps2_frac": ("APPS 2", "frac", 3),
        "gps_sigma_h_m": ("GPS σH", "m", 2),
        "gps_height_m": ("Altitude", "m", 1),
        "imu_0": ("IMU 1", "raw", 3),
        "imu_1": ("IMU 2", "raw", 3),
        "imu_2": ("IMU 3", "raw", 3),
        "enable": ("Enable", "bit", 0),
        "steer_col_angle": ("Wrapped angle", "°", 1),
        "gps_speed_kn": ("Raw GPS", "kn", 1),
        "lat": ("Latitude", "°", 7),
        "lon": ("Longitude", "°", 7),
    }
    clips = json.loads(Path("alignment.json").read_text())
    with zipfile.ZipFile("orion-raw.zip") as archive:
        inventory = json.loads(archive.read("inventory.json").decode("utf-8-sig"))
        classif = [
            json.loads(line)
            for line in gzip.decompress(
                archive.read("raw/classifier.jsonl.gz")
            ).splitlines()
        ]
    drivers = {name.split(".")[0]: drv for name, drv, *_ in inventory}

    sessions = []
    blocks = []

    def save(x, num, start, end, block=False):
        t0 = int(x.time_ms.iloc[0])
        t1 = int(x.time_ms.iloc[-1])
        code = ("B" if block else "R") + f"{num:02}"
        day = int(x.day.mode().iloc[0])
        b = int(x.block.iloc[0])
        name = (
            next(
                (
                    k
                    for k, r in clips.items()
                    if r["block"] == b
                    and r["clip_t0_logger_s"] * 1000 < start
                    and (r["clip_t0_logger_s"] + r["duration"]) * 1000 > start
                ),
                None,
            )
            if not block
            else None
        )
        driver = (
            drivers.get(name, {91: "Abishek", 94: "Sule"}.get(day, "Unknown"))
            if not block
            else "Logger"
        )
        r = clips.get(name, {})
        offset = round(t0 / 1000 - r.get("clip_t0_logger_s", t0 / 1000), 4)
        videoEnd = round(r.get("duration", 0) - offset, 3)
        tail = 12 if day in (97, 101) and not block else 0
        dur = round((t1 - t0) / 1000 + tail, 3)
        events = sorted(
            [
                [(e["start_time"] - t0) / 1000, e["notes"] or "Lap marker"]
                for e in classif
                if e["day_id"] in x.day.unique() and t0 <= e["start_time"] <= t1
            ]
        )
        meta = dict(
            code=code,
            number=num,
            day=day,
            driver=driver,
            inferred=not name and not block,
            start=stamp(t0),
            t0=t0,
            dur=dur,
            end=(t1 - t0) / 1000,
            clip=name,
            offset=offset,
            videoEnd=videoEnd,
            events=events,
            block=b,
            rows=len(x),
            sigma=round(float(x.gps_sigma_h_m.median()), 2)
            if x.gps_sigma_h_m.notna().any()
            else None,
            peak=round(float(x.speed_display.max()), 1)
            if x.speed_display.notna().any()
            else None,
        )
        (blocks if block else sessions).append(meta)
        z = x[list(cols) + ["steer_code", "packet_id"]].copy()
        for k, (_, _, digits) in cols.items():
            z[k] = z[k].round(max(3, digits))
        z["ms"] = x.time_ms - t0
        (data / (code + ".js")).write_text(
            'window.loadRun("'
            + code
            + '",'
            + "{"
            + ",".join(json.dumps(k) + ":" + z[k].to_json(orient="values") for k in z)
            + "}"
            + ");"
        )
        if not block:
            x.to_csv(data / (code + ".csv"), index=False)

    for b, group in a.groupby("block"):
        save(group, b, int(group.time_ms.iloc[0]), int(group.time_ms.iloc[-1]), True)
        if b not in [18, 20, 31, 33]:
            continue
        for start, end in run_spans(group):
            x = group[group.time_ms.between(start - 3000, end + 3000)].copy()
            save(x, len(sessions) + 1, start, end)
    if (
        len(sessions) != 19
        or len(blocks) != 34
        or sum(b["rows"] for b in blocks) != 260714
    ):
        raise ValueError("The packet or run count differs from the COTA snapshot.")
    app = dict(runs=sessions, blocks=blocks, cols=cols, clips=clips)
    (root / "index-data.js").write_text(
        "const DB=" + json.dumps(app, allow_nan=False) + ";", encoding="utf-8"
    )
    pd.DataFrame(sessions).drop(columns="events").to_csv("runs.csv", index=False)
    shutil.copyfile("orion.csv.gz", data / "orion.csv.gz")
    shutil.copyfile("alignment.json", data / "alignment.json")


if __name__ == "__main__":
    build()
