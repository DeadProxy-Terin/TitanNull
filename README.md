<p align="center">
  <img src="./TitanNull.png" width="120" alt="TitanNull Logo" />
</p>

<h1 align="center">TitanNull — <code>Titan(0)</code></h1>

<p align="center">
  <strong>Have you ever imagined TouchDesigner—built for pentesting, live system telemetry, media pipelines, and limitless local tool orchestration?</strong>
</p>

<p align="center">
  <em>A local-first visual operator studio pairing a Clang C++20 native PTY daemon, a FastAPI DAG engine, and a zero-bundler TouchDesigner-inspired multi-window workspace.</em>
</p>

![Titan(0) Workspace](./docs/preview.png)

---

## Navigation

* **Repository Entry:** [`README.md`](./README.md)
* **Plugin & Extension SDK:** [`docs/PLUGIN_SDK.md`](./docs/PLUGIN_SDK.md)
* **Default Guardrail Rules:** [`config/default_scope.json`](./config/default_scope.json)

---

## Why TitanNull (`Titan(0)`)?

Security engineers, system operators, and tool builders usually end up juggling ten terminal tabs, fragile shell pipelines, and ad-hoc Python scripts just to wire `nmap` into a parser, run an HTTP audit, inspect host telemetry, or process media/packet streams.

**TitanNull (`Titan(0)`)** turns your machine into a modular visual control plane:

* **Visual Node-Graph DAG Orchestration:** Wire typed operators together (`json`, `text`, `binary`, `pcap-stream`, `audio`, `video`, `image`, `media-stream`, `any`) in an infinite pan/zoom canvas with topological scheduling.
* **Sideband Telemetry Tunnels (`◇`):** Attach translucent dashed **Tunnel** monitors onto any parent operator without touching its data ports or script—streaming un-truncated, per-node live logs inside resizable canvas windows.
* **Native Clang C++20 PTY Terminal (`xterm.js`):** Built-in interactive Linux shell backed by `forkpty()` over a binary Unix domain socket IPC daemon (`bin/titannull-core`). Packages installed via `pip` or `apt` inside the PTY are immediately importable by Python nodes **without restarting the server**.
* **Engagement Scope Guardrails (`ScopeGuard`):** Pre-flight, runtime, and HTTP redirect-hop (`301`/`302`/`307`/`308`) validation against CIDR allowlists, wildcard domains, BSSIDs, and hard blocklists (such as `169.254.169.254/32`).
* **Shared Data Bus (`_bus/`):** Every output `DataEnvelope` is materialized per run under `_bus/<run_id>/` (including automatic 24-byte `libpcap` global headers for `pcap-stream` and direct browser playback for `audio`/`video`/`image`).
* **No-Code `Custom` Builder & Hot-Reload SDK:** Create reusable operators directly from the UI (**Save to Palette**), drop JSON blueprints into `plugins/custom/`, or write full Python `BaseNode` plugins in `plugins/*_node.py`.
* **Detachable Multi-Window Desktop UI:** Drag any panel header (`⋮⋮`) to float inside the canvas or drag past the window edge to tear it out into a separate OS window synchronized via `BroadcastChannel` and `/ws`.

----
> **Project Status — Functional Prototype (`MIT`):**
> TitanNull is released as a working architectural prototype and sandbox. I'm sharing it in the hope that the ideas here—a lightweight C++20 PTY core, a Python DAG runner, no-code blueprints, and sideband telemetry tunnels—spark useful forks, custom plugins, or derivative tools.
>
> I won't be maintaining this full-time or implementing every feature request, so **forks, experiments, and PRs are warmly encouraged!** If you want to take the concept further (or fork it into your own tool), the codebase is intentionally modular and yours under MIT.
>
> ----
## Architecture Overview

