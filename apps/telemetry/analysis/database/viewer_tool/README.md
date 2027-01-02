# viewer_tool

Next.js viewer for live telemetry and replay workflows.

## Run Artemis on your computer

The viewer reads all Artemis data through the query gateway. The gateway is
a Go service in the telemetry Docker stack, and `npm run dev` does not start
it. Without the gateway, Trackside shows `QUERY_API_TOKEN is not configured`
or `The query gateway ... does not answer`. Artemis is the default car, so
these errors are the first thing a new checkout shows.

You need these on your computer:

- Linux or macOS. On Windows, use WSL 2 (Windows Subsystem for Linux). The
  telemetry targets do not build on native Windows
  (see [BAZEL_BUILD.md](../../../BAZEL_BUILD.md)).
- Docker with Compose v2. Start Docker before you continue.
- Bazelisk, installed as `bazel` on your `PATH`.
- Node.js 22.

Do these steps from the repo root:

1. Build and start the stack. The first build can take many minutes.

   ```bash
   bash apps/telemetry/stack/server_devtool.sh build
   curl -fsS http://127.0.0.1:8090/healthz
   ```

   If `curl` fails, the gateway may still be starting. Wait a short time
   and run it again. If it still fails, run
   `bash apps/telemetry/stack/server_devtool.sh logs ingest`.

   If `.env` does not exist, `server_devtool.sh` creates it from
   `.env.example`. If `.env` does not have a key that `.env.example` has, the
   tool adds that key with its local value. It does not change your values,
   and it does not fill an empty value. On the production server
   (`TELEMETRY_STORAGE_ROOT` set), it does not create or change `.env`. It
   only lists the missing keys.
   The core stack is Kafka, ingest (Mosquitto, TimescaleDB, Grafana and the
   database writer), the query gateway and the field enricher.
2. Install and start the viewer:

   ```bash
   cd apps/telemetry/analysis/database/viewer_tool
   npm ci
   npm run dev
   ```

   `npm ci` also runs Bazel to generate the Prisma clients.
