"""
Titan(0) No-Code Custom Operator Node
Provides visual, code-free presets (JSON filter/extract, Regex match, CLI tool
builder, HTTP key=value call, text formatter) plus optional Python scripting,
with ScopeGuard redirect protection.
"""

from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
import asyncio
import importlib
import io
import json
import os
import re
import ssl
import sys
import urllib.request

from engine.bus import DataEnvelope
from engine.scope_guard import ScopeViolationError, build_scoped_opener
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec

TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.\-]+)\s*\}\}")

DEFAULT_CUSTOM_SCRIPT = """# Optional Python mode (used when Action Mode = python_script)
result = {"received": payload}
"""


def _resolve_dot(root: Any, path_str: str) -> Any:
    if not path_str:
        return root
    cur = root
    for part in path_str.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and 0 <= int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def _render_tpl(text: str, payload: Any, run_id: str) -> str:
    if not text or "{{" not in text:
        return text
    ctx_map = {"payload": payload if payload is not None else {}, "run_id": run_id}

    def _sub(match: re.Match[str]) -> str:
        val = _resolve_dot(ctx_map, match.group(1))
        if val is None:
            return ""
        return json.dumps(val) if isinstance(val, (dict, list)) else str(val)

    return TOKEN_RE.sub(_sub, text)