```text
+-----------------------------------------------------------------------------+
|  Desktop / Browser UI (web/)                                                |
|  Vanilla ES6 Modules · TouchDesigner Dark Theme · xterm.js · Multi-Window   |
+-------------------------------------+---------------------------------------+
                                      | HTTP REST + /ws (Origin-locked)
                                      v
+-----------------------------------------------------------------------------+
|  Python 3 Orchestration Engine (engine/)                                    |
|  - FastAPI + Uvicorn (single-flight asyncio execution lock)                 |
|  - GraphRunner (Kahn DAG sort, custom I/O remapping, tunnel injection)      |
|  - ScopeGuard (CIDR/Domain/BSSID + ScopedRedirectHandler)                   |
|  - SharedBus (_bus/<run_id>/ materializer + libpcap header framing)         |
|  - PluginRegistry & CustomNodeFactory (plugins/*_node.py + custom/*.json)   |
+-------------------------------------+---------------------------------------+
                                      | Binary IPC (!BBHI 8-byte header)
                                      | Unix Domain Socket (/tmp/titannull_core.sock)
                                      v
+-----------------------------------------------------------------------------+
|  Clang C++20 Native Core Daemon (core/ -> bin/titannull-core)               |
|  - Zero external C++ dependencies (POSIX/Linux)                             |
|  - forkpty() non-blocking PTY sessions (64 KiB read cap per poll tick)      |
|  - poll() multiplexed AF_UNIX server (0600 owner-only permissions)          |
+-----------------------------------------------------------------------------+
```

---

## Project Structure

```text
TitanNull/
├── TitanNull.png                # Application icon (used by desktop & favicon)
├── Makefile                     # Builds Clang C++20 core, downloads xterm vendor, runs server
├── requirements.txt             # Minimal Python runtime dependencies
├── config/
│   └── default_scope.json       # Default ScopeGuard engagement allowlist/blocklist
├── core/                        # [Clang C++20] Native PTY & Unix IPC daemon
│   ├── include/
│   │   ├── titan_types.hpp      # 8-byte null-byte-safe IPC FrameHeader & opcodes
│   │   ├── pty_session.hpp      # RAII POSIX forkpty() wrapper
│   │   └── socket_server.hpp    # Non-blocking AF_UNIX poll() multiplexer
│   └── src/
│       ├── main.cpp
│       ├── pty_session.cpp
│       └── socket_server.cpp
├── engine/                      # [Python 3] Orchestration backend
│   ├── config.py                # Runtime paths & environment variable overrides
│   ├── scope_guard.py           # Target validation + HTTP redirect guardrail
│   ├── bus.py                   # DataEnvelope & _bus/ artifact materializer
│   ├── custom_node_factory.py   # Compiles plugins/custom/*.json into BaseNode classes
│   ├── plugin_loader.py         # Dynamic plugin & blueprint registry
│   ├── graph_runner.py          # Topological DAG scheduler + tunnel execution
│   ├── core_client.py           # Async Unix socket client + core process supervisor
│   └── server.py                # FastAPI REST + Origin-checked WebSocket server
├── plugins/                     # [Python 3] Modular operators (1 file = 1 node)
│   ├── base_node.py             # BaseNode, PortSpec, ParamSpec, NodeMetadata
│   ├── custom/                  # User-defined JSON blueprints & saved no-code presets
│   └── *_node.py                # Built-in security, media, bridge & universal nodes
├── launcher/                    # Desktop wrappers
│   ├── titan_desktop.py         # Cross-platform pywebview launcher (Windows/WSL2 & Linux)
│   └── launch_brave_app.ps1     # Zero-install Brave/Edge --app launcher (Windows)
├── docs/
│   └── PLUGIN_SDK.md            # Developer guide for API, AI, CLI & Tunnel plugins
└── web/                         # [HTML + CSS + Vanilla ES6 JS] Zero TypeScript/npm
    ├── index.html               # Main studio shell
    ├── panel.html               # Lightweight host for torn-out OS panel windows
    ├── css/
    ├── vendor/xterm/            # Offline xterm.js + FitAddon assets
    └── js/
```

