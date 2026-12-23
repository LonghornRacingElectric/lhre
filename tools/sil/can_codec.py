"""Spec-driven CAN frame encoder and decoder for SIL integration tests.

Uses lib.spec.ir.loader directly so Python tests pack and unpack signals with
the same bit order, scaling, offset, enum, and bitfield rules as
lib/codegen/cpp/gen_can_lib.py.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lib.spec.ir import loader, validator
from lib.spec.proto import can_spec_pb2


@dataclass(frozen=True)
class CanFrame:
    """One CAN frame observed on or injected into a virtual bus."""

    bus: str
    can_id: int
    data: bytes
    extended: bool = False
    fd: bool = False
    bitrate_switch: bool = False
    sender: str = "harness"
    time_ms: int = 0


def _insert_bits(
    dst: bytearray,
    start_bit: int,
    bit_length: int,
    value: int,
    big_endian: bool,
) -> None:
    byte = start_bit // 8
    bit = start_bit % 8
    for i in range(bit_length):
        value_bit = (bit_length - 1 - i) if big_endian else i
        if (value >> value_bit) & 1:
            dst[byte] |= 1 << bit
        if big_endian:
            if bit == 0:
                byte += 1
                bit = 7
            else:
                bit -= 1
        else:
            if bit == 7:
                byte += 1
                bit = 0
            else:
                bit += 1


def _extract_bits(
    src: bytes | bytearray,
    start_bit: int,
    bit_length: int,
    big_endian: bool,
) -> int:
    value = 0
    byte = start_bit // 8
    bit = start_bit % 8
    for i in range(bit_length):
        value_bit = (bit_length - 1 - i) if big_endian else i
        if (src[byte] >> bit) & 1:
            value |= 1 << value_bit
        if big_endian:
            if bit == 0:
                byte += 1
                bit = 7
            else:
                bit -= 1
        else:
            if bit == 7:
                byte += 1
                bit = 0
            else:
                bit += 1
    return value


def _sign_extend(value: int, bit_length: int) -> int:
    sign_bit = 1 << (bit_length - 1)
    return (value ^ sign_bit) - sign_bit


def resolve_runfile(path_or_rlocation: str | Path) -> Path:
    """Resolves a Bazel rlocation path or returns an existing local path."""
    candidate = Path(path_or_rlocation)
    if candidate.exists():
        return candidate
    from runfiles import Runfiles

    rf = Runfiles.Create()
    if rf is not None:
        resolved = rf.Rlocation(str(path_or_rlocation))
        if resolved is not None and Path(resolved).exists():
            return Path(resolved)
    raise FileNotFoundError(f"Could not resolve runfile or path: {path_or_rlocation}")


class CanCodec:
    """Encodes and decodes CAN frames against a loaded CAN spec."""

    def __init__(self, spec: loader.Spec) -> None:
        self._enums: dict[str, can_spec_pb2.EnumType] = {
            e.name: e for _, e in spec.enum_types()
        }
        self._enum_by_name: dict[str, dict[str, int]] = {
            name: {v.name: v.number for v in enum_type.value}
            for name, enum_type in self._enums.items()
        }
        self._enum_by_number: dict[str, dict[int, str]] = {
            name: {v.number: v.name for v in enum_type.value}
            for name, enum_type in self._enums.items()
        }
        self._bitfields: dict[str, can_spec_pb2.BitfieldType] = {
            b.name: b for _, b in spec.bitfield_types()
        }
        self._by_name: dict[str, can_spec_pb2.CanMessage] = {}
        self._by_bus_id: dict[tuple[str, int], can_spec_pb2.CanMessage] = {}
        for _, msg in spec.messages():
            self._by_name[msg.name] = msg
            qty = validator.effective_quantity(msg)
            for offset in range(qty):
                self._by_bus_id[(msg.bus, msg.can_id + offset)] = msg

    @classmethod
    def from_paths(cls, paths: Iterable[str | Path]) -> CanCodec:
        return cls(loader.load([str(p) for p in paths]))

    @classmethod
    def from_runfiles(cls, rlocation_paths: Iterable[str]) -> CanCodec:
        resolved = [resolve_runfile(p) for p in rlocation_paths]
        return cls.from_paths(resolved)

    def message_info(self, message_name: str) -> can_spec_pb2.CanMessage:
        try:
            return self._by_name[message_name]
        except KeyError as err:
            raise KeyError(f"Unknown CAN message '{message_name}'") from err

    def encode(
        self,
        message_name: str,
        values: Mapping[str, Any] | None = None,
        *,
        index: int = 0,
    ) -> CanFrame:
        msg = self.message_info(message_name)
        qty = validator.effective_quantity(msg)
        if not (0 <= index < qty):
            raise ValueError(
                f"index {index} out of range for '{message_name}' (quantity={qty})"
            )

        data = bytearray(msg.dlc)
        provided = dict(values or {})
        consumed: set[str] = set()

        for signal in msg.signal:
            enc = signal.encoding
            big = enc.byte_order == can_spec_pb2.BIG_ENDIAN
            kind = signal.logical.WhichOneof("kind")

            if kind == "bitfield":
                bf = self._bitfields[signal.logical.bitfield.bitfield_type]
                if enc.byte_order != can_spec_pb2.LITTLE_ENDIAN:
                    raise ValueError(
                        f"{message_name}.{signal.name}: big-endian bitfields are not supported"
                    )
                raw = 0
                if signal.name in provided:
                    raw = int(provided[signal.name])
                    consumed.add(signal.name)
                for i, bit in enumerate(bf.bit):
                    bit_key = f"{signal.name}_{bit.name}"
                    if bit_key in provided:
                        consumed.add(bit_key)
                        if bool(provided[bit_key]):
                            raw |= 1 << i
                        else:
                            raw &= ~(1 << i)
                if raw < 0 or raw >= (1 << enc.bit_length):
                    raise ValueError(
                        f"{message_name}.{signal.name}: raw value {raw} out of "
                        f"{enc.bit_length}-bit range"
                    )
                _insert_bits(data, enc.start_bit, enc.bit_length, raw, False)
                continue

            if signal.name not in provided:
                continue
            consumed.add(signal.name)
            val = provided[signal.name]

            if kind == "boolean":
                _insert_bits(data, enc.start_bit, 1, 1 if bool(val) else 0, False)
            elif kind == "enum_type":
                enum_name = signal.logical.enum_type
                if isinstance(val, str):
                    try:
                        raw = self._enum_by_name[enum_name][val]
                    except KeyError as err:
                        raise ValueError(
                            f"{message_name}.{signal.name}: unknown {enum_name} value '{val}'"
                        ) from err
                else:
                    raw = int(val)
                if raw < 0 or raw >= (1 << enc.bit_length):
                    raise ValueError(
                        f"{message_name}.{signal.name}: enum value {raw} out of "
                        f"{enc.bit_length}-bit range"
                    )
                _insert_bits(data, enc.start_bit, enc.bit_length, raw, big)
            else:
                scale = validator.effective_scale(enc)
                offset = enc.offset
                if scale == 1.0 and float(offset).is_integer():
                    raw = int(val) - int(offset)
                else:
                    raw = round((float(val) - offset) / scale)
                lo, hi = validator.raw_range(enc)
                if not (lo <= raw <= hi):
                    raise ValueError(
                        f"{message_name}.{signal.name}: raw value {raw} out of "
                        f"range [{lo}, {hi}] for physical value {val}"
                    )
                mask = (1 << enc.bit_length) - 1
                _insert_bits(data, enc.start_bit, enc.bit_length, raw & mask, big)

        unknown = sorted(set(provided) - consumed)
        if unknown:
            raise ValueError(
                f"{message_name}: unknown signal(s): {', '.join(unknown)}"
            )

        can_id = msg.can_id + index
        return CanFrame(
            bus=msg.bus,
            can_id=can_id,
            data=bytes(data),
            extended=can_id > 0x7FF,
            fd=msg.dlc > 8,
        )

    def decode(self, frame: CanFrame) -> tuple[str, dict[str, Any]]:
        msg = self._by_bus_id.get((frame.bus, frame.can_id))
        if msg is None:
            raise KeyError(
                f"Unknown CAN frame id=0x{frame.can_id:X} ({frame.can_id}) on bus '{frame.bus}'"
            )
        return msg.name, self._decode_message(msg, frame)

    def decode_as(self, message_name: str, frame: CanFrame) -> dict[str, Any]:
        msg = self.message_info(message_name)
        return self._decode_message(msg, frame)

    def _decode_message(
        self, msg: can_spec_pb2.CanMessage, frame: CanFrame
    ) -> dict[str, Any]:
        if len(frame.data) < msg.dlc:
            raise ValueError(
                f"{msg.name}: frame too short ({len(frame.data)} < {msg.dlc})"
            )

        out: dict[str, Any] = {}
        ordered = sorted(msg.signal, key=lambda s: s.encoding.muxed)
        selector = next((s.name for s in msg.signal if s.logical.mux_selector), None)

        for signal in ordered:
            enc = signal.encoding
            if enc.muxed and selector is not None:
                sel_val = out.get(selector)
                if isinstance(sel_val, str):
                    sel_sig = next(s for s in msg.signal if s.name == selector)
                    sel_num = self._enum_by_name[sel_sig.logical.enum_type].get(sel_val)
                else:
                    sel_num = sel_val
                if sel_num != enc.mux_value:
                    continue

            big = enc.byte_order == can_spec_pb2.BIG_ENDIAN
            kind = signal.logical.WhichOneof("kind")
            raw = _extract_bits(frame.data, enc.start_bit, enc.bit_length, big)

            if kind == "bitfield":
                bf = self._bitfields[signal.logical.bitfield.bitfield_type]
                out[signal.name] = raw
                for i, bit in enumerate(bf.bit):
                    out[f"{signal.name}_{bit.name}"] = bool((raw >> i) & 1)
            elif kind == "boolean":
                out[signal.name] = raw != 0
            elif kind == "enum_type":
                out[signal.name] = self._enum_by_number[signal.logical.enum_type].get(
                    raw, raw
                )
            else:
                if enc.sign == can_spec_pb2.SIGNED:
                    raw = _sign_extend(raw, enc.bit_length)
                scale = validator.effective_scale(enc)
                offset = enc.offset
                if scale == 1.0 and float(offset).is_integer():
                    out[signal.name] = raw + int(offset)
                else:
                    out[signal.name] = raw * scale + offset

        return out
