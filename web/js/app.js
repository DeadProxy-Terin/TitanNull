/**
 * Titan(0) Frontend Studio Entrypoint
 * Bootstraps state, WebSocket telemetry, multi-window sync, detachable panel
 * layout, the '?' help dropdown, project export/import, and guarded execution.
 */

import { LayoutManager } from "./core/layout_manager.js";
import { state } from "./core/state.js";
import { WindowSync } from "./core/window_sync.js";
import { wsClient } from "./core/ws_client.js";
import { GraphCanvas } from "./graph/canvas.js";
import { buildDemoPipeline, renderNodePalette } from "./graph/node_registry.js";
import { HelpMenu } from "./panels/help_menu.js";
import { InspectorPanel } from "./panels/inspector.js";
import { ScopeBarPanel } from "./panels/scope_bar.js";
import { TerminalPanel } from "./panels/terminal.js";

async function refreshHealth() {
  const badge = document.getElementById("core-status-badge");
  try {
    const resp = await fetch("/api/health");
    if (!resp.ok) throw new Error("Health endpoint failed");
    const data = await resp.json();
    state.coreConnected = Boolean(data.core_connected);

    if (badge) {
      badge.textContent = state.coreConnected ? "CORE: ONLINE" : "CORE: OFFLINE";
      badge.className = state.coreConnected ? "badge badge-ok" : "badge badge-warn";
    }
  } catch {
    state.coreConnected = false;
    if (badge) {
      badge.textContent = "CORE: OFFLINE";
      badge.className = "badge badge-warn";
    }
  }
}

async function refreshBusArtifacts() {
  const container = document.getElementById("bus-artifacts");
  if (!container) return;

  try {
    const resp = await fetch("/api/bus/latest");
    if (!resp.ok) return;
    const data = await resp.json();

    if (!data.run_id || !data.files || data.files.length === 0) {
      container.textContent = "Empty";
      return;
    }

    container.innerHTML = "";
    const runHeader = document.createElement("div");
    runHeader.style.cssText = "margin-bottom:4px; color:var(--accent-primary);";
    runHeader.textContent = `Run #${data.run_id}`;
    container.appendChild(runHeader);

    for (const file of data.files) {
      const link = document.createElement("a");
      link.href = `/api/bus/${encodeURIComponent(data.run_id)}/${encodeURIComponent(file.name)}`;
      link.target = "_blank";
      link.style.cssText =
        "display:flex; justify-content:space-between; padding:3px 5px; margin-bottom:2px; " +
        "border-radius:3px; background:var(--bg-elevated); color:var(--text-primary); text-decoration:none;";

      const nameSpan = document.createElement("span");
      nameSpan.style.cssText = "overflow:hidden; text-overflow:ellipsis; white-space:nowrap;";
      nameSpan.textContent = file.name;
      const sizeSpan = document.createElement("span");
      sizeSpan.style.cssText = "color:var(--text-muted); margin-left:6px; flex-shrink:0;";
      sizeSpan.textContent = `${file.size}B`;

      link.appendChild(nameSpan);
      link.appendChild(sizeSpan);
      container.appendChild(link);
    }
  } catch {
    // Keep existing artifact list on transient error
  }
}

async function loadCatalog() {
  const resp = await fetch("/api/nodes");
  if (!resp.ok) return;
  const data = await resp.json();
  state.setCatalog(data.nodes || []);
}

async function reloadPlugins(terminal) {
  const resp = await fetch("/api/nodes/reload", { method: "POST" });
  if (!resp.ok) return;
  const data = await resp.json();
  state.setCatalog(data.nodes || []);
  terminal.appendLog(`Reloaded ${state.catalog.length} operators.`, "info");
}