---

## Built-In Operators

| Category | Operator | Description |
| :--- | :--- | :--- |
| **Scope & Input** | `Target Scope` | Entry node validating target IP/CIDR/host & port specs against `ScopeGuard`. |
| **Scope & Input** | `File I/O` | Read/write local text, JSON, or binary files. |
| **Reconnaissance** | `Nmap Scanner` | Asynchronous `nmap -oX -` scanner (no shell interpolation) emitting parsed JSON & raw XML. |
| **Web & Banner** | `HTTP Probe` | Inspects HTTP status, `Server` banners, `<title>`, and missing security headers (redirect-guarded). |
| **Transform & Splice** | `Python Bridge` | Lightweight inline Python transform splice for filtering bus payloads. |
| **Universal Tools** | `Python Tool Engine` | Full-power sync/`async def run(inputs, ctx)` Python runner with `.venv` cache refresh & multi-type outputs. |
| **Universal Tools** | `Shell / CLI Exec` | Runs any installed CLI tool or binary with live streaming output & `{{payload}}` interpolation. |
| **Universal Tools** | `HTTP / REST API` | Universal REST/Webhook/LLM API client (`GET`/`POST`/`PUT`/`PATCH`/`DELETE`) with `{{payload}}` templates. |
| **Custom Nodes** | `Custom` | No-code visual operator (`json_filter`, `regex_extract`, `cli_command`, `http_call`, `format_text`, `python_script`) saveable directly to the palette. |
| **Media & Streams** | `Media Input` | Reads local audio/video/image/binary files and probes metadata (`wave` / `ffprobe`). |
| **Media & Streams** | `Audio Synth / DSP` | Pure-Python PCM 16-bit WAV waveform synthesizer & WAV gain processor. |
| **Media & Streams** | `Media Stream` | Captures bounded HTTP chunks or transcodes streams via `ffmpeg`. |
| **Media & Streams** | `Media Output` | Saves media to disk and stages inline HTML5 `<audio>`, `<video>`, and `<img>` previews. |
| **Tunnels & Monitors** | `Log Tunnel` | Sideband monitor (`is_tunnel: true`) attaching to any parent node via translucent dashed links. |
| **PC Telemetry** | `System Monitor` | Example JSON blueprint (`plugins/custom/system_monitor.json`) reading host CPU/RAM/disk/uptime. |

---

## Quick Start

### 1. Linux / WSL2 Debian Prerequisites

```bash
sudo apt update && sudo apt install -y \
  clang build-essential make \
  python3 python3-pip python3-venv \
  nmap iputils-ping curl git
```

*(Optional for advanced media transcoding/probing: `sudo apt install -y ffmpeg`)*

### 2. Build Native Core, Vendor Assets & Python Environment

