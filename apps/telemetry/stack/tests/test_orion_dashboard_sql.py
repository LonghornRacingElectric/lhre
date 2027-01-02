"""Run the SQL of each Orion Grafana panel on the generated Orion schema.

The test makes a disposable database on the running Postgres server, so it
needs the server from `.env` and a user that can create a database.
"""

import json
import os
from pathlib import Path
import re
import unittest
import uuid

import psycopg2
from psycopg2 import sql
from runfiles import Runfiles

STEP_MS = 10  # Orion records 100 packets each second.
BUCKET_MS = 100
RUN_PACKETS = 100
# Each run starts 10 minutes after the previous one.
RUNS = {name: 1_780_000_000_000 + i * 600_000 for i, name in enumerate(("first", "second", "third"))}


def connect(database):
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", "5432"),
        user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"], dbname=database)


def dashboard_queries(root):
    """Map (dashboard, panel title) to SQL. Rows hold their panels one level down."""
    queries = {}
    for path in sorted(root.rglob("*.json")):
        pending = list(json.loads(path.read_text())["panels"])
        while pending:
            panel = pending.pop()
            pending += panel.get("panels", [])
            for target in panel.get("targets", []):
                if target.get("rawSql"):
                    key = (f"{path.parent.name}/{path.stem}", panel["title"])
                    if key in queries:
                        raise ValueError(f"Two queries have the key {key}")
                    queries[key] = target["rawSql"]
    return queries


def run_lists(root):
    """Map each dashboard to the SQL that fills its run dropdown."""
    return {
        f"{path.parent.name}/{path.stem}": variable["query"]
        for path in sorted(root.rglob("*.json"))
        for variable in json.loads(path.read_text())["templating"]["list"]
        if variable["name"] == "Zoom"
    }


def grafana(query, runs, visible):
    """Fill in the variables that Grafana fills in before it sends the SQL."""
    values = {
        "${Zoom:singlequote}": ",".join(f"'{run}'" for run in runs),
        "$__interval_ms": str(BUCKET_MS), "$__from": str(visible[0]), "$__to": str(visible[1]),
    }
    for name, value in values.items():
        query = query.replace(name, value)
    if "$" in query:
        raise ValueError(f"The test does not know a Grafana variable in: {query}")
    return query


class OrionDashboardSqlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runfiles = Runfiles.Create()
        schema = Path(runfiles.Rlocation("_main/lib/codegen/telemetry/orion_db_init.sql")).read_text()
        root = Path(runfiles.Rlocation(
            "_main/apps/telemetry/analysis/database/dashboards/orion/retrospect/gps.json")).parents[1]
        cls.queries, cls.run_lists = dashboard_queries(root), run_lists(root)
        cls.name = f"orion_dashboard_test_{uuid.uuid4().hex[:8]}"
        cls.admin = connect("postgres")
        cls.admin.autocommit = True
        cls.addClassCleanup(cls.admin.close)
        # The schema gives its function to the production role.
        schema = re.sub(r"ALTER FUNCTION .* OWNER TO electric;", "", schema)
        with cls.admin.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(cls.name)))
        cls.addClassCleanup(cls.drop)
        cls.db = connect(cls.name)
        cls.addClassCleanup(cls.db.close)
        with cls.db, cls.db.cursor() as cursor:
            cursor.execute(schema)
            cls.fill(cursor)

    @classmethod
    def drop(cls):
        with cls.admin.cursor() as cursor:
            cursor.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(cls.name)))

    @classmethod
    def fill(cls, cursor):
        packet = 0
        for run, (name, start) in enumerate(RUNS.items()):
            cursor.execute("INSERT INTO partitions VALUES (%s, %s, %s)", (name, start, start + (RUN_PACKETS - 1) * STEP_MS))
            for i in range(RUN_PACKETS):
                packet += 1
                cursor.execute("INSERT INTO packet VALUES (%s, %s)", (packet, start + i * STEP_MS))
                # Cell 1 rises by 0.01 V in each packet. The 0 V cell has no sensor.
                cursor.execute(
                    "INSERT INTO pack (packet_id, cells_v, cells_temps, hv_soc) VALUES (%s, %s, %s, %s)",
                    (packet, [3 + i / 100, 4.0, 0.0], [20.0 + run, 30.0, 46.0 + i], 90 - run))
                cursor.execute("INSERT INTO thermal (packet_id, cell_top_temp, module_a_temp, motor_temp) VALUES (%s, %s, %s, %s)",
                               (packet, 50 + run, packet, 70))
                cursor.execute("INSERT INTO diagnostics_low (packet_id, precharge_r_temp) VALUES (%s, 60)", (packet,))
                cursor.execute("INSERT INTO diagnostics_high (packet_id) VALUES (%s)", (packet,))
                cursor.execute("INSERT INTO board_status (packet_id) VALUES (%s)", (packet,))
                cursor.execute("INSERT INTO controls (packet_id, brake_pressure_f, torque_feedback) VALUES (%s, %s, %s)",
                               (packet, i, packet))
                cursor.execute(
                    "INSERT INTO dynamics (packet_id, gps, gps_imu, accel_pedal_travel, gps_speed, steer_col_angle) VALUES (%s, %s, %s, %s, %s, %s)",
                    (packet, [30.0, -97.0], [packet, 2 * packet, 9.8], 0.25, i, 5))

    def rows(self, dashboard, panel, runs=("first",), visible=(0, 2**62)):
        with self.db, self.db.cursor() as cursor:
            cursor.execute(grafana(self.queries[dashboard, panel], runs, visible))
            return [column.name for column in cursor.description], cursor.fetchall()

    def test_every_panel_returns_rows(self):
        self.assertGreater(len(self.queries), 100)
        for dashboard, panel in self.queries:
            with self.subTest(dashboard=dashboard, panel=panel):
                self.assertTrue(self.rows(dashboard, panel)[1])

    def test_the_run_list_leaves_out_a_run_of_one_packet(self):
        stray = RUNS["third"] + 600_000
        self.assertEqual(len(self.run_lists), 11)
        with self.db.cursor() as cursor:
            self.addCleanup(self.db.rollback)
            cursor.execute("INSERT INTO partitions VALUES ('stray', %s, %s), ('short', %s, %s)",
                           (stray, stray, stray + 600_000, stray + 600_000 + STEP_MS))
            for dashboard, query in self.run_lists.items():
                with self.subTest(dashboard=dashboard):
                    cursor.execute(query)
                    self.assertEqual([name for name, in cursor.fetchall()], [*RUNS, "short"])

    def test_cell_voltages_ignore_a_cell_with_no_sensor(self):
        _, rows = self.rows("retrospect/high_voltage_battery", "Cell Voltages [V]")
        self.assertEqual(len(rows), 10)
        # The first 100 ms hold 10 packets: cell 1 reads 3.00 V to 3.09 V and cell 2 reads 4 V.
        for got, expected in zip(rows[0][1:], ((3.045 + 4) / 2, 3.0, 4.0), strict=True):
            self.assertAlmostEqual(got, expected, places=5)

    def test_cell_temperatures_keep_each_statistic_and_sensor_apart(self):
        for dashboard in ("retrospect/high_voltage_battery", "retrospect/thermals"):
            with self.subTest(dashboard=dashboard):
                names, rows = self.rows(dashboard, "Cell and Bus Thermal Signals [C]", runs=("second",))
                self.assertEqual(len(rows), 10)
                first = dict(zip(names, rows[0], strict=True))
                # Cells 1 and 2 stay at 21 C and 30 C. Cell 3 reads 46 C to 55 C, which is 50.5 C on average.
                expected = {"hvc/cells_temp_avg [C]": (21 + 30 + 50.5) / 3, "hvc/cells_temp_min [C]": 21,
                            "hvc/cells_temp_max [C]": 55, "hvc/cell_top_temp [C]": 51, "hvc/precharge_r_temp [C]": 60}
                for name, value in expected.items():
                    self.assertAlmostEqual(first[name], value, places=5, msg=name)
        _, rows = self.rows("retrospect/endurance", "Battery Temp vs Time (Distance Next)", runs=("second",))
        self.assertAlmostEqual(rows[0][1], (21 + 30 + 50.5) / 3, places=5)

    def test_a_panel_shows_only_the_selected_runs(self):
        _, rows = self.rows("retrospect/inverter", "Inverter Command, Speed, and Fault Path", runs=("first", "third"))
        self.assertEqual(len(rows), 20)
        seconds = [row[0].timestamp() for row in rows]
        self.assertEqual((seconds[0], seconds[10]), (RUNS["first"] / 1000, RUNS["third"] / 1000))
        # torque_feedback holds the packet number: 1 to 10, then 201 to 210.
        self.assertEqual((rows[0][2], rows[10][2]), (5.5, 205.5))

    def test_the_live_inverter_panels_read_only_the_visible_time(self):
        end = RUNS["third"] + (RUN_PACKETS - 1) * STEP_MS
        _, rows = self.rows("real-time/inverter", "Inverter Temps A (4 fields)", visible=(end - 200, end))
        self.assertEqual([row[1] for row in rows], list(range(280, 301)))
        panels = [panel for dashboard, panel in self.queries if dashboard == "real-time/inverter"]
        self.assertEqual(len(panels), 9)
        for panel in panels:
            with self.subTest(panel=panel):
                self.assertEqual(len(self.rows("real-time/inverter", panel, visible=(end - 200, end))[1]), 21)

    def test_the_scatter_plots_keep_the_newest_point_in_each_cell_and_the_limits(self):
        _, rows = self.rows("retrospect/driver_style", "GG Diagram (colored by GPS Speed)", runs=RUNS)
        # Packet p has a lateral accel of 2p, a longitudinal accel of p and a speed of 0 to 99.
        points = [(2 * p, p, (p - 1) % RUN_PACKETS) for p in range(1, 301)]
        newest = {((p - 1) * 200 // 299, (p - 1) * 150 // 299): points[p - 1] for p in range(1, 301)}
        self.assertEqual(rows, sorted({points[0], *newest.values()}))
        self.assertLess(len(rows), len(points))
        self.assertEqual((rows[0], rows[-1]), (points[0], points[-1]))

    def test_a_scatter_plot_shows_a_value_that_never_changes(self):
        _, rows = self.rows("retrospect/driver_style", "Steering Angle vs Lateral Accel (Under/Oversteer Signature)")
        self.assertEqual({row[0] for row in rows}, {5})
        self.assertEqual((rows[0][1], rows[-1][1]), (2, 200))

    def test_the_gps_plots_read_the_newest_packets(self):
        _, rows = self.rows("retrospect/gps", "GPS IMU Accel X vs Y")
        self.assertEqual(len(rows), 300)
        # Each point is the mean of its packet and the 10 before it: 290 to 300.
        self.assertEqual(rows[0], (295, -590))
        self.assertEqual(rows[-1], (1, -2))
        _, rows = self.rows("retrospect/gps", "Panel Title")
        self.assertEqual([row[3] for row in rows], list(range(300, 0, -10)))
        self.assertEqual(rows[0][0], RUNS["third"] + (RUN_PACKETS - 1) * STEP_MS)

    def test_the_gps_plots_keep_their_row_limits(self):
        first, last = 1001, 101_010
        with self.db.cursor() as cursor:
            self.addCleanup(self.db.rollback)
            cursor.execute("INSERT INTO packet SELECT id, id FROM generate_series(%s, %s) id", (first, last))
            cursor.execute("INSERT INTO dynamics (packet_id, gps, gps_imu) SELECT id, ARRAY[30, -97], ARRAY[id, id, 9.8] "
                           "FROM generate_series(%s, %s) id", (first, last))
            cursor.execute(self.queries["retrospect/gps", "Panel Title"])
            self.assertEqual(len(cursor.fetchall()), 10_000)
            cursor.execute(self.queries["retrospect/gps", "GPS IMU Accel X vs Y"])
            rows = cursor.fetchall()
        # The oldest point is also the mean of 11 packets, so its mean is 5 less than its own value.
        self.assertEqual((len(rows), rows[-1][0]), (50_000, last - 49_999 - 5))


if __name__ == "__main__":
    unittest.main()
