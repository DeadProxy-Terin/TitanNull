/**
 * Titan(0) Reactive Studio State Store
 * Manages node catalog, graph topology, persistent monitor viewer sizes,
 * custom per-node I/O sockets, sideband tunnels, logs, and project export/import.
 */

const MAX_NODE_LOG_LINES = 2000;

class StudioState {
  constructor() {
    this.catalog = [];
    this.catalogByType = {};
    this.nodes = [];
    this.edges = [];
    this.tunnels = [];
    this.selectedNodeId = null;

    this.nodeStatuses = {};
    this.nodeOutputs = {};
    this.nodeLogs = {};
    this.scope = null;

    this.viewport = { panX: 40, panY: 40, zoom: 1.0 };
    this.coreConnected = false;
    this.wsConnected = false;
    this.isRunning = false;

    this._listeners = new Map();
    this._nodeCounter = 1;
  }

  on(eventName, handler) {
    if (!this._listeners.has(eventName)) {
      this._listeners.set(eventName, new Set());
    }
    this._listeners.get(eventName).add(handler);
    return () => this.off(eventName, handler);
  }

  off(eventName, handler) {
    const set = this._listeners.get(eventName);
    if (set) set.delete(handler);
  }

  emit(eventName, detail = null) {
    const set = this._listeners.get(eventName);
    if (!set) return;
    for (const handler of set) {
      handler(detail);
    }
  }

  setCatalog(items) {
    this.catalog = items || [];
    this.catalogByType = {};
    for (const meta of this.catalog) {
      this.catalogByType[meta.node_type] = meta;
    }
    this.emit("catalog:updated", this.catalog);
  }

  getNode(nodeId) {
    return this.nodes.find((n) => n.id === nodeId) || null;
  }

  selectNode(nodeId) {
    this.selectedNodeId = nodeId;
    this.emit("selection:changed", this.getNode(nodeId));
  }

  getEffectivePorts(node) {
    const meta = this.catalogByType[node.type];
    if (node.use_custom_io) {
      return {
        inputs: node.custom_inputs || [],
        outputs: node.custom_outputs || [],
      };
    }
    return {
      inputs: meta?.inputs || [],
      outputs: meta?.outputs || [],
    };
  }

  addNode(nodeType, x = 120, y = 120) {
    const meta = this.catalogByType[nodeType];
    if (!meta) return null;

    let candidateId = `${nodeType}_${this._nodeCounter++}`;
    while (this.getNode(candidateId)) {
      candidateId = `${nodeType}_${this._nodeCounter++}`;
    }

    const defaultParams = {};
    for (const param of meta.params || []) {
      defaultParams[param.name] = param.default;
    }

    const node = {
      id: candidateId,
      type: nodeType,
      label: "",
      color: "",
      viewerW: "",
      viewerH: "",
      use_custom_io: false,
      custom_inputs: [],
      custom_outputs: [],
      x: Math.round(x),
      y: Math.round(y),
      params: defaultParams,
    };

    this.nodes.push(node);
    this.nodeStatuses[node.id] = "idle";
    this.emit("graph:changed");
    this.selectNode(node.id);
    return node;
  }

  removeNode(nodeId) {
    this.nodes = this.nodes.filter((n) => n.id !== nodeId);
    this.edges = this.edges.filter(
      (e) => e.from_node !== nodeId && e.to_node !== nodeId
    );
    this.tunnels = this.tunnels.filter(
      (t) => t.tunnel_node !== nodeId && t.target_node !== nodeId
    );
    delete this.nodeStatuses[nodeId];
    delete this.nodeOutputs[nodeId];
    delete this.nodeLogs[nodeId];

    if (this.selectedNodeId === nodeId) {
      this.selectNode(null);
    }
    this.emit("graph:changed");
  }

  addEdge({ from_node, from_port, to_node, to_port }) {
    if (!from_node || !to_node || from_node === to_node) return false;

    const srcNode = this.getNode(from_node);
    const dstNode = this.getNode(to_node);
    if (!srcNode || !dstNode) return false;

    const srcPorts = this.getEffectivePorts(srcNode);
    const dstPorts = this.getEffectivePorts(dstNode);
    const outSpec = srcPorts.outputs.find((p) => p.name === from_port);
    const inSpec = dstPorts.inputs.find((p) => p.name === to_port);
    if (!outSpec || !inSpec) return false;

    if (
      outSpec.media_type !== "any" &&
      inSpec.media_type !== "any" &&
      outSpec.media_type !== inSpec.media_type
    ) {
      this.emit("toast:error", `Incompatible wire: ${outSpec.media_type} -> ${inSpec.media_type}`);
      return false;
    }

    this.edges = this.edges.filter(
      (e) => !(e.to_node === to_node && e.to_port === to_port)
    );

    const edgeId = `${from_node}:${from_port}->${to_node}:${to_port}`;
    this.edges.push({ id: edgeId, from_node, from_port, to_node, to_port });
    this.emit("graph:changed");
    return true;
  }

