"""
TitanNull Native Core IPC Client
Manages the lifecycle of the Clang C++20 daemon (bin/titannull-core) and
exchanges null-byte-safe binary frames over the local Unix domain socket.
"""

from collections import deque
from enum import IntEnum
from pathlib import Path
from typing import Awaitable, Callable
import asyncio
import contextlib
import logging
import struct

from engine.config import settings

logger = logging.getLogger("titannull.core_client")

# Matches FrameHeader & ResizePayload in core/include/titan_types.hpp
HEADER_STRUCT = struct.Struct("!BBHI")
RESIZE_STRUCT = struct.Struct("!HH")
MAX_FRAME_PAYLOAD = 1024 * 1024


class Opcode(IntEnum):
    SPAWN_PTY = 0x01
    PTY_SPAWNED = 0x02
    PTY_INPUT = 0x03
    PTY_OUTPUT = 0x04
    PTY_RESIZE = 0x05
    PTY_CLOSE = 0x06
    PING = 0x07
    PONG = 0x08
    ERROR = 0xFF


OutputCallback = Callable[[int, bytes], Awaitable[None]]
CloseCallback = Callable[[int, int], Awaitable[None]]
ErrorCallback = Callable[[int, str], Awaitable[None]]


class CoreClient:
    """Async Unix domain socket client for communicating with titannull-core."""

    def __init__(
        self,
        socket_path: str | None = None,
        core_binary: Path | None = None,
    ) -> None:
        self.socket_path = socket_path or settings.core_socket_path
        self.core_binary = core_binary or settings.core_binary

        self._process: asyncio.subprocess.Process | None = None
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._reader_task: asyncio.Task[None] | None = None

        self._write_lock = asyncio.Lock()
        self._spawn_lock = asyncio.Lock()
        self._pending_spawns: deque[asyncio.Future[tuple[int, int]]] = deque()
        self._pending_pings: deque[asyncio.Future[bool]] = deque()

        self.on_pty_output: OutputCallback | None = None
        self.on_pty_close: CloseCallback | None = None
        self.on_error: ErrorCallback | None = None

    @property
    def is_connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def start(self) -> bool:
        """
        Connect to an existing titannull-core socket or spawn the native binary
        automatically if it is compiled and available.
        """
        if self.is_connected:
            return True

        if await self._try_connect():
            logger.info("Connected to existing titannull-core socket: %s", self.socket_path)
            return True

        if not self.core_binary.exists():
            logger.warning(
                "Native core binary missing at %s. Run 'make core' to enable live PTY.",
                self.core_binary,
            )
            return False

        logger.info("Starting native daemon: %s", self.core_binary)
        self._process = await asyncio.create_subprocess_exec(
            str(self.core_binary),
            "--socket",
            self.socket_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        # Wait briefly for the Unix socket file to become ready
        for _ in range(40):
            if self._process.returncode is not None:
                err = b""
                if self._process.stderr:
                    err = await self._process.stderr.read()
                logger.error("titannull-core exited prematurely: %s", err.decode(errors="replace"))
                return False

            if await self._try_connect():
                logger.info("Connected to titannull-core (PID %s)", self._process.pid)
                return True
            await asyncio.sleep(0.05)

        logger.error("Timed out waiting for titannull-core socket at %s", self.socket_path)
        return False

    async def _try_connect(self) -> bool:
        try:
            self._reader, self._writer = await asyncio.open_unix_connection(self.socket_path)
        except OSError:
            return False

        self._reader_task = asyncio.create_task(self._reader_loop(), name="titannull-core-rx")
        return True

    async def stop(self) -> None:
        """Disconnect IPC stream and terminate the managed core daemon if we spawned it."""
        if self._reader_task:
            self._reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reader_task
            self._reader_task = None

        if self._writer:
            self._writer.close()
            with contextlib.suppress(OSError):
                await self._writer.wait_closed()
            self._writer = None
            self._reader = None

        self._fail_pending(ConnectionAbortedError("CoreClient stopped."))

        if self._process and self._process.returncode is None:
            self._process.terminate()
            try:
                await asyncio.wait_for(self._process.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                self._process.kill()
                await self._process.wait()
        self._process = None

    async def ping(self, timeout: float = 2.0) -> bool:
        """Send an IPC PING probe and wait for PONG."""
        if not self.is_connected:
            return False
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[bool] = loop.create_future()
        self._pending_pings.append(fut)
        try:
            await self._send_frame(Opcode.PING, 0, b"")
            return await asyncio.wait_for(fut, timeout=timeout)
        except (asyncio.TimeoutError, OSError):
            if fut in self._pending_pings:
                self._pending_pings.remove(fut)
            return False

    async def spawn_pty(
        self,
        cols: int = 80,
        rows: int = 24,
        shell: str | None = None,
        timeout: float = 3.0,
    ) -> tuple[int, int]:
        """Request a new interactive PTY session; returns (session_id, child_pid)."""
        if not self.is_connected:
            started = await self.start()
            if not started:
                raise RuntimeError("Native core daemon is not available. Run 'make core' first.")

        shell_bytes = (shell or settings.default_shell).encode("utf-8")
        payload = RESIZE_STRUCT.pack(max(1, cols), max(1, rows)) + shell_bytes

        async with self._spawn_lock:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[tuple[int, int]] = loop.create_future()
            self._pending_spawns.append(fut)
            try:
                await self._send_frame(Opcode.SPAWN_PTY, 0, payload)
                return await asyncio.wait_for(fut, timeout=timeout)
            except Exception:
                if fut in self._pending_spawns:
                    self._pending_spawns.remove(fut)
                raise

    async def send_pty_input(self, session_id: int, data: bytes) -> None:
        """Forward raw terminal input bytes into an active PTY session."""
        if not self.is_connected:
            raise RuntimeError("CoreClient is disconnected.")
        for offset in range(0, len(data), MAX_FRAME_PAYLOAD):
            chunk = data[offset : offset + MAX_FRAME_PAYLOAD]
            await self._send_frame(Opcode.PTY_INPUT, session_id, chunk)

    async def resize_pty(self, session_id: int, cols: int, rows: int) -> None:
        """Update terminal window dimensions on an active PTY session."""
        if not self.is_connected:
            return
        payload = RESIZE_STRUCT.pack(max(1, cols), max(1, rows))
        await self._send_frame(Opcode.PTY_RESIZE, session_id, payload)

    async def close_pty(self, session_id: int) -> None:
        """Terminate an active PTY session."""
        if not self.is_connected:
            return
        await self._send_frame(Opcode.PTY_CLOSE, session_id, b"")

    async def _send_frame(self, opcode: Opcode, session_id: int, payload: bytes) -> None:
        if not self._writer or self._writer.is_closing():
            raise ConnectionError("IPC socket is not connected.")
        if len(payload) > MAX_FRAME_PAYLOAD:
            raise ValueError(f"Payload length {len(payload)} exceeds MAX_FRAME_PAYLOAD.")

        header = HEADER_STRUCT.pack(int(opcode), 0, session_id, len(payload))
        async with self._write_lock:
            self._writer.write(header + payload)
            await self._writer.drain()

    async def _reader_loop(self) -> None:
        assert self._reader is not None
        try:
            while True:
                raw_hdr = await self._reader.readexactly(HEADER_STRUCT.size)
                opcode_val, _flags, session_id, payload_len = HEADER_STRUCT.unpack(raw_hdr)
                if payload_len > MAX_FRAME_PAYLOAD:
                    raise ValueError(f"Received oversized IPC frame: {payload_len} bytes")

                payload = await self._reader.readexactly(payload_len) if payload_len > 0 else b""
                await self._dispatch_frame(opcode_val, session_id, payload)
        except asyncio.IncompleteReadError:
            logger.info("titannull-core IPC stream closed.")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Unexpected error in CoreClient reader loop: %s", exc)
        finally:
            self._writer = None
            self._reader = None
            self._fail_pending(ConnectionError("IPC connection to titannull-core lost."))

    async def _dispatch_frame(self, opcode_val: int, session_id: int, payload: bytes) -> None:
        try:
            op = Opcode(opcode_val)
        except ValueError:
            logger.warning("Ignored unknown IPC opcode: 0x%02x", opcode_val)
            return

        if op == Opcode.PTY_SPAWNED:
            pid = int(payload.decode("utf-8", errors="replace") or "0")
            if self._pending_spawns:
                fut = self._pending_spawns.popleft()
                if not fut.done():
                    fut.set_result((session_id, pid))

        elif op == Opcode.PONG:
            if self._pending_pings:
                fut = self._pending_pings.popleft()
                if not fut.done():
                    fut.set_result(True)

        elif op == Opcode.PTY_OUTPUT:
            if self.on_pty_output:
                await self.on_pty_output(session_id, payload)

        elif op == Opcode.PTY_CLOSE:
            exit_code = 0
            if payload:
                with contextlib.suppress(ValueError):
                    exit_code = int(payload.decode("utf-8", errors="replace"))
            if self.on_pty_close:
                await self.on_pty_close(session_id, exit_code)

        elif op == Opcode.ERROR:
            msg = payload.decode("utf-8", errors="replace")
            if session_id == 0 and self._pending_spawns:
                fut = self._pending_spawns.popleft()
                if not fut.done():
                    fut.set_exception(RuntimeError(msg))
            if self.on_error:
                await self.on_error(session_id, msg)

    def _fail_pending(self, exc: Exception) -> None:
        while self._pending_spawns:
            fut = self._pending_spawns.popleft()
            if not fut.done():
                fut.set_exception(exc)
        while self._pending_pings:
            fut = self._pending_pings.popleft()
            if not fut.done():
                fut.set_result(False)