"""
TitanNull Graph DAG Orchestrator
Validates node wiring, dynamic custom I/O ports, and sideband tunnel links,
computes topological order, enforces ScopeGuard, streams per-node logs, and
materializes all produced envelopes onto the SharedBus.
"""

from collections import defaultdict, deque
from typing import Any, Awaitable, Callable
import time
import uuid

from engine.bus import DataEnvelope, SharedBus
from engine.plugin_loader import PluginRegistry
from engine.scope_guard import ScopeGuard, ScopeViolationError
from plugins.base_node import BaseNode, ExecutionContext, PortSpec

EventEmitter = Callable[[dict[str, Any]], Awaitable[None]]


class GraphValidationError(ValueError):
    """Raised when a workflow graph has invalid nodes, cycles, or incompatible wires."""


class GraphRunner:
    """Executes modular TitanNull node graphs asynchronously in topological order."""

    def __init__(
        self,
        registry: PluginRegistry,
        scope_guard: ScopeGuard,
        bus: SharedBus,
    ) -> None:
        self.registry = registry
        self.scope_guard = scope_guard
        self.bus = bus
        self.last_run_outputs: dict[str, dict[str, dict[str, Any]]] = {}

    @staticmethod
    def _resolve_node_ports(
        raw_node: dict[str, Any],
        plugin: BaseNode,
    ) -> tuple[list[PortSpec], list[PortSpec]]:
        """Return effective (inputs, outputs), honoring per-node custom I/O when enabled."""
        if not bool(raw_node.get("use_custom_io", False)):
            return list(plugin.metadata.inputs), list(plugin.metadata.outputs)

        def _parse_ports(raw_list: Any, default_required: bool) -> list[PortSpec]:
            ports: list[PortSpec] = []
            seen: set[str] = set()
            for item in raw_list or []:
                name = str(item.get("name", "")).strip()
                if not name or name in seen:
                    continue
                seen.add(name)
                ports.append(
                    PortSpec(
                        name=name,
                        media_type=str(item.get("media_type", "any")).strip() or "any",
                        required=bool(item.get("required", default_required)),
                    )
                )
            return ports

        in_ports = _parse_ports(raw_node.get("custom_inputs"), default_required=False)
        out_ports = _parse_ports(raw_node.get("custom_outputs"), default_required=False)
        return in_ports, out_ports

    def validate_and_sort(
        self,
        nodes: list[dict[str, Any]],
        edges: list[dict[str, Any]],
        tunnels: list[dict[str, Any]] | None = None,
    ) -> tuple[
        list[str],
        dict[str, dict[str, Any]],
        dict[str, BaseNode],
        list[dict[str, Any]],
        dict[str, str],
        dict[str, tuple[list[PortSpec], list[PortSpec]]],
    ]:
        """Validate topology, custom/built-in port compatibility, and sideband tunnels."""
        if not nodes:
            raise GraphValidationError("Cannot execute an empty workflow graph.")

        node_map: dict[str, dict[str, Any]] = {}
        instances: dict[str, BaseNode] = {}
        ports_by_node: dict[str, tuple[list[PortSpec], list[PortSpec]]] = {}

        for raw_node in nodes:
            nid = str(raw_node.get("id", "")).strip()
            ntype = str(raw_node.get("type", "")).strip()
            if not nid or nid in node_map:
                raise GraphValidationError(f"Invalid or duplicate node id '{nid}'.")
            try:
                instance = self.registry.create_instance(ntype)
            except KeyError as err:
                raise GraphValidationError(str(err)) from err

            node_map[nid] = raw_node
            instances[nid] = instance
            ports_by_node[nid] = self._resolve_node_ports(raw_node, instance)

        adjacency: dict[str, list[str]] = defaultdict(list)
        in_degree: dict[str, int] = {nid: 0 for nid in node_map}
        clean_edges: list[dict[str, Any]] = []

        for edge in edges:
            src_id = str(edge.get("from_node", ""))
            src_port = str(edge.get("from_port", ""))
            dst_id = str(edge.get("to_node", ""))
            dst_port = str(edge.get("to_port", ""))

            if src_id not in node_map or dst_id not in node_map:
                raise GraphValidationError(f"Edge references missing node: {src_id} -> {dst_id}")
            if src_id == dst_id:
                raise GraphValidationError(f"Self-loop detected on node '{src_id}'.")

            _, src_outputs = ports_by_node[src_id]
            dst_inputs, _ = ports_by_node[dst_id]

            out_spec = next((p for p in src_outputs if p.name == src_port), None)
            in_spec = next((p for p in dst_inputs if p.name == dst_port), None)
            if out_spec is None:
                raise GraphValidationError(f"Unknown output port '{src_port}' on node '{src_id}'.")
            if in_spec is None:
                raise GraphValidationError(f"Unknown input port '{dst_port}' on node '{dst_id}'.")

            if (
                out_spec.media_type != "any"
                and in_spec.media_type != "any"
                and out_spec.media_type != in_spec.media_type
            ):
                raise GraphValidationError(
                    f"Port type mismatch: {src_id}.{src_port} ({out_spec.media_type}) "
                    f"-> {dst_id}.{dst_port} ({in_spec.media_type})"
                )

            adjacency[src_id].append(dst_id)
            in_degree[dst_id] += 1
            clean_edges.append(edge)

        tunnel_parents: dict[str, str] = {}
        for t in tunnels or []:
            t_node = str(t.get("tunnel_node", ""))
            p_node = str(t.get("target_node", ""))
            if t_node not in node_map or p_node not in node_map:
                continue
            if t_node == p_node:
                raise GraphValidationError(f"Tunnel '{t_node}' cannot target itself.")
            tunnel_parents[t_node] = p_node
            adjacency[p_node].append(t_node)
            in_degree[t_node] += 1

        queue: deque[str] = deque(nid for nid, deg in in_degree.items() if deg == 0)
        order: list[str] = []

        while queue:
            current = queue.popleft()
            order.append(current)
            for neighbor in adjacency[current]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if len(order) != len(node_map):
            raise GraphValidationError("Workflow contains a cyclic dependency.")

        return order, node_map, instances, clean_edges, tunnel_parents, ports_by_node

    @staticmethod
    def _remap_custom_outputs(
        raw_outputs: dict[str, DataEnvelope],
        out_ports: list[PortSpec],
    ) -> dict[str, DataEnvelope]:
        """Map fixed built-in output names onto user-defined custom output ports cleanly."""
        if not out_ports:
            return raw_outputs

        declared_names = {p.name for p in out_ports}
        if any(k in declared_names for k in raw_outputs):
            return {k: v for k, v in raw_outputs.items() if k in declared_names}

        remapped: dict[str, DataEnvelope] = {}
        remaining_envs = list(raw_outputs.values())

        # First pass: pair by compatible media_type
        unmatched_ports: list[PortSpec] = []
        for port in out_ports:
            match_idx = next(
                (i for i, env in enumerate(remaining_envs) if env.media_type == port.media_type),
                None,
            )
            if match_idx is not None:
                env = remaining_envs.pop(match_idx)
                env.port = port.name
                remapped[port.name] = env
            else:
                unmatched_ports.append(port)

        # Second pass: pair remaining ports positionally
        for port, env in zip(unmatched_ports, remaining_envs):
            env.port = port.name
            if port.media_type != "any" and env.media_type == "any":
                env.media_type = port.media_type
            remapped[port.name] = env

        return remapped

    async def run(
        self,
        graph: dict[str, Any],
        emit: EventEmitter,
    ) -> dict[str, Any]:
        """Execute a workflow graph and stream live execution updates via `emit`."""
        run_id = uuid.uuid4().hex[:10]
        raw_nodes = list(graph.get("nodes", []))
        raw_edges = list(graph.get("edges", []))
        raw_tunnels = list(graph.get("tunnels", []))

        (
            order,
            node_map,
            instances,
            edges,
            tunnel_parents,
            ports_by_node,
        ) = self.validate_and_sort(raw_nodes, raw_edges, raw_tunnels)

        for nid in order:
            plugin = instances[nid]
            params = dict(node_map[nid].get("params", {}))
            if plugin.metadata.requires_scope_check:
                static_targets = plugin.extract_targets({}, params)
                self.scope_guard.validate_targets(static_targets)

        await emit({"type": "run_started", "run_id": run_id, "order": order})

        incoming: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for edge in edges:
            incoming[str(edge["to_node"])].append(edge)

        outputs_by_node: dict[str, dict[str, DataEnvelope]] = {}
        previews_by_node: dict[str, dict[str, dict[str, Any]]] = {}
        logs_by_node: dict[str, list[dict[str, str]]] = defaultdict(list)

        async def _log(node_id: str, raw_message: str, level: str = "info") -> None:
            ts = time.strftime("%H:%M:%S")
            logs_by_node[node_id].append({
                "ts": ts,
                "level": level,
                "message": raw_message,
            })
            await emit({
                "type": "exec_log",
                "run_id": run_id,
                "node_id": node_id,
                "raw_message": raw_message,
                "message": f"[{node_id}] {raw_message}",
                "level": level,
                "ts": ts,
            })

        current_nid = order[0]
        try:
            for nid in order:
                current_nid = nid
                plugin = instances[nid]
                raw_node = node_map[nid]
                params = dict(raw_node.get("params", {}))
                in_ports, out_ports = ports_by_node[nid]
                use_custom_io = bool(raw_node.get("use_custom_io", False))

                if plugin.metadata.is_tunnel and nid not in tunnel_parents:
                    continue

                await emit({
                    "type": "node_status",
                    "run_id": run_id,
                    "node_id": nid,
                    "status": "running",
                })

                node_inputs: dict[str, DataEnvelope] = {}
                for edge in incoming.get(nid, []):
                    src_id = str(edge["from_node"])
                    src_port = str(edge["from_port"])
                    dst_port = str(edge["to_port"])
                    src_outputs = outputs_by_node.get(src_id, {})
                    if src_port in src_outputs:
                        node_inputs[dst_port] = src_outputs[src_port]

                for port_spec in in_ports:
                    if port_spec.required and port_spec.name not in node_inputs:
                        raise GraphValidationError(
                            f"Node '{nid}' missing required input '{port_spec.name}'."
                        )

                # Bridge custom input names onto fixed built-in plugin port expectations
                is_dynamic = plugin.metadata.node_type == "python_tool" or bool(
                    getattr(plugin, "supports_dynamic_io", False)
                )
                if use_custom_io and not is_dynamic and plugin.metadata.inputs:
                    for idx, c_port in enumerate(in_ports):
                        if c_port.name in node_inputs and idx < len(plugin.metadata.inputs):
                            builtin_name = plugin.metadata.inputs[idx].name
                            node_inputs.setdefault(builtin_name, node_inputs[c_port.name])

                if plugin.metadata.is_tunnel:
                    parent_id = tunnel_parents[nid]
                    node_inputs["__tunnel_logs__"] = DataEnvelope(
                        run_id=run_id,
                        node_id=parent_id,
                        port="__tunnel_logs__",
                        media_type="json",
                        payload={
                            "parent_node_id": parent_id,
                            "lines": list(logs_by_node.get(parent_id, [])),
                        },
                    )
                    node_inputs["__tunnel_outputs__"] = DataEnvelope(
                        run_id=run_id,
                        node_id=parent_id,
                        port="__tunnel_outputs__",
                        media_type="json",
                        payload={
                            pname: env.payload
                            for pname, env in outputs_by_node.get(parent_id, {}).items()
                        },
                    )

                if plugin.metadata.requires_scope_check:
                    runtime_targets = plugin.extract_targets(node_inputs, params)
                    self.scope_guard.validate_targets(runtime_targets)

                ctx = ExecutionContext(
                    run_id=run_id,
                    node_id=nid,
                    bus=self.bus,
                    scope_guard=self.scope_guard,
                    log_callback=_log,
                )
                ctx.output_specs = {p.name: p.media_type for p in out_ports}

                raw_outputs = await plugin.execute(node_inputs, params, ctx)
                if use_custom_io:
                    raw_outputs = self._remap_custom_outputs(raw_outputs, out_ports)

                materialized: dict[str, DataEnvelope] = {}
                port_previews: dict[str, dict[str, Any]] = {}
                for port_name, envelope in raw_outputs.items():
                    saved = self.bus.write_envelope(envelope)
                    materialized[port_name] = saved
                    port_previews[port_name] = saved.to_preview_dict()

                outputs_by_node[nid] = materialized
                previews_by_node[nid] = port_previews

                await emit({
                    "type": "node_output",
                    "run_id": run_id,
                    "node_id": nid,
                    "envelopes": port_previews,
                })
                await emit({
                    "type": "node_status",
                    "run_id": run_id,
                    "node_id": nid,
                    "status": "done",
                })

            self.last_run_outputs = previews_by_node
            await emit({"type": "run_finished", "run_id": run_id, "status": "success"})
            return {"run_id": run_id, "status": "success", "outputs": previews_by_node}

        except (ScopeViolationError, GraphValidationError, Exception) as exc:
            await _log(current_nid, f"Execution halted: {exc}", level="error")
            await emit({
                "type": "node_status",
                "run_id": run_id,
                "node_id": current_nid,
                "status": "error",
                "error": str(exc),
            })
            await emit({
                "type": "run_finished",
                "run_id": run_id,
                "status": "failed",
                "error": str(exc),
            })
            raise