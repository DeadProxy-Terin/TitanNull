"""
TitanNull File & Buffer I/O Node
Reads text, JSON, or binary files from disk into the graph, or persists any
upstream DataEnvelope payload cleanly to a target filesystem path.
"""

from pathlib import Path
from typing import Any
import asyncio
import json

from engine.bus import DataEnvelope
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec


class FileIONode(BaseNode):
    metadata = NodeMetadata(
        node_type="file_io",
        title="File I/O",
        category="Scope & Input",
        description="Reads or writes local text, JSON, or binary files.",
        color="#6b7c93",
        inputs=[
            PortSpec(
                name="in_data",
                media_type="any",
                required=False,
                description="Upstream payload used when operation is write_upstream",
            ),
        ],
        outputs=[
            PortSpec(name="data", media_type="any", description="File contents or write receipt"),
            PortSpec(name="info", media_type="json", description="File path & byte size metadata"),
        ],
        params=[
            ParamSpec(
                name="operation",
                label="Operation",
                field_type="select",
                default="read_text",
                options=["read_text", "read_json", "read_binary", "write_upstream"],
                group="value",
            ),
            ParamSpec(
                name="file_path",
                label="File Path",
                field_type="string",
                default="",
                placeholder="/path/to/file.txt or report.json",
                group="value",
            ),
            ParamSpec(
                name="encoding",
                label="Text Encoding",
                field_type="select",
                default="utf-8",
                options=["utf-8", "latin-1", "ascii"],
                group="config",
            ),
            ParamSpec(
                name="pretty_json",
                label="Pretty Print JSON Output",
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
        op = str(params.get("operation", "read_text"))
        raw_path = str(params.get("file_path", "")).strip()
        if not raw_path:
            raise ValueError("FileIONode requires a valid file_path.")

        path = Path(raw_path).expanduser().resolve()
        encoding = str(params.get("encoding", "utf-8"))

        if op == "write_upstream":
            upstream = inputs.get("in_data")
            if upstream is None:
                raise ValueError("write_upstream requires an input connected to 'in_data'.")

            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(upstream.payload, (bytes, bytearray)):
                raw = bytes(upstream.payload)
                await asyncio.to_thread(path.write_bytes, raw)
                size = len(raw)
            elif isinstance(upstream.payload, (dict, list)):
                indent = 2 if bool(params.get("pretty_json", True)) else None
                text = json.dumps(upstream.payload, indent=indent, default=str)
                await asyncio.to_thread(path.write_text, text, encoding=encoding)
                size = len(text.encode(encoding))
            else:
                text = str(upstream.payload)
                await asyncio.to_thread(path.write_text, text, encoding=encoding)
                size = len(text.encode(encoding))

            await ctx.log(f"Wrote {size} bytes -> {path}")
            return {
                "data": DataEnvelope(
                    run_id=ctx.run_id,
                    node_id=ctx.node_id,
                    port="data",
                    media_type="json",
                    payload={"written": True, "path": str(path), "bytes": size},
                ),
                "info": DataEnvelope(
                    run_id=ctx.run_id,
                    node_id=ctx.node_id,
                    port="info",
                    media_type="json",
                    payload={"path": str(path), "bytes": size},
                ),
            }

        if not path.is_file():
            raise FileNotFoundError(f"File not found: {path}")

        if op == "read_binary":
            content: Any = await asyncio.to_thread(path.read_bytes)
            mtype = "binary"
            size = len(content)
        elif op == "read_json":
            text = await asyncio.to_thread(path.read_text, encoding=encoding)
            content = json.loads(text)
            mtype = "json"
            size = len(text.encode(encoding))
        else:
            content = await asyncio.to_thread(path.read_text, encoding=encoding)
            mtype = "text"
            size = len(content.encode(encoding))

        await ctx.log(f"Read {path.name} ({size} bytes)")
        return {
            "data": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="data",
                media_type=mtype,
                payload=content,
                filename=path.name,
            ),
            "info": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="info",
                media_type="json",
                payload={"path": str(path), "filename": path.name, "bytes": size, "media_type": mtype},
            ),
        }