import json
import logging
import os
import signal

import yaml
from expressions import compile_fields, enrich
from kafka import KafkaConsumer, KafkaProducer

logging.basicConfig(level=os.getenv("LOGLEVEL", "INFO"))

CAR = os.getenv("KAFKA_CAR", "orion")
SOURCE_TOPIC = os.getenv("KAFKA_SOURCE_TOPIC")
SOURCE_TOPICS = [SOURCE_TOPIC] if SOURCE_TOPIC else ["grafana_data_orion", "grafana_data_artemis"]
OUTPUT_TOPIC = os.getenv("KAFKA_OUTPUT_TOPIC", f"grafana_data_{CAR}_derived")
CONFIG_PATH = os.getenv("ENRICHER_CONFIG", "/app/stack/processors/field_enricher/config/orion.yaml")
KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")

_config_mtime: float = 0.0
_fields: list[tuple] = []


def _load_config() -> list[tuple]:
    global _config_mtime, _fields
    try:
        mtime = os.path.getmtime(CONFIG_PATH)
        if mtime == _config_mtime:
            return _fields
        with open(CONFIG_PATH) as f:
            cfg = yaml.safe_load(f)
        _fields = compile_fields(cfg.get("fields", []))
        _config_mtime = mtime
        logging.info("Loaded %d derived fields from %s", len(_fields), CONFIG_PATH)
    except Exception as e:  # noqa: BLE001 pre-existing when the lint gate went on
        logging.error("Failed to load config %s: %s", CONFIG_PATH, e)
    return _fields


shutdown_requested = False


def _on_signal(signum, _frame):
    global shutdown_requested
    shutdown_requested = True
    logging.info("Shutdown requested (signal %s)", signum)


signal.signal(signal.SIGTERM, _on_signal)
signal.signal(signal.SIGINT, _on_signal)

logging.info("field_enricher starting. sources=%s", SOURCE_TOPICS)

consumer = KafkaConsumer(
    *SOURCE_TOPICS,
    bootstrap_servers=KAFKA_BOOTSTRAP,
    group_id=f"field-enricher-{CAR}",
    auto_offset_reset="latest",
    enable_auto_commit=False,
    consumer_timeout_ms=1000,
)

producer = KafkaProducer(
    bootstrap_servers=KAFKA_BOOTSTRAP,
    value_serializer=lambda v: json.dumps(v).encode("utf-8"),
)

logging.info("Connected to Kafka. Consuming from %s.", SOURCE_TOPICS)

try:
    while not shutdown_requested:
        fields = _load_config()
        batch = consumer.poll(timeout_ms=500)
        if not batch:
            continue
        for _partition, records in batch.items():
            for record in records:
                try:
                    raw = json.loads(record.value.decode("utf-8"))
                    enriched = enrich(raw, fields)
                    output_topic = OUTPUT_TOPIC if SOURCE_TOPIC else record.topic + "_derived"
                    producer.send(output_topic, enriched, headers=record.headers)
                except Exception as e:  # noqa: BLE001 pre-existing when the lint gate went on
                    logging.error("Error processing message: %s", e)
        consumer.commit()
    logging.info("field_enricher shutdown cleanly.")
finally:
    producer.flush()
    producer.close()
    consumer.close()
