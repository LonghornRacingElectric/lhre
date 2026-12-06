// LAPDOG's database source. GET lists the drive days that have laps; GET ?day=<day_id> returns that day as a
// Trackside session export (laps and flags from `classifier`, samples aligned from frequency pools), so the viewer
// imports it the same way as a JSON file.
import { NextRequest, NextResponse } from "next/server";
import { getToken } from "next-auth/jwt";
import { gzipSync } from "zlib";
import pool from "@/lib/db-telemetry";
<<<<<<< HEAD
import { DB_CHANNELS, DB_IMU_CHANNELS, dbSessionExport, isTimedLap, type DbDay, type DbMark, type DbRow } from "@/lib/driveday/db";
=======
import { readBuckets } from "@/lib/motec/artemisStorage";
import { ReadOnlyDatabase } from "@/lib/motec/db";
import { getSettings } from "@/lib/motec/config";
import { DB_CHANNELS, dbSessionExport, isTimedLap, type DbDay, type DbMark, type DbRow } from "@/lib/driveday/db";
>>>>>>> 32ffd1b6bc4b2607e42b885180475603cd8d7362

export const dynamic = "force-dynamic";

const DAYS_SQL = `
  select d.day_id::int, d.date::text, d.track_name, e.event_type, dr.driver_name, car.car_name,
    (select count(*) from classifier c where c.day_id = d.day_id and c.type = 'lap')::int as laps,
    (select count(*) from classifier c where c.day_id = d.day_id and c.type = 'event_flag')::int as flags
  from drive_day d
  left join lut_car car on car.car_id = d.car_id
  left join lut_event_type e on e.type_id = d.event_type
  left join lut_driver dr on dr.driver_id = d.driver_id
  where car.car_name in ('Orion', 'Artemis')
    and exists (select 1 from classifier c where c.day_id = d.day_id and c.type = 'lap')
  order by d.day_id desc limit 200`;

const DAY_SQL = `
  select d.day_id::int, d.date::text, d.track_name, e.event_type, dr.driver_name, car.car_name
  from drive_day d
  left join lut_car car on car.car_id = d.car_id
  left join lut_event_type e on e.type_id = d.event_type
  left join lut_driver dr on dr.driver_id = d.driver_id
  where d.day_id = $1`;

const MARKS_SQL = `
  select type, start_time::float8 as start_time, end_time::float8 as end_time, notes
  from classifier where day_id = $1 and type in ('lap', 'event_flag') order by start_time`;

// Align requested subsystems within the lap windows. GPS prefers the double-precision fix.
const COLUMNS: Record<(typeof DB_CHANNELS)[number], string> = {
  accel_pedal_travel: "d", steer_col_angle: "d", gps_speed: "d",
  brake_pressure_f: "c", brake_pressure_rbll: "c", motor_speed: "c", torque_feedback: "c", net_energy: "c", regen_energy: "c",
  dc_bus_v: "k", dc_bus_current: "k", hv_pack_v: "k", soc_estimate: "k",
  motor_temp: "th", inverter_hotspot_temp: "th", gate_driver_temp: "th", coolant_temp: "th",
  min_cell_voltage: "th", max_cell_voltage: "th", module_a_temp: "th", module_b_temp: "th", module_c_temp: "th",
};
<<<<<<< HEAD
// Inertial channels: LocusLock PIMU accelerometer (gps_imu[1..3] = ax, ay, az) and the corner gyros (bl = rear left, br = rear right), each [x, y, z].
const IMU_SQL: Record<(typeof DB_IMU_CHANNELS)[number], string> = Object.fromEntries(DB_IMU_CHANNELS.map((k) => {
  if (k.startsWith("imu_")) return [k, `d.gps_imu[${"xyz".indexOf(k.slice(-1)) + 1}]`]; // imu_ax -> 1, imu_ay -> 2, imu_az -> 3 (1-based in SQL)
  const [, corner, axis] = k.split("_");
  const col = { fl: "fl_gyro", fr: "fr_gyro", rl: "bl_gyro", rr: "br_gyro" }[corner as "fl" | "fr" | "rl" | "rr"];
  return [k, `d.${col}[${"xyz".indexOf(axis) + 1}]`];
})) as Record<(typeof DB_IMU_CHANNELS)[number], string>;
const IMU_SELECT = DB_IMU_CHANNELS.map((k) => `${IMU_SQL[k]} as ${k}`).join(", ");

/** One packet per `binMs` (default 100 ms = 10 Hz). `?hz=` asks for more, up to 100 Hz, for work that needs angular acceleration; the payload grows with it. */
const samplesSql = (binMs: number) => `
  select distinct on (p.time / ${binMs}) p.time::float8 as t,
=======

const ORION_SAMPLES_SQL = `
  select distinct on (p.time / 100) p.time::float8 as t,