3. Open <http://localhost:3001/trackside-live>. `npm run dev` needs no
   sign-in (see [Sign-in](#sign-in)).
4. In a second terminal, from the repo root, send 30 seconds of synthetic
   Artemis data:

   ```bash
   bazel run --config=local //apps/telemetry/analysis:publish_demo -- --duration 30 --seed 42
   ```

   For a recorded drive, use `-- --replay` instead. The
   [demo guide](../README.md) gives all the sender modes.

`npm run dev` checks the gateway before it starts Next.js. If Artemis is not
ready, it prints the cause and the fix. The viewer still starts, because Orion
work does not need the gateway.

Troubleshooting:

| Message | Cause | Fix |
| ------- | ----- | --- |
| `QUERY_API_TOKEN is not configured` | `.env` has no token, or `QUERY_API_TOKEN=` has no value. | Do step 2. For an empty value, set any value, then run `server_devtool.sh up`. Restart `npm run dev`. |
| `The query gateway at ... does not answer` | The gateway is not running. | Do step 2. Then run `server_devtool.sh status`. |
| `The query gateway refused the viewer's QUERY_API_TOKEN` | The viewer and the gateway read different tokens. | Use one repo-root `.env`. Run `server_devtool.sh up`, then restart `npm run dev`. |

The token is not a password that someone gives you. Any value works on your
computer, because the viewer and the gateway read the same `.env`. A value
that you make up only fails when no gateway uses it.

To work on Orion only, set `NEXT_PUBLIC_DEFAULT_LIVE_CAR=orion` in `.env`.
The browser remembers the last car that you picked. Use the car picker to
change it.

## Artemis applications

Artemis history, discovery and live reads use the query gateway. Set
`QUERY_GATEWAY_URL` and `QUERY_API_TOKEN` on the viewer server; the token is never
sent to browser code. Open `/trackside-live`.
`/live-viewer` redirects there. Artemis requires a configured gateway and does
not silently substitute sample telemetry.

Live widgets use native `sensor_data` through `/v1/stream`; the gateway owns the
Kafka consumer. The viewer converts snake_case fields at the widget boundary.
Trackside converts Artemis GPS speed from knots to m/s. Angular wheel speed is
not used as vehicle speed without a wheel radius. Voltage/current can supply
power when an explicit power channel is absent.

Status events include Kafka lag and latest sample/observation timestamps.
Connection readiness alone does not establish freshness. Widget samples are a
latest-value view of independently arriving fields; they are not an atomic
cross-pool measurement. Query streams replace bounded windows. Historical
pagination errors discard the partial request and require a new query.
Trackside restores last-known readouts through `agg: "latest"`, including after
a fresh browser connection or gateway restart. Its expandable Last known status
lists each signal's original time, age and stale state. The display threshold
is `STALE_AFTER_MS` (3500 ms); another signal updating cannot freshen it.
Stored-only coverage is shown explicitly. Silence keeps the connection waiting,
and recoverable coverage gaps leave the SSE subscription open.
Restored readings never enter chart history, lap detection or energy integration.
The viewer opens one `agg: "latest"` stream for `sensor_data`. Each tick sends
the last-known readouts and a live sample. The live sample holds only the
fields that changed and are newer than `LIVE_SAMPLE_WINDOW_MS` (2000 ms) before
the gateway's evaluation time. The viewer does not ask for a raw 2 s window.
That window was about 8.5 MB for each tick and each client, and the viewer kept
only the newest value of each signal. Trackside marks Kafka backlog as delayed.
Finite query limits and buffers still apply.
Any upstream closing ends the viewer subscription so its normal reconnect
path can restore the feeds. GPS steps and energy deltas compare actual readings
across unrelated pool updates. Pack Status uses normalized power when available;
power derived from cumulative energy uses two actual recorded observations.

## Signal discovery

`GET /api/cars/artemis/signals` uses the authenticated gateway's deployed
`/v1/signals`, with its hash in `X-Schema-Version`. A requested version must
match the deployed version. Trackside channel discovery uses the same catalog
and units. Scalar numeric channels support charts; GPS arrays have explicit
latitude/longitude projections in the historical adapter.

Historical Orion tools retain their file-based catalogs, generated with
`bazel run --config=local //tools/spec:publish_signals`. Those archives use
`SIGNAL_CATALOG_DIR` and support exact versions and rollback through
`current.json`; see the [archive guide](../../../catalogs/README.md).

The legacy Orion Kafka/bus routes remain for historical workflows. Artemis
logical widget topics are normalized from the gateway's native feed; optional
derived processor topics can still be requested explicitly.

Run `npx vitest run --config vitest.config.mjs` for application tests and
`npx tsc --noEmit` for type checking. The [demo guide](../README.md) covers
publishing and the provisioned Grafana dashboard.

## Historical queries

`POST /api/query` reads Artemis's generated Timescale frequency pools using its
published signal catalog. It returns raw JSON/CSV pages ordered by timestamp,
recording session, nanosecond receipt time and signal. Its cursor has no packet
identifier; `sample_time_ns` is a decimal string in JSON/CSV. Other car
names are rejected; Orion's existing telemetry readers remain separate legacy
integration paths. The gateway does not migrate or reconcile databases.

Set `QUERY_GATEWAY_URL` and `QUERY_API_TOKEN` on the viewer server. Configure
database connections and `QUERY_CURSOR_SECRET` on the gateway. See the
[query guide](src/lib/query/README.md) for limits and pagination behavior.
Existing bucketed Artemis analysis remains available through the MoTeC interfaces.

`npm run test:query` runs the gateway's Bazel functionality checks. Real
Kafka/Timescale/Grafana checks are described in the [test guide](tests/query/README.md).

## Environment variables

Example viewer-side Kafka/env values:

```env
KAFKA_BROKERS=localhost:29092
KAFKA_CLIENT_ID=viewer-tool
KAFKA_GROUP_ID=viewer-tool-group
KAFKA_TOPICS=status,sensor_data,gg-plot,track-mapper
KAFKA_ROUTES_FILE=./kafka.routes.json
KAFKA_SENSOR_TOPIC=sensor_data
NEXT_PUBLIC_DEFAULT_LIVE_CAR=artemis
NEXT_PUBLIC_VIEWER_MULTI_CAR=true
```

## Sign-in

The [sign-in proxy](../../../stack/oauth2_proxy/README.md) signs people in with
GitHub and decides who gets in. Its README says how to add a person and how to
configure the server. The viewer has no passwords or users of its own
([ADR-045](../../../../../docs/architecture/045-github-sign-in-oauth2-proxy.md)).

The proxy sends `SIGN_IN_PROXY_SECRET` with each request. `src/middleware.ts`
refuses every request without it, `/api` and static files included. Set the
same value for both in the root `.env` of a deployed viewer.

- **Deployed, secret empty:** the viewer refuses everyone.
- **`npm run dev`, secret empty:** you are `local`, a member of the
  `telemetry` team.
- **Address:** the viewer listens on `127.0.0.1` only. If you run `npm run dev`
  with `--hostname 0.0.0.0`, everyone who can reach your computer is `local`.
- **Uploads:** Next cuts off a request body over 100 MB
  (`middlewareClientMaxBodySize` in `next.config.ts`).
- **Scripts:** on the server, `/api/query` also accepts `QUERY_API_TOKEN` as a
  bearer token. This does not work through `https://telemetry.lhre.org`.

The proxy also sends the person's teams. The [access matrix](#access-matrix)
uses them to decide what the person can change.

## Access matrix

The sign-in proxy decides who gets in. The access matrix decides what a
signed-in person can change in the viewer. Every signed-in person can read
every page. Only the routes that write check the matrix.

| Permission | What it lets a person do | Default |
| ---------- | ------------------------ | ------- |
| `car.send` | Change the race plan, the dash messages and the dash layouts. These reach the car. | `telemetry` team |
| `buffer.reset` | Empty the Kafka message buffers of the live pages (`/api/reset-buffer`). | `telemetry` team |
| `classifier.edit` | Change the thresholds of the car status classifier (`/api/car-status/config`). | `telemetry` team |
| `trackside.lead` | Take control of a live session from its leader at once. Without it, a person can [ask the leader](src/lib/trackside/README.md). | `telemetry` team |
| `driveday.edit` | Change drive days, events, laps, tracks, track mapping, LogSync files and the other analysis data. | Every member |
| `access.manage` | Change the matrix at `/admin/access`. | `telemetry` team, always |

The list is in [`src/lib/permissions.ts`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/analysis/database/viewer_tool/src/lib/permissions.ts).
To change the matrix, open `/admin/access`. The **Access** link in the
banner shows only for a person with `access.manage`.

- **Rows:** `org` is every signed-in member. `team:<slug>` is a team of the
  LonghornRacingElectric organization. `user:<login>` is one GitHub login.
- **Cells:** each cell is allow, deny or inherit. Inherit lets the next level
  decide. The `org` row is the last level, so it cannot inherit.
- **Order:** a person's own row wins over the rows of their teams. The team
  rows win over the `org` row. If one of the person's teams denies and
  another allows, deny wins.
- **Defaults:** with no rows in the table, the defaults above apply. A fresh
  install needs no rows.
- **Lockout guard:** the `telemetry` team always has `access.manage`. The code
  enforces this, and the page cannot change it.
- **Storage:** table `access_rule` in database `POSTGRES_DB`, the one that the
  viewer connects to. One row replaces the default of one cell. It records
  who changed it (`changed_by`) and when (`changed_at`). The table keeps no
  earlier values. A fresh install makes the table from
  [`common_schema.sql`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/stack/ingest/common_schema.sql).
  An existing server or local stack needs
  [step 3 of the proxy README](../../../stack/oauth2_proxy/README.md#configure).
- **No database:** if the viewer cannot read `access_rule`, the default
  matrix applies and `/api/me` sets `accessError`. The viewer waits at most 2 s
  for a connection and 2 s for the rules. The race plan and the dash
  libraries are files, so the telemetry team can still change them if
  Postgres stops at the track. A person outside the team still cannot. A
  deny row does not apply until the viewer can read the table again.
- **No answer from `/api/me`:** the page asks again every 5 s. Until it gets an
  answer, it shows no permissions, so Trackside is read-only.

Teams come from two headers that nginx sets. A browser cannot send them.

- **`telemetry` team:** from `X-Telemetry-Role`. nginx asks GitHub on each
  request and keeps the answer for 1 min. A change to this team reaches an
  open session in 1 min.
- **Other teams:** from `X-Telemetry-Teams`. oauth2-proxy reads the person's
  organizations and teams from GitHub at sign-in only. A change to these
  teams reaches the viewer at the next sign-in, which can be 24 h later. To
  take a permission from a person at once, set deny in their `user:<login>`
  row.
- **Nested teams:** GitHub may not list a parent team for a member of a
  child team. Give the permission to the child team.

The matrix covers the viewer only. Grafana takes its role from nginx: `Admin`
for the `telemetry` team and `Viewer` for the other members. `/mqtt` sends the
`telemetry` team to the broker port that sends to the car, and the other
members to the port that can only watch. So `car.send` for a person outside
the `telemetry` team lets them change the race plan and the message and layout
libraries. The broker still drops their sends to the dash, and the page hides
**Send to dash** from them.

To add a write route, wrap each `POST`, `PUT`, `PATCH` or `DELETE` export in
`withPermission("<permission>", ...)` from `src/lib/withPermission.ts`. If
every signed-in person may call it, add it to `OPEN` in
`tests/access/routes.test.ts` with the reason. That test fails on a write
route that has neither. It also fails on `export { POST }`, because it cannot
read that form.

## Local setup

The viewer, the Prisma seed scripts, and the docker compose stack all read one
`.env` at the repository root (`cp .env.example .env`).

Install deps. The `postinstall` hook generates the `telemetry`, `orion` and
`artemis` Prisma clients into `.prisma/`:

```bash
npm install
```

Orion and Artemis protobuf and Prisma definitions are generated by Bazel from `lib/spec`;
there are no editable Orion copies in this package. `npm run protobuf-orion`
builds the shared protobuf. The Kafka consumer reads `ORION_PROTO_PATH` when
explicitly set, otherwise the generated file under the checkout's
`bazel-bin/lib/codegen/telemetry/`. Missing outputs must be built, not replaced
by a checked-in fallback.

`npm run prisma-orion-generate` and `npm run prisma-artemis-generate` build the
generated schemas and stage them under ignored `.prisma/` for Prisma module
resolution. Each run replaces the staged schemas, including read-only Bazel outputs.
Clients are generated into `.prisma/<car>-client`. Artemis generation
also builds its storage contract and protobuf.
It is part of `postinstall`; it does not connect to or migrate the database.

Build the protobuf artifacts:

```bash
bazel build //apps/telemetry:new_car_schema_proto
npm run protobuf-orion
```

Run dev server:

```bash
npm run dev
```

## Hosting

The viewer is self-hosted: `npm run build` + `npm start` on the telemetry
box, kept up by PM2 (see [the stack README](../../../stack/README.md)) and
reached through a Cloudflare tunnel and the
[sign-in proxy](../../../stack/oauth2_proxy/README.md). Nothing in this directory targets
Vercel; the `lapdog` Vercel check that used to post on PRs belonged to the
removed standalone drive day app and is managed in Vercel's dashboard, not
here.

## Trackside live

`/trackside-live` is the pit-wall page: live samples from Kafka, lap timing,
energy plan, driver dash. Lap controls, in the Live Laps panel:

- **Start Lap / Log Lap** starts the timer, then closes a lap and re-arms the
  next one (a loop). **Stop Lap** closes the lap without re-arming, for
  autocross, accel and skidpad runs where the drive back is not a lap; Start
  Lap arms the next run. Both are leader-only.
- **Add time** enters a lap by its duration (`m:ss.ss` or seconds) when the
  official timing or a stopwatch has it and the page does not. It is a
  `manual` lap with no samples, sectors or energy, so it counts toward laps
  and the average and nothing else.
- A new session is named `<venue> · <event type> N · YYYY-MM-DD`, N counting
  this browser's sessions of that type today; type over it if you want.

The page keeps the last 6,000 samples in memory and in the JSON export, so
at 20 Hz the export holds the last 5 minutes of samples and at 50 Hz the last
2 minutes (laps keep their times either way). The full stream is in Postgres.

The driver dash controls connect to an MQTT broker from the browser. On an
HTTPS page they use `wss://<viewer host>/mqtt`. On an HTTP page they use
`ws://localhost:8080`, the broker of the local stack. The viewer server
reports the broker host in `LIVE_MQTT_HOST` (default `localhost`).

## Drive day viewer

`/trackside-retro` replays a trackside-live session export after the fact:
map with sectors, lap timeline, corners and braking zones, cell temperatures,
energy plan. It runs entirely in the browser and keeps its data in IndexedDB.
How it sorts lap presses into courses, where the export comes from and how to
test it are in [src/lib/driveday/README.md](src/lib/driveday/README.md);
`npm run test:driveday` runs its tests.

## Tests

CI's `Telemetry viewer` job type-checks the app and runs every suite on
every change under `apps/telemetry/`. A change to this app alone runs only
this job: Bazel and the `Telemetry` job never read it, except its Python
(`get_schema.py` is in `analysis_lib`), which still runs both
([tools/ci](../../../../../tools/ci/README.md)). The type-check is what catches a
component that names something it never defines: vitest only loads the
modules a test imports, so it passes while `next build` fails. Locally:

```bash
npm ci --ignore-scripts      # postinstall runs Bazel; typecheck runs it later
npm rebuild ffmpeg-static    # fetches the ffmpeg the video helper test uses
npm run typecheck            # generates the Prisma clients, then tsc --noEmit
npm run test:driveday        # vitest: every suite in tests/
npm run test:video-helper    # node --test: tools/video-helper.test.mjs
npm run build && npm run test:sign-in   # starts the build and checks who gets in
```

`tests/access/` pins the access matrix. `permissions.test.ts` tests the
order of the rows and the lockout guard. `routes.test.ts` calls the real
routes with a fake database. It also reads every `route.ts` and fails on a
write route with no permission check.

The COTA, UTA and real-session suites skip unless their recordings are on
disk, since those aren't in the repo.

## LAPDOG refresh

Trackside Retro includes the current LAPDOG video/track/analysis workspace,
wheel-zoom timeline, route-matched cross-file comparisons, GPS-quality checks
and driving debrief tools. Drive days load only from the database; Trackside
event notes come with them. See [the retro guide](src/lib/driveday/README.md).

The welcome card shows a Trackside Live link when no run is open. The Tires
panel follows the timeline by default. Select Before or After to hold readings
while playback moves. The sample-data badge stays visible in full-screen mode.
Multi-course sessions show only tire runs that overlap the open course.

Video playback copies are made locally using `ffmpeg-static`.
`npm run dev` and `npm start` launch the loopback helper; remote users run
`npm run video-helper -- --origin https://your-viewer-host.example` on their
own computer. Originals are not uploaded to the viewer server. See
[helper setup](tools/README.md). No database setup is needed for the helper.

## Database reads

Orion retains packet-based reads and packet ranges. Artemis uses time windows
and the generated frequency-pool read interfaces below. Retired cars are not
accepted as live sources.

The active Artemis database client is generated by Bazel during
`prisma-artemis-generate` (now part of `postinstall`). It builds the storage
contract as well as the Prisma models; generated artifacts remain outside git.
Set `ARTEMIS_DATABASE_URL` to override the existing `ARTEMIS_DB_*` connection
settings. `ARTEMIS_STORAGE_CONTRACT_PATH` explicitly overrides the generated
contract path when deploying artifacts outside the checkout.

The direct database connections do not use TLS by default. To use it, set
`ORION_DB_SSLMODE` or `ARTEMIS_DB_SSLMODE` to `require`, or add
`?sslmode=require` to the database URL. The viewer then checks the server
certificate, for every `sslmode` except `disable`. The certificate must be
valid for the host name or IP address in the settings. If a public CA did not
sign it, set `ORION_DB_SSLROOTCERT` or `ARTEMIS_DB_SSLROOTCERT` to the path of
the CA file, or add `sslrootcert=<path>` to the URL. Some hosted databases,
for example Amazon RDS, have their own CA. An Artemis setting that is not set
uses the Orion value. `TELEMETRY_DATABASE_URL` does not use these settings.

Artemis replay uses drive-day start/end times and session/time sample keys.
Replay returns fields from the selected raw nanosecond sample and recording;
it preserves peaks and leaves missing subsystem fields absent rather than
averaging the following 100 ms. See the [replay reader](src/lib/prisma/README.md).
Trackside Retro database exports and MoTeC series use the generated Timescale
bucket functions, aligning each pool before combining subsystems. The bucket
widens to the slowest participating periodic pool; cell arrays require at least
one second. Logical channel names stay the same. Live widgets continue to read
Kafka and do not wait for database bucketing.

`GET /api/motec/series` accepts `aggregate=avg|min|max|last` for Artemis floating
channels (default `avg`). Arrays and states retain the last sample. The handshake
returns `latest_sample_ms` and preserves `last_packet` for Orion; Artemis replay returns `session_start_ms`, not a
packet identifier. No Artemis packet-table compatibility layer is installed.

Artemis telemetry reads use the shared gateway; Prisma remains for application
metadata and legacy readers. Clients are generated only: never run `db push`
against telemetry data.


The isolated [gateway integration runner](../../../stack/tests/README.md)
exercises real Kafka, Timescale, mixed-rate queries and Grafana. `npm run
test:driveday` runs the viewer's browser-analysis tests independently of that
Docker stack.

For existing shared metadata databases, `npm run prisma-cars-register` registers
Orion ID 5 and Artemis ID 6 through Prisma without deleting old drive days or
lookups. It refuses an ID already assigned to a different name. Fresh stack
initialization includes both. See [existing-volume setup](../../../stack/README.md).

Trackside Retro's **Driver** panel combines overlaid throttle/front-brake
traces with a subdued session-best comparison and a lap/sector table that
highlights the current playback position. It shares the video sync clock;
see [the driver guide](src/lib/driveday/README.md#driver-view).

### Team layouts and simultaneous analysis

Choose **Team layout** for Driver (video, map, pedals and laps), Electronics
(full-width car, cells, power and temperatures), or Trackside (laps and cones, map
and video). Windows still hide, resize, move and float. Analysis chips now
independently open and close panels. Multiple panels tile in wide windows and
stack in narrow ones, sharing the playback clock. Named layouts retain every
open panel; older single-panel layouts still load. The timeline starts compact
and remains manually resizable. Existing saved sizes are preserved.

Layout presets and saved configurations share the **Layouts** menu. **Import**
contains JSON files, the last Trackside session and database drive days. Each
analysis panel has its own Float, Dock and Close controls; drag docked panel
headers to reorder them. Floating panels move by their header and resize from
the corner. Their position and size are remembered in this browser.

Docked analysis panels resize from the bottom-right grip (or its arrow keys).
Widths snap to a shared grid; narrow workspaces stack panels at full width.
Panel height and width preferences persist separately from floating geometry.
Panel contents have additional inset padding in narrow workspaces.

Driver and Trackside hide intervals between laps from the timeline; Electronics
shows the entire session. Use **More > Show between laps** in the playback
toolbar to switch. Hidden intervals collapse from the axis and playback skips
them, while zoom, seeking and video retain original session timestamps. Notes
and alerts in hidden intervals reappear when enabled. No samples are removed.
If a recording has no lap intervals, the full session remains visible. The
selected map trace uses a thinner four-pixel stroke with a contrasting casing.

### Compact analysis panels

Analysis panels focus on charts, measurements and actions. The Laps panel has
an Include checkbox for each completed lap instead of marking dropdowns and
eligibility-rule controls; existing saved marks remain intact. Compare selects
a lap for comparison, and cone counts and penalties remain editable. Help text
lives here rather than in panel paragraphs. The experimental 3D replay panel
has been removed; video, track, layouts and other analysis panels remain.

Analysis windows clip their contents and scroll independently, docked or floating. The compact header keeps session controls beside the title where space allows. Timeline chapters retain their colours at every height: purple is fastest, yellow is slowest, green is other eligible laps; excluded laps remain hatched. Notes use speech bubbles and timed cones use orange dots above the chapters.

The header shows the session name once; Runs opens the session selector. Video, Track and Analysis can each be hidden or restored from the toolbar. On the map, the gray reference layout uses a neutral dashed centerline beneath the selected lap, rather than sector coloring. Fine dots show the selected ghost’s recorded path (hidden when Ghost is off or the same lap is selected); larger dashes at the lap boundary show an untimed continuation between manual presses. Layout-only mode still colors the reference by sector.

Legacy “Manual N” lap names display as “Lap N”, preserving their logged numbers. Metric tooltips fit within the viewport and scroll when their content exceeds the available height.

Docked analysis panels fill their workspace and divide its height equally whenever panels are opened, closed or docked. Manual resizing remains available until the next panel change. Pane headers retain drag and window controls without repeating Video/Track labels.

Use the side-by-side control above analysis panels to switch between equal columns and equal rows. Dropping a panel header on the left or right third of another header snaps it to that side; the center retains reorder behavior. Each panel scrolls independently. Map controls include inset spacing around Colour by.

Track color, overlay and sector controls live in the track window header, freeing map height. They wrap within narrow or floating windows while window actions stay accessible.

The map road band is 11.5 ft (3.5052 m) wide at the current map scale, centered on the reference path. This is a visual width guide, not surveyed road boundaries. The car remains a readable position dot; its marker size does not represent the physical vehicle envelope.

Video, track and analysis header rows share the same inset and minimum height. Runs sizes to its label so the session title has more room. Driver lap tables include an inset and reserved scrollbar space.

Out laps are omitted from the lap table, ghost choices, timeline chapters and previous/next lap navigation. Source samples and lap indices remain intact, preserving notes and cone associations. The optional between-lap timeline view can still expose recording gaps.

The compact top toolbar leaves more space for session metadata, which wraps instead of truncating.

## Checks before you push

CI runs these in the `Telemetry viewer` job:

```bash
npm run typecheck
npm run lint
npm run build
npm run test:driveday
npm run test:video-helper
```

`npm run build` (`next build`) stops on any ESLint or type error. It deletes
the old `.next` build before it runs these checks. On the server, a failed
build therefore leaves the running viewer with no files. For this reason,
`server_devtool.sh build viewer` runs `npm run lint` and `tsc --noEmit`
first, and stops before `npm run build` if either fails. It does not run
`npm run typecheck`, because that script regenerates the Prisma clients that
the running viewer uses. It runs `tsc` with `tsconfig.deploy-check.json`,
which leaves out the live build's `.next/types`. Those files may name routes
that the new code removed. It also copies the
old build to `.next.prev` before `npm run build`. If the build fails for any
other reason, or Ctrl-C or a dropped SSH session stops it, it puts the old
build back.

Do not commit a `.env` file in this directory. Next.js loads it before
`next.config.ts` loads the repository-root `.env`, so its values replace the
server values. `.gitignore` ignores it, and `tests/config/dotenv.test.ts`
fails if one is tracked.
