"""Print the SQL that exports a drive day for an overlay video, and read the CSV back.

    python -m overlay_video.export days --date 2026-12-08
    python -m overlay_video.export sql --day 93 > day93.sql
    psql --csv -d orion -f day93.sql > day93.csv

The tool prints SQL only. It does not connect to a database.
"""

import argparse
import csv
import sys

import numpy as np

from overlay_video import channels


def load_export(path):
    """Read an export CSV into {column: float array}. Empty cells become NaN."""
    with open(path, newline="") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if not header:
            raise ValueError(f"{path}: empty file")
        rows = list(reader)
    if "time_ms" not in header:
        raise ValueError(f"{path}: no time_ms column")

    def num(s):
        if s in ("", None):
            return np.nan
        if s in ("t", "true"):
            return 1.0
        if s in ("f", "false"):
            return 0.0
        return float(s)

    cols = {h: np.array([num(r[i]) if i < len(r) else np.nan for r in rows]) for i, h in enumerate(header)}
    order = np.argsort(cols["time_ms"], kind="stable")
    data = {k: v[order] for k, v in cols.items()}
    data["t_logger_s"] = data["time_ms"] / 1000.0
    return channels.derived(data)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("days", help="SQL that lists the drive days of a date")
    d.add_argument("--date", required=True, help="YYYY-MM-DD")
    d.add_argument("--car", type=int, default=channels.ORION_CAR_ID, help="car_id (default: %(default)s, Orion)")
    s = sub.add_parser("sql", help="SQL that exports one drive day")
    s.add_argument("--day", type=int, required=True, help="drive_day.day_id")
    s.add_argument("--car", type=int, default=channels.ORION_CAR_ID, help="car_id (default: %(default)s, Orion)")
    s.add_argument("--channels", default=",".join(channels.DEFAULT_EXPORT),
                   help="comma-separated channel names (default: %(default)s)")
    sub.add_parser("list", help="list the known channels with their units and notes")
    a = p.parse_args(argv)
    if a.cmd == "days":
        print(channels.find_days_sql(a.date, a.car) + ";")
    elif a.cmd == "sql":
        print(channels.export_sql(a.day, [c.strip() for c in a.channels.split(",") if c.strip()], a.car) + ";")
    else:
        for name, ch in channels.CHANNELS.items():
            flag = "" if ch.usable else "  [no data]"
            print(f"{name:26s} {ch.table}.{ch.column:22s} {ch.unit:9s} {ch.note}{flag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