def _parse_kv_lines(raw: str, payload: Any, run_id: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line or "=" not in line:
            continue
        k, v = line.split("=", 1)
        pairs[k.strip()] = _render_tpl(v.strip(), payload, run_id)
    return pairs


class CustomNode(BaseNode):
    metadata = NodeMetadata(
        node_type="custom",
        title="Custom",
        category="Custom Nodes",
        description="Configurable no-code operator (filter, regex, CLI, HTTP, template) saveable to palette.",
        color="#6b8fb8",
        inputs=[
            PortSpec(name="in_data", media_type="any", required=False, description="Optional upstream data"),
        ],
        outputs=[
            PortSpec(name="out_data", media_type="any", description="Processed output"),
        ],
        params=[
            ParamSpec(
                name="action_mode",
                label="Action Mode",
                field_type="select",
                default="json_filter",
                options=[
                    "json_filter",
                    "regex_extract",
                    "cli_command",
                    "http_call",
                    "format_text",
                    "python_script",
                ],
                group="value",
            ),
            ParamSpec(
                name="field_path",
                label="JSON Path (e.g. hosts or services)",
                field_type="string",
                default="",
                placeholder="Leave empty to use root payload",
                group="value",
            ),
            ParamSpec(
                name="match_expr",
                label="Match Filter (key=value)",
                field_type="string",
                default="",
                placeholder="e.g. state=open",
                group="value",
            ),
            ParamSpec(
                name="pick_fields",
                label="Keep Fields (comma-separated)",
                field_type="string",
                default="",
                placeholder="e.g. address,port,service",
                group="value",
            ),
            ParamSpec(
                name="regex_pattern",
                label="Regex Pattern",
                field_type="string",
                default=r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
                group="value",
            ),
            ParamSpec(
                name="find_all",
                label="Find All Matches",
                field_type="bool",
                default=True,
                group="value",
            ),
            ParamSpec(
                name="cli_binary",
                label="Tool / Binary",
                field_type="string",
                default="echo",
                placeholder="e.g. ping, ffuf, curl, ffmpeg",
                group="value",
            ),
            ParamSpec(
                name="cli_args",
                label="Arguments",
                field_type="string",
                default="Titan(0) custom tool ready",
                placeholder="e.g. -c 1 {{payload.target}}",
                group="value",
            ),
            ParamSpec(
                name="http_method",
                label="HTTP Method",
                field_type="select",
                default="GET",
                options=["GET", "POST", "PUT", "PATCH", "DELETE"],
                group="value",
            ),
            ParamSpec(
                name="http_url",
                label="URL",
                field_type="string",
                default="http://127.0.0.1:8420/api/health",
                group="value",
            ),
            ParamSpec(
                name="kv_body",
                label="Body Fields (key=value per line)",
                field_type="code",
                default="",
                placeholder="target={{payload.target}}\nstatus=ok",
                group="value",
            ),
            ParamSpec(
                name="text_template",
                label="Text Template",
                field_type="code",
                default="Result: {{payload}}",
                group="value",
            ),
            ParamSpec(
                name="custom_script",
                label="Python Script (Optional)",
                field_type="code",
                default=DEFAULT_CUSTOM_SCRIPT,
                group="script",
            ),
            ParamSpec(
                name="scope_target",
                label="ScopeGuard Target (Optional)",
                field_type="string",
                default="",
                placeholder="e.g. {{payload.target}}",
                group="config",
            ),
            ParamSpec(
                name="enforce_scope",
                label="Enforce ScopeGuard on HTTP",
                field_type="bool",
                default=True,
                group="config",
            ),
            ParamSpec(
                name="timeout",
                label="Timeout (sec)",
                field_type="int",
                default=30,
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
        first_env = inputs.get("in_data") or next(iter(inputs.values()), None)
        payload = first_env.payload if first_env else None
        targets: list[str] = []

        scope_t = str(params.get("scope_target", "")).strip()
        if scope_t:
            rendered = _render_tpl(scope_t, payload, "preflight").strip()
            if rendered:
                targets.append(rendered)

        if (
            str(params.get("action_mode", "")) == "http_call"
            and bool(params.get("enforce_scope", True))
        ):
            raw_url = str(params.get("http_url", "")).strip()
            rendered_url = _render_tpl(raw_url, payload, "preflight").strip()
            if rendered_url:
                targets.append(rendered_url)

        return targets

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        out_specs: dict[str, str] = getattr(ctx, "output_specs", None) or {"out_data": "any"}
        primary_port = next(iter(out_specs.keys()), "out_data")
        declared_type = out_specs.get(primary_port, "any")

        first_env = inputs.get("in_data") or next(iter(inputs.values()), None)
        payload = first_env.payload if first_env else None
        mode = str(params.get("action_mode", "json_filter"))

        scope_t = str(params.get("scope_target", "")).strip()
        if scope_t:
            rendered_scope = _render_tpl(scope_t, payload, ctx.run_id).strip()
            if rendered_scope:
                ctx.scope_guard.validate_target(rendered_scope)

        if mode == "json_filter":
            out_val = self._run_json_filter(payload, params)
            mtype = "json"
            await ctx.log("Applied no-code JSON filter.")
        elif mode == "regex_extract":
            out_val = self._run_regex(payload, params)
            mtype = "json"
            await ctx.log(f"Regex matched {out_val['count']} item(s).")
        elif mode == "cli_command":
            out_val = await self._run_cli(payload, params, ctx)
            mtype = "json" if isinstance(out_val, (dict, list)) else "text"
        elif mode == "http_call":
            out_val = await self._run_http(payload, params, ctx)
            mtype = "json"
        elif mode == "format_text":
            tpl = str(params.get("text_template", "{{payload}}"))
            out_val = _render_tpl(tpl, payload, ctx.run_id)
            mtype = "text"
            await ctx.log("Formatted text output.")
        else:
            out_val, mtype = await self._run_python(inputs, payload, params, ctx)

        if declared_type != "any":
            mtype = declared_type

        return {
            primary_port: DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port=primary_port,
                media_type=mtype,
                payload=out_val,
            )
        }

    @staticmethod
    def _run_json_filter(payload: Any, params: dict[str, Any]) -> Any:
        path_str = str(params.get("field_path", "")).strip()
        target = _resolve_dot(payload, path_str) if path_str else payload

        match_expr = str(params.get("match_expr", "")).strip()
        pick_raw = str(params.get("pick_fields", "")).strip()
        pick_cols = [c.strip() for c in pick_raw.split(",") if c.strip()]

        if isinstance(target, list):
            items = list(target)
            if match_expr and "=" in match_expr:
                mk, mv = [x.strip() for x in match_expr.split("=", 1)]
                items = [
                    it for it in items
                    if isinstance(it, dict) and str(it.get(mk, "")).lower() == mv.lower()
                ]
            if pick_cols:
                items = [
                    {c: it.get(c) for c in pick_cols if isinstance(it, dict) and c in it}
                    if isinstance(it, dict) else it
                    for it in items
                ]
            return {"count": len(items), "items": items}

        if isinstance(target, dict) and pick_cols:
            return {c: target.get(c) for c in pick_cols if c in target}
        return target

    @staticmethod
    def _run_regex(payload: Any, params: dict[str, Any]) -> dict[str, Any]:
        pattern = str(params.get("regex_pattern", ""))
        if not pattern:
            raise ValueError("Regex pattern cannot be empty.")
        text = payload if isinstance(payload, str) else json.dumps(payload, default=str)
        rx = re.compile(pattern)
        if bool(params.get("find_all", True)):
            matches = rx.findall(text)
        else:
            m = rx.search(text)
            matches = [m.group(0)] if m else []
        return {"count": len(matches), "matches": matches}

    @staticmethod
    async def _run_cli(payload: Any, params: dict[str, Any], ctx: ExecutionContext) -> dict[str, Any]:
        binary = str(params.get("cli_binary", "")).strip()
        if not binary:
            raise ValueError("CLI binary name is required.")
        args = _render_tpl(str(params.get("cli_args", "")).strip(), payload, ctx.run_id)
        full_cmd = f"{binary} {args}".strip()
        timeout = max(1, min(int(params.get("timeout", 30)), 600))

        env = os.environ.copy()
        venv_bin = str(Path(sys.executable).resolve().parent)
        env["PATH"] = f"{venv_bin}:{env.get('PATH', '')}"

        await ctx.log(f"$ {full_cmd}")
        proc = await asyncio.create_subprocess_shell(
            full_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError as err:
            proc.kill()
            await proc.wait()
            raise TimeoutError(f"Command exceeded timeout of {timeout}s.") from err

        out_text = out_b.decode("utf-8", errors="replace").strip()
        err_text = err_b.decode("utf-8", errors="replace").strip()
        for line in out_text.splitlines():
            await ctx.log(line)
        if err_text:
            for line in err_text.splitlines():
                await ctx.log(line, level="warn")

        if out_text.lstrip().startswith(("{", "[")):
            try:
                return json.loads(out_text)
            except json.JSONDecodeError:
                pass
        return {"returncode": proc.returncode, "lines": out_text.splitlines(), "raw": out_text}

    @staticmethod
    async def _run_http(payload: Any, params: dict[str, Any], ctx: ExecutionContext) -> dict[str, Any]:
        method = str(params.get("http_method", "GET")).upper()
        url = _render_tpl(str(params.get("http_url", "")).strip(), payload, ctx.run_id)
        if not url:
            raise ValueError("URL is required for http_call mode.")

        enforce_scope = bool(params.get("enforce_scope", True))
        if enforce_scope:
            ctx.scope_guard.validate_target(url)

        kv = _parse_kv_lines(str(params.get("kv_body", "")), payload, ctx.run_id)
        body_bytes = json.dumps(kv).encode("utf-8") if kv and method not in ("GET", "HEAD") else None
        headers = {"User-Agent": "Titan0-Custom/1.0"}
        if body_bytes:
            headers["Content-Type"] = "application/json"

        timeout = max(1, min(int(params.get("timeout", 30)), 120))
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE

        opener = build_scoped_opener(ctx.scope_guard if enforce_scope else None, ssl_ctx)

        def _req() -> tuple[int, str]:
            req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
            try:
                with opener.open(req, timeout=timeout) as resp:
                    return resp.status, resp.read().decode("utf-8", errors="replace")
            except ScopeViolationError:
                raise
            except HTTPError as err:
                return err.code, err.read().decode("utf-8", errors="replace") if err.fp else ""

        await ctx.log(f"{method} {url}")
        try:
            code, body = await asyncio.to_thread(_req)
        except URLError as err:
            raise RuntimeError(f"HTTP call failed: {err}") from err

        parsed = None
        if body.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                parsed = None

        await ctx.log(f"HTTP {code}")
        return {"url": url, "status": code, "json": parsed, "text": body if parsed is None else None}

    @staticmethod
    async def _run_python(
        inputs: dict[str, DataEnvelope],
        payload: Any,
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> tuple[Any, str]:
        importlib.invalidate_caches()
        src = str(params.get("custom_script") or DEFAULT_CUSTOM_SCRIPT)
        ns: dict[str, Any] = {
            "__builtins__": __builtins__,
            "inputs": inputs,
            "payload": payload,
            "ctx": ctx,
            "result": None,
            "json": json,
            "re": re,
        }

        def _exec() -> str:
            buf = io.StringIO()
            with redirect_stdout(buf):
                exec(compile(src, f"<titan_custom:{ctx.node_id}>", "exec"), ns, ns)
            return buf.getvalue()

        printed = await asyncio.to_thread(_exec)
        if printed.strip():
            for line in printed.strip().splitlines():
                await ctx.log(f"[stdout] {line}")

        val = ns.get("result")
        mtype = "binary" if isinstance(val, (bytes, bytearray)) else ("text" if isinstance(val, str) else "json")
        return val, mtype