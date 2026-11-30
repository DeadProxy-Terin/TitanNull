"""
TitanNull Universal Python Tool Engine Node
Executes arbitrary Python scripts or async def run(inputs, ctx) pipelines using
any package installed in .venv, with full support for custom I/O sockets.
"""

from contextlib import redirect_stdout
from typing import Any
import asyncio
import importlib
import inspect
import io
import json
import os
import re
import sys

from engine.bus import DataEnvelope
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec

DEFAULT_PYTHON_TOOL = """# Available variables:
#   inputs  : dict of connected input DataEnvelopes (including custom ports!)
#   payload : shortcut to first connected input's payload
#   ctx     : ExecutionContext (await ctx.log(...) inside async def run)
#   emit(port_name, data, media_type=None) : emit to default or custom outputs
#
# Write top-level Python OR `async def run(inputs, ctx):`.

import platform, sys

result = {
    "python": sys.version.split()[0],
    "platform": platform.platform(),
    "payload": payload,
}
"""

DEFAULT_OUTPUT_TYPES = {
    "out_json": "json",
    "out_text": "text",
    "out_pcap": "pcap-stream",
    "out_binary": "binary",
}

RESERVED_NS_KEYS = {
    "__builtins__",
    "inputs",
    "in_a",
    "in_b",
    "payload",
    "ctx",
    "emit",
    "result",
    "json",
    "re",
    "os",
    "sys",
    "asyncio",
}


class PythonToolNode(BaseNode):
    metadata = NodeMetadata(
        node_type="python_tool",
        title="Python Tool Engine",
        category="Universal Tools",
        description="Full-power Python script/async node supporting any .venv library & custom I/O.",
        color="#c99a49",
        inputs=[
            PortSpec(name="in_a", media_type="any", required=False, description="Primary input"),
            PortSpec(name="in_b", media_type="any", required=False, description="Secondary input"),
        ],
        outputs=[
            PortSpec(name="out_json", media_type="json", description="Structured JSON output"),
            PortSpec(name="out_text", media_type="text", description="Text / log output"),
            PortSpec(name="out_pcap", media_type="pcap-stream", description="Raw libpcap stream"),
            PortSpec(name="out_binary", media_type="binary", description="Raw binary payload"),
        ],
        params=[
            ParamSpec(
                name="script",
                label="Python Code (Sync or async def run)",
                field_type="code",
                default=DEFAULT_PYTHON_TOOL,
                group="script",
            ),
            ParamSpec(
                name="scope_targets",
                label="ScopeGuard Targets (Optional, comma-separated)",
                field_type="string",
                default="",
                placeholder="e.g. 127.0.0.1, 192.168.1.10",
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
        raw = str(params.get("scope_targets", "")).strip()
        if not raw:
            return []
        return [t.strip() for t in raw.split(",") if t.strip()]

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        script_src = str(params.get("script") or DEFAULT_PYTHON_TOOL)
        importlib.invalidate_caches()

        # Use custom I/O port map attached by GraphRunner when Use Custom I/O is enabled
        out_port_types: dict[str, str] = getattr(ctx, "output_specs", None) or dict(DEFAULT_OUTPUT_TYPES)
        emitted: dict[str, tuple[str, Any]] = {}

        def _infer_media_type(data: Any) -> str:
            if isinstance(data, (bytes, bytearray)):
                return "binary"
            if isinstance(data, str):
                return "text"
            return "json"

        def emit(port_name: str, data: Any, media_type: str | None = None) -> None:
            declared = out_port_types.get(port_name)
            if media_type:
                mtype = media_type
            elif declared and declared != "any":
                mtype = declared
            else:
                mtype = _infer_media_type(data)
            emitted[port_name] = (mtype, data)

        first_env = inputs.get("in_a") or next(iter(inputs.values()), None)
        namespace: dict[str, Any] = {
            "__builtins__": __builtins__,
            "inputs": inputs,
            "in_a": inputs.get("in_a"),
            "in_b": inputs.get("in_b"),
            "payload": first_env.payload if first_env else None,
            "ctx": ctx,
            "emit": emit,
            "result": None,
            "json": json,
            "re": re,
            "os": os,
            "sys": sys,
            "asyncio": asyncio,
        }

        # Expose every custom-named input port payload directly as a convenience variable
        for port_name, env in inputs.items():
            if port_name.isidentifier() and port_name not in RESERVED_NS_KEYS:
                namespace[port_name] = env.payload

        compiled = compile(script_src, f"<titan_python_tool:{ctx.node_id}>", "exec")

        def _exec_top_level() -> str:
            buf = io.StringIO()
            with redirect_stdout(buf):
                exec(compiled, namespace, namespace)
            return buf.getvalue()

        printed = await asyncio.to_thread(_exec_top_level)
        if printed.strip():
            for line in printed.strip().splitlines():
                await ctx.log(f"[stdout] {line}")

        run_fn = namespace.get("run")
        ret_val = None
        if callable(run_fn):
            if inspect.iscoroutinefunction(run_fn):
                ret_val = await run_fn(inputs, ctx)
            else:
                ret_val = await asyncio.to_thread(run_fn, inputs, ctx)

        final_val = ret_val if ret_val is not None else namespace.get("result")

        if isinstance(final_val, dict) and any(k in out_port_types for k in final_val):
            for port_name, val in final_val.items():
                if port_name in out_port_types and val is not None:
                    emit(port_name, val)
        elif final_val is not None and not emitted:
            # If user customized a single output port, route default result directly to it
            if len(out_port_types) == 1:
                only_port = next(iter(out_port_types.keys()))
                emit(only_port, final_val)
            elif isinstance(final_val, (bytes, bytearray)):
                emit("out_binary", bytes(final_val))
            elif isinstance(final_val, str):
                emit("out_text", final_val)
            else:
                emit("out_json", final_val)

        if not emitted:
            fallback_port = next(iter(out_port_types.keys()), "out_json")
            emit(fallback_port, {"status": "ok", "note": "No output emitted by script."})

        return {
            port_name: DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port=port_name,
                media_type=mtype,
                payload=data,
            )
            for port_name, (mtype, data) in emitted.items()
        }