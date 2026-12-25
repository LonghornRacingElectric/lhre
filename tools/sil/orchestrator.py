"""Loopback TCP orchestrator for multi-process host integration tests (SIL).

The harness binds 127.0.0.1:0, launches each board binary with
--sil-addr=127.0.0.1:<port> --sil-name=<name>, drives a deterministic lockstep
1 ms virtual clock, routes CAN frames across named virtual buses, and tracks
GPIO transitions for assertions.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
import json
from pathlib import Path
import socket
import subprocess
import time
from typing import Any, TextIO

from tools.sil.can_codec import CanCodec, CanFrame, resolve_runfile


@dataclass(frozen=True)
class GpioEvent:
    """One recorded output pin transition from a board."""

    board: str
    pin: str
    level: bool
    time_ms: int


@dataclass(frozen=True)
class AdcInfo:
    """Metadata reported by a board for one ADC bank."""

    channels: int
    full_scale: int


@dataclass
class BoardHandle:
    """Connected board process and its latest reported state."""

    name: str
    proc: subprocess.Popen[str]
    sock: socket.socket
    reader: TextIO
    buses: set[str]
    gpio_inputs: dict[str, bool]
    gpio_outputs: dict[str, bool]
    adcs: dict[str, AdcInfo]
    time_ms: int = 0
    _closed: bool = field(default=False, repr=False)


class SilHarness:
    """Orchestrates host board binaries over loopback TCP in lockstep."""

    def __init__(
        self,
        codec: CanCodec | None = None,
        *,
        startup_timeout_s: float = 10.0,
        io_timeout_s: float = 10.0,
    ) -> None:
        self.codec = codec
        self._startup_timeout_s = startup_timeout_s
        self._io_timeout_s = io_timeout_s
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", 0))
        self._server.listen(16)
        self._server.settimeout(0.05)
        self._port = self._server.getsockname()[1]

        self._boards: dict[str, BoardHandle] = {}
        self._hooks: list[Callable[[CanFrame], CanFrame | None]] = []
        self.can_log: list[CanFrame] = []
        self.gpio_log: list[GpioEvent] = []
        self.time_ms: int = 0
        self._closed = False

    def __enter__(self) -> SilHarness:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close(raise_on_exit_error=(exc_type is None))

    @property
    def addr(self) -> str:
        return f"127.0.0.1:{self._port}"

    def add_board(
        self,
        name: str,
        binary: str | Path,
        extra_args: Sequence[str] = (),
    ) -> BoardHandle:
        """Spawns a board binary and waits for its SIL hello handshake."""
        if name in self._boards:
            raise ValueError(f"Duplicate board name '{name}'")
        exe = resolve_runfile(binary)
        cmd = [
            str(exe),
            f"--sil-addr={self.addr}",
            f"--sil-name={name}",
            *extra_args,
        ]
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + self._startup_timeout_s
        conn: socket.socket | None = None
        while time.monotonic() < deadline:
            exit_code = proc.poll()
            if exit_code is not None:
                stdout, stderr = proc.communicate(timeout=2)
                raise RuntimeError(
                    f"Board '{name}' exited early with code {exit_code}\n"
                    f"stdout:\n{stdout}\nstderr:\n{stderr}"
                )
            try:
                conn, _ = self._server.accept()
                break
            except TimeoutError:
                continue
        if conn is None:
            proc.terminate()
            stdout, stderr = proc.communicate(timeout=5)
            raise TimeoutError(
                f"Board '{name}' did not connect within {self._startup_timeout_s} s\n"
                f"stdout:\n{stdout}\nstderr:\n{stderr}"
            )

        # Disable Nagle so 1 ms lockstep ticks do not wait for delayed ACKs.
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn.settimeout(self._io_timeout_s)
        reader = conn.makefile("r", encoding="utf-8", newline="\n")
        try:
            hello = self._read_msg(reader, name)
            if hello.get("type") != "hello":
                raise RuntimeError(f"Board '{name}' sent unexpected handshake: {hello}")
            reported_name = hello.get("name")
            if reported_name != name:
                raise RuntimeError(
                    f"Board '{name}' reported name '{reported_name}'"
                )
            adcs = {
                adc_name: AdcInfo(
                    channels=int(info["channels"]),
                    full_scale=int(info["full_scale"]),
                )
                for adc_name, info in hello.get("adcs", {}).items()
            }
            handle = BoardHandle(
                name=name,
                proc=proc,
                sock=conn,
                reader=reader,
                buses=set(hello.get("buses", [])),
                gpio_inputs={
                    k: bool(v) for k, v in hello.get("gpio_inputs", {}).items()
                },
                gpio_outputs={
                    k: bool(v) for k, v in hello.get("gpio_outputs", {}).items()
                },
                adcs=adcs,
            )
            self._send_msg(handle, {"type": "welcome"})
            self._boards[name] = handle
            return handle
        except BaseException:
            reader.close()
            conn.close()
            proc.terminate()
            proc.wait(timeout=5)
            raise

    def add_can_hook(self, hook: Callable[[CanFrame], CanFrame | None]) -> None:
        """Adds a hook called for every routed frame. Return None to drop it."""
        self._hooks.append(hook)

    def can_mark(self) -> int:
        """Returns the current index in can_log for wait_for_can(since_index=...)."""
        return len(self.can_log)

    def send_can(self, frame: CanFrame, *, exclude: str | None = None) -> CanFrame:
        """Injects a frame directly onto a bus before the next step."""
        routed = CanFrame(
            bus=frame.bus,
            can_id=frame.can_id,
            data=bytes(frame.data),
            extended=frame.extended,
            fd=frame.fd,
            bitrate_switch=frame.bitrate_switch,
            sender=frame.sender,
            time_ms=self.time_ms,
        )
        surviving = self._route_frame(routed, exclude=exclude)
        return surviving if surviving is not None else routed

    def send_message(
        self,
        message_name: str,
        values: dict[str, Any] | None = None,
        *,
        index: int = 0,
        exclude: str | None = None,
    ) -> CanFrame:
        if self.codec is None:
            raise RuntimeError("SilHarness was created without a CanCodec")
        frame = self.codec.encode(message_name, values, index=index)
        return self.send_can(frame, exclude=exclude)

    def set_gpio(self, board: str, pin: str, level: bool) -> None:
        handle = self._board(board)
        if pin not in handle.gpio_inputs:
            raise KeyError(
                f"Board '{board}' has no GPIO input '{pin}' "
                f"(known: {sorted(handle.gpio_inputs)})"
            )
        level_bool = bool(level)
        handle.gpio_inputs[pin] = level_bool
        self._send_msg(handle, {"type": "set_gpio", "pin": pin, "level": level_bool})

    def set_adc(
        self,
        board: str,
        adc: str,
        channel: int,
        *,
        counts: int | None = None,
        volts: float | None = None,
        vref: float = 3.3,
    ) -> None:
        handle = self._board(board)
        info = handle.adcs.get(adc)
        if info is None:
            raise KeyError(
                f"Board '{board}' has no ADC '{adc}' (known: {sorted(handle.adcs)})"
            )
        if not (0 <= channel < info.channels):
            raise ValueError(
                f"ADC '{board}.{adc}' channel {channel} out of range [0, {info.channels})"
            )
        if (counts is None) == (volts is None):
            raise ValueError("Specify exactly one of counts or volts")
        msg: dict[str, Any] = {"type": "set_adc", "adc": adc, "channel": int(channel)}
        if volts is not None:
            if not (vref > 0.0):
                raise ValueError("vref must be positive")
            msg["volts"] = float(volts)
            msg["vref"] = float(vref)
        else:
            if not (0 <= int(counts) <= info.full_scale):
                raise ValueError(
                    f"ADC counts {counts} out of range [0, {info.full_scale}]"
                )
            msg["counts"] = int(counts)
        self._send_msg(handle, msg)

    def set_adc_alive(self, board: str, adc: str, alive: bool) -> None:
        handle = self._board(board)
        if adc not in handle.adcs:
            raise KeyError(
                f"Board '{board}' has no ADC '{adc}' (known: {sorted(handle.adcs)})"
            )
        self._send_msg(
            handle, {"type": "set_adc_alive", "adc": adc, "alive": bool(alive)}
        )

    def gpio(self, board: str, pin: str) -> bool:
        handle = self._board(board)
        if pin in handle.gpio_outputs:
            return handle.gpio_outputs[pin]
        if pin in handle.gpio_inputs:
            return handle.gpio_inputs[pin]
        raise KeyError(f"Board '{board}' has no GPIO pin '{pin}'")

    def step(self, dt_ms: int = 1) -> list[CanFrame]:
        """Advances every board by dt_ms in 1 ms lockstep ticks."""
        if dt_ms < 0:
            raise ValueError("dt_ms must be non-negative")
        emitted: list[CanFrame] = []
        for _ in range(dt_ms):
            tick_frames: list[CanFrame] = []
            for handle in self._boards.values():
                self._send_msg(handle, {"type": "step", "dt_ms": 1})
            for handle in self._boards.values():
                while True:
                    msg = self._read_msg(handle.reader, handle.name)
                    msg_type = msg.get("type")
                    if msg_type == "can_tx":
                        frame = CanFrame(
                            bus=msg["bus"],
                            can_id=int(msg["id"]),
                            data=bytes.fromhex(msg["data"]),
                            extended=bool(msg.get("ext", False)),
                            fd=bool(msg.get("fd", False)),
                            bitrate_switch=bool(msg.get("brs", False)),
                            sender=handle.name,
                            time_ms=self.time_ms,
                        )
                        tick_frames.append(frame)
                    elif msg_type == "gpio":
                        pin = msg["pin"]
                        level = bool(msg["level"])
                        handle.gpio_outputs[pin] = level
                        self.gpio_log.append(
                            GpioEvent(
                                board=handle.name,
                                pin=pin,
                                level=level,
                                time_ms=self.time_ms,
                            )
                        )
                    elif msg_type == "step_done":
                        handle.time_ms = int(msg["time_ms"])
                        break
                    elif msg_type == "error":
                        raise RuntimeError(
                            f"Board '{handle.name}' reported error: {msg.get('message')}"
                        )
                    else:
                        raise RuntimeError(
                            f"Board '{handle.name}' sent unknown message: {msg}"
                        )
            self.time_ms += 1
            for frame in tick_frames:
                surviving = self._route_frame(frame, exclude=frame.sender)
                if surviving is not None:
                    emitted.append(surviving)
        return emitted

    def run_until(
        self,
        predicate: Callable[[], bool],
        *,
        timeout_ms: int,
        step_ms: int = 1,
    ) -> bool:
        """Steps up to timeout_ms until predicate returns True."""
        if predicate():
            return True
        elapsed = 0
        while elapsed < timeout_ms:
            dt = min(step_ms, timeout_ms - elapsed)
            self.step(dt)
            elapsed += dt
            if predicate():
                return True
        return False

    def frames(
        self,
        *,
        bus: str | None = None,
        can_id: int | None = None,
        message_name: str | None = None,
        sender: str | None = None,
        since_index: int = 0,
    ) -> list[CanFrame]:
        expected_ids: set[int] | None = None
        if message_name is not None:
            if self.codec is None:
                raise RuntimeError("SilHarness was created without a CanCodec")
            info = self.codec.message_info(message_name)
            bus = bus or info.bus
            qty = max(1, info.quantity)
            expected_ids = {info.can_id + i for i in range(qty)}
        out: list[CanFrame] = []
        for frame in self.can_log[since_index:]:
            if bus is not None and frame.bus != bus:
                continue
            if can_id is not None and frame.can_id != can_id:
                continue
            if expected_ids is not None and frame.can_id not in expected_ids:
                continue
            if sender is not None and frame.sender != sender:
                continue
            out.append(frame)
        return out

    def last_can(  # unused-ok: pre-existing when the slop gate went on
        self,
        *,
        bus: str | None = None,
        can_id: int | None = None,
        message_name: str | None = None,
        sender: str | None = None,
        since_index: int = 0,
    ) -> CanFrame | None:
        matched = self.frames(
            bus=bus,
            can_id=can_id,
            message_name=message_name,
            sender=sender,
            since_index=since_index,
        )
        return matched[-1] if matched else None

    def wait_for_can(
        self,
        bus: str | None = None,
        can_id: int | None = None,
        *,
        message_name: str | None = None,
        sender: str | None = None,
        predicate: Callable[[CanFrame], bool] | None = None,
        timeout_ms: int = 100,
        since_index: int | None = None,
    ) -> CanFrame:
        """Waits for a matching CAN frame, defaulting to frames after this call."""
        expected_ids: set[int] | None = None
        if message_name is not None:
            if self.codec is None:
                raise RuntimeError("SilHarness was created without a CanCodec")
            info = self.codec.message_info(message_name)
            bus = bus or info.bus
            qty = max(1, info.quantity)
            expected_ids = {info.can_id + i for i in range(qty)}

        cursor = len(self.can_log) if since_index is None else since_index

        def find() -> CanFrame | None:
            nonlocal cursor
            while cursor < len(self.can_log):
                frame = self.can_log[cursor]
                cursor += 1
                if bus is not None and frame.bus != bus:
                    continue
                if can_id is not None and frame.can_id != can_id:
                    continue
                if expected_ids is not None and frame.can_id not in expected_ids:
                    continue
                if sender is not None and frame.sender != sender:
                    continue
                if predicate is not None and not predicate(frame):
                    continue
                return frame
            return None

        hit = find()
        if hit is not None:
            return hit
        elapsed = 0
        while elapsed < timeout_ms:
            self.step(1)
            elapsed += 1
            hit = find()
            if hit is not None:
                return hit

        recent = self.can_log[-10:]
        summary = ", ".join(
            f"{f.bus}:0x{f.can_id:X}({f.sender})@{f.time_ms}ms" for f in recent
        )
        raise AssertionError(
            f"Timed out after {timeout_ms} ms waiting for CAN "
            f"(bus={bus!r}, id={can_id!r}, message={message_name!r}, sender={sender!r}). "
            f"Recent frames: [{summary}]"
        )

    def wait_for_gpio(
        self,
        board: str,
        pin: str,
        level: bool,
        *,
        timeout_ms: int = 100,
    ) -> bool:
        """Waits until a board's GPIO pin matches level."""
        want = bool(level)
        if self.gpio(board, pin) == want:
            return True
        if self.run_until(lambda: self.gpio(board, pin) == want, timeout_ms=timeout_ms):
            return True
        recent = [e for e in self.gpio_log if e.board == board and e.pin == pin][-10:]
        raise AssertionError(
            f"Timed out after {timeout_ms} ms waiting for {board}.{pin} == {want} "
            f"(current={self.gpio(board, pin)}, history={recent})"
        )

    def close(self, *, raise_on_exit_error: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        errors: list[str] = []
        for handle in self._boards.values():
            if handle._closed:
                continue
            handle._closed = True
            try:
                if handle.proc.poll() is None:
                    try:
                        self._send_msg(handle, {"type": "shutdown"})
                    except OSError:
                        pass
            finally:
                handle.reader.close()
                handle.sock.close()
            try:
                code = handle.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                handle.proc.terminate()
                try:
                    code = handle.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    handle.proc.kill()
                    code = handle.proc.wait(timeout=2)
            stdout = handle.proc.stdout.read() if handle.proc.stdout else ""
            stderr = handle.proc.stderr.read() if handle.proc.stderr else ""
            if handle.proc.stdout:
                handle.proc.stdout.close()
            if handle.proc.stderr:
                handle.proc.stderr.close()
            if code != 0:
                errors.append(
                    f"Board '{handle.name}' exited with code {code}\n"
                    f"stdout:\n{stdout}\nstderr:\n{stderr}"
                )
        self._server.close()
        if raise_on_exit_error and errors:
            raise RuntimeError("\n".join(errors))

    def _board(self, name: str) -> BoardHandle:
        try:
            return self._boards[name]
        except KeyError as err:
            raise KeyError(
                f"Unknown board '{name}' (connected: {sorted(self._boards)})"
            ) from err

    def _route_frame(
        self, frame: CanFrame, *, exclude: str | None
    ) -> CanFrame | None:
        current: CanFrame | None = frame
        for hook in self._hooks:
            if current is None:
                break
            current = hook(current)
        if current is None:
            return None
        self.can_log.append(current)
        wire = {
            "type": "can_rx",
            "bus": current.bus,
            "id": current.can_id,
            "ext": current.extended,
            "fd": current.fd,
            "brs": current.bitrate_switch,
            "data": current.data.hex(),
        }
        for name, handle in self._boards.items():
            if name == exclude or current.bus not in handle.buses:
                continue
            self._send_msg(handle, wire)
        return current

    def _send_msg(self, handle: BoardHandle, payload: dict[str, Any]) -> None:
        encoded = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        handle.sock.sendall(encoded)

    def _read_msg(self, reader: TextIO, board_name: str) -> dict[str, Any]:
        line = reader.readline()
        if not line:
            handle = self._boards.get(board_name)
            detail = ""
            if handle is not None and handle.proc.poll() is not None:
                stderr = handle.proc.stderr.read() if handle.proc.stderr else ""
                detail = f" (exit={handle.proc.returncode}, stderr={stderr!r})"
            raise RuntimeError(f"Board '{board_name}' closed connection unexpectedly{detail}")
        return json.loads(line)
