# logsync — on-demand log retrieval from the BEVO Pi

Pulls `BEVO/loggerd/logs` CSV files from the car's Raspberry Pi to the server
within a requested **time range**, then serves them for download through the
viewer tool. Built to run while the car is parked between sessions without
hogging the cellular uplink during a run.

## What it does

- **Time-range selection.** Loggerd writes one file per frequency pool,
  `artemis_<startMs>_<pool>.csv`, with a shared recording start across files. A file's window is
  `[startMs, mtime]`; a job pulls every file whose window overlaps your request.
- **rsync over SSH over Tailscale.** `rsync --partial --append-verify` makes
  every transfer resumable: killing and re-running continues from the byte it
  left off and correctly extends the still-growing active log.
- **Pause when the car moves.** The worker watches the freshest
  speed observations in Artemis frequency pools; if wheel/GPS speed is above threshold and the
  sample is fresh, it kills rsync and waits. When telemetry is stale or absent
  there is no live stream to protect, so it transfers freely.
- **Survives restarts.** Job state is persisted to SQLite; interrupted jobs are
  re-queued and resumed on boot.
- **Shared file store.** Files are kept once, keyed by their unique loggerd
  name, in a store shared across jobs — so a new job that overlaps an earlier
  one reuses what's already on disk instead of re-pulling it (rsync skips
  complete files and only appends the new tail of a still-growing one).
- **One transfer at a time** to keep bandwidth predictable.

### Known limitation
Selection is **file-granular**. Because a logging session can run for many
hours into a single multi-GB file, requesting a narrow window still pulls any
file whose session overlaps it. Row-level CSV slicing after transfer is a
possible future enhancement.

## Endpoints (proxied by the viewer at `/api/logsync/*`)

| Method | Path | Purpose |
| ------ | ---- | ------- |
| GET  | `/logs?from_ms&to_ms` | Dry-run: files + total bytes a job would pull |
| POST | `/jobs` | Create a job `{from_ms, to_ms, bwlimit_kbps?}` |
| GET  | `/jobs` / `/jobs/{id}` | List / get jobs |
| POST | `/jobs/{id}/pause\|resume\|cancel` | Control a job |
| GET  | `/jobs/{id}/files/{name}` | Download one CSV (add `?cols=a,b,c` to project to just those columns) |
| GET  | `/jobs/{id}/files/{name}/head?rows=N` | Header + first N rows, for preview / column picking |
| GET  | `/jobs/{id}/archive` | Stream a ZIP of completed files |
| GET  | `/events` | SSE stream of job progress |
| GET  | `/motion` | Current motion reading (debug) |
| GET  | `/annotations` | All file annotations as a `{name: annotation}` map |
| GET  | `/annotations/{name}` | One file's annotation (blank if none) |
| PUT  | `/annotations/{name}` | Save trackside notes/tags/flags for a file |

### File annotations

Trackside notes attached to a log **file**, keyed by its loggerd name
(`orion_<startMs>.csv`) — not by job, since the same file can belong to several
jobs (shared store) and the notes describe the run, not the transfer. Fields:
free-text `notes`, `tags[]`, run context (`driver`, `track`, `session`),
conditions (`weather`, `tires`, `setup`), and quick flags (`starred`,
`quality` ∈ `good|bad|corrupt`). Stored as JSON rows in an `annotations` table
in the same SQLite DB as jobs; an annotation cleared back to empty is deleted.
In the viewer, click any file in a job's file list to open the annotation modal.

## Deploy

1. **Provision the SSH key** (one time, on the server):
   ```bash
   ssh-keygen -t ed25519 -f telemetry/stack/logsync/keys/id_logsync -N ""
   ssh-copy-id -i telemetry/stack/logsync/keys/id_logsync.pub lhre@100.64.195.68
   # verify:
   ssh -i telemetry/stack/logsync/keys/id_logsync lhre@100.64.195.68 'echo ok'
   ```
   The key dir is git-ignored. The Pi must be reachable on the server's
   Tailscale (`tailscale status` should list `raspberrypi`).

2. **Confirm `rsync` is on the Pi** (it is on the current image: rsync 3.4.1).

3. **Bring it up via the dev tool** (db from the ingest stack must already be
   running so `localhost:5432` resolves). logsync is a registered component, so:
   ```bash
   cd telemetry/stack
   ./server_devtool.sh enable logsync      # or `apps` for viewer + logsync
   curl localhost:8095/health
   ./server_devtool.sh status              # logsync shows in the health table
   ```
   With `TELEMETRY_STORAGE_ROOT=/mnt/server_ssd`, the dev tool points staging
   at `/mnt/server_ssd/logsync`; local runs default to `./data`.

