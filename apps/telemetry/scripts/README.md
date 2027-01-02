# Schema tools

`common_schema.sql` in ingest is the source for shared database metadata.
From the repository root, run:

```bash
bash apps/telemetry/scripts/sync_schema.sh
```

The default is Orion. The script reads the checked-in protobuf from
`apps/BEVO/schema/can_packets.proto`, selected by the telemetry
`current_schema_proto` alias, and updates Orion initialization SQL, Prisma,
sensor models, dataclasses, and runtime protobuf copies. Commit generated
changes with their sources. `gen_orion/sensors.sql` is an intermediate file removed after syncing.
The script can also target `Angelique`; do not run that option as part of an
Orion-only rollout. Nightwatch retains its legacy schema.

SQL-to-Prisma generation includes the tire-set relation, unique trackside
code, retirement default, and drive-day index. Common-schema generation uses
`day_id` for classifier keys and track-point relations. The viewer currently
imports its separately maintained `telemetry.prisma` client for Orion;
adding form fields to that client and the form is a separate application
change, after the database migration.

The sync command only updates source files. Existing databases require the
manual migration described in [ingest](../stack/ingest/README.md).
`REFRESH_COMMON_FROM_ORION=1` is a legacy recovery option that overwrites the
common source from the generated Orion SQL; leave it unset for normal edits.

Run `python3 apps/telemetry/scripts/test_tire_set_migration.py` to verify the
upgrade with real PostgreSQL. The test creates a private temporary cluster,
seeds a drive day before the migration, and compares fresh and migrated
schemas. PostgreSQL binaries must be on PATH; it does not use live credentials.
