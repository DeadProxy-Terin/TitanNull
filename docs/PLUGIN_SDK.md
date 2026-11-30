[← Back to README.md](../README.md)

# TitanNull (`Titan(0)`) Plugin & Extension SDK

TitanNull is designed so users and developers can add new tools, external APIs, AI/LLM models, media processors, and sideband monitors **without editing core engine files**.

---

## Table of Contents

1. [Three Ways to Create Custom Nodes](#1-three-ways-to-create-custom-nodes)
2. [Port Media Types & Custom I/O (`use_custom_io`)](#2-port-media-types--custom-io-use_custom_io)
3. [Tier 1 — Declarative JSON Blueprints (`plugins/custom/*.json`)](#3-tier-1--declarative-json-blueprints-pluginscustomjson)
4. [Tier 2 — Full Python Plugin SDK (`plugins/*_node.py`)](#4-tier-2--full-python-plugin-sdk-plugins_nodepy)
5. [Real-World Recipes (API, AI Models, Tunnels, C++ Binaries)](#5-real-world-recipes-api-ai-models-tunnels-c-binaries)
   * [Recipe A: External REST API Node](#recipe-a-external-rest-api-node)
   * [Recipe B: Local AI Model Node (Ollama / LLM)](#recipe-b-local-ai-model-node-ollama--llm)
   * [Recipe C: Custom AI Log-Watcher Tunnel (`is_tunnel=True`)](#recipe-c-custom-ai-log-watcher-tunnel-is_tunneltrue)
   * [Recipe D: Wrapping a Compiled Clang C++ Binary](#recipe-d-wrapping-a-compiled-clang-c-binary)
6. [Testing & Hot-Reload Workflow](#6-testing--hot-reload-workflow)

---

## 1. Three Ways to Create Custom Nodes

| Tier | Approach | Best For | Restart Needed? |
| :--- | :--- | :--- | :--- |
| **No-Code** | Drop the built-in **`Custom`** node ➔ configure **Action Mode** & **I/O** ➔ click **Save to Palette** | Quick JSON filters, regex extractors, CLI wrappers, HTTP webhooks, text formatters | No (auto-reloaded) |
| **Declarative JSON** | Create `plugins/custom/<name>.json` | Reusable Python/Shell tools & custom sideband tunnels without boilerplate | No (click **Reload**) |
| **Full Python SDK** | Create `plugins/<name>_node.py` subclassing `BaseNode` | Complex async nodes, AI models, streaming sockets, external APIs, binary wrappers | No (click **Reload**) |

> **Tip:** Packages installed inside the built-in **PTY Shell** (`pip install ...`) land directly in the active `.venv`. Python nodes call `importlib.invalidate_caches()` or share the running interpreter's `.venv`, so newly installed packages become available immediately.

---

## 2. Port Media Types & Custom I/O (`use_custom_io`)

Every connection in `GraphRunner` validates compatibility between source output and destination input `media_type`.

| `media_type` | Materialized `_bus/` Extension | Notes |
| :--- | :--- | :--- |
| `json` | `.json` | Dicts, lists, structured results |
| `text` | `.log` | Strings, XML, stdout, formatted reports |
| `binary` | `.bin` | Arbitrary raw bytes |
| `pcap-stream` | `.pcap` | Prepends a 24-byte little-endian `libpcap` global header (`0xA1B2C3D4`) if missing |
| `audio` | `.wav` (or `filename` ext) | Rendered with inline HTML5 `<audio controls>` in Inspector **Output** |
| `video` | `.mp4` (or `filename` ext) | Rendered with inline HTML5 `<video controls>` in Inspector **Output** |
| `image` | `.png` (or `filename` ext) | Rendered with inline `<img>` preview in Inspector **Output** |
| `media-stream` | `.ts` (or `filename` ext) | Chunked HTTP/FFmpeg media buffers |
| `any` | `.dat` | Wildcard socket compatible with every other `media_type` |

### How `use_custom_io` Works at Runtime

When a user checks **Use custom in/out** in the Inspector's **I/O** tab and adds/renames ports:

1. `GraphRunner` validates edges against `node.custom_inputs` / `node.custom_outputs` instead of static `metadata` ports.
2. `ctx.output_specs` (a `dict[str, str]` mapping `{port_name: media_type}`) is populated on `ExecutionContext` before `execute()` is called.
3. For dynamic nodes (`python_tool`, `custom`, and `custom/*.json` blueprints where `supports_dynamic_io = True`), custom port names are available directly in `inputs[port_name]` (and as top-level script variables if valid Python identifiers), and `emit(port_name, data)` writes to the exact custom output port.
4. For fixed built-in nodes (e.g., `nmap_scan`, `audio_synth`), `GraphRunner` automatically bridges positional custom inputs and remaps outputs (`_remap_custom_outputs`) by `media_type` and position.

---

## 3. Tier 1 — Declarative JSON Blueprints (`plugins/custom/*.json`)

`engine/custom_node_factory.py` compiles every valid `.json` file inside `plugins/custom/` into a `BaseNode` subclass at startup and on **Reload**.

### Schema Reference

```json
{
  "node_type": "custom_dns_lookup",
  "title": "DNS Resolver",
  "category": "Reconnaissance",
  "description": "Resolves A/AAAA records for an upstream target.",
  "color": "#5b8ec9",
  "runner": "python",
  "requires_scope_check": true,
  "scope_target_param": "host",
  "is_tunnel": false,
  "inputs": [
    { "name": "in_data", "media_type": "json", "required": false }
  ],
  "outputs": [
    { "name": "dns_json", "media_type": "json" }
  ],
  "params": [
    {
      "name": "host",
      "label": "Fallback Hostname",
      "field_type": "string",
      "default": "localhost",
      "group": "value"
    }
  ],
  "code": [
    "import socket",
    "target = (payload or {}).get('target') or params.get('host')",
    "ips = sorted({info[4][0] for info in socket.getaddrinfo(target, None)})",
    "print(f'Resolved {target} -> {ips}')",
    "result = {'host': target, 'ips': ips}"
  ]
}
```

### Variables Injected into Python Blueprints

* `inputs`: `dict[str, DataEnvelope]` of connected user input ports
* `params`: `dict[str, Any]` of current Inspector parameter values
* `payload`: shortcut to the first connected input's `.payload` (or `None`)
* `ctx`: `ExecutionContext` (`await ctx.log(...)` if defining `async def run(inputs, params, ctx):`)
* `emit(port_name, value, media_type=None)`: emit to multiple output ports explicitly
* `result` / `outputs`: assign `result = ...` or populate `outputs["port_name"] = ...`
* **If `"is_tunnel": true`**: `parent_node_id`, `parent_logs` (`list[{ts, level, message}]`), and `parent_outputs` (`dict[port, payload]`) are automatically injected from the attached parent operator.

### Shell Blueprints (`"runner": "shell"`)

Set `"runner": "shell"` and provide `"command"` (string or array of strings). Variables such as `{{param_name}}`, `{{payload.field}}`, `{{artifact_path}}`, and `{{parent_node_id}}` are interpolated, with `.venv/bin` prepended to `PATH`.

---

## 4. Tier 2 — Full Python Plugin SDK (`plugins/*_node.py`)

`PluginRegistry` (`engine/plugin_loader.py`) scans `plugins/*_node.py` (excluding `base_node.py`) and registers every subclass of `BaseNode` that defines `metadata`.

### Core Contracts (`plugins/base_node.py`)

1. **`PortSpec(name, media_type="json", required=True, description="")`**
2. **`ParamSpec(name, label, field_type="string", default="", placeholder="", options=[], group="")`**
   * `field_type`: `"string"`, `"int"`, `"bool"`, `"code"`, or `"select"`
   * `group`: `"value"`, `"script"`, or `"config"` (controls which Inspector tab displays the parameter)
3. **`NodeMetadata(...)`**
   * `requires_scope_check=True`: tells `GraphRunner` to call `extract_targets(inputs, params)` and validate every returned target through `ScopeGuard` both **pre-flight** (with empty `inputs`) and **at runtime** (with populated upstream `inputs`).
   * `is_tunnel=True`: renders the diamond anchor (`◇`) and resizable in-card live viewer on the canvas; `GraphRunner` skips unattached tunnels and injects `__tunnel_logs__` and `__tunnel_outputs__` into attached tunnels immediately after their parent finishes.
4. **`BaseNode.execute(self, inputs, params, ctx) -> dict[str, DataEnvelope]`**
   * Must be `async def`.
   * Offload blocking I/O or CPU work with `await asyncio.to_thread(...)` so the FastAPI/WebSocket PTY loop stays responsive.
   * Emit live progress lines via `await ctx.log("message", level="info"|"warn"|"error")`.

---

## 5. Real-World Recipes (API, AI Models, Tunnels, C++ Binaries)

### Recipe A: External REST API Node

Save as `plugins/shodan_lookup_node.py` (example template for any authenticated external API):

```python
from typing import Any
from urllib.error import HTTPError, URLError
import asyncio
import json
import os
import ssl
import urllib.request

from engine.bus import DataEnvelope
from engine.scope_guard import ScopeViolationError, build_scoped_opener
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec


class ShodanLookupNode(BaseNode):
    metadata = NodeMetadata(
        node_type="shodan_host",
        title="Shodan Host API",
        category="External APIs",
        description="Queries host intelligence from Shodan REST API.",
        color="#5b9eb8",
        inputs=[
            PortSpec(name="target_in", media_type="json", required=False),
        ],
        outputs=[
            PortSpec(name="intel", media_type="json"),
        ],
        params=[
            ParamSpec(name="ip", label="Target IP", field_type="string", default="", group="value"),
            ParamSpec(name="api_key_env", label="API Key Env Var", field_type="string", default="SHODAN_API_KEY", group="config"),
            ParamSpec(name="enforce_scope", label="Enforce ScopeGuard on API URL", field_type="bool", default=False, group="config"),
            ParamSpec(name="timeout", label="Timeout (sec)", field_type="int", default=10, group="config"),
        ],
        requires_scope_check=True,
    )

    def _build_url(self, ip: str, api_key: str) -> str:
        return f"https://api.shodan.io/shodan/host/{ip}?key={api_key}"

    def extract_targets(self, inputs: dict[str, DataEnvelope], params: dict[str, Any]) -> list[str]:
        if not bool(params.get("enforce_scope", False)):
            return []
        ip = str(params.get("ip", "")).strip()
        if not ip and "target_in" in inputs and isinstance(inputs["target_in"].payload, dict):
            ip = str(inputs["target_in"].payload.get("target", "")).strip()
        return [f"https://api.shodan.io/shodan/host/{ip}"] if ip else []

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        ip = str(params.get("ip", "")).strip()
        if not ip and "target_in" in inputs and isinstance(inputs["target_in"].payload, dict):
            ip = str(inputs["target_in"].payload.get("target", "")).strip()
        if not ip:
            raise ValueError("Target IP is required.")

        env_name = str(params.get("api_key_env", "SHODAN_API_KEY")).strip()
        api_key = os.getenv(env_name, "")
        if not api_key:
            raise RuntimeError(f"Environment variable '{env_name}' is not set.")

        enforce_scope = bool(params.get("enforce_scope", False))
        url = self._build_url(ip, api_key)
        if enforce_scope:
            ctx.scope_guard.validate_target(url)

        opener = build_scoped_opener(
            ctx.scope_guard if enforce_scope else None,
            ssl.create_default_context(),
        )
        timeout = max(1, int(params.get("timeout", 10)))

        def _fetch() -> dict[str, Any]:
            req = urllib.request.Request(url, headers={"User-Agent": "TitanNull/0.2"})
            try:
                with opener.open(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode("utf-8", errors="replace"))
            except ScopeViolationError:
                raise
            except HTTPError as err:
                body = err.read().decode("utf-8", errors="replace") if err.fp else ""
                raise RuntimeError(f"Shodan API HTTP {err.code}: {body}") from err
            except URLError as err:
                raise RuntimeError(f"Request error: {err}") from err

        await ctx.log(f"Querying Shodan intel for {ip}...")
        data = await asyncio.to_thread(_fetch)
        await ctx.log(f"Received {len(data.get('ports', []))} indexed port(s).")

        return {
            "intel": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="intel",
                media_type="json",
                payload=data,
            )
        }
```

---

### Recipe B: Local AI Model Node (Ollama / LLM)

Save as `plugins/ollama_llm_node.py` to run local LLMs (e.g. `llama3.2`, `qwen2.5-coder`, `deepseek-r1`) hosted by Ollama on `127.0.0.1:11434`—or adapt `_call_ollama` to call `llama-cpp-python`, `transformers`, or Gemini/OpenAI APIs.

```python
from typing import Any
import asyncio
import json
import urllib.request

from engine.bus import DataEnvelope
from engine.scope_guard import build_scoped_opener
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec


class OllamaLLMNode(BaseNode):
    metadata = NodeMetadata(
        node_type="ollama_llm",
        title="Ollama AI",
        category="AI & Inference",
        description="Runs local LLM inference against upstream JSON/text payloads via Ollama.",
        color="#9d78b8",
        inputs=[
            PortSpec(name="context_in", media_type="any", required=False),
        ],
        outputs=[
            PortSpec(name="response_text", media_type="text"),
            PortSpec(name="response_json", media_type="json"),
        ],
        params=[
            ParamSpec(name="model", label="Model Name", field_type="string", default="qwen2.5-coder:7b", group="value"),
            ParamSpec(
                name="system_prompt",
                label="System Prompt",
                field_type="code",
                default="You are a concise security and systems analyst. Summarize findings and risks clearly.",
                group="script",
            ),
            ParamSpec(
                name="user_prompt",
                label="User Prompt",
                field_type="code",
                default="Analyze the following operator payload:",
                group="script",
            ),
            ParamSpec(name="endpoint", label="Ollama Endpoint", field_type="string", default="http://127.0.0.1:11434/api/generate", group="config"),
            ParamSpec(name="timeout", label="Timeout (sec)", field_type="int", default=60, group="config"),
        ],
        requires_scope_check=True,
    )

    def extract_targets(self, inputs: dict[str, DataEnvelope], params: dict[str, Any]) -> list[str]:
        endpoint = str(params.get("endpoint", "")).strip()
        return [endpoint] if endpoint else []

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        endpoint = str(params.get("endpoint", "http://127.0.0.1:11434/api/generate")).strip()
        ctx.scope_guard.validate_target(endpoint)

        model = str(params.get("model", "qwen2.5-coder:7b")).strip()
        sys_prompt = str(params.get("system_prompt", "")).strip()
        usr_prompt = str(params.get("user_prompt", "")).strip()

        upstream = inputs.get("context_in")
        context_str = ""
        if upstream is not None:
            context_str = (
                json.dumps(upstream.payload, indent=2, default=str)
                if isinstance(upstream.payload, (dict, list))
                else str(upstream.payload)
            )

        full_prompt = f"{usr_prompt}\n\n{context_str}".strip()
        body = json.dumps({
            "model": model,
            "system": sys_prompt,
            "prompt": full_prompt,
            "stream": False,
        }).encode("utf-8")

        opener = build_scoped_opener(ctx.scope_guard)
        timeout = max(5, int(params.get("timeout", 60)))

        def _infer() -> dict[str, Any]:
            req = urllib.request.Request(
                endpoint,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with opener.open(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))

        await ctx.log(f"Running local inference with '{model}'...")
        raw_resp = await asyncio.to_thread(_infer)
        answer = str(raw_resp.get("response", "")).strip()
        await ctx.log(f"Inference complete ({len(answer)} chars).")

        return {
            "response_text": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="response_text",
                media_type="text",
                payload=answer,
            ),
            "response_json": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="response_json",
                media_type="json",
                payload={"model": model, "response": answer, "eval_count": raw_resp.get("eval_count")},
            ),
        }
```

---

### Recipe C: Custom AI Log-Watcher Tunnel (`is_tunnel=True`)

Because **any** node with `is_tunnel=True` automatically receives `__tunnel_logs__` and `__tunnel_outputs__` from its attached parent operator, you can create custom sideband AI/filter tunnels that attach to any node via the diamond anchor (`◇`).

Save as `plugins/custom/error_analyzer_tunnel.json`:

```json
{
  "node_type": "tunnel_error_summary",
  "title": "Error Summary Tunnel",
  "category": "Tunnels & Monitors",
  "description": "Custom sideband tunnel extracting warnings and errors from any parent node.",
  "color": "#b85c6b",
  "runner": "python",
  "is_tunnel": true,
  "inputs": [],
  "outputs": [
    { "name": "alerts", "media_type": "json" }
  ],
  "params": [],
  "code": [
    "alerts = [",
    "    line for line in parent_logs",
    "    if line.get('level') in ('warn', 'error')",
    "]",
    "outputs['alerts'] = {",
    "    'parent': parent_node_id,",
    "    'alert_count': len(alerts),",
    "    'alerts': alerts",
    "}"
  ]
}
```

Any non-`captured_log` output emitted by a tunnel node is automatically rendered inside its resizable in-card canvas viewer.

---

### Recipe D: Wrapping a Compiled Clang C++ Binary

When building high-speed native security or telemetry utilities in C/C++/Rust:

1. Compile your binary into `bin/` (e.g. `bin/my-scanner`).
2. Invoke it with `asyncio.create_subprocess_exec` (never `shell=True` with untrusted inputs), passing `--` before user targets to prevent option-injection:

```python
from pathlib import Path
import asyncio

from engine.bus import DataEnvelope
from engine.config import settings
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec


class NativeToolNode(BaseNode):
    metadata = NodeMetadata(
        node_type="native_probe",
        title="Native C++ Probe",
        category="Reconnaissance",
        description="Invokes a compiled C++ binary from bin/ cleanly.",
        color="#5b8ec9",
        inputs=[],
        outputs=[PortSpec(name="result", media_type="json")],
        params=[ParamSpec(name="target", label="Target", field_type="string", default="127.0.0.1", group="value")],
        requires_scope_check=True,
    )

    def extract_targets(self, inputs, params):
        t = str(params.get("target", "")).strip()
        return [t] if t else []

    async def execute(self, inputs, params, ctx: ExecutionContext):
        bin_path = Path(settings.bin_dir) / "my-scanner"
        if not bin_path.exists():
            raise FileNotFoundError(f"Compile binary first: {bin_path}")

        target = ctx.scope_guard.validate_target(str(params.get("target", "")))
        proc = await asyncio.create_subprocess_exec(
            str(bin_path), "--json", "--", target,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, err_b = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(err_b.decode("utf-8", errors="replace"))

        return {
            "result": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="result",
                media_type="json",
                payload=out_b.decode("utf-8", errors="replace"),
            )
        }
```

---

## 6. Testing & Hot-Reload Workflow

1. Save your new plugin to `plugins/<name>_node.py` or `plugins/custom/<name>.json`.
2. In Titan(0), click **Reload** at the top of the **Operators** panel (calls `POST /api/nodes/reload`).
3. Drag your new operator onto the canvas and click **▶ Execute**.
4. Inspect live logs via a **Log Tunnel** (`◇`), check materialized outputs in **Inspector → Output**, or inspect raw files under `_bus/<run_id>/`.

[← Back to README.md](../README.md)