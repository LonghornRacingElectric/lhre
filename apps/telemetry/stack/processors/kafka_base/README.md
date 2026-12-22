# Kafka Processor Starter Template (`kafka_base`)

Use this folder as the baseline for new Kafka processors that consume `sensor_data` protobuf packets.

## What this template includes

- Kafka consumer loop with manual offset commits
- `car_type` header handling (`Orion`/`Artemis`)
- Shared lightweight protobuf/presence decoder (no ingest worker startup)
- Docker + docker-compose scaffolding

The Bazel OCI packaging targets work on Linux and macOS and are intentionally
incompatible with native Windows Bazel. Use WSL2 when developing this image on
Windows.

## Best practices for new processors

1. Use `stack.ingest.sensor_decode` and validate the raw payload-format header.
2. Keep a dedicated consumer group ID per processor (`KAFKA_GROUP_ID`).
3. Commit offsets only after your batch processing logic succeeds.
4. Preserve `car_type` metadata when publishing derived topics.
5. Keep Docker images minimal: copy only processor code + protobuf definitions unless extra dependencies are required.
6. Configure `logging.basicConfig(...)` and emit a periodic "waiting for messages" info log so `docker compose up` is observably healthy.

## Quick start for a new processor

Use this folder for the consumer loop and the decode helpers. Do not use its
`Dockerfile`, `docker-compose.yml` or `BUILD.bazel` as a pattern. They are
from the old Docker workflow, and the stack does not run them
(`server_devtool.sh` omits `kafka_base`). Copy the Bazel and Compose files of
a current processor, for example
[lap_timer](../lap_timer/README.md), instead.

1. Make `apps/telemetry/stack/processors/<name>/`. Copy `main.py` from this
   folder. Copy `BUILD.bazel` and `docker-compose.yml` from `lap_timer/`.
2. In `BUILD.bazel`, rename the targets. The `telemetry_service_image` macro
   makes `<name>_image`, `<name>_load`, `<name>_push` and
   `<name>_smoke_test`. Set `schema_consumer = True` if the processor decodes
   Artemis data.
3. In `docker-compose.yml`, set the image tag from `repo_tags` and a unique
   `container_name`.
4. Update `main.py`: the input and output topics, the processing logic and
   the payload that it publishes.
5. Register the processor in
   [`apps/telemetry/BUILD.bazel`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/BUILD.bazel).
   Add it to `optional_images`, `load_optional_images`, `load_all_images`
   (`args` and `data` in both), `optional_smoke_tests` and `compose_files`.
6. Register it in
   [`server_devtool.sh`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/stack/server_devtool.sh):
   add a line to `STACK_COMPONENTS` and the name to `ALL_ORDER`.
7. If `schema_consumer = True`, add the container name to `known` in
   [`schema_registry/deployment.py`](https://github.com/LonghornRacingElectric/lhre/blob/main/apps/telemetry/schema_registry/deployment.py).
8. Write a `README.md` for the processor.
9. Build, load and start it:

```bash
./apps/telemetry/stack/server_devtool.sh enable <name>
docker logs -f <container_name>
```

## Environment variables

- `KAFKA_BOOTSTRAP_SERVERS` (default: `kafka:9092`)
- `KAFKA_INPUT_TOPIC` (default: `sensor_data`)
- `KAFKA_GROUP_ID` (default in template: `kafka-base-group`)
- `KAFKA_DEFAULT_CAR` (default: `Orion`)
- `LOGLEVEL` (default: `INFO`)

Raw telemetry decoding supports only explicit Orion and Artemis car headers.
Unknown headers are rejected rather than decoded as the default car.

Artemis input requires `payload_format: artemis_updates_v1`. The shared decode
helper applies only observed fields to a timestamped live-state cache; older
observations cannot replace newer values. Orion decoding remains independent.