>>>>>>> 32ffd1b6bc4b2607e42b885180475603cd8d7362
    coalesce(d.gps_precise[1], d.gps[1]) as lat, coalesce(d.gps_precise[2], d.gps[2]) as lon, k.cells_temps,
    ${DB_CHANNELS.map((k) => `${COLUMNS[k]}.${k}`).join(", ")}, ${IMU_SELECT}
  from packet p
  left join dynamics d on d.packet_id = p.packet_id
  left join controls c on c.packet_id = p.packet_id
  left join pack k on k.packet_id = p.packet_id
  left join thermal th on th.packet_id = p.packet_id
  where p.time between $1 and $2
    and exists (select 1 from unnest($3::bigint[], $4::bigint[]) w(a, b) where p.time between w.a and w.b)
  order by p.time / ${binMs}, p.time
  limit 600000`;

export async function GET(req: NextRequest) {
  // Same sign-in as the pages: the middleware skips /api (see src/app/api/logsync).
  if (!(await getToken({ req }))) return NextResponse.json({ error: "sign in required" }, { status: 401 });
  const day = req.nextUrl.searchParams.get("day");
  try {
    if (day === null) {
      const { rows } = await pool.query(DAYS_SQL);
      return NextResponse.json({ days: rows });
    }
    if (!/^\d{1,5}$/.test(day)) return NextResponse.json({ error: "day must be a drive day id" }, { status: 400 });
    const [{ rows: [info] }, { rows: marks }] = await Promise.all([
      pool.query<DbDay>(DAY_SQL, [day]),
      pool.query<DbMark>(MARKS_SQL, [day]),
    ]);
    if (!info) return NextResponse.json({ error: "No drive day " + day + "." }, { status: 404 });
    const laps = marks.filter(isTimedLap);
    if (!laps.length) return NextResponse.json({ error: "Drive day " + day + " has no timed laps." }, { status: 404 });
<<<<<<< HEAD
    const hzParam = Number(req.nextUrl.searchParams.get("hz") ?? 10);
    const hz = Number.isFinite(hzParam) ? Math.min(100, Math.max(1, Math.round(hzParam))) : 10;
    const { rows } = await pool.query<DbRow>(samplesSql(Math.round(1000 / hz)), [
      Math.min(...laps.map((l) => l.start_time)), Math.max(...laps.map((l) => l.end_time)),
      laps.map((l) => l.start_time), laps.map((l) => l.end_time),
    ]);
=======
    let rows: DbRow[];
    if (info.car_name === "Artemis") {
    const buckets = await readBuckets(["dynamics", "controls", "pack", "thermal"],
      Math.min(...laps.map(l => l.start_time)), Math.max(...laps.map(l => l.end_time)) + 1);
    rows = buckets.filter(row => laps.some(l => Number(row.time) >= l.start_time && Number(row.time) <= l.end_time)).map(row => {
      const dynamics = (row.dynamics || {}) as Record<string, any>;
      const pack = (row.pack || {}) as Record<string, any>;
      const result: Record<string, any> = {
        t: Number(row.time), lat: dynamics.gps_precise?.[0] ?? dynamics.gps?.[0] ?? null,
        lon: dynamics.gps_precise?.[1] ?? dynamics.gps?.[1] ?? null, cells_temps: pack.cells_temps ?? null,
      };
      const groupForAlias: Record<string, string> = { d: "dynamics", c: "controls", k: "pack", th: "thermal" };
      for (const channel of DB_CHANNELS) {
        result[channel] = (row[groupForAlias[COLUMNS[channel]]] as Record<string, unknown> | undefined)?.[channel] ?? null;
      }
      return result as DbRow;
    });
    } else if (info.car_name === "Orion") {
      rows = await new ReadOnlyDatabase(getSettings("orion")).query<DbRow>(ORION_SAMPLES_SQL, [
        Math.min(...laps.map(l => l.start_time)), Math.max(...laps.map(l => l.end_time)),
        laps.map(l => l.start_time), laps.map(l => l.end_time),
      ]);
    } else {
      return NextResponse.json({ error: "Unsupported car" }, { status: 400 });
    }
>>>>>>> 32ffd1b6bc4b2607e42b885180475603cd8d7362
    const body = JSON.stringify(dbSessionExport(info, marks, rows));
    // A day is tens of MB of JSON and next start does not compress (compress: false keeps SSE unbuffered).
    const gzip = /\bgzip\b/.test(req.headers.get("accept-encoding") || "");
    return new NextResponse(gzip ? new Uint8Array(gzipSync(body)) : body, {
      headers: { "content-type": "application/json", ...(gzip && { "content-encoding": "gzip" }) },
    });
  } catch (e) {
    return NextResponse.json({ error: "Database error: " + (e as Error).message }, { status: 500 });
  }
}
