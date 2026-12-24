# Ingest

Forwards Artemis `TelemetryBatch` payloads from MQTT `artemis/data` or
`artemis/data/<schema_id>` through the gRPC bridge to Kafka. Other telemetry
topics are rejected. The bridge request
sets `car_type: Artemis` and `payload_format: artemis_updates_v1`.

The MQTT callback queues raw bytes without blocking on network I/O. A single
worker forwards them in order and retries failed or uncertain sends until Kafka
acknowledges the record. The queue holds 30,000 batches; a full queue logs and
drops new input. MQTT subscriptions are restored after reconnecting.

The shared pool writer assigns ordinary contiguous batches to a recording in
one lookup and flush. Discontinuous batches and late data spanning multiple
recordings retain the historical merge path.
Pool upserts use SQLAlchemy's bulk execution within the existing transaction;
replays remain idempotent and conflicting values roll back the batch.

Ingest does not allocate packet IDs, write CSVs, open database sessions or apply
DDL. GPS travels in the native Artemis updates. There is no separate GPS JSON
input or packet-ID welcome exchange.

```bash
bazel build //apps/telemetry/stack/ingest:ingest_binary
bazel build //apps/telemetry/stack/ingest:ingest_image
bazel run //apps/telemetry/stack/ingest:ingest_load
bazel test //apps/telemetry/stack/ingest:ingest_smoke_test
```

`ingest_binary` uses `:mqtt_transport`, containing the MQTT/gRPC transport and
generated bridge bindings. `:ingest_lib` also exposes the shared decoding and
storage helpers used by consumers. These helpers are separate from the active
ingest executable.

The image packages the generated Artemis contract and descriptor under
`/schema/` for the [schema authority](../../schema_registry/README.md). The
bridge uses matching generated Artemis bindings. Network defaults come from
`net_configs.json`; `AWS_MQTT_IP` overrides the broker target.

The broker has one port for each kind of client:

| Port on the server | Who | What it can do |
| ------------------ | --- | -------------- |
| `1883`, open to the tailnet | The car, with a login | `car.acl` |
| `127.0.0.1:1885`. Containers use `mosquitto:1883`. | This server's own programs | Everything |
| `127.0.0.1:8080` | Browsers of the `telemetry` team | `dash_send.acl` |
| `127.0.0.1:8081` | Browsers of other members | `dash_watch.acl` |

