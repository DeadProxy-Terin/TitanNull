"""
TitanNull Target Scope Entry Node
Defines and validates an engagement target (IP/CIDR/hostname) and target port list,
emitting a structured JSON envelope for downstream security nodes.
"""

from typing import Any

from engine.bus import DataEnvelope
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec


class TargetScopeNode(BaseNode):
    metadata = NodeMetadata(
        node_type="target_scope",
        title="Target Scope",
        category="Scope & Input",
        description="Defines an authorized target IP, CIDR, or host validated by ScopeGuard.",
        color="#10b981",
        inputs=[],
        outputs=[
            PortSpec(name="target", media_type="json", description="Validated target object"),
        ],
        params=[
            ParamSpec(
                name="target",
                label="Target (IP / CIDR / Host)",
                field_type="string",
                default="127.0.0.1",
                placeholder="e.g. 127.0.0.1 or 192.168.1.0/24",
            ),
            ParamSpec(
                name="ports",
                label="Port Spec",
                field_type="string",
                default="22,80,443,8080",
                placeholder="e.g. 80,443 or 1-1000",
            ),
            ParamSpec(
                name="notes",
                label="Engagement Notes",
                field_type="string",
                default="Authorized local lab test",
            ),
        ],
        requires_scope_check=True,
    )

    def extract_targets(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
    ) -> list[str]:
        target = str(params.get("target", "")).strip()
        return [target] if target else []

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        raw_target = str(params.get("target", "127.0.0.1")).strip()
        validated_target = ctx.scope_guard.validate_target(raw_target)
        ports_spec = str(params.get("ports", "80,443")).strip()
        notes = str(params.get("notes", "")).strip()

        await ctx.log(f"Target validated within scope: {validated_target} (ports: {ports_spec})")

        payload = {
            "target": validated_target,
            "ports": ports_spec,
            "notes": notes,
        }
        return {
            "target": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="target",
                media_type="json",
                payload=payload,
            )
        }