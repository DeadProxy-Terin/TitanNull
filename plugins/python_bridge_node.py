"""
TitanNull Python Bridge Splice Node
Transforms or filters an upstream DataEnvelope payload using an inline Python
expression/snippet before passing structured JSON downstream.
"""

from contextlib import redirect_stdout
from typing import Any
import asyncio
import io
import json
import re

from engine.bus import DataEnvelope
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec

DEFAULT_BRIDGE_SCRIPT = """# Input variables:
#   payload : upstream DataEnvelope payload
#   envelope: full upstream DataEnvelope metadata
# Assign your final output to `result`.

if isinstance(payload, dict) and "hosts" in payload:
    open_services = []
    for host in payload["hosts"]:
        for port in host.get("ports", []):
            if port.get("state") == "open":
                open_services.append({
                    "address": host.get("address"),
                    "port": port.get("port"),
                    "service": port.get("service"),
                })
    result = {"open_count": len(open_services), "services": open_services}
else:
    result = payload
"""


class PythonBridgeNode(BaseNode):
    metadata = NodeMetadata(
        node_type="python_bridge",
        title="Python Bridge",
        category="Transform & Splice",
        description="Inline Python transform splice for filtering and reshaping bus envelopes.",
        color="#f59e0b",
        inputs=[
            PortSpec(name="in_data", media_type="any", required=True, description="Upstream envelope"),
        ],
        outputs=[
            PortSpec(name="out_data", media_type="json", description="Transformed JSON envelope"),
        ],
        params=[
            ParamSpec(
                name="script",
                label="Transform Script (Python)",
                field_type="code",
                default=DEFAULT_BRIDGE_SCRIPT,
            ),
        ],
        requires_scope_check=False,
    )

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        upstream = inputs.get("in_data")
        if upstream is None:
            raise ValueError("PythonBridgeNode requires an input connected to 'in_data'.")

        script_src = str(params.get("script") or DEFAULT_BRIDGE_SCRIPT)

        def _run_transform() -> tuple[Any, str]:
            stdout_capture = io.StringIO()
            local_ns: dict[str, Any] = {
                "payload": upstream.payload,
                "envelope": upstream,
                "result": None,
                "json": json,
                "re": re,
            }
            compiled = compile(script_src, f"<titan_bridge:{ctx.node_id}>", "exec")
            with redirect_stdout(stdout_capture):
                exec(compiled, {"__builtins__": __builtins__}, local_ns)
            out_val = local_ns.get("result")
            if out_val is None:
                out_val = local_ns.get("payload")
            return out_val, stdout_capture.getvalue()

        result_data, printed = await asyncio.to_thread(_run_transform)
        if printed.strip():
            for line in printed.strip().splitlines():
                await ctx.log(f"[stdout] {line}")

        await ctx.log("Bridge transformation completed.")
        return {
            "out_data": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="out_data",
                media_type="json",
                payload=result_data,
            )
        }