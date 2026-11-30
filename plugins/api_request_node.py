"""
Titan(0) Universal HTTP / REST / Webhook / LLM API Node
Sends arbitrary HTTP requests with custom headers, {{payload}} templating,
JSON parsing, and ScopeGuard enforcement across HTTP redirects.
"""

from typing import Any
from urllib.error import HTTPError, URLError
import asyncio
import json
import re
import ssl
import urllib.request

from engine.bus import DataEnvelope
from engine.scope_guard import ScopeViolationError, build_scoped_opener
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec

TEMPLATE_TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.\-]+)\s*\}\}")


def _resolve_dot_path(root: Any, path_str: str) -> Any:
    current = root
    for part in path_str.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit():
            idx = int(part)
            if 0 <= idx < len(current):
                current = current[idx]
            else:
                return ""
        else:
            return ""
    return current


def _render_template(text: str, upstream: DataEnvelope | None, run_id: str) -> str:
    if not text or "{{" not in text:
        return text

    ctx_map = {
        "run_id": run_id,
        "artifact_path": upstream.artifact_path if upstream else "",
        "payload": upstream.payload if upstream else {},
    }

    def _replace(match: re.Match[str]) -> str:
        val = _resolve_dot_path(ctx_map, match.group(1))
        if isinstance(val, (dict, list)):
            return json.dumps(val)
        return str(val)

    return TEMPLATE_TOKEN_RE.sub(_replace, text)


class ApiRequestNode(BaseNode):
    metadata = NodeMetadata(
        node_type="api_request",
        title="HTTP / REST API",
        category="Universal Tools",
        description="Universal REST, Webhook, and AI/LLM API client with {{payload}} templating.",
        color="#ec4899",
        inputs=[
            PortSpec(
                name="in_data",
                media_type="any",
                required=False,
                description="Optional upstream envelope for {{payload}} interpolation",
            ),
        ],
        outputs=[
            PortSpec(name="response", media_type="json", description="Parsed response status, headers & JSON"),
            PortSpec(name="body_text", media_type="text", description="Raw response body text"),
        ],
        params=[
            ParamSpec(
                name="method",
                label="HTTP Method",
                field_type="select",
                default="GET",
                options=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"],
                group="value",
            ),
            ParamSpec(
                name="url",
                label="Endpoint URL",
                field_type="string",
                default="http://127.0.0.1:8420/api/health",
                placeholder="https://api.example.com/v1/resource",
                group="value",
            ),
            ParamSpec(
                name="headers_json",
                label="Headers (JSON)",
                field_type="code",
                default='{\n  "Content-Type": "application/json"\n}',
                group="script",
            ),
            ParamSpec(
                name="body",
                label="Request Body (Optional)",
                field_type="code",
                default="",
                placeholder='{"data": "{{payload}}"}',
                group="script",
            ),
            ParamSpec(
                name="enforce_scope",
                label="Enforce ScopeGuard on URL",
                field_type="bool",
                default=True,
                group="config",
            ),
            ParamSpec(
                name="verify_tls",
                label="Verify TLS Certificates",
                field_type="bool",
                default=False,
                group="config",
            ),
            ParamSpec(
                name="timeout",
                label="Timeout (sec)",
                field_type="int",
                default=15,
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
        if not bool(params.get("enforce_scope", True)):
            return []
        raw_url = str(params.get("url", "")).strip()
        if not raw_url:
            return []
        rendered = _render_template(raw_url, inputs.get("in_data"), run_id="preflight")
        return [rendered] if rendered else []

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        upstream = inputs.get("in_data")
        method = str(params.get("method", "GET")).upper()
        url = _render_template(str(params.get("url", "")).strip(), upstream, ctx.run_id)
        if not url:
            raise ValueError("ApiRequestNode requires a valid Endpoint URL.")

        enforce_scope = bool(params.get("enforce_scope", True))
        if enforce_scope:
            ctx.scope_guard.validate_target(url)

        raw_headers = _render_template(str(params.get("headers_json", "{}")), upstream, ctx.run_id)
        try:
            headers = json.loads(raw_headers or "{}")
            if not isinstance(headers, dict):
                raise ValueError("Headers JSON must be an object.")
        except Exception as err:
            raise ValueError(f"Invalid Headers JSON: {err}") from err

        headers = {str(k): str(v) for k, v in headers.items()}
        headers.setdefault("User-Agent", "TitanNull-API/1.0")

        raw_body = _render_template(str(params.get("body", "")), upstream, ctx.run_id)
        body_bytes = raw_body.encode("utf-8") if raw_body and method not in ("GET", "HEAD") else None

        timeout = max(1, min(int(params.get("timeout", 15)), 120))
        verify_tls = bool(params.get("verify_tls", False))

        ssl_ctx = ssl.create_default_context()
        if not verify_tls:
            ssl_ctx.check_hostname = False
            ssl_ctx.verify_mode = ssl.CERT_NONE

        opener = build_scoped_opener(ctx.scope_guard if enforce_scope else None, ssl_ctx)

        def _do_request() -> tuple[int, dict[str, str], str]:
            req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
            try:
                with opener.open(req, timeout=timeout) as resp:
                    text = resp.read().decode("utf-8", errors="replace")
                    hdrs = {k.lower(): v for k, v in resp.headers.items()}
                    return resp.status, hdrs, text
            except ScopeViolationError:
                raise
            except HTTPError as err:
                text = err.read().decode("utf-8", errors="replace") if err.fp else ""
                hdrs = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
                return err.code, hdrs, text

        await ctx.log(f"{method} {url}")
        try:
            status_code, resp_headers, text_body = await asyncio.to_thread(_do_request)
        except URLError as err:
            raise RuntimeError(f"API request failed: {err}") from err

        parsed_json: Any = None
        if text_body.lstrip().startswith(("{", "[")):
            try:
                parsed_json = json.loads(text_body)
            except json.JSONDecodeError:
                parsed_json = None

        await ctx.log(f"Response HTTP {status_code} ({len(text_body)} chars)")
        return {
            "response": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="response",
                media_type="json",
                payload={
                    "url": url,
                    "method": method,
                    "status": status_code,
                    "headers": resp_headers,
                    "json": parsed_json,
                    "text": text_body if parsed_json is None else None,
                },
            ),
            "body_text": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="body_text",
                media_type="text",
                payload=text_body,
            ),
        }