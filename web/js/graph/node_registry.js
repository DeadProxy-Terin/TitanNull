/**
 * Titan(0) TouchDesigner-Style Operator Palette & Media-Type Registry
 * Renders a two-tier category tree and compact flat operator list, maps socket
 * media types to subdued colors, and supplies the default demo pipeline.
 */

import { state } from "../core/state.js";

export const MEDIA_TYPES = [
  "any",
  "json",
  "text",
  "binary",
  "audio",
  "video",
  "image",
  "media-stream",
  "pcap-stream",
];

const PORT_COLOR_MAP = {
  json: "var(--port-json)",
  text: "var(--port-text)",
  binary: "var(--port-binary)",
  "pcap-stream": "var(--port-pcap)",
  audio: "var(--port-audio)",
  video: "var(--port-video)",
  image: "var(--port-image)",
  "media-stream": "var(--port-stream)",
  any: "var(--port-any)",
};

let activeCategory = "All";

export function getPortColor(mediaType) {
  return PORT_COLOR_MAP[mediaType] || "var(--port-any)";
}

export function renderNodePalette(containerEl, onSpawnCenter) {
  const catContainer = document.getElementById("palette-categories");
  if (!containerEl) return;

  const grouped = new Map();
  for (const meta of state.catalog) {
    if (!grouped.has(meta.category)) {
      grouped.set(meta.category, []);
    }
    grouped.get(meta.category).push(meta);
  }

  const categories = ["All", ...Array.from(grouped.keys())];
  if (!categories.includes(activeCategory)) {
    activeCategory = "All";
  }

  if (catContainer) {
    catContainer.innerHTML = "";
    for (const cat of categories) {
      const row = document.createElement("div");
      row.className = `palette-cat-item${cat === activeCategory ? " active" : ""}`;

      const label = document.createElement("span");
      label.textContent = cat;
      const count = document.createElement("span");
      count.style.cssText = "font-family:var(--font-mono); font-size:10px; color:var(--text-muted);";
      count.textContent = cat === "All" ? state.catalog.length : grouped.get(cat).length;

      row.appendChild(label);
      row.appendChild(count);
      row.addEventListener("click", () => {
        activeCategory = cat;
        renderNodePalette(containerEl, onSpawnCenter);
      });
      catContainer.appendChild(row);
    }
  }

  containerEl.innerHTML = "";
  const itemsToShow =
    activeCategory === "All" ? state.catalog : grouped.get(activeCategory) || [];

  for (const meta of itemsToShow) {
    const row = document.createElement("div");
    row.className = "palette-op-item";
    row.title = meta.description || meta.title;
    row.draggable = true;

    const chip = document.createElement("span");
    chip.className = "palette-op-chip";
    chip.style.backgroundColor = meta.color || "var(--accent-primary)";

    const name = document.createElement("span");
    name.className = "palette-op-name";
    name.textContent = meta.title;

    row.appendChild(chip);
    row.appendChild(name);

    row.addEventListener("click", () => onSpawnCenter(meta.node_type));
    row.addEventListener("dragstart", (ev) => {
      ev.dataTransfer.setData("text/titan-node-type", meta.node_type);
    });

    containerEl.appendChild(row);
  }
}

export function buildDemoPipeline() {
  const bridgeMeta = state.catalogByType["python_bridge"];
  const defaultScript =
    bridgeMeta?.params.find((p) => p.name === "script")?.default || "";

  return {
    nodes: [
      {
        id: "scope_1",
        type: "target_scope",
        label: "",
        color: "",
        x: 60,
        y: 120,
        params: {
          target: "127.0.0.1",
          ports: "80,443,8080,8420",
          notes: "Local Titan(0) HTTP probe test",
        },
      },
      {
        id: "nmap_1",
        type: "nmap_scan",
        label: "",
        color: "",
        x: 320,
        y: 100,
        params: {
          target: "",
          ports: "",
          profile: "tcp_connect",
          timing: "T4",
        },
      },
      {
        id: "bridge_1",
        type: "python_bridge",
        label: "",
        color: "",
        x: 590,
        y: 120,
        params: {
          script: defaultScript,
        },
      },
      {
        id: "http_1",
        type: "http_probe",
        label: "",
        color: "",
        x: 860,
        y: 120,
        params: {
          url: "",
          timeout: 5,
          verify_tls: false,
        },
      },
    ],
    edges: [
      {
        from_node: "scope_1",
        from_port: "target",
        to_node: "nmap_1",
        to_port: "target_in",
      },
      {
        from_node: "nmap_1",
        from_port: "scan_json",
        to_node: "bridge_1",
        to_port: "in_data",
      },
      {
        from_node: "bridge_1",
        from_port: "out_data",
        to_node: "http_1",
        to_port: "targets_in",
      },
    ],
    tunnels: [],
  };
}