/**
 * Titan(0) Multi-Window BroadcastChannel Synchronizer
 * Keeps the main studio window and torn-out OS panel windows synchronized
 * without interrupting active input focus or dropping catalog/bus updates.
 */

import { state } from "./state.js";

const CHANNEL_NAME = "titan0-studio-sync";

export class WindowSync {
  constructor(role = "main") {
    this.role = role; // "main" | "panel"
    this.channel = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel(CHANNEL_NAME) : null;
    this.activePtySessionId = null;
    this._handlers = new Map();
    this._suppressStateBroadcast = false;

    if (this.channel) {
      this.channel.addEventListener("message", (ev) => {
        if (ev.data && ev.data.type) {
          this._handleMessage(ev.data);
        }
      });
    }

    if (this.role === "main") {
      this._bindMainStateForwarders();
    } else {
      this._bindPanelCatalogForwarder();
    }
  }

  on(type, handler) {
    if (!this._handlers.has(type)) {
      this._handlers.set(type, new Set());
    }
    this._handlers.get(type).add(handler);
    return () => this._handlers.get(type)?.delete(handler);
  }

  post(type, payload = {}) {
    this.channel?.postMessage({ type, ...payload });
  }

  setPtySession(sessionId) {
    this.activePtySessionId = sessionId;
    if (this.role === "main") {
      this.post("pty:session", { sessionId });
    }
  }

  requestSnapshot() {
    this.post("sync:request-snapshot");
  }

  buildSnapshot() {
    return {
      catalog: state.catalog,
      nodes: state.nodes,
      edges: state.edges,
      tunnels: state.tunnels,
      selectedNodeId: state.selectedNodeId,
      nodeStatuses: state.nodeStatuses,
      nodeOutputs: state.nodeOutputs,
      nodeLogs: state.nodeLogs,
      ptySessionId: this.activePtySessionId,
    };
  }

  _bindMainStateForwarders() {
    state.on("catalog:updated", (catalog) => {
      if (!this._suppressStateBroadcast) this.post("sync:catalog", { catalog });
    });

    state.on("graph:changed", () => {
      if (!this._suppressStateBroadcast) {
        this.post("sync:graph", {
          nodes: state.nodes,
          edges: state.edges,
          tunnels: state.tunnels,
          selectedNodeId: state.selectedNodeId,
        });
      }
    });

    state.on("selection:changed", (node) => {
      if (!this._suppressStateBroadcast) {
        this.post("sync:selection", { selectedNodeId: node ? node.id : null });
      }
    });

    state.on("node:status", ({ nodeId, status }) => {
      this.post("sync:node-status", { nodeId, status });
    });

    state.on("node:output", ({ nodeId, envelopes }) => {
      this.post("sync:node-output", { nodeId, envelopes });
    });

    state.on("node:log", ({ nodeId, entry }) => {
      this.post("sync:node-log", { nodeId, entry });
    });

    state.on("node:visual", ({ nodeId, label, color }) => {
      if (!this._suppressStateBroadcast) {
        this.post("sync:node-visual", { nodeId, label, color });
      }
    });
  }

  _bindPanelCatalogForwarder() {
    // When a detached Inspector saves or deletes a custom preset, sync to Main Window
    state.on("catalog:updated", (catalog) => {
      if (!this._suppressStateBroadcast) {
        this.post("cmd:sync-catalog", { catalog });
      }
    });
  }

  _handleMessage(msg) {
    const set = this._handlers.get(msg.type);
    if (set) {
      for (const fn of set) fn(msg);
    }

    if (this.role === "main") {
      if (msg.type === "sync:request-snapshot") {
        this.post("sync:snapshot", this.buildSnapshot());
      }
      return;
    }

    this._suppressStateBroadcast = true;
    try {
      if (msg.type === "sync:snapshot") {
        state.setCatalog(msg.catalog || []);
        state.nodes = msg.nodes || [];
        state.edges = msg.edges || [];
        state.tunnels = msg.tunnels || [];
        state.nodeStatuses = msg.nodeStatuses || {};
        state.nodeOutputs = msg.nodeOutputs || {};
        state.nodeLogs = msg.nodeLogs || {};
        state.selectedNodeId = msg.selectedNodeId || null;
        this.activePtySessionId = msg.ptySessionId || null;
        state.emit("graph:changed");
        state.emit("selection:changed", state.getNode(state.selectedNodeId));
      } else if (msg.type === "sync:catalog") {
        state.setCatalog(msg.catalog || []);
      } else if (msg.type === "sync:graph") {
        const prevSelected = state.selectedNodeId;
        state.nodes = msg.nodes || [];
        state.edges = msg.edges || [];
        state.tunnels = msg.tunnels || [];
        state.selectedNodeId = msg.selectedNodeId || null;
        state.emit("graph:changed");

        // Avoid re-rendering Inspector unnecessarily when the selected node did not change
        if (prevSelected !== state.selectedNodeId) {
          state.emit("selection:changed", state.getNode(state.selectedNodeId));
        }
      } else if (msg.type === "sync:selection") {
        state.selectNode(msg.selectedNodeId);
      } else if (msg.type === "sync:node-status") {
        state.setNodeStatus(msg.nodeId, msg.status);
      } else if (msg.type === "sync:node-output") {
        state.setNodeOutput(msg.nodeId, msg.envelopes);
      } else if (msg.type === "sync:node-log") {
        state.appendNodeLog(msg.nodeId, msg.entry.message, msg.entry.level, msg.entry.ts);
      } else if (msg.type === "sync:node-visual") {
        state.updateNodeVisual(msg.nodeId, { label: msg.label, color: msg.color });
      } else if (msg.type === "pty:session") {
        this.activePtySessionId = msg.sessionId;
      }
    } finally {
      this._suppressStateBroadcast = false;
    }
  }
}