4. **Point the viewer at it.** The viewer reads `LOGSYNC_URL` (default
   `http://localhost:8095`, set in its `ecosystem.config.js`). The viewer
   exposes the UI at `/log-sync` and a tile on the splash page. Rebuild/restart
   it with `./server_devtool.sh build viewer`.

### Tuning (env)
See the repository-root `.env.example`. Key knobs: `LOGSYNC_SPEED_THRESHOLD_MPS`,
`LOGSYNC_MOTION_STALENESS_MS`, `LOGSYNC_DEFAULT_BWLIMIT_KBPS`,
`BEVO_SSH_TARGET`, `BEVO_LOG_DIR`.

### Storage
Staging + state are bind-mounted from `${LOGSYNC_DATA_DIR}/{staging,state}`
(default `./data` locally; the dev tool sets it to the SSD on the deploy box).
The copied CSVs are large — the current log set is ~40 GB, individual files up
to ~4 GB — so keep it on roomy storage, not the root disk. The worker refuses a
job that wouldn't fit in free space.

## Test

```bash
uv run --no-project --python 3.11 --with-requirements requirements.txt python -m unittest logsync_test
```

This starts the server and calls it over HTTP. It also runs the real `rsync`
against a folder that acts as the car, with a stand-in for `ssh` that can drop
the link. It needs `rsync`, but no car, database or Docker. It does not test
the real SSH connection or the read of the car speed from the database. CI
runs it in the `logsync` job.

## Networking note (host mode)

The container uses `network_mode: host` so it can reach **both** the Pi over the
host's Tailscale interface and the `db` container on `localhost:5432`. If host
networking isn't acceptable, run a Tailscale sidecar instead: add a `tailscale`
service (userspace or `/dev/net/tun` + `NET_ADMIN`) with a `TS_AUTHKEY`, attach
`logsync` to the `telemetry_network` for DB access, and set
`LOGSYNC_PG_HOST=db`. Also set `LOGSYNC_HOST` to an address that the viewer
can reach, and publish the port on `127.0.0.1` only. The transfer/motion logic
is unchanged.

The worker listens on `127.0.0.1` only, so it is not reachable from the
tailnet. This is the default of the code and the image, and
`docker-compose.yml` also sets `LOGSYNC_HOST` to it. The worker has no
sign-in and no CORS headers, so a page from a different origin cannot read
from it. Use it through the viewer at `/api/logsync/*`, which requires the
same sign-in as the pages, or with `curl localhost:8095/...` on the server
itself.

## The Pi's SSH host key

The worker accepts the Pi's host key at the first connection
(`StrictHostKeyChecking=accept-new`). It saves the key in
`${LOGSYNC_DATA_DIR}/state/known_hosts`, which stays when the container is
rebuilt. If the key changes later, SSH refuses the connection.

To check the first connection also, write that file before you start the
worker for the first time:

1. On the Pi, read `/etc/ssh/ssh_host_ed25519_key.pub`.
2. On the server, add one line to the file: the Pi's address, then the key
   type and the key from step 1.

If you install the Pi again, its host key changes and all transfers fail.
Delete the old line, then do these steps again.

The worker uses port 8095. Do not use 8090: the query gateway publishes
`127.0.0.1:8090` on the same server, and host networking puts both on one
port space. The service that starts second cannot bind, and the viewer can
send log-sync requests to the gateway. If a `.env` from before this change
has `LOGSYNC_URL=http://localhost:8090`, change it to port 8095.
`host_ports_test.py` in `apps/telemetry/stack/` fails if the ports clash or
the viewer and the worker disagree.

Artemis CSV previews, column downloads, ZIPs, annotations and resumed transfers
use the existing paths. Filename parsing includes the pool suffix. Presence is
recorded in `updated_fields`; include it when exporting sparse array columns.
There is no automatic log-to-database conversion or historical migration.

Motion reads the latest non-NULL value of each speed channel in its native
pool. New unrelated observations cannot refresh stale speeds. GPS knots are
converted to m/s for `LOGSYNC_SPEED_THRESHOLD_MPS`; wheel angular speed uses
`LOGSYNC_WHEEL_THRESHOLD_RAD_S` (default 1 rad/s), avoiding an assumed tire radius.
`speed_mps` reports GPS speed when available. Defaults select the Artemis DB and
`bevo/loggerd/logs`; override `BEVO_LOG_DIR` for the Pi's installed bundle path.
SQLAlchemy builds the asyncpg read query; no packet joins remain.
