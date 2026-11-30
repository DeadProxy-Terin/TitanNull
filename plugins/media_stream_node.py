"""
Titan(0) Media Stream Node
Captures bounded chunks from HTTP/RTSP/media streams or transcodes upstream
media envelopes via FFmpeg into streamable buffers with redirect ScopeGuard.
"""

from pathlib import Path
from typing import Any
from urllib.error import URLError
import asyncio
import shutil
import ssl
import tempfile
import urllib.request

from engine.bus import DataEnvelope
from engine.scope_guard import ScopeGuard, ScopeViolationError, build_scoped_opener
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec


class MediaStreamNode(BaseNode):
    metadata = NodeMetadata(
        node_type="media_stream",
        title="Media Stream",
        category="Media & Streams",
        description="Captures HTTP/RTSP streams or transcodes upstream media via FFmpeg.",
        color="#5b8ec9",
        inputs=[
            PortSpec(
                name="media_in",
                media_type="any",
                required=False,
                description="Optional upstream media bytes for FFmpeg transcode mode",
            ),
        ],
        outputs=[
            PortSpec(name="stream_out", media_type="media-stream", description="Captured stream bytes"),
            PortSpec(name="meta", media_type="json", description="Stream capture summary"),
        ],
        params=[
            ParamSpec(
                name="mode",
                label="Stream Mode",
                field_type="select",
                default="http_chunk_capture",
                options=["http_chunk_capture", "ffmpeg_capture", "ffmpeg_transcode_in"],
                group="value",
            ),
            ParamSpec(
                name="source_url",
                label="Stream URL / Input Source",
                field_type="string",
                default="",
                placeholder="http://..., rtsp://..., or /path/to/media",
                group="value",
            ),
            ParamSpec(
                name="output_format",
                label="Container Format",
                field_type="select",
                default="ts",
                options=["ts", "mp4", "webm", "wav", "mp3"],
                group="config",
            ),
            ParamSpec(
                name="duration_sec",
                label="Capture Limit (sec)",
                field_type="int",
                default=5,
                group="config",
            ),
            ParamSpec(
                name="max_bytes_kb",
                label="Max Stream Buffer (KB)",
                field_type="int",
                default=2048,
                group="config",
            ),
            ParamSpec(
                name="enforce_scope",
                label="Enforce ScopeGuard on Source URL",
                field_type="bool",
                default=True,
                group="config",
            ),
        ],
        requires_scope_check=True,
    )

    def extract_targets(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
    ) -> list[str]:
        if not bool(params.get("enforce_scope", True)):
            return []
        mode = str(params.get("mode", "http_chunk_capture"))
        src = str(params.get("source_url", "")).strip()
        if mode in ("http_chunk_capture", "ffmpeg_capture") and "://" in src:
            return [src]
        return []

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        mode = str(params.get("mode", "http_chunk_capture"))
        src = str(params.get("source_url", "")).strip()
        fmt = str(params.get("output_format", "ts")).strip()
        duration = max(1, min(int(params.get("duration_sec", 5)), 120))
        max_bytes = max(16, min(int(params.get("max_bytes_kb", 2048)), 65536)) * 1024
        enforce_scope = bool(params.get("enforce_scope", True))

        if mode in ("http_chunk_capture", "ffmpeg_capture") and not src:
            raise ValueError(f"MediaStreamNode ({mode}) requires a source_url.")

        if enforce_scope and "://" in src:
            ctx.scope_guard.validate_target(src)

        if mode == "http_chunk_capture":
            guard = ctx.scope_guard if enforce_scope else None
            stream_bytes = await asyncio.to_thread(
                self._capture_http_chunks, src, max_bytes, duration, guard
            )
            ext = Path(src.split("?")[0]).suffix.lstrip(".") or fmt
        elif mode == "ffmpeg_capture":
            stream_bytes = await self._ffmpeg_capture(src, fmt, duration, max_bytes)
            ext = fmt
        else:
            upstream = inputs.get("media_in")
            if not upstream or not isinstance(upstream.payload, (bytes, bytearray)):
                raise ValueError("ffmpeg_transcode_in requires raw bytes connected to 'media_in'.")
            stream_bytes = await self._ffmpeg_transcode(bytes(upstream.payload), fmt)
            ext = fmt

        out_media_type = "audio" if ext in ("wav", "mp3", "ogg") else ("video" if ext in ("mp4", "webm") else "media-stream")
        fname = f"stream.{ext}"
        await ctx.log(f"Stream ready ({fname}, {len(stream_bytes)} bytes)")

        return {
            "stream_out": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="stream_out",
                media_type=out_media_type,
                payload=stream_bytes,
                filename=fname,
            ),
            "meta": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="meta",
                media_type="json",
                payload={"mode": mode, "format": ext, "bytes": len(stream_bytes)},
            ),
        }

    @staticmethod
    def _capture_http_chunks(
        url: str,
        max_bytes: int,
        timeout_sec: int,
        scope_guard: ScopeGuard | None,
    ) -> bytes:
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE
        opener = build_scoped_opener(scope_guard, ssl_ctx)

        req = urllib.request.Request(url, headers={"User-Agent": "TitanNull-Stream/1.0"})
        chunks = bytearray()
        try:
            with opener.open(req, timeout=timeout_sec) as resp:
                while len(chunks) < max_bytes:
                    part = resp.read(min(16384, max_bytes - len(chunks)))
                    if not part:
                        break
                    chunks.extend(part)
        except ScopeViolationError:
            raise
        except URLError as err:
            if not chunks:
                raise RuntimeError(f"HTTP stream capture failed: {err}") from err
        return bytes(chunks)

    @staticmethod
    async def _ffmpeg_capture(source: str, fmt: str, duration: int, max_bytes: int) -> bytes:
        if shutil.which("ffmpeg") is None:
            raise FileNotFoundError("ffmpeg binary not found. Install via: sudo apt install -y ffmpeg")

        cmd = ["ffmpeg", "-y", "-t", str(duration), "-i", source]
        if fmt == "mp4":
            cmd.extend(["-movflags", "frag_keyframe+empty_moov"])
        cmd.extend(["-f", fmt, "pipe:1"])

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, stderr_b = await proc.communicate()
        if proc.returncode != 0 and not stdout_b:
            raise RuntimeError(stderr_b.decode("utf-8", errors="replace").strip())
        return stdout_b[:max_bytes]

    @staticmethod
    async def _ffmpeg_transcode(raw_bytes: bytes, fmt: str) -> bytes:
        if shutil.which("ffmpeg") is None:
            raise FileNotFoundError("ffmpeg binary not found. Install via: sudo apt install -y ffmpeg")

        with tempfile.TemporaryDirectory(prefix="titan_ff_") as tmpdir:
            in_path = Path(tmpdir) / "input.bin"
            out_path = Path(tmpdir) / f"output.{fmt}"
            in_path.write_bytes(raw_bytes)

            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-y", "-i", str(in_path), str(out_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr_b = await proc.communicate()
            if proc.returncode != 0 or not out_path.exists():
                raise RuntimeError(stderr_b.decode("utf-8", errors="replace").strip())
            return out_path.read_bytes()