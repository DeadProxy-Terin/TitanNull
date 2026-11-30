/**
 * Titan(0) TouchDesigner-Style Operator Network Canvas
 * Manages pan/zoom transforms synchronized with minor/major grid lines, smooth
 * operator dragging, dynamic custom I/O sockets (CSS.escape-safe), translucent
 * dashed tunnels, and size-persistent resizable telemetry viewers.
 */

import { state } from "../core/state.js";
import { getPortColor } from "./node_registry.js";

const SVG_NS = "http://www.w3.org/2000/svg";
const MIN_ZOOM = 0.35;
const MAX_ZOOM = 2.0;

function escapeSelectorAttr(value) {
  if (typeof CSS !== "undefined" && typeof CSS.escape === "function") {
    return CSS.escape(String(value));
  }
  return String(value).replace(/["\\]/g, "\\$&");
}

export class GraphCanvas {
  constructor(paneEl) {
    this.paneEl = paneEl;
    this.viewportEl = document.getElementById("canvas-viewport");
    this.wireLayerEl = document.getElementById("wire-layer");
    this.nodesLayerEl = document.getElementById("nodes-layer");
    this.zoomLabelEl = document.getElementById("zoom-label");

    this._nodeElements = new Map();
    this._tunnelViewers = new Map();
    this._resizeObservers = [];

    this._dragState = null;
    this._panState = null;
    this._wireDragState = null;
    this._tunnelDragState = null;
    this._hoveredTargetCard = null;
    this._previewPathEl = null;

    this._bindStateEvents();
    this._bindCanvasEvents();
    this._bindHudControls();
    this._applyViewportTransform();
  }

  // ---------------------------------------------------------------------------
  // State Subscriptions
  // ---------------------------------------------------------------------------

  _bindStateEvents() {
    state.on("graph:changed", () => this.renderAll());

    state.on("selection:changed", (selectedNode) => {
      const targetId = selectedNode ? selectedNode.id : null;
      for (const [nid, el] of this._nodeElements.entries()) {
        el.classList.toggle("selected", nid === targetId);
      }
    });

    state.on("node:status", ({ nodeId, status }) => {
      const el = this._nodeElements.get(nodeId);
      if (!el) return;
      el.classList.remove("status-idle", "status-running", "status-done", "status-error");
      el.classList.add(`status-${status}`);
      const badge = el.querySelector(".node-status-pill");
      if (badge) badge.textContent = status.toUpperCase();
    });

    state.on("node:visual", ({ nodeId }) => {
      this._applyNodeVisual(nodeId);
    });

    state.on("node:param", ({ nodeId }) => {
      const node = state.getNode(nodeId);
      const meta = node ? state.catalogByType[node.type] : null;
      if (meta?.is_tunnel) {
        this._refreshTunnelViewer(nodeId);
      }
    });

    state.on("node:log", ({ nodeId, entry }) => {
      for (const t of state.tunnels) {
        if (t.target_node === nodeId) {
          this._appendTunnelLogEntry(t.tunnel_node, entry);
        }
      }
    });

    state.on("node:output", ({ nodeId, envelopes }) => {
      const node = state.getNode(nodeId);
      const meta = node ? state.catalogByType[node.type] : null;
      if (meta?.is_tunnel) {
        this._appendTunnelCustomOutputs(nodeId, envelopes);
      }
    });
  }

  // ---------------------------------------------------------------------------
  // Viewport Pan, Zoom, Drop & Global Pointer Handling
  // ---------------------------------------------------------------------------

  _bindCanvasEvents() {
    if (!this.paneEl) return;

    this.paneEl.addEventListener("mousedown", (ev) => {
      if (ev.button !== 0 && ev.button !== 1) return;
      const onBackground =
        ev.target === this.paneEl ||
        ev.target === this.viewportEl ||
        ev.target === this.wireLayerEl;

      if (!onBackground) return;

      if (ev.button === 0 && state.selectedNodeId !== null) {
        state.selectNode(null);
      }

      this._panState = {
        startX: ev.clientX,
        startY: ev.clientY,
        origPanX: state.viewport.panX,
        origPanY: state.viewport.panY,
      };
      this.paneEl.style.cursor = "grabbing";
    });

    this.paneEl.addEventListener(
      "wheel",
      (ev) => {
        if (ev.target.closest?.(".tunnel-log-viewer")) return;

        ev.preventDefault();
        const rect = this.paneEl.getBoundingClientRect();
        const mouseX = ev.clientX - rect.left;
        const mouseY = ev.clientY - rect.top;

        const vp = state.viewport;
        const worldX = (mouseX - vp.panX) / vp.zoom;
        const worldY = (mouseY - vp.panY) / vp.zoom;

        const factor = ev.deltaY < 0 ? 1.1 : 0.9;
        vp.zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, vp.zoom * factor));
        vp.panX = mouseX - worldX * vp.zoom;
        vp.panY = mouseY - worldY * vp.zoom;

        this._applyViewportTransform();
      },
      { passive: false }
    );

    this.paneEl.addEventListener("dragover", (ev) => {
      ev.preventDefault();
      ev.dataTransfer.dropEffect = "copy";
    });

    this.paneEl.addEventListener("drop", (ev) => {
      ev.preventDefault();
      const nodeType = ev.dataTransfer.getData("text/titan-node-type");
      if (!nodeType) return;
      const world = this._clientToWorld(ev.clientX, ev.clientY);
      state.addNode(nodeType, world.x - 102, world.y - 18);
    });

    window.addEventListener("mousemove", (ev) => {
      if (this._panState) {
        state.viewport.panX = this._panState.origPanX + (ev.clientX - this._panState.startX);
        state.viewport.panY = this._panState.origPanY + (ev.clientY - this._panState.startY);
        this._applyViewportTransform();
        return;
      }

      if (this._dragState) {
        const { node, el, startClientX, startClientY, origX, origY } = this._dragState;
        const dx = (ev.clientX - startClientX) / state.viewport.zoom;
        const dy = (ev.clientY - startClientY) / state.viewport.zoom;
        node.x = Math.round(origX + dx);
        node.y = Math.round(origY + dy);
        el.style.left = `${node.x}px`;
        el.style.top = `${node.y}px`;
        this.renderWires();
        return;
      }

      if (this._wireDragState) {
        const world = this._clientToWorld(ev.clientX, ev.clientY);
        this._updatePreviewWire(world.x, world.y);
        return;
      }

      if (this._tunnelDragState) {
        const world = this._clientToWorld(ev.clientX, ev.clientY);
        this._updateTunnelPreview(world.x, world.y, ev.clientX, ev.clientY);
      }
    });

    window.addEventListener("mouseup", (ev) => {
      if (this._panState) {
        this._panState = null;
        this.paneEl.style.cursor = "default";
      }

      if (this._dragState) {
        this._dragState.headerEl.style.cursor = "grab";
        this._dragState = null;
      }

      if (this._wireDragState) {
        this._completeWireDrag(ev.clientX, ev.clientY);
      }

      if (this._tunnelDragState) {
        this._completeTunnelDrag(ev.clientX, ev.clientY);
      }
    });

    window.addEventListener("keydown", (ev) => {
      if (ev.key !== "Delete" && ev.key !== "Backspace") return;
      const active = document.activeElement;
      if (
        active &&
        (active.tagName === "INPUT" ||
          active.tagName === "TEXTAREA" ||
          active.tagName === "SELECT" ||
          active.id === "pty-container" ||
          active.closest("#pty-container"))
      ) {
        return;
      }
      if (state.selectedNodeId) {
        ev.preventDefault();
        state.removeNode(state.selectedNodeId);
      }
    });
  }

  _bindHudControls() {
    document.getElementById("btn-zoom-in")?.addEventListener("click", () => {
      this._zoomCentered(1.15);
    });
    document.getElementById("btn-zoom-out")?.addEventListener("click", () => {
      this._zoomCentered(0.87);
    });
    document.getElementById("btn-reset-view")?.addEventListener("click", () => {
      state.viewport = { panX: 40, panY: 40, zoom: 1.0 };
      this._applyViewportTransform();
    });
  }

  _zoomCentered(factor) {
    const rect = this.paneEl.getBoundingClientRect();
    const cx = rect.width / 2;
    const cy = rect.height / 2;
    const vp = state.viewport;
    const worldX = (cx - vp.panX) / vp.zoom;
    const worldY = (cy - vp.panY) / vp.zoom;

    vp.zoom = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, vp.zoom * factor));
    vp.panX = cx - worldX * vp.zoom;
    vp.panY = cy - worldY * vp.zoom;
    this._applyViewportTransform();
  }

  applyViewportFromState() {
    this._applyViewportTransform();
  }

  _applyViewportTransform() {
    const { panX, panY, zoom } = state.viewport;
    if (this.viewportEl) {
      this.viewportEl.style.transform = `translate(${panX}px, ${panY}px) scale(${zoom})`;
    }
    if (this.paneEl) {
      const minor = 28 * zoom;
      const major = 140 * zoom;
      this.paneEl.style.backgroundSize =
        `${minor}px ${minor}px, ${minor}px ${minor}px, ${major}px ${major}px, ${major}px ${major}px`;
      this.paneEl.style.backgroundPosition = `${panX}px ${panY}px`;
    }
    if (this.zoomLabelEl) {
      this.zoomLabelEl.textContent = `${Math.round(zoom * 100)}%`;
    }
  }

  _clientToWorld(clientX, clientY) {
    const rect = this.paneEl.getBoundingClientRect();
    return {
      x: (clientX - rect.left - state.viewport.panX) / state.viewport.zoom,
      y: (clientY - rect.top - state.viewport.panY) / state.viewport.zoom,
    };
  }

  spawnNodeInCenter(nodeType) {
    const rect = this.paneEl.getBoundingClientRect();
    const jitter = (state.nodes.length % 5) * 24;
    const world = this._clientToWorld(
      rect.left + rect.width / 2 + jitter,
      rect.top + rect.height / 2 + jitter
    );
    state.addNode(nodeType, world.x - 102, world.y - 36);
  }

  // ---------------------------------------------------------------------------
  // Node Card, Custom Visuals & Persistent Tunnel Viewer Rendering
  // ---------------------------------------------------------------------------

  _snapshotTunnelSizes() {
    for (const [nid, refs] of this._tunnelViewers.entries()) {
      const el = refs.viewerEl;
      if (el && (el.style.width || el.style.height)) {
        state.setNodeViewerSize(nid, el.style.width, el.style.height);
      }
    }
  }

  renderAll() {
    if (!this.nodesLayerEl) return;

    this._snapshotTunnelSizes();

    // Disconnect previous ResizeObservers before rebuilding DOM nodes
    for (const ro of this._resizeObservers) {
      ro.disconnect();
    }
    this._resizeObservers = [];

    this.nodesLayerEl.innerHTML = "";
    this._nodeElements.clear();
    this._tunnelViewers.clear();

    for (const node of state.nodes) {
      const card = this._createNodeElement(node);
      if (card) {
        this.nodesLayerEl.appendChild(card);
        this._nodeElements.set(node.id, card);
      }
    }

    for (const tunnelNodeId of this._tunnelViewers.keys()) {
      this._refreshTunnelViewer(tunnelNodeId);
    }

    requestAnimationFrame(() => this.renderWires());
  }

  _applyNodeVisual(nodeId) {
    const card = this._nodeElements.get(nodeId);
    const node = state.getNode(nodeId);
    const meta = node ? state.catalogByType[node.type] : null;
    if (!card || !node || !meta) return;

    const customLabel = (node.label || "").trim();
    const accentColor = node.color || meta.color || "var(--accent-primary)";

    const header = card.querySelector(".node-header");
    const colorDot = card.querySelector(".node-color-dot");
    const titleSpan = card.querySelector(".node-title-text");
    const subSpan = card.querySelector(".node-subtitle");
    const anchor = card.querySelector(".tunnel-anchor");

    if (header) header.style.borderTop = `2px solid ${accentColor}`;
    if (colorDot) colorDot.style.backgroundColor = accentColor;
    if (anchor) anchor.style.borderColor = accentColor;
    if (titleSpan) titleSpan.textContent = customLabel || meta.title;
    if (subSpan) {
      subSpan.textContent = customLabel ? meta.title : "";
      subSpan.style.display = customLabel ? "block" : "none";
    }

    for (const t of state.tunnels) {
      if (t.target_node === nodeId) {
        this._refreshTunnelViewer(t.tunnel_node);
      }
    }

    requestAnimationFrame(() => this.renderWires());
  }

  _createNodeElement(node) {
    const meta = state.catalogByType[node.type];
    if (!meta) return null;

    const status = state.nodeStatuses[node.id] || "idle";
    const customLabel = (node.label || "").trim();
    const accentColor = node.color || meta.color || "var(--accent-primary)";
    const { inputs, outputs } = state.getEffectivePorts(node);

    const card = document.createElement("div");
    card.className = `node-card status-${status}`;
    if (state.selectedNodeId === node.id) {
      card.classList.add("selected");
    }
    card.style.left = `${node.x}px`;
    card.style.top = `${node.y}px`;
    card.dataset.nodeId = node.id;

    card.addEventListener("mousedown", (ev) => {
      ev.stopPropagation();
      if (state.selectedNodeId !== node.id) {
        state.selectNode(node.id);
      }
    });

    const header = document.createElement("div");
    header.className = "node-header";
    header.style.borderTop = `2px solid ${accentColor}`;

    const headerLeft = document.createElement("div");
    headerLeft.style.cssText = "display:flex; align-items:center; gap:6px; min-width:0;";

    if (meta.is_tunnel) {
      const anchor = document.createElement("div");
      anchor.className = "tunnel-anchor";
      anchor.style.borderColor = accentColor;
      anchor.title = "Drag onto any parent node";
      anchor.addEventListener("mousedown", (ev) => {
        if (ev.button !== 0) return;
        ev.stopPropagation();
        this._beginTunnelDrag(node.id, anchor, accentColor);
      });
      headerLeft.appendChild(anchor);
    } else {
      const colorDot = document.createElement("span");
      colorDot.className = "node-color-dot";
      colorDot.style.cssText =
        `width:7px; height:7px; border-radius:2px; flex-shrink:0; background:${accentColor};`;
      headerLeft.appendChild(colorDot);
    }

    const titleBlock = document.createElement("div");
    titleBlock.style.cssText = "display:flex; flex-direction:column; min-width:0;";

    const titleSpan = document.createElement("span");
    titleSpan.className = "node-title-text";
    titleSpan.textContent = customLabel || meta.title;

    const subSpan = document.createElement("span");
    subSpan.className = "node-subtitle";
    subSpan.style.cssText =
      "font-size:9.5px; font-weight:400; color:var(--text-muted); font-family:var(--font-mono);";
    subSpan.textContent = customLabel ? meta.title : "";
    subSpan.style.display = customLabel ? "block" : "none";

    titleBlock.appendChild(titleSpan);
    titleBlock.appendChild(subSpan);
    headerLeft.appendChild(titleBlock);

    const statusPill = document.createElement("span");
    statusPill.className = "node-status-pill";
    statusPill.style.cssText =
      "font-family:var(--font-mono); font-size:9.5px; color:var(--text-muted); margin-left:8px; flex-shrink:0;";
    statusPill.textContent = status.toUpperCase();

    header.appendChild(headerLeft);
    header.appendChild(statusPill);

    header.addEventListener("mousedown", (ev) => {
      if (ev.button !== 0) return;
      ev.stopPropagation();
      if (state.selectedNodeId !== node.id) {
        state.selectNode(node.id);
      }
      header.style.cursor = "grabbing";
      this._dragState = {
        node,
        el: card,
        headerEl: header,
        startClientX: ev.clientX,
        startClientY: ev.clientY,
        origX: node.x,
        origY: node.y,
      };
    });

    card.appendChild(header);

    if (meta.is_tunnel) {
      this._buildTunnelCardBody(card, node);
    }

    if (inputs.length > 0 || outputs.length > 0) {
      const body = document.createElement("div");
      body.className = "node-body";

      const inputsCol = document.createElement("div");
      inputsCol.className = "ports-col inputs";
      for (const port of inputs) {
        inputsCol.appendChild(this._createPortRow(node.id, port, "input"));
      }

      const outputsCol = document.createElement("div");
      outputsCol.className = "ports-col outputs";
      for (const port of outputs) {
        outputsCol.appendChild(this._createPortRow(node.id, port, "output"));
      }

      body.appendChild(inputsCol);
      body.appendChild(outputsCol);
      card.appendChild(body);
    }

    return card;
  }

  _buildTunnelCardBody(card, node) {
    const toolbar = document.createElement("div");
    toolbar.className = "tunnel-log-toolbar";

    const targetLabel = document.createElement("span");
    targetLabel.className = "tunnel-target-label";

    const btnGroup = document.createElement("div");
    btnGroup.style.cssText = "display:flex; gap:4px;";

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "btn";
    copyBtn.style.cssText = "padding:1px 5px; font-size:10px;";
    copyBtn.textContent = "Copy";

    const clearBtn = document.createElement("button");
    clearBtn.type = "button";
    clearBtn.className = "btn";
    clearBtn.style.cssText = "padding:1px 5px; font-size:10px;";
    clearBtn.textContent = "Clear";

    btnGroup.appendChild(copyBtn);
    btnGroup.appendChild(clearBtn);
    toolbar.appendChild(targetLabel);
    toolbar.appendChild(btnGroup);

    const viewer = document.createElement("div");
    viewer.className = "tunnel-log-viewer";

    if (node.viewerW) viewer.style.width = node.viewerW;
    if (node.viewerH) viewer.style.height = node.viewerH;

    viewer.addEventListener("mousedown", (ev) => ev.stopPropagation());

    copyBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      navigator.clipboard?.writeText(viewer.innerText || "");
      copyBtn.textContent = "Copied";
      setTimeout(() => {
        copyBtn.textContent = "Copy";
      }, 900);
    });

    clearBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      viewer.innerHTML = "";
    });

    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(() => {
        if (viewer.style.width || viewer.style.height) {
          state.setNodeViewerSize(node.id, viewer.style.width, viewer.style.height);
        }
        this.renderWires();
      });
      ro.observe(viewer);
      this._resizeObservers.push(ro);
    }

    card.appendChild(toolbar);
    card.appendChild(viewer);
    this._tunnelViewers.set(node.id, { viewerEl: viewer, targetLabelEl: targetLabel });
  }

  _refreshTunnelViewer(tunnelNodeId) {
    const refs = this._tunnelViewers.get(tunnelNodeId);
    const node = state.getNode(tunnelNodeId);
    if (!refs || !node) return;

    const targetId = state.getTunnelTarget(tunnelNodeId);
    const parentNode = targetId ? state.getNode(targetId) : null;
    const parentMeta = parentNode ? state.catalogByType[parentNode.type] : null;

    if (parentNode) {
      const pName = parentNode.label?.trim() || parentMeta?.title || parentNode.type;
      refs.targetLabelEl.textContent = `Target: ${pName}`;
      refs.targetLabelEl.style.color = "var(--accent-primary)";
    } else {
      refs.targetLabelEl.textContent = "Unattached";
      refs.targetLabelEl.style.color = "var(--text-muted)";
    }

    refs.viewerEl.innerHTML = "";
    if (!targetId) {
      refs.viewerEl.textContent = "Drag diamond anchor onto any parent operator.";
      return;
    }

    const logs = state.nodeLogs[targetId] || [];
    if (logs.length === 0) {
      const waitEl = document.createElement("div");
      waitEl.style.color = "var(--text-muted)";
      waitEl.textContent = `Attached to ${targetId}. Waiting...`;
      refs.viewerEl.appendChild(waitEl);
    } else {
      for (const entry of logs) {
        this._appendTunnelLogEntry(tunnelNodeId, entry);
      }
    }

    const ownOutputs = state.nodeOutputs[tunnelNodeId];
    if (ownOutputs) {
      this._appendTunnelCustomOutputs(tunnelNodeId, ownOutputs);
    }
  }

  _appendTunnelLogEntry(tunnelNodeId, entry) {
    const refs = this._tunnelViewers.get(tunnelNodeId);
    const node = state.getNode(tunnelNodeId);
    if (!refs || !node) return;

    const viewer = refs.viewerEl;
    if (
      viewer.firstElementChild &&
      viewer.firstElementChild.textContent?.startsWith("Attached to ")
    ) {
      viewer.innerHTML = "";
    }

    const showTs = node.params?.show_timestamps !== false;
    const wrapLines = node.params?.wrap_lines !== false;
    const autoScroll = node.params?.auto_scroll !== false;
    const maxLines = Math.max(50, Number(node.params?.max_lines || 1000));

    const line = document.createElement("div");
    line.className = `tunnel-log-line ${wrapLines ? "wrap" : "nowrap"}`;
    line.textContent = showTs && entry.ts ? `[${entry.ts}] ${entry.message}` : entry.message;

    if (entry.level === "error") line.style.color = "var(--accent-err)";
    else if (entry.level === "warn") line.style.color = "var(--accent-warn)";

    viewer.appendChild(line);
    while (viewer.childElementCount > maxLines) {
      viewer.firstElementChild?.remove();
    }
    if (autoScroll) {
      viewer.scrollTop = viewer.scrollHeight;
    }
  }

  _appendTunnelCustomOutputs(tunnelNodeId, envelopes) {
    const refs = this._tunnelViewers.get(tunnelNodeId);
    if (!refs || !envelopes) return;

    const customEntries = Object.entries(envelopes).filter(
      ([portName, env]) => !(portName === "captured_log" && env.media_type === "text")
    );
    if (customEntries.length === 0) return;

    const viewer = refs.viewerEl;
    for (const [portName, env] of customEntries) {
      const block = document.createElement("div");
      block.style.cssText =
        "margin-top:6px; padding-top:6px; border-top:1px dashed var(--border-strong); color:var(--accent-ok);";
      const body =
        typeof env.preview === "string"
          ? env.preview
          : JSON.stringify(env.preview, null, 2);
      block.textContent = `[${portName} · ${env.media_type}]\n${body}`;
      block.style.whiteSpace = "pre-wrap";
      viewer.appendChild(block);
    }
    viewer.scrollTop = viewer.scrollHeight;
  }

  _createPortRow(nodeId, portSpec, direction) {
    const row = document.createElement("div");
    row.className = "port-row";

    const dot = document.createElement("div");
    dot.className = "port-dot";
    const portColor = getPortColor(portSpec.media_type);
    dot.style.backgroundColor = portColor;
    dot.title = `${portSpec.name} (${portSpec.media_type})`;

    dot.dataset.nodeId = nodeId;
    dot.dataset.portName = portSpec.name;
    dot.dataset.direction = direction;
    dot.dataset.mediaType = portSpec.media_type;

    dot.addEventListener("mousedown", (ev) => {
      if (ev.button !== 0) return;
      ev.stopPropagation();
      this._beginWireDrag(dot, portColor);
    });

    const label = document.createElement("span");
    label.textContent = portSpec.name;

    row.appendChild(dot);
    row.appendChild(label);
    return row;
  }

  // ---------------------------------------------------------------------------
  // SVG Wires: Data Edges (Solid) + Sideband Tunnels (Translucent Dashed)
  // ---------------------------------------------------------------------------

  _getSocketWorldCenter(nodeId, portName, direction) {
    const card = this._nodeElements.get(nodeId);
    if (!card) return null;

    const safePort = escapeSelectorAttr(portName);
    const safeDir = escapeSelectorAttr(direction);
    const dot = card.querySelector(
      `.port-dot[data-port-name="${safePort}"][data-direction="${safeDir}"]`
    );
    if (!dot) return null;

    const dotRect = dot.getBoundingClientRect();
    return this._clientToWorld(
      dotRect.left + dotRect.width / 2,
      dotRect.top + dotRect.height / 2
    );
  }

  _getTunnelAnchorWorldCenter(tunnelNodeId) {
    const card = this._nodeElements.get(tunnelNodeId);
    if (!card) return null;
    const anchor = card.querySelector(".tunnel-anchor");
    if (!anchor) return null;
    const r = anchor.getBoundingClientRect();
    return this._clientToWorld(r.left + r.width / 2, r.top + r.height / 2);
  }

  _getNodeTopWorldCenter(nodeId) {
    const card = this._nodeElements.get(nodeId);
    if (!card) return null;
    const r = card.getBoundingClientRect();
    return this._clientToWorld(r.left + r.width / 2, r.top);
  }

  _buildBezierPath(x1, y1, x2, y2) {
    const dx = Math.max(55, Math.abs(x2 - x1) * 0.45);
    return `M ${x1} ${y1} C ${x1 + dx} ${y1}, ${x2 - dx} ${y2}, ${x2} ${y2}`;
  }

  _buildTunnelPath(x1, y1, x2, y2) {
    const dy = Math.max(45, Math.abs(y2 - y1) * 0.45);
    return `M ${x1} ${y1} C ${x1} ${y1 - dy}, ${x2} ${y2 - dy}, ${x2} ${y2}`;
  }

  renderWires() {
    if (!this.wireLayerEl) return;
    this.wireLayerEl.innerHTML = "";

    for (const edge of state.edges) {
      const start = this._getSocketWorldCenter(edge.from_node, edge.from_port, "output");
      const end = this._getSocketWorldCenter(edge.to_node, edge.to_port, "input");
      if (!start || !end) continue;

      const srcNode = state.getNode(edge.from_node);
      const srcOutputs = srcNode ? state.getEffectivePorts(srcNode).outputs : [];
      const outSpec = srcOutputs.find((p) => p.name === edge.from_port);
      const wireColor = getPortColor(outSpec?.media_type || "json");

      const path = document.createElementNS(SVG_NS, "path");
      path.setAttribute("d", this._buildBezierPath(start.x, start.y, end.x, end.y));
      path.setAttribute("class", "wire-path");
      path.style.stroke = wireColor;

      const titleEl = document.createElementNS(SVG_NS, "title");
      titleEl.textContent = `${edge.from_node}.${edge.from_port} -> ${edge.to_node}.${edge.to_port} (click to disconnect)`;
      path.appendChild(titleEl);

      path.addEventListener("click", (ev) => {
        ev.stopPropagation();
        state.removeEdge(edge.id);
      });

      this.wireLayerEl.appendChild(path);
    }

    for (const tunnel of state.tunnels) {
      const start = this._getTunnelAnchorWorldCenter(tunnel.tunnel_node);
      const end = this._getNodeTopWorldCenter(tunnel.target_node);
      if (!start || !end) continue;

      const tNode = state.getNode(tunnel.tunnel_node);
      const tMeta = tNode ? state.catalogByType[tNode.type] : null;
      const tColor = tNode?.color || tMeta?.color || "var(--accent-primary)";

      const path = document.createElementNS(SVG_NS, "path");
      path.setAttribute("d", this._buildTunnelPath(start.x, start.y, end.x, end.y));
      path.setAttribute("class", "tunnel-wire");
      path.style.stroke = tColor;

      const titleEl = document.createElementNS(SVG_NS, "title");
      titleEl.textContent = `Tunnel: ${tunnel.tunnel_node} ~> ${tunnel.target_node} (click to detach)`;
      path.appendChild(titleEl);

      path.addEventListener("click", (ev) => {
        ev.stopPropagation();
        state.removeTunnel(tunnel.id);
      });

      this.wireLayerEl.appendChild(path);
    }

    if (this._previewPathEl) {
      this.wireLayerEl.appendChild(this._previewPathEl);
    }
  }

  _beginWireDrag(dotEl, color) {
    const nodeId = dotEl.dataset.nodeId;
    const portName = dotEl.dataset.portName;
    const direction = dotEl.dataset.direction;
    const origin = this._getSocketWorldCenter(nodeId, portName, direction);
    if (!origin) return;

    this._previewPathEl = document.createElementNS(SVG_NS, "path");
    this._previewPathEl.setAttribute("class", "wire-path");
    this._previewPathEl.style.stroke = color;
    this._previewPathEl.style.strokeDasharray = "6 4";
    this._previewPathEl.style.pointerEvents = "none";

    this._wireDragState = { nodeId, portName, direction, origin };
    this.wireLayerEl?.appendChild(this._previewPathEl);
    this._updatePreviewWire(origin.x, origin.y);
  }

  _updatePreviewWire(cursorWorldX, cursorWorldY) {
    if (!this._wireDragState || !this._previewPathEl) return;
    const { origin, direction } = this._wireDragState;
    const d =
      direction === "output"
        ? this._buildBezierPath(origin.x, origin.y, cursorWorldX, cursorWorldY)
        : this._buildBezierPath(cursorWorldX, cursorWorldY, origin.x, origin.y);
    this._previewPathEl.setAttribute("d", d);
  }

  _completeWireDrag(clientX, clientY) {
    const drag = this._wireDragState;
    this._wireDragState = null;

    if (this._previewPathEl) {
      this._previewPathEl.remove();
      this._previewPathEl = null;
    }

    const dropEl = document.elementFromPoint(clientX, clientY);
    const targetDot = dropEl?.closest(".port-dot");
    if (!targetDot || !drag) return;

    const targetNodeId = targetDot.dataset.nodeId;
    const targetPortName = targetDot.dataset.portName;
    const targetDir = targetDot.dataset.direction;

    if (targetDir === drag.direction || targetNodeId === drag.nodeId) return;

    if (drag.direction === "output") {
      state.addEdge({
        from_node: drag.nodeId,
        from_port: drag.portName,
        to_node: targetNodeId,
        to_port: targetPortName,
      });
    } else {
      state.addEdge({
        from_node: targetNodeId,
        from_port: targetPortName,
        to_node: drag.nodeId,
        to_port: drag.portName,
      });
    }
  }

  _beginTunnelDrag(tunnelNodeId, anchorEl, color) {
    const r = anchorEl.getBoundingClientRect();
    const origin = this._clientToWorld(r.left + r.width / 2, r.top + r.height / 2);

    this._previewPathEl = document.createElementNS(SVG_NS, "path");
    this._previewPathEl.setAttribute("class", "tunnel-wire");
    this._previewPathEl.style.stroke = color;
    this._previewPathEl.style.opacity = "0.75";
    this._previewPathEl.style.pointerEvents = "none";

    this._tunnelDragState = { tunnelNodeId, origin };
    this.wireLayerEl?.appendChild(this._previewPathEl);
    this._updateTunnelPreview(origin.x, origin.y, r.left, r.top);
  }

  _updateTunnelPreview(cursorWorldX, cursorWorldY, clientX, clientY) {
    if (!this._tunnelDragState || !this._previewPathEl) return;
    const { origin, tunnelNodeId } = this._tunnelDragState;
    this._previewPathEl.setAttribute(
      "d",
      this._buildTunnelPath(origin.x, origin.y, cursorWorldX, cursorWorldY)
    );

    if (this._hoveredTargetCard) {
      this._hoveredTargetCard.classList.remove("tunnel-target-hover");
      this._hoveredTargetCard = null;
    }

    const hoverCard = document.elementFromPoint(clientX, clientY)?.closest(".node-card");
    const targetId = hoverCard?.dataset.nodeId;
    const targetNode = targetId ? state.getNode(targetId) : null;
    const targetMeta = targetNode ? state.catalogByType[targetNode.type] : null;
    if (hoverCard && targetId !== tunnelNodeId && targetMeta && !targetMeta.is_tunnel) {
      hoverCard.classList.add("tunnel-target-hover");
      this._hoveredTargetCard = hoverCard;
    }
  }

  _completeTunnelDrag(clientX, clientY) {
    const drag = this._tunnelDragState;
    this._tunnelDragState = null;

    if (this._hoveredTargetCard) {
      this._hoveredTargetCard.classList.remove("tunnel-target-hover");
      this._hoveredTargetCard = null;
    }
    if (this._previewPathEl) {
      this._previewPathEl.remove();
      this._previewPathEl = null;
    }

    const dropCard = document.elementFromPoint(clientX, clientY)?.closest(".node-card");
    const targetId = dropCard?.dataset.nodeId;
    if (!drag || !targetId || targetId === drag.tunnelNodeId) return;

    const targetNode = state.getNode(targetId);
    const targetMeta = targetNode ? state.catalogByType[targetNode.type] : null;
    if (!targetMeta || targetMeta.is_tunnel) return;

    state.setTunnel(drag.tunnelNodeId, targetId);
  }
}