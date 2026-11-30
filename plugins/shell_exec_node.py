"""
TitanNull Universal Shell & CLI Tool Node
Executes arbitrary system binaries, custom C++ tools, or .venv CLI utilities
with live stdout/stderr streaming, {{payload}} template interpolation, and
optional STDIN piping from upstream DataEnvelopes.
"""

from pathlib import Path
from typing import Any
import asyncio
import json
import os
import re
import sys

from engine.bus import DataEnvelope
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec

TEMPLATE_TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.\-]+)\s*\}\}")


def _resolve_dot_path(root: Any, path_str: str) -> Any:
    """Resolve dotted lookup paths like 'payload.hosts.0.address' safely."""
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
    """Interpolate {{payload...}}, {{artifact_path}}, and {{run_id}} placeholders."""
    if not text or "{{" not in text:
        return text

    root_ctx: dict[str, Any] = {
        "run_id": run_id,
        "artifact_path": upstream.artifact_path if upstream else "",
        "payload": upstream.payload if upstream else {},
    }

    def _replace(match: re.Match[str]) -> str:
        val = _resolve_dot_path(root_ctx, match.group(1))
        if isinstance(val, (dict, list)):
            return json.dumps(val)
        return str(val)

    return TEMPLATE_TOKEN_RE.sub(_replace, text)


class ShellExecNode(BaseNode):
    metadata = NodeMetadata(
        node_type="shell_exec",
        title="Shell / CLI Exec",
        category="Universal Tools",
        description="Runs any Linux/CLI binary or .venv tool with live streaming output.",
        color="#22d3ee",
        inputs=[
            PortSpec(
                name="in_data",
                media_type="any",
                required=False,
                description="Optional upstream envelope for {{payload}} or STDIN",
            ),
        ],
        outputs=[
            PortSpec(name="out_data", media_type="json", description="Structured result / parsed JSON"),
            PortSpec(name="stdout", media_type="text", description="Raw stdout text"),
        ],
        params=[
            ParamSpec(
                name="command",
                label="Shell Command",
                field_type="code",
                default="echo 'TitanNull Universal CLI' && uname -a",
                placeholder="e.g. ffuf -u {{payload.url}}/FUZZ -w wordlist.txt",
            ),
            ParamSpec(
                name="scope_target",
                label="ScopeGuard Target (Optional)",
                field_type="string",
                default="",
                placeholder="e.g. {{payload.target}} (checked if non-empty)",
            ),
            ParamSpec(
                name="output_mode",
                label="Output Parser",
                field_type="select",
                default="auto",
                options=["auto", "lines", "json", "text"],
            ),
            ParamSpec(
                name="pass_stdin",
                label="Pipe Upstream Payload to STDIN",
                field_type="bool",
                default=False,
            ),
            ParamSpec(
                name="prepend_venv",
                label="Include Active .venv/bin in PATH",
                field_type="bool",
                default=True,
            ),
            ParamSpec(
                name="workdir",
                label="Working Directory (Optional)",
                field_type="string",
                default="",
            ),
            ParamSpec(
                name="timeout",
                label="Timeout (sec)",
                field_type="int",
                default=60,
            ),
        ],
        requires_scope_check=True,
    )

    def extract_targets(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
    ) -> list[str]:
        raw_scope = str(params.get("scope_target", "")).strip()
        if not raw_scope:
            return []
        upstream = inputs.get("in_data")
        rendered = _render_template(raw_scope, upstream, run_id="preflight").strip()
        return [rendered] if rendered else []

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        upstream = inputs.get("in_data")
        raw_cmd = str(params.get("command", "")).strip()
        if not raw_cmd:
            raise ValueError("ShellExecNode requires a non-empty command.")

        cmd = _render_template(raw_cmd, upstream, ctx.run_id)
        scope_target = str(params.get("scope_target", "")).strip()
        if scope_target:
            rendered_target = _render_template(scope_target, upstream, ctx.run_id).strip()
            if rendered_target:
                ctx.scope_guard.validate_target(rendered_target)

        env = os.environ.copy()
        if bool(params.get("prepend_venv", True)):
            venv_bin = str(Path(sys.executable).resolve().parent)
            env["PATH"] = f"{venv_bin}:{env.get('PATH', '')}"

        cwd = str(params.get("workdir", "")).strip() or None
        timeout = max(1, min(int(params.get("timeout", 60)), 3600))
        pass_stdin = bool(params.get("pass_stdin", False))

        stdin_bytes: bytes | None = None
        if pass_stdin and upstream is not None:
            if isinstance(upstream.payload, (bytes, bytearray)):
                stdin_bytes = bytes(upstream.payload)
            elif isinstance(upstream.payload, (dict, list)):
                stdin_bytes = json.dumps(upstream.payload).encode("utf-8")
            else:
                stdin_bytes = str(upstream.payload).encode("utf-8")

        await ctx.log(f"$ {cmd}")

        proc = await asyncio.create_subprocess_shell(
            cmd,
            stdin=asyncio.subprocess.PIPE if pass_stdin else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=env,
        )

        if pass_stdin and proc.stdin is not None:
            if stdin_bytes:
                proc.stdin.write(stdin_bytes)
            await proc.stdin.drain()
            proc.stdin.close()

        stdout_lines: list[str] = []
        stderr_lines: list[str] = []

        async def _stream(stream: asyncio.StreamReader | None, bucket: list[str], level: str) -> None:
            if stream is None:
                return
            while True:
                line = await stream.readline()
                if not line:
                    break
                text_line = line.decode("utf-8", errors="replace").rstrip("\r\n")
                bucket.append(text_line)
                await ctx.log(text_line, level=level)

        try:
            await asyncio.wait_for(
                asyncio.gather(
                    _stream(proc.stdout, stdout_lines, "info"),
                    _stream(proc.stderr, stderr_lines, "warn"),
                    proc.wait(),
                ),
                timeout=timeout,
            )
        except asyncio.TimeoutError as err:
            proc.kill()
            await proc.wait()
            raise TimeoutError(f"Command exceeded timeout of {timeout}s.") from err

        stdout_text = "\n".join(stdout_lines)
        output_mode = str(params.get("output_mode", "auto"))
        parsed_payload = self._format_output(
            output_mode, proc.returncode or 0, stdout_text, stdout_lines, stderr_lines
        )

        if proc.returncode != 0:
            await ctx.log(f"Process exited with non-zero code: {proc.returncode}", level="warn")

        return {
            "out_data": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="out_data",
                media_type="json",
                payload=parsed_payload,
            ),
            "stdout": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="stdout",
                media_type="text",
                payload=stdout_text,
            ),
        }

    @staticmethod
    def _format_output(
        mode: str,
        returncode: int,
        stdout_text: str,
        stdout_lines: list[str],
        stderr_lines: list[str],
    ) -> Any:
        if mode == "json":
            return json.loads(stdout_text or "{}")
        if mode == "lines":
            return {"returncode": returncode, "count": len(stdout_lines), "lines": stdout_lines}
        if mode == "text":
            return {"returncode": returncode, "text": stdout_text, "stderr": "\n".join(stderr_lines)}

        # Auto mode: attempt JSON parse first, fall back to structured lines summary
        try:
            if stdout_text.lstrip().startswith(("{", "[")):
                return json.loads(stdout_text)
        except json.JSONDecodeError:
            pass
        return {
            "returncode": returncode,
            "lines": stdout_lines,
            "stderr": stderr_lines,
            "raw": stdout_text,
        }