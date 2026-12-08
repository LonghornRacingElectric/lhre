# LAPDOG prod rollout on the 2026 stack

This plan puts the current LAPDOG on the prod telemetry server. The rest of
the LHRe-2026 telemetry stack stays as it is. LAPDOG is the drive-day review
page at `/trackside-retro` in the telemetry viewer. The
[Drive Day Viewer README](../analysis/database/viewer_tool/src/lib/driveday/README.md)
describes it.

| Item | Value |
| ---- | ----- |
| Status | Proposal. Nobody deployed it. |
| Prod commit | `1a99e03`, the server checkout. Its last pull was on 2026-11-15. |
| Source commit | `8dbd0aeb` on `main` |
| Facts checked on | 2026-12-08, with read-only commands on the server |

## Scope

- Prod keeps the LHRe-2026 stack: containers, ingest, Kafka, Grafana, logsync
  and the `orion` database.
- Only the LAPDOG code and the files that it imports go to prod.
- The cutover to the new stack (query gateway, catalog, Artemis) is a separate
  change. This plan does not include it.
- This plan changes no code on `main`.

## Recommendation

Use option A from [Options](#4-options):

1. Make a deploy branch from the prod commit plus the LAPDOG files from `main`.
2. Build the branch in a new directory on the server, next to the current
   checkout.
3. Test it on port 3002 with the real database and the real logins.
4. Stop the old PM2 app and start the new app on port 3001.
5. If a problem occurs, one command starts the old app again.

Option A has these advantages:

- The diff is small: 85 files, all in `viewer_tool`.
- The current checkout, its `node_modules` and its `.next` build do not change.
- The staging test uses the prod database and logins on a side port.
- One command reverts to the current app.
- A local build with the prod Node and npm versions passed. Refer to
  [Make the deploy branch](#5-make-the-deploy-branch).

## 1. What runs on prod

| Item | Value |
| ---- | ----- |
| Checkout | `/mnt/server_ssd/lhre/lhre-2027` at `1a99e03` |
| Viewer | Next.js 15.5.7. The PM2 app `viewer_tool` runs `next start -p 3001`. |
| Toolchain | `/usr/bin/node` 18.19.1, npm 9.2.0, PM2 6.0.13. PM2 also runs `lhr-jobs`. |
| Traffic path | Cloudflare tunnel, then nginx on port 443, then `127.0.0.1:3001` |
| Viewer env | The repo-root `.env`, which `next.config.ts` loads. PM2 adds only `LOGSYNC_URL`. |
| Logins | NextAuth. The users are in the SQLite file `viewer_tool/prisma/dev.db`. |
| Telemetry database | PostgreSQL 17 in the `db` container. Database `orion`, role `electric`. |
| Cars in the data | `lut_car` has only Orion: 89 days, 39 of them with laps. |
| Runtime data | `.cache`, `exports`, `tracks` and `channel_charts` in the viewer directory |

The root `.env` has the `POSTGRES_*`, `KAFKA_*`, `NEXTAUTH_*` and
`AUTH_DATABASE_URL` keys. It has no `ORION_DB_*`, no `TELEMETRY_SOURCE` and no
`NEXT_PUBLIC_DEFAULT_LIVE_CAR`. Some lines end in CRLF, and two keys have a
space before `=`. dotenv accepts both. The commands in this plan allow for both.

Git marks `prisma/dev.db` as skip-worktree on the server, because the file holds
the prod users. Commit `4c141559` changed the tracked `dev.db`. Thus a
`git pull` on the server can conflict with the prod users.

## 2. What LAPDOG on main needs

- The page `/trackside-retro` and the API route `/api/driveday/db`. The route
  returns 401 without a login.
- The route reads the day list and the lap marks through the `POSTGRES_*` pool.
  Prod has these keys.
- For an Orion day, the route reads samples through
  `ReadOnlyDatabase(getSettings("orion"))`
  ([route.ts, line 108](https://github.com/LonghornRacingElectric/lhre/blob/8dbd0aebb5c2fe4baeb62460be9bbc1560e7d0ee/apps/telemetry/analysis/database/viewer_tool/src/app/api/driveday/db/route.ts#L108)).
  This needs the five `ORION_DB_*` keys. Without them, the route fails with
  "ORION_DB_PASSWORD is not set."
- The sample query reads 53 columns. A read-only check found all 53 columns in
  the prod `orion` database.
- For an Artemis day, the route reads through the query gateway. Prod has no
  Artemis days, so LAPDOG on prod does not call the gateway.
- The page also calls `/api/motec/live/session-cache`. Prod has this route,
  and the route did not change.
- The video helper runs on the user's computer at `127.0.0.1:43129`. The
  server does not need it.

LAPDOG imports these files from outside its own directories. The paths are
relative to `viewer_tool/src`.

| Status on `main` | Files |
| ---------------- | ----- |
| Changed | `components/ui/button.tsx`, `checkbox.tsx`, `label.tsx`, `select.tsx`. `lib/motec/config.ts`, `lib/motec/db.ts`. |
| New | `components/ui/popover.tsx`, `portal-container.tsx`, `textarea.tsx`, `toggle-group.tsx`, `toggle.tsx`, `tooltip.tsx`. `lib/motec/artemisContract.ts`, `lib/motec/artemisStorage.ts`, `lib/query/client.ts`, `lib/query/setup.ts`. |
| Not changed | `components/ui/input.tsx`, `lib/db-telemetry.ts`, `lib/utils.ts` |

The backport keeps the prod `config.ts` and `db.ts`. The `main` route compiles
against them with no change. LAPDOG also needs one new runtime package,
`radix-ui` 1.8.1, and one new dev package, `fast-check` 3.23.2.

## 3. Incompatibilities with the 2026 stack

| # | Item | Deploy `main` as-is | LAPDOG-only backport |
| - | ---- | ------------------- | -------------------- |
| 1 | The prod `.env` has no `ORION_DB_*` keys. | Orion samples fail. | Add the keys to the new `.env`. |
| 2 | `main` makes Artemis the default car ([config.ts, line 60](https://github.com/LonghornRacingElectric/lhre/blob/8dbd0aebb5c2fe4baeb62460be9bbc1560e7d0ee/apps/telemetry/analysis/database/viewer_tool/src/lib/motec/config.ts#L60)). | Pages that use the default car show Artemis, which has no data on prod. | No effect. The backport keeps the prod `config.ts`. |
| 3 | The `main` `postinstall` and schema step need Bazel codegen output. Prod `bazel-bin` has only `orion_db_init.sql`. | The install fails. | No effect. The backport keeps the prod `postinstall`. |
| 4 | `main` adds npm packages. The old deploy script does not run `npm ci`. | The build fails on the old `node_modules`. | A clean `npm ci` runs in the new directory. |
| 5 | The `main` `server_devtool.sh` function `ensure_env` adds missing `.env.example` keys to the server `.env` ([line 168](https://github.com/LonghornRacingElectric/lhre/blob/8dbd0aebb5c2fe4baeb62460be9bbc1560e7d0ee/apps/telemetry/stack/server_devtool.sh#L168)). | It writes placeholder values into the prod `.env`. | Do not use the `main` dev tool. |
| 6 | The `main` Kafka consumer reads `KAFKA_LIVE_TOPICS` and creates missing topics ([kafkaConsumer.ts, line 578](https://github.com/LonghornRacingElectric/lhre/blob/8dbd0aebb5c2fe4baeb62460be9bbc1560e7d0ee/apps/telemetry/analysis/database/viewer_tool/src/lib/kafka/kafkaConsumer.ts#L578)). | It creates new topics on the prod Kafka. | No effect. The backport keeps the prod consumer. |
| 7 | Kafka decode on `main` needs the Bazel `can_packets.proto`. Commit `4c141559` removed `orion.proto`. | Live decode fails. | No effect. |
| 8 | `main` needs the query gateway and catalog. Prod does not have them. | Artemis paths fail. | LAPDOG reads only Orion days on prod. |
| 9 | `git pull` changes compose files, processors and the tracked `dev.db`. | It can conflict with the prod users. | The old checkout does not change. |
| 10 | `next build` in place deletes `.next` while PM2 serves it. | A failed build stops the viewer. | The build runs in a new directory. |
| 11 | With `ORION_DB_*` set, the prod `/api/car-status/history` route stops its 503 response ([route.ts, line 38](https://github.com/LonghornRacingElectric/lhre/blob/1a99e0372958cd70ee7cf1ff2ff714a666cb3c46/apps/telemetry/analysis/database/viewer_tool/src/app/api/car-status/history/route.ts#L38)). | Not checked | The route returns rows from `car_status_segment`. API routes skip NextAuth, so anyone can read them, as with `/api/car-status/stream` today. |
| 12 | The backport changes four shared UI components. `radix-ui` also moves 21 `@radix-ui/*` packages to newer versions. | Same | Test the pages that use these components. |
| 13 | `tests/driveday/video-compression.test.ts` needs the global `File`. Node 18 does not have it. | Same | 3 tests fail on Node 18 and pass on Node 24. No server code uses `File`. |
| 14 | Scope | It replaces the 2026 stack. | It keeps the 2026 stack. |

## 4. Options

| Option | What it does | Decision |
| ------ | ------------ | -------- |
| A. Deploy branch in a new directory | Prod commit plus the LAPDOG files from `main`. A new build directory. PM2 changes from the old app to the new app. | Recommended |
| B. The same backport in the current checkout | It changes files, `node_modules` and `.next` under the running app. | Rejected. The build replaces files that the live app uses. A revert needs a full rebuild. |
| C. Cherry-pick the LAPDOG commits | `6667b1ce`, `3cc25098`, `4c141559`, `53dacbc7` and `d402ca63` also change the stack, CI and docs. | Rejected. With their dependencies, the viewer becomes the same as on `main`. It gets the problems of option D, plus conflicts. |
| D. Deploy `main` as-is | Pull `main` and rebuild with the `main` dev tool. | Rejected. Items 1 to 10 in the incompatibility table break prod. |

## 5. Make the deploy branch

Do these steps on a workstation, not on the server. Use Node 18.19.1 and npm
9.2.0, the same versions as prod.

```bash
git fetch origin
git worktree add -b deploy/lhre-2026-lapdog ../lhre-deploy 1a99e03
cd ../lhre-deploy
V=apps/telemetry/analysis/database/viewer_tool
SRC=8dbd0aeb
N18="npx -y -p node@18.19.1 -p npm@9.2.0"
DIRS="$V/src/app/trackside-retro $V/src/app/api/driveday $V/src/components/driveday $V/src/lib/driveday $V/tests/driveday"
FILES="$V/vitest.config.mjs
  $V/src/components/ui/button.tsx $V/src/components/ui/checkbox.tsx
  $V/src/components/ui/label.tsx $V/src/components/ui/select.tsx
  $V/src/components/ui/popover.tsx $V/src/components/ui/portal-container.tsx
  $V/src/components/ui/textarea.tsx $V/src/components/ui/toggle-group.tsx
  $V/src/components/ui/toggle.tsx $V/src/components/ui/tooltip.tsx
  $V/src/lib/motec/artemisContract.ts $V/src/lib/motec/artemisStorage.ts
  $V/src/lib/query/client.ts $V/src/lib/query/setup.ts"

# Remove the old LAPDOG files, then copy the LAPDOG files from main.
git rm -r -q $DIRS
git checkout $SRC -- $DIRS $FILES

cd $V
$N18 npm ci
$N18 npm install radix-ui@1.8.1
$N18 npm install -D fast-check@3.23.2
$N18 npx tsc --noEmit
$N18 npm run lint
$N18 npm run test:driveday
$N18 npm run test:video-helper
$N18 npm run build
cd -

# Stage only the backport. Never stage prisma/dev.db.
git add -A $DIRS $FILES $V/package.json $V/package-lock.json
git commit -m "Deploy: LAPDOG from main 8dbd0aeb on the 2026 stack"

# Each command must print nothing.
git diff --name-only 1a99e03 HEAD | grep -v "^$V/"
git diff --name-only 1a99e03 HEAD | grep dev.db
```

Push the branch for review:

1. Push a branch `prod/lhre-2026` at `1a99e03`.
2. Push `deploy/lhre-2026-lapdog`.
3. Open a pull request from `deploy/lhre-2026-lapdog` into `prod/lhre-2026`.
   The diff then shows only the backport.
4. Do not merge either branch into `main`.

Results of a local run on 2026-12-08, with Node 18.19.1 and npm 9.2.0:

| Check | Result |
| ----- | ------ |
| Diff from `1a99e03` | 85 files: 43 new, 42 changed, 0 deleted. 6,726 lines added, 281 lines removed. All are in `viewer_tool`. |
| `npm ci` | Pass. 692 packages. The auth setup step skipped, because `AUTH_DATABASE_URL` was not set. |
| `tsc --noEmit` | Pass |
| `npm run lint` | Pass. Warnings occur only in files that the backport does not change. |
| `npm run test:driveday` | 263 pass, 3 fail, 10 skipped. The 3 failures are item 13 in the incompatibility table. |
| `npm run test:video-helper` | 3 of 3 pass |
| `npm run build` | Pass. The route list has `/trackside-retro` (120 kB) and `/api/driveday/db`. |
| Local `next start` | `/trackside-retro` gives 307, `/api/driveday/db` gives 401 and `/login` gives 200. |

## 6. Pre-deploy checklist

Do these steps on the server, as the `electric` user, before the staging test.

```bash
OLD=/mnt/server_ssd/lhre/lhre-2027
VT=apps/telemetry/analysis/database/viewer_tool
SHA=<first 7 characters of the deploy branch commit>
NEW=/mnt/server_ssd/lhre/viewer-lapdog-$SHA
BK=~/backup-lapdog-$(date +%F)
export PATH=/usr/bin:$PATH
```

1. Record the prod state: `git -C $OLD rev-parse HEAD`, `cat $OLD/$VT/.next/BUILD_ID` and `pm2 ls`.
2. Make a backup directory: `mkdir -m 700 $BK`.
3. Copy the PM2 dump: `install -m 600 ~/.pm2/dump.pm2 $BK/`.
4. Copy the users database: `install -m 600 $OLD/$VT/prisma/dev.db $BK/`.
5. Copy the env file: `install -m 600 $OLD/.env $BK/root.env`.
6. Make sure `/mnt/server_ssd` has at least 3 GB free. The new directory needs about 1.3 GB.
7. Make sure `node -v` prints `v18.19.1` and `npm -v` prints `9.2.0`.
8. Make sure nothing listens on port 3002: `ss -ltnH 'sport = :3002'` prints nothing.
9. Make sure the car is not on track and no drive day is in progress.
10. Make sure all the approvals in [Approvals](#13-approvals) are recorded.

## 7. Build on the server

1. Clone only the deploy branch into the new directory.

   ```bash
   git clone --depth 1 --branch deploy/lhre-2026-lapdog \
     https://github.com/LonghornRacingElectric/lhre.git "$NEW"
   git -C "$NEW" rev-parse --short HEAD   # must print $SHA
   ```

2. Install the packages before you write the new `.env`. Then
   `prisma/auth_setup.ts` finds no `AUTH_DATABASE_URL`, and it does not
   change the prod users.

   ```bash
   cd "$NEW/$VT"
   env -u AUTH_DATABASE_URL npm ci 2>&1 | tee "$BK/npm-ci.log"
   grep -c "skipping auth DB setup" "$BK/npm-ci.log"   # must print 1
   ```

3. Write the new `.env`. These commands never print a value.

   ```bash
   install -m 600 "$OLD/.env" "$NEW/.env"
   sed -i -E '/^AUTH_DATABASE_URL[[:space:]]*=/d' "$NEW/.env"
   printf '\n' >> "$NEW/.env"
   # ORION_DB_* use the same connection as the POSTGRES_* pool.
   grep -E '^POSTGRES_(HOST|PORT|DB|USER|PASSWORD)=' "$OLD/.env" \
     | sed -e 's/^POSTGRES_DB=/ORION_DB_NAME=/' -e 's/^POSTGRES_/ORION_DB_/' >> "$NEW/.env"
   cat >> "$NEW/.env" <<EOF
   AUTH_DATABASE_URL=file:$OLD/$VT/prisma/dev.db
   CACHE_DIR=$OLD/$VT/.cache
   EXPORT_DIR=$OLD/$VT/exports
   TRACK_DIR=$OLD/$VT/tracks
   CHANNEL_CHART_DIR=$OLD/$VT/channel_charts
   LOGSYNC_URL=http://localhost:8090
   EOF
   # Each key once. Five ORION_DB_* keys.
   sed -n -E 's/^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)[[:space:]]*=.*/\1/p' "$NEW/.env" | sort | uniq -d
   grep -c '^ORION_DB_' "$NEW/.env"   # must print 5
   ```

   Do not add `TELEMETRY_SOURCE`, `NEXT_PUBLIC_DEFAULT_LIVE_CAR`,
   `QUERY_API_TOKEN` or `KAFKA_LIVE_TOPICS`. Without `TELEMETRY_SOURCE`, the
   MoTeC pages stay on sample data, as they are today.

4. Build.

   ```bash
   npx tsc --noEmit && npm run lint && npm run build
   ```

The new app reads and writes the same `.cache`, `exports`, `tracks`,
`channel_charts` and users database as the old app. The backport does not
change the code for these files. The new directory has its own copy of the
root `.env`. If you change one copy, change the other copy too.

## 8. Staging test on port 3002

1. Start the new app on port 3002. Use a separate Kafka group, so the staging
   app does not take Kafka partitions from the prod app.

   ```bash
   NEXTAUTH_URL=http://localhost:3002 \
   KAFKA_GROUP_ID=viewer-tool-staging KAFKA_CLIENT_ID=viewer-tool-staging \
   pm2 start "$NEW/$VT/node_modules/next/dist/bin/next" --name viewer_lapdog_staging \
     --cwd "$NEW/$VT" --interpreter /usr/bin/node -- start -p 3002
   ```

2. Do not run `pm2 save` while the staging app exists.
3. On your computer, open a tunnel: `ssh -L 3002:localhost:3002 electric@<server>`.
4. Open `http://localhost:3002` in a browser.
5. Use the staging app to read only. It shares the prod users, `.cache` and
   exports. Do not save layouts, race plans, messages or drive days.
6. Do the [smoke tests](#9-smoke-tests).
7. Stop the staging app: `pm2 delete viewer_lapdog_staging`.

## 9. Smoke tests

1. Without a login, `curl -s -o /dev/null -w '%{http_code}\n' http://localhost:3002/trackside-retro` prints 307.
2. Without a login, `/api/driveday/db` gives 401 and `/login` gives 200.
3. Log in with a normal prod account.
4. Open `/trackside-retro`. The day list shows the Orion days with laps. On
   2026-12-08 there were 39.
5. Open one day. The samples load.
6. Make sure the PM2 log has no "ORION_DB_PASSWORD is not set".
7. Use the tire panel, the player controls, the popovers and the tooltips.
8. Open the pages that use the changed UI components: login, log sync (file
   annotation and file preview), replay, event flagger, map and one live page.
9. Read the log: `pm2 logs viewer_lapdog_staging --lines 200 --nostream`.
   Make sure it has no errors.
10. Open `/api/car-status/history?car=orion`. It gives 200 with rows (item 11).
11. Watch the database load while a long day loads. The pool has at most 4
    connections. One request returns at most 600,000 rows. The `hz` query
    parameter lowers the row count.
12. Run `pm2 ls`. `viewer_tool` is online, and its restart count did not change.

## 10. Cutover

Do the cutover when the car is not on track. The viewer is down for a few
seconds. nginx and the tunnel do not change.

```bash
pm2 stop viewer_tool && \
pm2 start "$NEW/$VT/node_modules/next/dist/bin/next" --name viewer_lapdog \
  --cwd "$NEW/$VT" --interpreter /usr/bin/node --max-restarts 10 -- start -p 3001 && \
pm2 save
```

Then do smoke tests 1 to 9 on `https://telemetry.lhre.org`.

## 11. Revert

Run one command:

```bash
pm2 stop viewer_lapdog && pm2 start viewer_tool && pm2 save
```

The old checkout, its `.next` build and its `node_modules` did not change.
Thus the old app starts as before. The revert does not change the database
or the `.env` files.

## 12. Soak and cleanup

1. Keep `viewer_tool` in PM2, stopped, for at least one drive day.
2. After a reboot, run `pm2 ls`. PM2 may start both apps. If it does, stop
   `viewer_tool`, so only `viewer_lapdog` uses port 3001.
3. After the soak, run `pm2 delete viewer_tool && pm2 save`.
4. Keep the old checkout. The rest of the 2026 stack runs from it.

## 13. Approvals

| Role | Approves |
| ---- | -------- |
| LAPDOG code owners in `.github/CODEOWNERS` | The deploy branch diff and the staging result |
| Telemetry server operator (the `electric` account) | The time window. The operator does the steps. |
| Telemetry database owner | The use of the `electric` role for `ORION_DB_*`, and public reads from `/api/car-status/history` |
| The requester | The scope: LAPDOG only, and the 2026 stack stays |

## 14. Go or no-go

Go only if all these conditions are true:

1. The deploy branch diff has only files in `viewer_tool`, and no `dev.db`.
2. `npm ci` on the server printed "skipping auth DB setup".
3. `tsc`, lint and the build passed on the server.
4. All the staging smoke tests passed.
5. The `viewer_tool` restart count did not change during the staging test.
6. The car is not on track, and no drive day is in progress.
7. The operator can stay for 30 minutes after the cutover.
8. All the approvals are recorded.

If one condition is false, stop. Delete the staging app. Prod does not change.

## 15. Not in this plan

- A read-only database role for LAPDOG. The prod `.env` has `ANALYSIS_PWD`,
  but the `analysis` role does not exist.
- A Node upgrade on the server. Node 18 reached end of life in April 2025.
- The full cutover to the new telemetry stack.
