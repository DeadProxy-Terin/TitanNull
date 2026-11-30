"""
Titan(0) Dynamic Custom Node Blueprint Factory
Compiles declarative JSON blueprints inside plugins/custom/*.json into concrete
BaseNode subclasses, and persists no-code custom operators built from the UI.
"""

from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
import asyncio
import importlib
import inspect
import io
import json
import logging
import os
import re
import sys

from engine.bus import DataEnvelope
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec
from plugins.custom_node import CustomNode

logger = logging.getLogger("titannull.custom_nodes")
TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.\-]+)\s*\}\}")
RESERVED_NS_KEYS = {
    "__builtins__",
    "inputs",
    "params",
    "payload",
    "parent_node_id",
    "parent_logs",
    "parent_outputs",
    "ctx",
    "emit",
    "result",
    "outputs",
    "json",
    "os",
    "sys",
}


def _join_code_block(raw: Any) -> str:
    if isinstance(raw, list):
        return "\n".join(str(line) for line in raw)
    return str(raw or "")


def _render_shell_vars(template: str, params: dict[str, Any], ctx_extra: dict[str, Any]) -> str:
    ctx_map: dict[str, Any] = {"params": params, **ctx_extra}
    for k, v in params.items():
        ctx_map.setdefault(k, v)

    def _replace(match: re.Match[str]) -> str:
        cur: Any = ctx_map
        for part in match.group(1).split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, list) and part.isdigit() and 0 <= int(part) < len(cur):
                cur = cur[int(part)]
            else:
                return ""
        return json.dumps(cur) if isinstance(cur, (dict, list)) else str(cur)

    return TOKEN_RE.sub(_replace, template)


