/**
 * Titan(0) Detached Panel Window Host
 * Bootstraps a torn-out OS window (?panel=operators|inspector|pty|log),
 * keeps Operators Bus (_bus/) artifacts synced, forwards shortcuts & commands
 * to Main Window, and seamlessly re-docks on window close.
 */

import { state } from "./core/state.js";
import { WindowSync } from "./core/window_sync.js";
import { wsClient } from "./core/ws_client.js";
import { renderNodePalette } from "./graph/node_registry.js";
import { InspectorPanel } from "./panels/inspector.js";
import { TerminalPanel } from "./panels/terminal.js";

const params = new URLSearchParams(window.location.search);
const panelId = params.get("panel") || "inspector";
const initialSid = Number(params.get("sid") || 0);

const TITLES = {
  operators: "Operators",
  inspector: "Inspector",
  pty: "PTY Shell",
  log: "Execution Log",
};

document.title = `Titan(0) — ${TITLES[panelId] || "Panel"}`;
document.getElementById("detached-title").textContent = TITLES[panelId] || panelId;
document.getElementById(`view-${panelId}`)?.classList.remove("hidden");

const windowSync = new WindowSync("panel");
let hiddenByMain = false;

function reportBounds() {
  windowSync.post("panel:bounds", {
    panelId,
    x: window.screenX,
    y: window.screenY,
    w: window.outerWidth,
    h: window.outerHeight,
  });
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

window.addEventListener(
  "keydown",
  (ev) => {
    const key = ev.key.toLowerCase();
    let action = null;
    if (ev.ctrlKey && !ev.altKey && !ev.shiftKey) {
      if (key === "b") action = "operators";
      else if (key === "o") action = "inspector";
      else if (key === "t" || ev.key === "`") action = "pty";
    } else if (ev.altKey && !ev.ctrlKey) {
      if (key === "t") action = "pty";
      else if (key === "l") action = "log";
      else if (key === "f") action = "zen";
    }
    if (action) {
      ev.preventDefault();
      ev.stopPropagation();
      windowSync.post("panel:shortcut", { action });
    }
  },
  true
);

windowSync.on("panel:hide", (msg) => {
  if (msg.panelId === panelId) {
    hiddenByMain = true;
    window.close();
  }
});

function installStateCommandProxies() {
  const origRemove = state.removeNode.bind(state);
  state.removeNode = (nodeId) => {
    if (!windowSync._suppressStateBroadcast) {
      windowSync.post("cmd:remove-node", { nodeId });
    }
    return origRemove(nodeId);
  };

  const origUpdateParam = state.updateNodeParam.bind(state);
  state.updateNodeParam = (nodeId, key, value) => {
    if (!windowSync._suppressStateBroadcast) {
      windowSync.post("cmd:update-param", { nodeId, key, value });
    }
    return origUpdateParam(nodeId, key, value);
  };

  const origUpdateVisual = state.updateNodeVisual.bind(state);
  state.updateNodeVisual = (nodeId, visual) => {
    if (!windowSync._suppressStateBroadcast) {
      windowSync.post("cmd:update-visual", { nodeId, ...visual });
    }
    return origUpdateVisual(nodeId, visual);
  };

  const origSetCustomIO = state.setUseCustomIO.bind(state);
  state.setUseCustomIO = (nodeId, enabled) => {
    if (!windowSync._suppressStateBroadcast) {
      windowSync.post("cmd:set-custom-io", { nodeId, enabled });
    }
    return origSetCustomIO(nodeId, enabled);
  };

  const origUpdatePorts = state.updateCustomPorts.bind(state);
  state.updateCustomPorts = (nodeId, customInputs, customOutputs) => {
    if (!windowSync._suppressStateBroadcast) {
      windowSync.post("cmd:update-custom-ports", { nodeId, customInputs, customOutputs });
    }
    return origUpdatePorts(nodeId, customInputs, customOutputs);
  };

  const origSetTunnel = state.setTunnel.bind(state);
  state.setTunnel = (tunnelNodeId, targetNodeId) => {
    if (!windowSync._suppressStateBroadcast) {
      windowSync.post("cmd:set-tunnel", { tunnelNodeId, targetNodeId });
    }
    return origSetTunnel(tunnelNodeId, targetNodeId);
  };

  const origRemoveTunnelByNode = state.removeTunnelByNode.bind(state);
  state.removeTunnelByNode = (tunnelNodeId) => {
    if (!windowSync._suppressStateBroadcast) {
      windowSync.post("cmd:remove-tunnel-by-node", { tunnelNodeId });
    }
    return origRemoveTunnelByNode(tunnelNodeId);
  };
}

function addActionButton(label, onClick) {
  const bar = document.getElementById("detached-actions");
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "btn";
  btn.style.cssText = "padding:2px 7px; font-size:10px;";
  btn.textContent = label;
  btn.addEventListener("click", onClick);
  bar?.appendChild(btn);
}

function initDetachedPanel() {
  const actionsBar = document.getElementById("detached-actions");
  if (actionsBar) actionsBar.innerHTML = "";

  if (panelId === "operators") {
    addActionButton("Reload", () => windowSync.post("cmd:reload-plugins"));
    const paletteEl = document.getElementById("node-palette");
    state.on("catalog:updated", () => {
      renderNodePalette(paletteEl, (nodeType) =>
        windowSync.post("cmd:spawn-node", { nodeType })
      );
    });
    windowSync.on("sync:run-finished", () => refreshBusArtifacts());
    windowSync.on("sync:node-output", () => refreshBusArtifacts());
    windowSync.requestSnapshot();
    refreshBusArtifacts();
    return;
  }

  if (panelId === "inspector") {
    installStateCommandProxies();
    new InspectorPanel(document.getElementById("inspector-content"));
    windowSync.requestSnapshot();
    return;
  }

  if (panelId === "pty" || panelId === "log") {
    const terminal = new TerminalPanel({
      autoSpawnPty: panelId === "pty",
      attachSessionId: initialSid > 0 ? initialSid : null,
      onSessionChange: (sid) => windowSync.post("pty:child-session", { sessionId: sid }),
    });

    if (panelId === "pty") {
      addActionButton("New", () => terminal.spawnNewSession());
      addActionButton("Clear", () => terminal.clearPty());
    } else {
      addActionButton("Clear", () => terminal.clearLog());
      wsClient.on("run_started", (msg) => {
        terminal.appendLog(`--- Run #${msg.run_id} started ---`, "info");
      });
      wsClient.on("exec_log", (msg) => {
        terminal.appendLog(msg.message, msg.level || "info");
      });
      wsClient.on("run_finished", (msg) => {
        terminal.appendLog(
          `--- Run #${msg.run_id} ${msg.status.toUpperCase()} ---`,
          msg.status === "success" ? "info" : "error"
        );
      });
    }

    wsClient.connect();

    window.addEventListener("beforeunload", () => {
      if (panelId === "pty" && terminal.sessionId !== null) {
        terminal.detachSession();
      }
    });
  }
}

window.addEventListener("resize", reportBounds);
window.addEventListener("beforeunload", () => {
  reportBounds();
  if (!hiddenByMain) {
    windowSync.post("panel:redock", { panelId });
  }
});

initDetachedPanel();