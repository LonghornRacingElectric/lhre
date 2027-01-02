"""Resolve a durable Artemis contract from verified producer contracts."""

import argparse
from copy import deepcopy
import json
from pathlib import Path

from lib.codegen.telemetry import catalog
from lib.spec.ir.wire_compat import parse_lock
from lib.telemetry.contract import Manifest, canonical_json, content_id, seal_manifest


def add_named(existing, incoming, label):
    for key, value in incoming.items():
        if key in existing and existing[key] != value:
            raise ValueError(f"Conflicting {label} {key}")
        existing[key] = value


def by_key(rows, key):
    indexed = {key(row): row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError("Duplicate contract entry")
    return indexed


def check_names(entries, reserved_ids, reserved_names, label):
    names = set(entries.values())
    if len(names) != len(entries):
        raise ValueError(f"Conflicting names in {label}")
    if entries.keys() & reserved_ids or names & reserved_names:
        raise ValueError(f"A live entry uses a reservation in {label}")


def merge_lock(existing, incoming):
    fields, ids, names, water = existing
    more_fields, more_ids, more_names, more_water = incoming
    add_named(fields, more_fields, "wire entry")
    ids.update(more_ids)
    names.update(more_names)
    for section, number in more_water.items():
        water[section] = max(water.get(section, 0), number)
    numbers = {}
    for (section, name), (number, _) in fields.items():
        section_numbers = numbers.setdefault(section, {})
        add_named(section_numbers, {number: name}, f"wire number in {section}")
    for section, section_numbers in numbers.items():
        check_names(section_numbers, {number for scope, number in ids if scope == section},
                    {name for scope, name in names if scope == section}, section)


def write_lock(lock):
    fields, ids, names, water = lock
    sections = {section for section, _ in fields.keys() | ids | names} | water.keys()
    lines = []
    for section in sorted(sections, key=lambda section: (section != "Root", section.startswith("Enum:"), section)):
        suffix = f" next_free_id={water[section]}" if section in water else ""
        lines.append(f"[{section}]{suffix}")
        entries = [(number, name, kind) for (scope, name), (number, kind) in fields.items() if scope == section]
        lines.extend(f"{section}.{name} {number} {kind}" for number, name, kind in sorted(entries))
        lines.extend(f"{section} RESERVED_ID {number}" for scope, number in sorted(ids) if scope == section)
        lines.extend(f"{section} RESERVED_NAME {name}" for scope, name in sorted(names) if scope == section)
        lines.append("")
    return "\n".join(lines)


def merge_reservations(existing, incoming, keys):
    for key in keys:
        existing[key] = sorted(set(existing[key]) | set(incoming[key]))


def merge_schema(existing, incoming):
    for key in ("root", "format_version"):
        if existing[key] != incoming[key]:
            raise ValueError("Incompatible Artemis schema")
    merge_reservations(existing, incoming, ("reserved_root_ids", "reserved_root_names"))
    groups = by_key(existing["groups"], lambda group: group["id"])
    for group in incoming["groups"]:
        current = groups.setdefault(group["id"], deepcopy(group))
        if group["name"] != current["name"]:
            raise ValueError(f"Conflicting group number {group['id']}")
        merge_reservations(current, group, ("reserved_ids", "reserved_names"))
    enums = by_key(existing["enums"], lambda enum: enum["name"])
    for enum in incoming["enums"]:
        current = enums.setdefault(enum["name"], deepcopy(enum))
        merge_reservations(current, enum, ("reserved_numbers", "reserved_names"))
    fields, enum_values = {}, {}
    for field in existing["fields"] + incoming["fields"]:
        path = tuple(field["path"])
        add_named(fields, {path: {key: value for key, value in field.items() if key != "enum"}}, "field")
        if field["enum"]:
            values = enum_values.setdefault(field["type"], {})
            add_named(values, {int(number): name for number, name in field["enum"].items()}, "enum number")
    for name, values in enum_values.items():
        enum = enums[name]
        check_names(values, set(enum["reserved_numbers"]), set(enum["reserved_names"]), name)
    root = {path[0]: field["names"][0] for path, field in fields.items()}
    check_names(root, set(existing["reserved_root_ids"]), set(existing["reserved_root_names"]), "Artemis")
    for group_id, group in groups.items():
        check_names({path[1]: field["names"][1] for path, field in fields.items() if len(path) == 2 and path[0] == group_id},
                    set(group["reserved_ids"]), set(group["reserved_names"]), group["name"])
    existing["fields"] = [dict(field, enum={str(number): name for number, name in enum_values.get(field["type"], {}).items()})
                          for field in fields.values()]
    existing["groups"] = list(groups.values())
    existing["enums"] = list(enums.values())


def pool_header(pool):
    return {key: value for key, value in pool.items() if key != "fields"}


def storage_locations(pools):
    return by_key([(pool["table"], field) for pool in pools for field in pool["fields"]], lambda item: tuple(item[1]["path"]))


def storage_header(document):
    return {key: value for key, value in document.items() if key not in {"pools", "storage_id"}}


def merge_storage(existing, incoming):
    if storage_header(existing) != storage_header(incoming):
        raise ValueError("Incompatible storage contract")
    pools = by_key(existing["pools"], lambda pool: pool["table"])
    locations = storage_locations(existing["pools"])
    for other in incoming["pools"]:
        pool = pools.get(other["table"])
        if pool is None or pool_header(pool) != pool_header(other):
            raise ValueError(f"A new or changed storage pool requires a migration: {other['table']}")
        names = by_key(pool["fields"], lambda field: field["name"])
        for field in other["fields"]:
            path = tuple(field["path"])
            if path in locations:
                if locations[path] != (pool["table"], field):
                    raise ValueError(f"Conflicting storage field {path}")
            else:
                add_named(names, {field["name"]: field}, "storage column")
                locations[path] = (pool["table"], field)
                pool["fields"].append(field)


def source_meanings(candidate):
    if "source_meanings" in candidate:
        meanings = deepcopy(candidate["source_meanings"])
        if any(not isinstance(item, dict) for values in meanings.values() for item in values):
            raise ValueError("The published union lacks complete CAN definitions. Resolve its baseline manually")
        return meanings
    if "can_json" not in candidate:
        raise ValueError("The published union lacks complete CAN definitions. Resolve its baseline manually")
    fields = {field["names"][-1]: ".".join(map(str, field["path"]))
              for field in candidate["schema"]["fields"] if len(field["path"]) == 2}
    meanings = {}
    for packet in candidate["can_json"]:
        frame = {key: packet[key] for key in ("packet_id", "bus", "from", "data_length", "frequency", "quantity")}
        for signal in packet["bytes"]:
            encoding = {key: signal[key] for key in ("start_byte", "length", "conv_type", "precision")}
            encoding["is_boolean"] = signal.get("is_boolean", False)
            bindings = ([signal["protobuf"]] if signal.get("protobuf") else [])
            bindings += [dict(bit, field=bit["protobuf_field"]) for bit in signal.get("bitfield_encoding", ())]
            for binding in bindings:
                mapping = {key: value for key, value in binding.items() if key not in ("field", "protobuf_field")}
                meanings.setdefault(fields[binding["field"]], []).append(
                    {"frame": frame, "encoding": encoding, "mapping": mapping}
                )
    return {field: sorted(values, key=canonical_json) for field, values in meanings.items()}


def check_meanings(expected, incoming):
    for field in expected.keys() & incoming.keys():
        if expected[field] != incoming[field]:
            raise ValueError(f"CAN measurement definition changed for {field}")
    frames, bits = {}, {}
    for field, definitions in (expected | incoming).items():
        for definition in definitions:
            frame = definition["frame"]
            encoding = definition["encoding"]
            mapping = definition["mapping"]
            start = encoding["start_byte"] * 8
            if "bit_index" in mapping:
                positions = [start + mapping["bit_index"]]
            else:
                positions = range(start, start + encoding["length"] * 8)
            for index in range(frame["quantity"]):
                identity = (frame["bus"], frame["packet_id"] + index)
                add_named(frames, {identity: {key: frame[key] for key in ("from", "data_length", "frequency")}}, "CAN frame")
                for bit in positions:
                    add_named(bits, {(*identity, bit): field}, "CAN bit")


def candidate_state(candidate):
    manifest = Manifest(candidate["schema"])
    schema = manifest.manifest
    if schema["root"] != "artemis.ArtemisSensorData":
        raise ValueError("Expected an Artemis schema")
    storage = deepcopy(candidate["storage"])
    storage_id = storage.pop("storage_id")
    if storage_id != content_id(storage):
        raise ValueError("Invalid storage identity")
    signal_catalog = catalog.validate(candidate["signals"])
    if signal_catalog["car"] != "artemis":
        raise ValueError("Expected an Artemis signal catalog")
    fields = {path: field for path, field in manifest.fields.items() if len(path) == 2}
    locations = storage_locations(storage["pools"])
    if fields.keys() != locations.keys():
        raise ValueError("Storage fields differ from the schema")
    signals = by_key(signal_catalog["signals"], lambda row: row["signal"])
    if signals.keys() != {".".join(field["names"]) for field in fields.values()}:
        raise ValueError("Signal catalog differs from the schema")
    return schema, storage, signals, parse_lock(candidate["wire_lock"])


def merge(state, source):
    schema, storage, signals, lock = state
    source_schema, source_storage, source_signals, source_lock = source
    merge_lock(lock, source_lock)
    merge_schema(schema, source_schema)
    merge_storage(storage, source_storage)
    for name, row in source_signals.items():
        signals.setdefault(name, row)


def require_main_definitions(previous, current):
    schema, storage, _, lock = previous
    current_schema, current_storage, _, current_lock = current
    current_fields = by_key(current_schema["fields"], lambda field: tuple(field["path"]))
    for field in schema["fields"]:
        replacement = current_fields.get(tuple(field["path"]))
        if replacement is None or field["enum"].items() - replacement["enum"].items():
            raise ValueError(f"Main removed a field or enum value from {field['names']}")
    fields, ids, names, water = lock
    new_fields, new_ids, new_names, new_water = current_lock
    if fields.keys() - new_fields.keys() or ids - new_ids or names - new_names:
        raise ValueError("Main removed wire definitions or reservations")
    if any(new_water.get(section, 0) < number for section, number in water.items()):
        raise ValueError("Main decreased a wire ledger")
    if storage_locations(storage["pools"]).keys() - storage_locations(current_storage["pools"]).keys():
        raise ValueError("Main removed a storage field")


def provenance(candidate):
    keys = ("branch", "revision", "bevo_release", "producer_release_id", "can_json_sha256")
    return {key: candidate[key] for key in keys} | {"schema_id": candidate["schema"]["schema_id"]}


def resolve(previous, candidates, selected_branch):
    branches = by_key(candidates, lambda candidate: candidate["branch"])
    main = branches.pop("main")
    main_state = candidate_state(main)
    baseline = deepcopy(main_state)
    meanings = source_meanings(main)
    sources = deepcopy(previous.get("provenance", {})) if previous else {}
    if previous is not None:
        if "main" in previous:
            require_main_definitions(candidate_state(previous["main"]), main_state)
            if source_meanings(previous["main"]).keys() - meanings.keys():
                raise ValueError("Main removed a published CAN measurement")
        baseline = candidate_state(previous)
        published_meanings = source_meanings(previous)
        check_meanings(published_meanings, meanings)
        meanings = {**published_meanings, **meanings}
        merge(baseline, main_state)
    eligible, held = {}, {}
    for branch, candidate in sorted(branches.items()):
        try:
            state = candidate_state(candidate)
            definitions = source_meanings(candidate)
            check_meanings(meanings, definitions)
            merge(deepcopy(baseline), state)
        except ValueError as error:
            held[branch] = str(error)
        else:
            eligible[branch] = (state, definitions)
    items = list(eligible.items())
    for index, (left, (left_state, left_meanings)) in enumerate(items):
        for right, (right_state, right_meanings) in items[index + 1:]:
            trial = deepcopy(baseline)
            merge(trial, left_state)
            try:
                check_meanings(left_meanings, right_meanings)
                merge(trial, right_state)
            except ValueError as error:
                held.setdefault(left, f"Conflict with {right}. {error}")
                held.setdefault(right, f"Conflict with {left}. {error}")
    accepted = [provenance(main)]
    for branch, (state, definitions) in eligible.items():
        if branch not in held:
            merge(baseline, state)
            meanings.update(definitions)
            accepted.append(provenance(branches[branch]))
    for item in accepted:
        candidate = main if item["branch"] == "main" else branches[item["branch"]]
        for field in candidate["schema"]["fields"]:
            path = ".".join(map(str, field["path"]))
            sources[path] = sorted(set(sources.get(path, ())) | {item["branch"]})
    schema, storage, signals, lock = baseline
    return {
        "schema": seal_manifest(schema),
        "storage": dict(storage, storage_id=content_id(storage)),
        "signals": catalog.build("artemis", signals.values()),
        "wire_lock": write_lock(lock),
        "source_meanings": meanings,
        "provenance": sources,
        "main": {key: main[key] for key in ("schema", "storage", "signals", "wire_lock")} | {"source_meanings": source_meanings(main)},
        "accepted": accepted,
        "held": [{"branch": branch, "revision": branches[branch]["revision"], "reason": reason}
                 for branch, reason in sorted(held.items())],
        "selected": next((item for item in accepted if item["branch"] == selected_branch), None),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    document = json.loads(args.input.read_bytes())
    result = resolve(document.get("previous"), document["candidates"], document["selected_branch"])
    args.output.write_text(canonical_json(result) + "\n")


if __name__ == "__main__":
    main()