```bash
git clone https://github.com/DeadProxy-Terin/TitanNull.git
cd TitanNull

make check-env
make core
make vendor

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Launch TitanNull

* **Headless / Browser Mode (Linux & WSL2):**
  ```bash
  make run
  # Open http://127.0.0.1:8420
  ```

* **Native Desktop Window (Windows Host + WSL2 Debian Backend):**
  ```powershell
  pip install pywebview
  python launcher\titan_desktop.py
  ```
  *(Or zero-install Brave/Edge app window: `.\launcher\launch_brave_app.ps1`)*

* **Native Desktop Window (Arch / Debian / Ubuntu Linux):**
  ```bash
  pip install "pywebview[qt]"   # or distro packages python-pywebview + qt6-webengine
  python3 launcher/titan_desktop.py
  ```

---

## Controls & Keyboard Shortcuts

| Shortcut / Gesture | Action |
| :--- | :--- |
| `Ctrl + B` | Toggle **Operators** panel (Left) |
| `Ctrl + O` | Toggle **Inspector** panel (Right Top) |
| `Ctrl + T` / `Alt + T` / `Ctrl + `` ` `` | Toggle **PTY Shell** (`Ctrl+T` works natively inside `titan_desktop.py`) |
| `Alt + L` | Toggle **Execution Log** panel |
| `Alt + F` | **Zen Canvas** (hide/restore all panels while remembering layout positions) |
| `Delete` / `Backspace` | Remove selected operator (ignored while typing in inputs or PTY) |
| `Mouse Wheel` | Cursor-anchored zoom on the network canvas |
| `Drag Panel Header (⋮⋮)` | Float inside workspace, snap back to dock edge, or drag outside window edges to open a separate OS window |
| `Double-Click Panel Header` | Re-dock a floating panel |
| `Drag Socket (●)` | Connect typed data ports (click any wire to disconnect) |
| `Drag Diamond (◇)` | Attach a Tunnel node to any parent operator (click dashed wire to detach) |

---

## IPC & Security Design Notes

* **Null-Byte-Safe Native IPC (`core/include/titan_types.hpp`):** All frames between Python and `bin/titannull-core` use a packed 8-byte network-order `FrameHeader` (`!BBHI`: `opcode`, `flags`, `session_id`, `payload_len`), capped at `1 MiB` per frame. `PtySession::read_output()` bounds reads to `64 KiB` per `poll()` tick so terminal floods never starve `Ctrl+C` signals.
* **WebSocket Origin Lock:** `/ws` rejects browser upgrade requests whose `Origin` does not match local Titan(0) studio origins (`127.0.0.1` / `localhost` on `TITAN_PORT`), preventing Cross-Site WebSocket Hijacking (CSWSH).
* **Redirect-Safe ScopeGuard:** HTTP-capable nodes route requests through `ScopedRedirectHandler` so `3xx` redirects to blocked CIDRs (like cloud metadata `169.254.169.254/32`) or unauthorized external domains are rejected before connecting.

---

## Extending TitanNull

Want to add your own REST API integrations, local/cloud AI models (Ollama, `llama.cpp`, `whisper`, Gemini/OpenAI), custom sideband tunnels, or compiled C++ tools?

👉 **Read the full Developer Guide: [`docs/PLUGIN_SDK.md`](./docs/PLUGIN_SDK.md)**

---

## Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `TITAN_HOST` | `127.0.0.1` | Bind host for FastAPI server |
| `TITAN_PORT` | `8420` | HTTP & WebSocket port |
| `TITAN_CORE_SOCKET` | `/tmp/titannull_core.sock` | Unix domain socket path for `titannull-core` |
| `TITAN_BUS_DIR` | `./_bus` | Ephemeral artifact bus directory |
| `TITAN_SCOPE_FILE` | `./config/default_scope.json` | Initial scope guardrail JSON |
| `TITAN_GUI` | Auto (`edgechromium` / `qt` / `gtk`) | Override `pywebview` GUI backend |

----
## Ideas for Forks & Community Contributors

If you'd like to fork TitanNull or submit a PR, here are high-impact directions ready to explore:

* **Native Windows ConPTY (`core/`):** Add `#ifdef _WIN32` `CreatePseudoConsole` support to `core/src/pty_session.cpp` so the native core runs on Windows without WSL2.
* **Per-Node Container Sandboxing:** Wire `docker` SDK into `GraphRunner` so untrusted security nodes execute inside ephemeral Kali/Alpine containers.
* **AI Copilot & Analysis Tunnels:** Build `is_tunnel: true` nodes powered by Ollama / `llama.cpp` that watch any operator and summarize errors or findings in real time.
* **Custom Domain Forks:** Strip out the recon nodes and fork the engine (`Titan(0)`) into an FFmpeg media pipeline studio, local IoT monitor, or hardware testbench.
* **Prebuilt Packaging:** Publish AUR (`packaging/arch/PKGBUILD`), AppImage, or `.deb` packages.
----
