"""
TitanNull Log Tunnel Node
Attaches to any parent node via a translucent dashed sideband tunnel wire,
streaming un-truncated live node logs directly inside a resizable canvas card
and persisting the parent's full log into _bus/ after execution.
"""

from typing import Any

from engine.bus import DataEnvelope
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec


class TunnelLogNode(BaseNode):
    metadata = NodeMetadata(
        node_type="tunnel_log",
        title="Log Tunnel",
        category="Tunnels & Monitors",
        description="Sideband log viewer attached to any parent node via a dashed tunnel link.",
        color="#64748b",
        inputs=[],
        outputs=[
            PortSpec(
                name="captured_log",
                media_type="text",
                description="Full captured log from the attached parent node",
            ),
        ],
        params=[
            ParamSpec(
                name="show_timestamps",
                label="Show Timestamps",
                field_type="bool",
                default=True,
            ),
            ParamSpec(
                name="wrap_lines",
                label="Wrap Long Lines",
                field_type="bool",
                default=True,
            ),
            ParamSpec(
                name="auto_scroll",
                label="Auto-Scroll to Bottom",
                field_type="bool",
                default=True,
            ),
            ParamSpec(
                name="max_lines",
                label="Max Retained Lines",
                field_type="int",
                default=1000,
            ),
        ],
        requires_scope_check=False,
        is_tunnel=True,
    )

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        tunnel_logs_env = inputs.get("__tunnel_logs__")
        if tunnel_logs_env is None or not isinstance(tunnel_logs_env.payload, dict):
            return {
                "captured_log": DataEnvelope(
                    run_id=ctx.run_id,
                    node_id=ctx.node_id,
                    port="captured_log",
                    media_type="text",
                    payload="No parent node attached to this Log Tunnel.",
                )
            }

        parent_id = tunnel_logs_env.payload.get("parent_node_id", "unknown")
        entries = tunnel_logs_env.payload.get("lines", [])
        show_ts = bool(params.get("show_timestamps", True))

        formatted_lines: list[str] = []
        for entry in entries:
            msg = str(entry.get("message", ""))
            lvl = str(entry.get("level", "info")).upper()
            ts = str(entry.get("ts", ""))
            if show_ts and ts:
                formatted_lines.append(f"[{ts}] [{lvl}] {msg}")
            else:
                formatted_lines.append(msg)

        full_text = "\n".join(formatted_lines) if formatted_lines else f"({parent_id} emitted no log lines)"
        return {
            "captured_log": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="captured_log",
                media_type="text",
                payload=full_text,
            )
        }