  removeEdge(edgeId) {
    this.edges = this.edges.filter((e) => e.id !== edgeId);
    this.emit("graph:changed");
  }

  setUseCustomIO(nodeId, enabled) {
    const node = this.getNode(nodeId);
    const meta = node ? this.catalogByType[node.type] : null;
    if (!node || !meta) return;

    node.use_custom_io = Boolean(enabled);
    if (
      node.use_custom_io &&
      node.custom_inputs.length === 0 &&
      node.custom_outputs.length === 0
    ) {
      node.custom_inputs = (meta.inputs || []).map((p) => ({
        name: p.name,
        media_type: p.media_type,
        required: false,
      }));
      node.custom_outputs = (meta.outputs || []).map((p) => ({
        name: p.name,
        media_type: p.media_type,
      }));
    }

    this._pruneOrphanEdges(nodeId);
    this.emit("graph:changed");
    if (this.selectedNodeId === nodeId) {
      this.emit("selection:changed", node);
    }
  }

  updateCustomPorts(nodeId, customInputs, customOutputs) {
    const node = this.getNode(nodeId);
    if (!node) return;
    node.custom_inputs = customInputs;
    node.custom_outputs = customOutputs;
    this._pruneOrphanEdges(nodeId);
    this.emit("graph:changed");
  }

  _pruneOrphanEdges(nodeId) {
    const node = this.getNode(nodeId);
    if (!node) return;
    const { inputs, outputs } = this.getEffectivePorts(node);
    const inNames = new Set(inputs.map((p) => p.name));
    const outNames = new Set(outputs.map((p) => p.name));

    this.edges = this.edges.filter((e) => {
      if (e.from_node === nodeId && !outNames.has(e.from_port)) return false;
      if (e.to_node === nodeId && !inNames.has(e.to_port)) return false;
      return true;
    });
  }

  setNodeViewerSize(nodeId, widthStr, heightStr) {
    const node = this.getNode(nodeId);
    if (!node) return;
    if (widthStr) node.viewerW = widthStr;
    if (heightStr) node.viewerH = heightStr;
  }

  setTunnel(tunnelNodeId, targetNodeId) {
    if (!tunnelNodeId || !targetNodeId || tunnelNodeId === targetNodeId) return false;
    const tNode = this.getNode(tunnelNodeId);
    const pNode = this.getNode(targetNodeId);
    if (!tNode || !pNode) return false;

    const tMeta = this.catalogByType[tNode.type];
    if (!tMeta?.is_tunnel) return false;

    this.tunnels = this.tunnels.filter((t) => t.tunnel_node !== tunnelNodeId);
    const id = `${tunnelNodeId}~>${targetNodeId}`;
    this.tunnels.push({ id, tunnel_node: tunnelNodeId, target_node: targetNodeId });
    this.emit("graph:changed");
    if (this.selectedNodeId === tunnelNodeId) {
      this.emit("selection:changed", tNode);
    }
    return true;
  }

  removeTunnel(tunnelId) {
    const existing = this.tunnels.find((t) => t.id === tunnelId);
    this.tunnels = this.tunnels.filter((t) => t.id !== tunnelId);
    this.emit("graph:changed");
    if (existing && this.selectedNodeId === existing.tunnel_node) {
      this.emit("selection:changed", this.getNode(existing.tunnel_node));
    }
  }

  removeTunnelByNode(tunnelNodeId) {
    this.tunnels = this.tunnels.filter((t) => t.tunnel_node !== tunnelNodeId);
    this.emit("graph:changed");
    if (this.selectedNodeId === tunnelNodeId) {
      this.emit("selection:changed", this.getNode(tunnelNodeId));
    }
  }

  getTunnelTarget(tunnelNodeId) {
    return this.tunnels.find((t) => t.tunnel_node === tunnelNodeId)?.target_node || null;
  }

