"""
TitanNull Media Output & Preview Sink Node
Receives upstream audio, video, image, or stream bytes, optionally writes them
to a user-specified file path on disk, and publishes a browser-playable artifact.
"""

from pathlib import Path
from typing import Any
import asyncio

from engine.bus import DataEnvelope
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec


class MediaOutputNode(BaseNode):
    metadata = NodeMetadata(
        node_type="media_output",
        title="Media Output",
        category="Media & Streams",
        description="Saves or previews upstream audio, video, image, or media stream data.",
        color="#4f9d8a",
        inputs=[
            PortSpec(
                name="media_in",
                media_type="any",
                required=True,
                description="Audio, video, image, or stream envelope",
            ),
        ],
        outputs=[
            PortSpec(name="artifact", media_type="any", description="Materialized playable artifact"),
        ],
        params=[
            ParamSpec(
                name="save_path",
                label="Export File Path (Optional)",
                field_type="string",
                default="",
                placeholder="/tmp/output.wav (leave empty for bus preview only)",
                group="value",
            ),
            ParamSpec(
                name="filename_override",
                label="Filename Override (Optional)",
                field_type="string",
                default="",
                placeholder="e.g. render.mp4 or capture.wav",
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
        upstream = inputs.get("media_in")
        if upstream is None:
            raise ValueError("MediaOutputNode requires an input on 'media_in'.")

        raw_data = upstream.payload
        if isinstance(raw_data, str):
            raw_bytes = raw_data.encode("utf-8")
        elif isinstance(raw_data, (bytes, bytearray)):
            raw_bytes = bytes(raw_data)
        else:
            raw_bytes = str(raw_data).encode("utf-8")

        fname = str(params.get("filename_override", "")).strip() or upstream.filename
        save_path_str = str(params.get("save_path", "")).strip()

        if save_path_str:
            dest = Path(save_path_str).expanduser().resolve()
            dest.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(dest.write_bytes, raw_bytes)
            await ctx.log(f"Exported {len(raw_bytes)} bytes -> {dest}")
        else:
            await ctx.log(f"Staged {upstream.media_type} preview ({len(raw_bytes)} bytes)")

        return {
            "artifact": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="artifact",
                media_type=upstream.media_type,
                payload=raw_bytes,
                filename=fname,
            )
        }