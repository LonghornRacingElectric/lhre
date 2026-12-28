import argparse
import itertools
import json
import math
import os
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent


def load(path):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def cases(study):
    names = list(study["sweep"])
    for values in itertools.product(*study["sweep"].values()):
        yield {**study["parameters"], **dict(zip(names, values, strict=True))}


def car_mass_kg(vehicle):
    return vehicle["sprung_mass"]["mass_kg"] + vehicle["driver_mass"]["mass_kg"]


def solve(vehicle, study, case):
    ballast_kg = study["assumptions"]["ballast_kg"]["value"]
    return {**case, "mass_kg": case["scale"] * car_mass_kg(vehicle) + ballast_kg}


def check(vehicle, study, rows):
    known = solve(vehicle, {"assumptions": {"ballast_kg": {"value": 0.0}}}, {"scale": 1.0})
    by_scale = sorted(rows, key=lambda row: row["scale"])
    checks = {
        "scale 1.0 with no ballast gives the mass of the car": math.isclose(known["mass_kg"], car_mass_kg(vehicle)),
        "a larger scale gives a larger mass": by_scale[-1]["mass_kg"] > by_scale[0]["mass_kg"],
        "each mass is that of a car in kg": all(100.0 < row["mass_kg"] < 1000.0 for row in rows),
    }
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        raise SystemExit(f"Checks failed: {'; '.join(failed)}")
    return "; ".join(checks)


def answer(study, rows):
    over_kg = max(row["mass_kg"] for row in rows) - study["max_mass_kg"]
    if abs(over_kg) <= study["min_difference_kg"]:
        return "too close to call"
    return "too high" if over_kg > 0.0 else "low enough"


def write(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=HERE / "study.yml", help="the study inputs, for a variant")
    study = load(parser.parse_args().config)
    out = Path(os.environ["OUT_DIR"])
    vehicle = load(os.environ["BOBSIM_VEHICLE"])

    rows = [solve(vehicle, study, case) for case in cases(study)]
    checks = check(vehicle, study, rows)

    table = ["| Scale | Mass |", "| ----- | ---- |"] + [f"| {r['scale']:.2f} | {r['mass_kg']:.1f} kg |" for r in rows]
    (out / "table.md").write_text("\n".join(table) + "\n", encoding="utf-8")
    write(out / "summary.json", {"study": study, "rows": rows})
    write(out / "readme.json", {
        "question": study["question"],
        "answer": answer(study, rows),
        "checks": checks,
        "max_mass_kg": max(r["mass_kg"] for r in rows),
    })


if __name__ == "__main__":
    main()