function downloadProjectJson() {
  const project = state.exportProject();
  const blob = new Blob([JSON.stringify(project, null, 2)], {
    type: "application/json",
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  a.href = url;
  a.download = `titan0-project-${stamp}.json`;
  a.click();
  URL.revokeObjectURL(url);
}

async function bootstrap() {
  const windowSync = new WindowSync("main");
  const terminal = new TerminalPanel({
    autoSpawnPty: false,
    onSessionChange: (sid) => windowSync.setPtySession(sid),
  });
  new InspectorPanel(document.getElementById("inspector-content"));
  new HelpMenu();
  const scopeBar = new ScopeBarPanel((msg, lvl) => terminal.appendLog(msg, lvl));
  const canvas = new GraphCanvas(document.getElementById("canvas-pane"));

  state.on("catalog:updated", () => {
    renderNodePalette(document.getElementById("node-palette"), (t) =>
      canvas.spawnNodeInCenter(t)
    );
  });

  const layoutManager = new LayoutManager(windowSync, {
    onPtyDockChange: (mode) => {
      if (mode === "window") {
        terminal.detachSession();
      } else if (mode === "docked") {
        if (windowSync.activePtySessionId) {
          terminal.attachExistingSession(windowSync.activePtySessionId);
        } else {
          terminal.spawnNewSession();
        }
      }
    },
    onLayoutApplied: (panels) => {
      if (panels.pty?.visible && panels.pty?.mode !== "window") {
        terminal.fitAndFocus();
      }
    },
  });

  const runBtn = document.getElementById("btn-run-graph");
  const importInput = document.getElementById("file-import-graph");

  wsClient.on("ws:open", () => {
    const ptyState = layoutManager.getPanelState("pty");
    if (ptyState?.visible && ptyState?.mode !== "window" && terminal.sessionId === null) {
      if (windowSync.activePtySessionId) {
        terminal.attachExistingSession(windowSync.activePtySessionId);
      } else {
        terminal.spawnNewSession();
      }
    }
  });

  windowSync.on("cmd:spawn-node", ({ nodeType }) => canvas.spawnNodeInCenter(nodeType));
  windowSync.on("cmd:remove-node", ({ nodeId }) => state.removeNode(nodeId));
  windowSync.on("cmd:update-param", ({ nodeId, key, value }) =>
    state.updateNodeParam(nodeId, key, value)
  );
  windowSync.on("cmd:update-visual", ({ nodeId, label, color }) =>
    state.updateNodeVisual(nodeId, { label, color })
  );
  windowSync.on("cmd:set-custom-io", ({ nodeId, enabled }) =>
    state.setUseCustomIO(nodeId, enabled)
  );
  windowSync.on("cmd:update-custom-ports", ({ nodeId, customInputs, customOutputs }) =>
    state.updateCustomPorts(nodeId, customInputs, customOutputs)
  );
  windowSync.on("cmd:set-tunnel", ({ tunnelNodeId, targetNodeId }) =>
    state.setTunnel(tunnelNodeId, targetNodeId)
  );
  windowSync.on("cmd:remove-tunnel-by-node", ({ tunnelNodeId }) =>
    state.removeTunnelByNode(tunnelNodeId)
  );
  windowSync.on("cmd:reload-plugins", () => reloadPlugins(terminal));
  windowSync.on("cmd:sync-catalog", ({ catalog }) => state.setCatalog(catalog || []));
  windowSync.on("pty:child-session", ({ sessionId }) => windowSync.setPtySession(sessionId));

  wsClient.on("run_started", (msg) => {
    state.isRunning = true;
    state.clearRunState();
    if (runBtn) runBtn.disabled = true;
    terminal.appendLog(`--- Run #${msg.run_id} started (${msg.order.length} nodes) ---`, "info");
  });

  wsClient.on("node_status", (msg) => {
    state.setNodeStatus(msg.node_id, msg.status);
  });

  wsClient.on("node_output", (msg) => {
    state.setNodeOutput(msg.node_id, msg.envelopes);
  });

  wsClient.on("exec_log", (msg) => {
    terminal.appendLog(msg.message, msg.level || "info");
    if (msg.node_id) {
      state.appendNodeLog(
        msg.node_id,
        msg.raw_message ?? msg.message,
        msg.level || "info",
        msg.ts || ""
      );
    }
  });

  wsClient.on("run_finished", (msg) => {
    state.isRunning = false;
    if (runBtn) runBtn.disabled = false;
    const lvl = msg.status === "success" ? "info" : "error";
    terminal.appendLog(`--- Run #${msg.run_id} finished: ${msg.status.toUpperCase()} ---`, lvl);
    if (msg.status !== "success") {
      layoutManager.setPanelVisible("log", true);
    }
    refreshBusArtifacts();
    windowSync.post("sync:run-finished", { runId: msg.run_id, status: msg.status });
  });

  wsClient.on("scope_updated", (msg) => {
    if (msg.scope) scopeBar.applyScopeState(msg.scope);
  });

  state.on("toast:error", (err) => terminal.appendLog(err, "error"));
  state.on("toast:info", (info) => terminal.appendLog(info, "info"));

  document.getElementById("btn-export-graph")?.addEventListener("click", () => {
    downloadProjectJson();
    terminal.appendLog("Exported Titan(0) project JSON.", "info");
  });

  document.getElementById("btn-import-graph")?.addEventListener("click", () => {
    importInput?.click();
  });

  importInput?.addEventListener("change", async () => {
    const file = importInput.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      if (!Array.isArray(parsed.nodes)) {
        throw new Error("Invalid project file: missing 'nodes' array.");
      }
      if (parsed.scope && typeof parsed.scope === "object") {
        const resp = await fetch("/api/scope", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(parsed.scope),
        });
        if (resp.ok) {
          scopeBar.applyScopeState(await resp.json());
        }
      }
      state.loadGraph(parsed);
      canvas.applyViewportFromState?.();
      terminal.appendLog(`Imported project '${file.name}' (${parsed.nodes.length} nodes).`, "info");
    } catch (err) {
      terminal.appendLog(`Import failed: ${err.message}`, "error");
    } finally {
      importInput.value = "";
    }
  });

  document.getElementById("btn-load-demo")?.addEventListener("click", () => {
    state.loadGraph(buildDemoPipeline());
    terminal.appendLog("Loaded demo pipeline.", "info");
  });

  document.getElementById("btn-clear-graph")?.addEventListener("click", () => {
    state.loadGraph({ nodes: [], edges: [], tunnels: [] });
  });

  document.getElementById("btn-reload-plugins")?.addEventListener("click", () =>
    reloadPlugins(terminal)
  );

  runBtn?.addEventListener("click", async () => {
    if (state.isRunning) return;

    // Lock immediately before fetch to prevent accidental double-click overlap
    state.isRunning = true;
    runBtn.disabled = true;
    const graphPayload = state.exportGraph();

    try {
      const resp = await fetch("/api/graph/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(graphPayload),
      });
      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        terminal.appendLog(`Execution rejected: ${errData.detail || resp.statusText}`, "error");
        layoutManager.setPanelVisible("log", true);
        state.isRunning = false;
        runBtn.disabled = false;
      }
    } catch (err) {
      terminal.appendLog(`Network error: ${err.message}`, "error");
      layoutManager.setPanelVisible("log", true);
      state.isRunning = false;
      runBtn.disabled = false;
    }
  });

  wsClient.connect();
  await Promise.all([refreshHealth(), loadCatalog(), scopeBar.fetchScope(), refreshBusArtifacts()]);
  state.loadGraph(buildDemoPipeline());

  setInterval(refreshHealth, 10000);
}

bootstrap();