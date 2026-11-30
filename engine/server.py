"""
Titan(0) Orchestrator HTTP & WebSocket Server
Enforces strict WebSocket Origin checks (CSWSH mitigation), single-flight
execution locking, REST endpoints, icon/panel serving, and PTY multiplexing.
"""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
import asyncio
import base64
import contextlib
import logging

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import uvicorn

from engine.bus import SharedBus
from engine.config import settings
from engine.core_client import CoreClient
from engine.custom_node_factory import save_custom_blueprint
from engine.graph_runner import GraphRunner, GraphValidationError
from engine.plugin_loader import PluginRegistry
from engine.scope_guard import ScopeGuard, ScopeViolationError

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("titannull.server")


def _is_allowed_ws_origin(origin: str | None) -> bool:
    """Allow WebSocket upgrades exclusively from local Titan(0) studio origins."""
    if not origin:
        return False
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https"):
        return False

    allowed_hosts = {"127.0.0.1", "localhost", "::1"}
    if settings.host not in ("0.0.0.0", "::", ""):
        allowed_hosts.add(settings.host)

    return parsed.hostname in allowed_hosts and parsed.port == settings.port


class StudioRuntime:
    """Holds shared runtime services, execution lock, and active WS subscriptions."""

    def __init__(self) -> None:
        settings.ensure_runtime_dirs()
        self.scope_guard = ScopeGuard()
        self.bus = SharedBus()
        self.registry = PluginRegistry()
        self.runner = GraphRunner(self.registry, self.scope_guard, self.bus)
        self.core_client = CoreClient()
        self.run_lock = asyncio.Lock()

        self.ws_clients: set[WebSocket] = set()
        self.pty_subscribers: dict[int, set[WebSocket]] = {}
        self.active_ptys: set[int] = set()
        self.last_run_id: str | None = None

    async def broadcast(self, event: dict[str, Any]) -> None:
        """Broadcast a studio event (graph status, logs, outputs) to all UI clients."""
        dead: list[WebSocket] = []
        for ws in list(self.ws_clients):
            try:
                await ws.send_json(event)
            except Exception:
                dead.append(ws)
        for ws in dead:
            await self.disconnect_ws(ws)

    async def send_to_pty_subscribers(self, session_id: int, event: dict[str, Any]) -> None:
        """Deliver PTY frames to WebSocket clients currently attached to that session."""
        subs = self.pty_subscribers.get(session_id)
        if not subs:
            return
        dead: list[WebSocket] = []
        for ws in list(subs):
            try:
                await ws.send_json(event)
            except Exception:
                dead.append(ws)
        for ws in dead:
            await self.disconnect_ws(ws)

    async def disconnect_ws(self, ws: WebSocket) -> None:
        """Clean up WebSocket memberships; keep PTYs alive while any studio window remains."""
        self.ws_clients.discard(ws)
        for subs in self.pty_subscribers.values():
            subs.discard(ws)

        if not self.ws_clients:
            for sid in list(self.active_ptys):
                with contextlib.suppress(Exception):
                    await self.core_client.close_pty(sid)
            self.active_ptys.clear()
            self.pty_subscribers.clear()


runtime = StudioRuntime()


async def _on_core_pty_output(session_id: int, data: bytes) -> None:
    encoded = base64.b64encode(data).decode("ascii")
    await runtime.send_to_pty_subscribers(
        session_id,
        {"type": "pty_output", "session_id": session_id, "data_b64": encoded},
    )


async def _on_core_pty_close(session_id: int, exit_code: int) -> None:
    await runtime.send_to_pty_subscribers(
        session_id,
        {"type": "pty_close", "session_id": session_id, "exit_code": exit_code},
    )
    runtime.pty_subscribers.pop(session_id, None)
    runtime.active_ptys.discard(session_id)


