# CAN decode table (JSON)

`//lib/codegen/can_table:can_table` writes every message in
[lib/spec](../../spec/README.md) as one JSON file. For each signal it gives
the bit layout, scale, offset, unit, and enum or bitfield names. A Python
decoder reads it and needs no generated code. The first user is the VCU
software-in-the-loop (SIL) run log:
[candecode.py](https://github.com/LonghornRacingElectric/lhre/blob/main/boards/VCU/Sil/host/vcusil/candecode.py)
decodes the frames that the firmware sends, so the run log and the firmware
always agree on the spec.

| Target | What |
| ------ | ---- |
| `:can_table` | `can_table.json`, in `bazel-bin/lib/codegen/can_table/`. Public. |
| `:gen_can_table` | The generator, [gen_can_table.py](https://github.com/LonghornRacingElectric/lhre/blob/main/lib/codegen/can_table/gen_can_table.py). Private: use `:can_table`. |
| `:gen_can_table_test` | The generator on the real spec, and on copies with a big-endian signal, a multiplexed message and an overlap. The overlap must still fail. |

## Format

- `spec_sha256`: a hash of the spec files that made the table.
- `messages`: one entry for each message, with its signals in wire order.
- `unsupported`: each message that the table leaves out, with the reasons.
- `enums`: every enum type, number to name.

A message with a big-endian or multiplexed signal goes under `unsupported`,
and a decoder leaves its frames raw. No such signal exists yet. Such a
signal never fails the build, so a spec change never breaks a decoder. An
invalid spec still fails the build.

## How it differs from telemetry's `can.json`

[`//lib/codegen/telemetry:can_json`](../telemetry/README.md) is the BEVO
decoder table. It takes only byte-aligned signals with no offset, and it
fails the build on any other signal. This table is bit-level: it keeps
offsets, signed values, enums and bitfields, and it lists what it cannot
decode.

## Gotchas

- The generator writes `"\n"` line ends on every host, so a Windows build
  gives the same bytes as a Linux build.