The [sign-in](../oauth2_proxy/README.md#who-gets-in) picks the port of a browser.
The broker does not start without the three `.acl` files, so mount them where you
mount `mosquitto.conf`. `mosquitto_test` runs the real broker with the settings of
the Compose file and checks each port.

Do not give a client a fixed MQTT client ID. The broker disconnects a client when
another client uses the same ID. With an empty ID, the broker makes one that
nobody can guess.

### The car's broker login

`publishd` and `dashd` sign in as `car`, with one password
([ADR-046](../../../../docs/architecture/046-car-broker-login.md)). At this time
the broker also accepts a client with no login on port 1883, so that the car keeps
its telemetry while you do these steps. The car gets data to the server only if
its password is correct or empty. So set the password on the server first.

1. Make a password with `openssl rand -hex 32`.
2. On the server, set `MQTT_CAR_PASSWORD` in the root `.env`. Then recreate the
   broker and look for an error in its log:

   ```bash
   ./server_devtool.sh build ingest
   docker logs --tail 20 mosquitto
   ```

3. On the car, do the steps in
   [Start to use signatures on a car](../../../BEVO/updater/README.md#start-to-use-signatures-on-a-car).
   The updater installs the new `publishd`. The bundle installs the new `dashd`.
4. On the car, add the password to `/etc/default/bevo-telemetry` as
   `BEVO_MQTT_PASSWORD=<password>`. Let only root read the file:
   `sudo chmod 600 /etc/default/bevo-telemetry`.
5. Restart the car's telemetry service. On the server, look at the connections on
   the car's port. Inside the container, that port is 1884:

   ```bash
   docker logs --since 1h mosquitto 2>&1 | grep -A1 'on port 1884'
   ```

   The line after each connection ends with `u'car')` if the client signed in. The
   car has three connections. `not authorised` means that the password is wrong. A
   client with no `u'car'` stops when the login becomes mandatory. Find its
   program by the address, and move it to port 1885 first.

To change the password, do steps 1, 2, 4 and 5 again when the car is parked. The
car sends no live telemetry between steps 2 and 5. Its own log continues.

The password stops other people on the tailnet. The MQTT connection itself has no
encryption, because Tailscale encrypts it.

If `AWS_MQTT_IP` in the root `.env` is not empty, ingest uses port 1883 of that
address, not this broker. Keep it empty on the server.

The [Kafka bridge](../kafka/README.md) acknowledges successful raw publication.
The [database writer](../processors/db_writer/README.md) owns subsequent storage.
Database/Grafana provisioning is described in the [stack guide](../README.md).

The Bazel image packages its generated Artemis schema, CAN and storage metadata
and is labeled as a schema consumer for deployment agreement checks. See the
[stack deployment guide](../README.md).
## Query access

Compose runs the [Artemis gateway](../kafka/gateway/README.md) alongside the
existing writer. Set `QUERY_API_TOKEN` in the root environment and the viewer's
server environment. Artemis Grafana uses UID `artemis` with the gateway
datasource and generated signal builder; convert any old SQL panel targets.
The [Grafana and API setup guide](../kafka/grafana/README.md) covers token
generation, container versus host URLs, dashboard selection and troubleshooting.
`GRAFANA_ROOT_URL` and `GRAFANA_SERVE_FROM_SUB_PATH` select local root access or
the production `/grafana/` proxy; recreate containers after changing dotenv.
The query port is published only on loopback. Existing Postgres access remains
available for metadata and legacy clients; restrict it after those clients have
completed their cutover. The `analysis` role
receives read grants on fresh database initialization. Existing installations
must apply the generated schema and provision equivalent grants before rollout.
Compose explicitly preloads Timescale so existing PostgreSQL volumes acquire
the required extension setting when the database container is recreated.

The query ring and its baseline start with conservative 64 MiB bootstrap
budgets. Sealed L1/L2 caches default off; configure measured budgets through
`QUERY_L1_BYTES` and `QUERY_L2_BYTES`. The cache volume is disposable.

## Decode router

Every `sensor_data` record carries a `schema_fingerprint` header: the
`schema_id` of the wire contract its payload was encoded with
(`//lib/codegen/telemetry:artemis_schema_contract`). The bridge stamps its own
deployed `schema_id` (from `/schema/schema_contract.json` in its image) unless
the publisher named one by sending to `artemis/data/<schema_id>`.
Before decoding, the bridge sends foreign-schema bytes to
`sensor_data_quarantine` with a `quarantine_reason: schema_mismatch` header.
Malformed deployed-schema batches go there with `invalid_payload` instead.
Kafka retains the original bytes and headers for inspection and later replay;
the RPC succeeds only after Kafka acknowledges them. This lets subsequent
valid batches continue through the existing MQTT worker.
Only valid deployed-schema batches reach `sensor_data` and the best-effort
`grafana_data_artemis` feed. The database writer, processors and gateway ring
continue consuming `sensor_data` with the deployed decoder.

`decode_router.route()` decodes Artemis records only with the deployed schema.
The [decoder table](../../schema_registry/README.md#decoder-table) distinguishes
unknown and unapproved fingerprints. Approval alone does not provide a decoder:
an approved non-deployed entry raises `decoder_unavailable`. Other rejection
reasons are `unknown_schema`, `unapproved_bundle` and `invalid_payload`.
Records with no fingerprint from older bridges retain the deployed-schema
assumption. Per-bundle decoders and automatic replay are not implemented.
BEVO still needs to send its fingerprint explicitly; an unlabelled publisher
asserts that its bytes match the deployed schema.

```bash
# inspect accepted and quarantined records on the running stack (read-only)
bazel run --config=local //apps/telemetry/stack/ingest:decode_router_demo -- --from-kafka localhost:29092
# publish one batch per case through MQTT -> ingest -> bridge
bazel run --config=local //apps/telemetry/stack/ingest:decode_router_demo -- --send localhost:1885
# no stack: route the same cases plus malformed records in-process
bazel run --config=local //apps/telemetry/stack/ingest:decode_router_demo -- --samples

bazel test --config=local //apps/telemetry/stack/ingest:decode_router_test
bazel test --config=local //apps/telemetry/stack/ingest:decode_router_integration_test
```

The Telemetry CI job runs `decode_router_integration_test` against disposable
Docker services before checks that require deployment secrets. It verifies
accepted and quarantined MQTT records through the actual bridge and ingest.

Telemetry and bridge Python protobuf modules use the existing cross-platform
generator. Windows builds require no Bash for either module.