def compile_custom_blueprint(blueprint_path: Path) -> type[BaseNode]:
    """Build a concrete BaseNode subclass from a declarative JSON blueprint file."""
    data = json.loads(blueprint_path.read_text(encoding="utf-8"))

    node_type = str(data["node_type"]).strip()
    title = str(data["title"]).strip()
    category = str(data.get("category", "Custom Nodes")).strip()
    description = str(data.get("description", "User-defined custom operator.")).strip()
    color = str(data.get("color", "#5b8ec9")).strip()
    runner_kind = str(data.get("runner", "python")).strip().lower()
    requires_scope = bool(data.get("requires_scope_check", False))
    is_tunnel = bool(data.get("is_tunnel", False))
    scope_param_name = str(data.get("scope_target_param", "")).strip()

    inputs = [
        PortSpec(
            name=str(p["name"]),
            media_type=str(p.get("media_type", "any")),
            required=bool(p.get("required", False)),
            description=str(p.get("description", "")),
        )
        for p in data.get("inputs", [])
    ]

    outputs = [
        PortSpec(
            name=str(p["name"]),
            media_type=str(p.get("media_type", "json")),
            description=str(p.get("description", "")),
        )
        for p in data.get("outputs", [{"name": "out", "media_type": "json"}])
    ]

    # For no-code preset blueprints, inherit CustomNode's ParamSpecs with saved defaults
    if runner_kind == "custom_preset":
        saved_defaults = dict(data.get("preset_params", {}))
        params = [
            ParamSpec(
                name=pr.name,
                label=pr.label,
                field_type=pr.field_type,
                default=saved_defaults.get(pr.name, pr.default),
                placeholder=pr.placeholder,
                options=list(pr.options),
                group=pr.group,
            )
            for pr in CustomNode.metadata.params
        ]
        requires_scope = True
    else:
        params = [
            ParamSpec(
                name=str(pr["name"]),
                label=str(pr.get("label", pr["name"])),
                field_type=str(pr.get("field_type", "string")),
                default=pr.get("default", ""),
                placeholder=str(pr.get("placeholder", "")),
                options=[str(o) for o in pr.get("options", [])],
                group=str(pr.get("group", "")),
            )
            for pr in data.get("params", [])
        ]

    metadata = NodeMetadata(
        node_type=node_type,
        title=title,
        category=category,
        description=description,
        color=color,
        inputs=inputs,
        outputs=outputs,
        params=params,
        requires_scope_check=requires_scope,
        is_tunnel=is_tunnel,
    )

    if runner_kind == "custom_preset":
        delegate = CustomNode()
        safe_cls_name = f"CustomPreset_{re.sub(r'[^a-zA-Z0-9_]', '_', node_type)}"
        return type(
            safe_cls_name,
            (BaseNode,),
            {
                "metadata": metadata,
                "supports_dynamic_io": True,
                "extract_targets": lambda _self, ni, np: delegate.extract_targets(ni, np),
                "execute": lambda _self, ni, np, ctx: delegate.execute(ni, np, ctx),
            },
        )

    code_src = _join_code_block(data.get("code") or data.get("command"))

    def extract_targets(
        self: BaseNode,
        node_inputs: dict[str, DataEnvelope],
        node_params: dict[str, Any],
    ) -> list[str]:
        if not scope_param_name:
            return []
        val = str(node_params.get(scope_param_name, "")).strip()
        return [val] if val else []

    async def execute(
        self: BaseNode,
        node_inputs: dict[str, DataEnvelope],
        node_params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        out_specs: dict[str, str] = getattr(ctx, "output_specs", None) or {
            p.name: p.media_type for p in metadata.outputs
        }
        primary_port = next(iter(out_specs.keys()), "out")

        user_inputs = {k: v for k, v in node_inputs.items() if not k.startswith("__tunnel_")}
        first_env = next(iter(user_inputs.values()), None)

        tunnel_logs_env = node_inputs.get("__tunnel_logs__")
        tunnel_outputs_env = node_inputs.get("__tunnel_outputs__")
        parent_node_id = (
            tunnel_logs_env.payload.get("parent_node_id", "")
            if tunnel_logs_env and isinstance(tunnel_logs_env.payload, dict)
            else ""
        )
        parent_logs = (
            tunnel_logs_env.payload.get("lines", [])
            if tunnel_logs_env and isinstance(tunnel_logs_env.payload, dict)
            else []
        )
        parent_outputs = (
            tunnel_outputs_env.payload
            if tunnel_outputs_env and isinstance(tunnel_outputs_env.payload, dict)
            else {}
        )

        if runner_kind == "shell":
            cmd = _render_shell_vars(
                code_src,
                node_params,
                {
                    "payload": first_env.payload if first_env else {},
                    "artifact_path": first_env.artifact_path if first_env else "",
                    "parent_node_id": parent_node_id,
                    "parent_logs": parent_logs,
                    "parent_outputs": parent_outputs,
                },
            )
            await ctx.log(f"$ {cmd}")
            env = os.environ.copy()
            venv_bin = str(Path(sys.executable).resolve().parent)
            env["PATH"] = f"{venv_bin}:{env.get('PATH', '')}"

            proc = await asyncio.create_subprocess_shell(
                cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            out_b, err_b = await proc.communicate()
            out_text = out_b.decode("utf-8", errors="replace").strip()
            err_text = err_b.decode("utf-8", errors="replace").strip()
            if err_text:
                await ctx.log(err_text, level="warn")

            primary_mtype = out_specs.get(primary_port, "json")
            payload: Any = out_text
            if primary_mtype == "json":
                try:
                    payload = json.loads(out_text) if out_text.lstrip().startswith(("{", "[")) else {
                        "returncode": proc.returncode,
                        "lines": out_text.splitlines(),
                    }
                except json.JSONDecodeError:
                    payload = {"returncode": proc.returncode, "text": out_text}

            return {
                primary_port: DataEnvelope(
                    run_id=ctx.run_id,
                    node_id=ctx.node_id,
                    port=primary_port,
                    media_type=primary_mtype,
                    payload=payload,
                )
            }

        importlib.invalidate_caches()
        emitted: dict[str, tuple[str, Any]] = {}

        def emit(port_name: str, val: Any, media_type: str | None = None) -> None:
            mtype = media_type or out_specs.get(port_name) or "json"
            if mtype == "any":
                mtype = "binary" if isinstance(val, (bytes, bytearray)) else ("text" if isinstance(val, str) else "json")
            emitted[port_name] = (mtype, val)

        ns: dict[str, Any] = {
            "__builtins__": __builtins__,
            "inputs": user_inputs,
            "params": node_params,
            "payload": first_env.payload if first_env else None,
            "parent_node_id": parent_node_id,
            "parent_logs": parent_logs,
            "parent_outputs": parent_outputs,
            "ctx": ctx,
            "emit": emit,
            "result": None,
            "outputs": {},
            "json": json,
            "os": os,
            "sys": sys,
        }
        for pname, env in user_inputs.items():
            if pname.isidentifier() and pname not in RESERVED_NS_KEYS:
                ns[pname] = env.payload

        compiled = compile(code_src, str(blueprint_path), "exec")

        def _exec_sync() -> str:
            buf = io.StringIO()
            with redirect_stdout(buf):
                exec(compiled, ns, ns)
            return buf.getvalue()

        printed = await asyncio.to_thread(_exec_sync)
        if printed.strip():
            for line in printed.strip().splitlines():
                await ctx.log(f"[stdout] {line}")

        run_fn = ns.get("run")
        ret_val = None
        if callable(run_fn):
            if inspect.iscoroutinefunction(run_fn):
                ret_val = await run_fn(user_inputs, node_params, ctx)
            else:
                ret_val = await asyncio.to_thread(run_fn, user_inputs, node_params, ctx)

        raw_out = ns.get("outputs") or {}
        final_val = ret_val if ret_val is not None else ns.get("result")

        if isinstance(raw_out, dict) and raw_out:
            for pname, val in raw_out.items():
                if pname in out_specs:
                    emit(pname, val)
        elif isinstance(final_val, dict) and any(k in out_specs for k in final_val):
            for pname, val in final_val.items():
                if pname in out_specs:
                    emit(pname, val)
        elif final_val is not None and not emitted:
            emit(primary_port, final_val)

        if not emitted:
            emit(primary_port, {"status": "ok"})

        return {
            pname: DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port=pname,
                media_type=mtype,
                payload=val,
            )
            for pname, (mtype, val) in emitted.items()
        }

    safe_cls_name = f"CustomBlueprint_{re.sub(r'[^a-zA-Z0-9_]', '_', node_type)}"
    return type(
        safe_cls_name,
        (BaseNode,),
        {
            "metadata": metadata,
            "supports_dynamic_io": True,
            "extract_targets": extract_targets,
            "execute": execute,
        },
    )


def save_custom_blueprint(custom_dir: Path, payload: dict[str, Any]) -> Path:
    """Persist a user-configured no-code Custom node as a reusable JSON blueprint."""
    custom_dir.mkdir(parents=True, exist_ok=True)
    title = str(payload.get("title", "")).strip()
    if not title:
        raise ValueError("Custom operator title is required.")

    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_") or "custom_op"
    node_type = f"user_{slug}"

    blueprint = {
        "node_type": node_type,
        "title": title,
        "category": str(payload.get("category", "Custom Nodes")).strip() or "Custom Nodes",
        "description": f"User preset ({payload.get('params', {}).get('action_mode', 'custom')})",
        "color": str(payload.get("color", "#6b8fb8")).strip() or "#6b8fb8",
        "runner": "custom_preset",
        "is_tunnel": bool(payload.get("is_tunnel", False)),
        "inputs": list(payload.get("inputs", [{"name": "in_data", "media_type": "any", "required": False}])),
        "outputs": list(payload.get("outputs", [{"name": "out_data", "media_type": "any"}])),
        "preset_params": dict(payload.get("params", {})),
    }

    out_path = custom_dir / f"{node_type}.json"
    out_path.write_text(json.dumps(blueprint, indent=2), encoding="utf-8")
    return out_path


def load_custom_blueprints(custom_dir: Path) -> dict[str, type[BaseNode]]:
    """Scan plugins/custom/*.json and compile all valid node blueprints."""
    custom_dir.mkdir(parents=True, exist_ok=True)
    loaded: dict[str, type[BaseNode]] = {}

    for json_file in sorted(custom_dir.glob("*.json")):
        try:
            cls = compile_custom_blueprint(json_file)
            loaded[cls.metadata.node_type] = cls
        except Exception as exc:
            logger.warning("Failed loading custom blueprint %s: %s", json_file.name, exc)

    return loaded