async def _on_core_error(session_id: int, message: str) -> None:
    logger.warning("Core IPC error (session=%s): %s", session_id, message)
    await runtime.broadcast(
        {"type": "exec_log", "level": "error", "message": f"[Core] {message}"}
    )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    runtime.core_client.on_pty_output = _on_core_pty_output
    runtime.core_client.on_pty_close = _on_core_pty_close
    runtime.core_client.on_error = _on_core_error
    await runtime.core_client.start()
    yield
    await runtime.core_client.stop()


app = FastAPI(title="Titan(0) Studio API", version="0.2.0", lifespan=lifespan)


if (settings.web_dir / "css").exists():
    app.mount("/css", StaticFiles(directory=str(settings.web_dir / "css")), name="css")
if (settings.web_dir / "js").exists():
    app.mount("/js", StaticFiles(directory=str(settings.web_dir / "js")), name="js")
if (settings.web_dir / "vendor").exists():
    app.mount("/vendor", StaticFiles(directory=str(settings.web_dir / "vendor")), name="vendor")


@app.get("/")
async def serve_index() -> FileResponse:
    index_path = settings.web_dir / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="web/index.html not found.")
    return FileResponse(index_path)


@app.get("/panel.html")
async def serve_panel() -> FileResponse:
    panel_path = settings.web_dir / "panel.html"
    if not panel_path.exists():
        raise HTTPException(status_code=404, detail="web/panel.html not found.")
    return FileResponse(panel_path)


@app.get("/TitanNull.png")
@app.get("/favicon.ico")
async def serve_icon() -> FileResponse:
    icon_path = settings.base_dir / "TitanNull.png"
    if not icon_path.exists():
        raise HTTPException(status_code=404, detail="TitanNull.png not found.")
    return FileResponse(icon_path, media_type="image/png")


@app.get("/api/health")
async def get_health() -> dict[str, Any]:
    core_ok = await runtime.core_client.ping(timeout=1.0) if runtime.core_client.is_connected else False
    return {
        "status": "ok",
        "core_connected": core_ok,
        "plugins": len(runtime.registry.list_catalog()),
    }


@app.get("/api/nodes")
async def list_nodes() -> dict[str, Any]:
    return {"nodes": runtime.registry.list_catalog()}


@app.post("/api/nodes/reload")
async def reload_nodes() -> dict[str, Any]:
    runtime.registry.reload()
    return {"nodes": runtime.registry.list_catalog()}


