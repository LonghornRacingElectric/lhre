# Field enricher

The field enricher consumes a car's Grafana JSON topic, evaluates configured
derived fields, and publishes an enriched topic. It is part of the core because
downstream dashboards depend on those stable derived names.

Targets follow the standard `field_enricher_binary`, `_image`, `_load`,
`_push`, and `_smoke_test` contract. The image packages `config/*.yaml` at the
absolute path used by `ENRICHER_CONFIG`; add new car configurations to that
directory rather than mounting an untracked file.

Run it with `./apps/telemetry/stack/server_devtool.sh build field_enricher` or
load it directly with
`bazel run //apps/telemetry/stack/processors/field_enricher:field_enricher_load`.

By default one consumer handles `grafana_data_orion` and `grafana_data_artemis`,
writing each to its corresponding `_derived` topic. Both currently use the
shared current-field expressions in `config/orion.yaml`. `ENRICHER_CONFIG`
overrides that file. An explicit `KAFKA_SOURCE_TOPIC` selects a single input;
`KAFKA_OUTPUT_TOPIC` then overrides its destination.

The Bazel image packages its generated Artemis schema, CAN and storage metadata
and is labeled as a schema consumer for deployment agreement checks. See the
[stack deployment guide](../../README.md).

## Expressions

An `expr` is a small subset of Python. `expressions.py` allows only these parts:

- Names of fields in the source message, and of derived fields above this one
- Numbers and `None`
- `+`, `-`, `*`, `/` and `** 2`
- `<`, `>`, `>=` and `is not`
- `a and b`, and `a if condition else b`
- A list index that is a plain number, for example `gps_imu[0]`
- `abs`, `len`, `max`, `min` and `math.sqrt`, each with one argument

The enricher checks the file when it loads it. If one expression uses a
different part, the enricher refuses the whole file and logs an error that
names the field. It continues with the last good file. If it has none, it
publishes messages without derived fields. To allow a new part, add it to
`expressions.py` with a test. Do not use `eval`: it lets an expression run any
code in the container.

If a signal is missing or has the wrong type, the enricher leaves out the
derived fields that use it. `LOGLEVEL=DEBUG` logs each of them.
