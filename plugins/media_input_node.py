"""
TitanNull Media Input Node
Loads local audio, video, image, or binary media files onto the SharedBus,
auto-detects media type, and probes stream metadata via ffprobe or stdlib wave.
"""

from pathlib import Path
from typing import Any
import asyncio
import io
import json
import shutil
import wave

from engine.bus import DataEnvelope
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec

AUDIO_EXTS = {".wav", ".mp3", ".ogg", ".flac", ".aac", ".m4a"}
VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".ts"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}


class MediaInputNode(BaseNode):
    metadata = NodeMetadata(
        node_type="media_input",
        title="Media Input",
        category="Media & Streams",
        description="Reads local audio, video, or image files into the node graph.",
        color="#4f9d8a",
        inputs=[],
        outputs=[
            PortSpec(name="media", media_type="any", description="Media payload bytes"),
            PortSpec(name="info", media_type="json", description="Media metadata & probe info"),
        ],
        params=[
            ParamSpec(
                name="file_path",
                label="Media File Path",
                field_type="string",
                default="",
                placeholder="/path/to/audio.wav or video.mp4",
                group="value",
            ),
            ParamSpec(
                name="media_kind",
                label="Media Type Override",
                field_type="select",
                default="auto",
                options=["auto", "audio", "video", "image", "binary"],
                group="config",
            ),
            ParamSpec(
                name="probe_metadata",
                label="Run Metadata Probe (ffprobe/wave)",
                field_type="bool",
                default=True,
                group="config",
            ),
        ],
    )

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        raw_path = str(params.get("file_path", "")).strip()
        if not raw_path:
            raise ValueError("MediaInputNode requires a valid file_path.")

        path = Path(raw_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Media file not found: {path}")

        raw_bytes = await asyncio.to_thread(path.read_bytes)
        ext = path.suffix.lower()

        kind = str(params.get("media_kind", "auto"))
        if kind == "auto":
            if ext in AUDIO_EXTS:
                kind = "audio"
            elif ext in VIDEO_EXTS:
                kind = "video"
            elif ext in IMAGE_EXTS:
                kind = "image"
            else:
                kind = "binary"

        meta_info: dict[str, Any] = {
            "filename": path.name,
            "path": str(path),
            "size_bytes": len(raw_bytes),
            "media_type": kind,
            "extension": ext,
        }

        if bool(params.get("probe_metadata", True)):
            if ext == ".wav":
                try:
                    with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
                        meta_info["wav"] = {
                            "channels": wf.getnchannels(),
                            "sample_width_bytes": wf.getsampwidth(),
                            "sample_rate": wf.getframerate(),
                            "frames": wf.getnframes(),
                            "duration_sec": round(wf.getnframes() / max(1, wf.getframerate()), 3),
                        }
                except Exception:
                    pass
            elif shutil.which("ffprobe"):
                proc = await asyncio.create_subprocess_exec(
                    "ffprobe",
                    "-v", "quiet",
                    "-print_format", "json",
                    "-show_format",
                    "-show_streams",
                    str(path),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                out_b, _ = await proc.communicate()
                if proc.returncode == 0 and out_b:
                    try:
                        meta_info["ffprobe"] = json.loads(out_b.decode("utf-8", errors="replace"))
                    except json.JSONDecodeError:
                        pass

        await ctx.log(f"Loaded {kind} '{path.name}' ({len(raw_bytes)} bytes)")
        return {
            "media": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="media",
                media_type=kind,
                payload=raw_bytes,
                filename=path.name,
            ),
            "info": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="info",
                media_type="json",
                payload=meta_info,
            ),
        }