  updateNodeParam(nodeId, key, value) {
    const node = this.getNode(nodeId);
    if (!node) return;
    node.params[key] = value;
    this.emit("node:param", { nodeId, key, value });
  }

  updateNodeVisual(nodeId, { label, color }) {
    const node = this.getNode(nodeId);
    if (!node) return;
    if (label !== undefined) node.label = label;
    if (color !== undefined) node.color = color;
    this.emit("node:visual", {
      nodeId,
      label: node.label,
      color: node.color,
    });
  }

  setNodeStatus(nodeId, status) {
    this.nodeStatuses[nodeId] = status;
    this.emit("node:status", { nodeId, status });
  }

  setNodeOutput(nodeId, envelopes) {
    this.nodeOutputs[nodeId] = envelopes;
    this.emit("node:output", { nodeId, envelopes });
  }

  appendNodeLog(nodeId, message, level = "info", ts = "") {
    if (!nodeId) return;
    if (!this.nodeLogs[nodeId]) {
      this.nodeLogs[nodeId] = [];
    }
    const entry = {
      ts: ts || new Date().toLocaleTimeString("en-GB", { hour12: false }),
      level,
      message,
    };
    const list = this.nodeLogs[nodeId];
    list.push(entry);
    if (list.length > MAX_NODE_LOG_LINES) {
      list.splice(0, list.length - MAX_NODE_LOG_LINES);
    }
    this.emit("node:log", { nodeId, entry });
  }

  clearRunState() {
    this.nodeStatuses = {};
    this.nodeOutputs = {};
    this.nodeLogs = {};
    for (const n of this.nodes) {
      this.nodeStatuses[n.id] = "idle";
    }
    this.emit("graph:changed");
    this.emit("selection:changed", this.getNode(this.selectedNodeId));
  }

  loadGraph(graphData) {
    if (graphData.viewport) {
      this.viewport = {
        panX: Number(graphData.viewport.panX ?? 40),
        panY: Number(graphData.viewport.panY ?? 40),
        zoom: Number(graphData.viewport.zoom ?? 1.0),
      };
    }

    this.nodes = (graphData.nodes || []).map((n) => ({
      id: n.id,
      type: n.type,
      label: n.label || "",
      color: n.color || "",
      viewerW: n.viewerW || "",
      viewerH: n.viewerH || "",
      use_custom_io: Boolean(n.use_custom_io),
      custom_inputs: Array.isArray(n.custom_inputs) ? n.custom_inputs.map((p) => ({ ...p })) : [],
      custom_outputs: Array.isArray(n.custom_outputs) ? n.custom_outputs.map((p) => ({ ...p })) : [],
      x: n.x ?? 80,
      y: n.y ?? 80,
      params: { ...(n.params || {}) },
    }));

    this.edges = (graphData.edges || []).map((e) => ({
      id: e.id || `${e.from_node}:${e.from_port}->${e.to_node}:${e.to_port}`,
      from_node: e.from_node,
      from_port: e.from_port,
      to_node: e.to_node,
      to_port: e.to_port,
    }));

    this.tunnels = (graphData.tunnels || []).map((t) => ({
      id: t.id || `${t.tunnel_node}~>${t.target_node}`,
      tunnel_node: t.tunnel_node,
      target_node: t.target_node,
    }));

    this.nodeStatuses = {};
    this.nodeOutputs = {};
    this.nodeLogs = {};
    this.selectNode(this.nodes[0]?.id || null);
    this.emit("graph:changed");
  }

  exportGraph() {
    return {
      nodes: this.nodes.map((n) => ({
        id: n.id,
        type: n.type,
        label: n.label || "",
        color: n.color || "",
        viewerW: n.viewerW || "",
        viewerH: n.viewerH || "",
        use_custom_io: Boolean(n.use_custom_io),
        custom_inputs: (n.custom_inputs || []).map((p) => ({ ...p })),
        custom_outputs: (n.custom_outputs || []).map((p) => ({ ...p })),
        x: n.x,
        y: n.y,
        params: { ...n.params },
      })),
      edges: this.edges.map((e) => ({ ...e })),
      tunnels: this.tunnels.map((t) => ({ ...t })),
    };
  }

  exportProject() {
    return {
      format: "titannull-project",
      version: 2,
      exported_at: new Date().toISOString(),
      scope: this.scope ? { ...this.scope } : null,
      viewport: { ...this.viewport },
      ...this.exportGraph(),
    };
  }
}

export const state = new StudioState();