@app.post("/api/nodes/custom")
async def save_custom_node(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        custom_dir = settings.plugins_dir / "custom"
        saved_path = save_custom_blueprint(custom_dir, payload)
        runtime.registry.reload()
        return {"saved": saved_path.name, "nodes": runtime.registry.list_catalog()}
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err


@app.delete("/api/nodes/custom/{node_type}")
async def delete_custom_node(node_type: str) -> dict[str, Any]:
    safe_name = Path(node_type).name
    target = (settings.plugins_dir / "custom" / f"{safe_name}.json").resolve()
    custom_root = (settings.plugins_dir / "custom").resolve()
    if target.parent != custom_root or not target.is_file():
        raise HTTPException(status_code=404, detail="Custom blueprint not found.")
    target.unlink()
    runtime.registry.reload()
    return {"deleted": safe_name, "nodes": runtime.registry.list_catalog()}


@app.get("/api/scope")
async def get_scope() -> dict[str, Any]:
    return runtime.scope_guard.to_dict()


@app.put("/api/scope")
async def update_scope(payload: dict[str, Any]) -> dict[str, Any]:
    runtime.scope_guard.update_rules(payload)
    updated = runtime.scope_guard.to_dict()
    await runtime.broadcast({"type": "scope_updated", "scope": updated})
    return updated


@app.post("/api/graph/run")
async def run_graph(graph: dict[str, Any]) -> dict[str, Any]:
    if runtime.run_lock.locked():
        raise HTTPException(
            status_code=409,
            detail="A graph execution is already in progress.",
        )

    async with runtime.run_lock:
        try:
            result = await runtime.runner.run(graph, runtime.broadcast)
            runtime.last_run_id = result.get("run_id")
            return result
        except ScopeViolationError as err:
            await runtime.broadcast(
                {"type": "exec_log", "level": "error", "message": f"[ScopeGuard] {err}"}
            )
            raise HTTPException(status_code=403, detail=str(err)) from err
        except GraphValidationError as err:
            await runtime.broadcast(
                {"type": "exec_log", "level": "error", "message": f"[GraphError] {err}"}
            )
            raise HTTPException(status_code=400, detail=str(err)) from err
        except Exception as err:
            raise HTTPException(status_code=500, detail=str(err)) from err


@app.get("/api/bus/latest")
async def list_latest_bus_artifacts() -> dict[str, Any]:
    run_id = runtime.last_run_id
    if not run_id:
        return {"run_id": None, "files": []}

    run_path = runtime.bus.run_dir(run_id)
    files = [
        {"name": p.name, "size": p.stat().st_size}
        for p in sorted(run_path.iterdir())
        if p.is_file()
    ]
    return {"run_id": run_id, "files": files}


@app.get("/api/bus/{run_id}/{filename}")
async def download_bus_artifact(run_id: str, filename: str) -> FileResponse:
    run_path = runtime.bus.run_dir(run_id).resolve()
    candidate = (run_path / Path(filename).name).resolve()
    if candidate.parent != run_path or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Bus artifact not found.")
    return FileResponse(candidate, filename=candidate.name)


@app.websocket("/ws")
async def studio_websocket(ws: WebSocket) -> None:
    origin = ws.headers.get("origin")
    if not _is_allowed_ws_origin(origin):
        logger.warning("Rejected WebSocket connection from unauthorized Origin: %s", origin)
        await ws.close(code=1008)
        return

    await ws.accept()
    runtime.ws_clients.add(ws)

    try:
        while True:
            msg = await ws.receive_json()
            msg_type = msg.get("type")

            if msg_type == "ping":
                await ws.send_json({"type": "pong"})

            elif msg_type == "pty_spawn":
                cols = int(msg.get("cols", 80))
                rows = int(msg.get("rows", 24))
                try:
                    sid, pid = await runtime.core_client.spawn_pty(cols=cols, rows=rows)
                    runtime.active_ptys.add(sid)
                    runtime.pty_subscribers.setdefault(sid, set()).add(ws)
                    await ws.send_json({"type": "pty_spawned", "session_id": sid, "pid": pid})
                except Exception as exc:
                    await ws.send_json({"type": "pty_error", "message": str(exc)})

            elif msg_type == "pty_attach":
                sid = int(msg.get("session_id", 0))
                if sid > 0 and sid in runtime.active_ptys:
                    runtime.pty_subscribers.setdefault(sid, set()).add(ws)
                    await ws.send_json({"type": "pty_attached", "session_id": sid})
                else:
                    await ws.send_json({"type": "pty_detach_missing", "session_id": sid})

            elif msg_type == "pty_detach":
                sid = int(msg.get("session_id", 0))
                if sid in runtime.pty_subscribers:
                    runtime.pty_subscribers[sid].discard(ws)

            elif msg_type == "pty_input":
                sid = int(msg.get("session_id", 0))
                data_str = str(msg.get("data", ""))
                if sid > 0 and data_str:
                    await runtime.core_client.send_pty_input(sid, data_str.encode("utf-8"))

            elif msg_type == "pty_resize":
                sid = int(msg.get("session_id", 0))
                cols = int(msg.get("cols", 80))
                rows = int(msg.get("rows", 24))
                if sid > 0:
                    await runtime.core_client.resize_pty(sid, cols, rows)

            elif msg_type == "pty_close":
                sid = int(msg.get("session_id", 0))
                if sid > 0:
                    runtime.pty_subscribers.pop(sid, None)
                    runtime.active_ptys.discard(sid)
                    await runtime.core_client.close_pty(sid)

    except WebSocketDisconnect:
        await runtime.disconnect_ws(ws)
    except Exception:
        await runtime.disconnect_ws(ws)


if __name__ == "__main__":
    uvicorn.run(
        "engine.server:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        log_level="info",
    )