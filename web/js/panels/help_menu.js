/**
 * Titan(0) Help Dropdown Panel
 * Compact tabbed reference menu attached to the bare '?' topbar button covering
 * quick-start usage, keyboard shortcuts, socket media types, and project info.
 */

const PORT_LEGEND = [
  ["json", "var(--port-json)", "Structured objects & scan results"],
  ["text", "var(--port-text)", "Plain text, XML, logs, templates"],
  ["binary", "var(--port-binary)", "Raw byte buffers & files"],
  ["audio", "var(--port-audio)", "WAV/MP3/OGG audio streams"],
  ["video", "var(--port-video)", "MP4/WEBM/MKV video streams"],
  ["image", "var(--port-image)", "PNG/JPG/WEBP image buffers"],
  ["media-stream", "var(--port-stream)", "FFmpeg / HTTP live media chunks"],
  ["pcap-stream", "var(--port-pcap)", "libpcap packet capture streams"],
  ["any", "var(--port-any)", "Wildcard compatible with all types"],
];

const SHORTCUTS = [
  ["Ctrl + B", "Toggle Operators (Left)"],
  ["Ctrl + O", "Toggle Inspector (Right)"],
  ["Ctrl + T / Alt + T / Ctrl + `", "Toggle PTY Shell"],
  ["Alt + L", "Toggle Execution Log"],
  ["Alt + F", "Zen Canvas (Hide/Restore All)"],
  ["Delete / Backspace", "Remove Selected Operator"],
  ["Mouse Wheel", "Zoom Canvas to Cursor"],
  ["Drag Panel ⋮⋮", "Float / Tear Out OS Window"],
  ["Dbl-Click Panel ⋮⋮", "Re-Dock Floating Panel"],
];

export class HelpMenu {
  constructor() {
    this.btnEl = document.getElementById("btn-help-menu");
    this.dropdownEl = document.getElementById("help-dropdown");
    this.activeTab = "guide";

    if (!this.btnEl || !this.dropdownEl) return;

    this.btnEl.addEventListener("click", (ev) => {
      ev.stopPropagation();
      this.toggle();
    });

    document.addEventListener("pointerdown", (ev) => {
      if (!this.dropdownEl.classList.contains("hidden") && !ev.target.closest(".help-anchor")) {
        this.close();
      }
    });

    window.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && !this.dropdownEl.classList.contains("hidden")) {
        this.close();
      }
    });
  }

  toggle() {
    const isHidden = this.dropdownEl.classList.contains("hidden");
    if (isHidden) {
      this.render();
      this.dropdownEl.classList.remove("hidden");
      this.btnEl.classList.add("active");
    } else {
      this.close();
    }
  }

  close() {
    this.dropdownEl?.classList.add("hidden");
    this.btnEl?.classList.remove("active");
  }

  render() {
    this.dropdownEl.innerHTML = "";

    const tabBar = document.createElement("div");
    tabBar.className = "insp-tabs";
    for (const [id, label] of [
      ["guide", "Guide"],
      ["keys", "Shortcuts"],
      ["ports", "Ports"],
      ["about", "About"],
    ]) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `insp-tab-btn${this.activeTab === id ? " active" : ""}`;
      btn.textContent = label;
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        this.activeTab = id;
        this.render();
      });
      tabBar.appendChild(btn);
    }

    const body = document.createElement("div");
    body.className = "help-body";

    if (this.activeTab === "guide") {
      this._renderGuide(body);
    } else if (this.activeTab === "keys") {
      this._renderShortcuts(body);
    } else if (this.activeTab === "ports") {
      this._renderPorts(body);
    } else {
      this._renderAbout(body);
    }

    this.dropdownEl.appendChild(tabBar);
    this.dropdownEl.appendChild(body);
  }

  _renderGuide(container) {
    const steps = [
      ["1. Add Operators", "Click or drag any module from the left Operators list onto the canvas."],
      ["2. Wire Data", "Drag between colored circles (●). Click any wire to disconnect."],
      ["3. Sideband Tunnels", "Drag a Tunnel node's diamond (◇) onto any parent card to stream live logs without changing data wires."],
      ["4. No-Code Custom", "Drop 'Custom', pick an Action Mode, optionally configure I/O -> 'Use custom in/out', then click 'Save to Palette'."],
      ["5. Detach Panels", "Drag any panel grip (⋮⋮) inside to float or past window edges to pop out into a separate OS window."],
      ["6. Scope & Bus", "ScopeGuard validates IP/CIDR/URL targets. Every output is saved to _bus/<run_id>/ and previewable in Output."],
    ];
    for (const [title, desc] of steps) {
      const item = document.createElement("div");
      item.style.marginBottom = "8px";
      const strong = document.createElement("strong");
      strong.style.color = "var(--text-primary)";
      strong.textContent = title + ": ";
      const text = document.createElement("span");
      text.textContent = desc;
      item.appendChild(strong);
      item.appendChild(text);
      container.appendChild(item);
    }
  }

  _renderShortcuts(container) {
    for (const [keys, desc] of SHORTCUTS) {
      const row = document.createElement("div");
      row.className = "help-row";
      const d = document.createElement("span");
      d.textContent = desc;
      const k = document.createElement("span");
      k.className = "help-kbd";
      k.textContent = keys;
      row.appendChild(d);
      row.appendChild(k);
      container.appendChild(row);
    }
  }

  _renderPorts(container) {
    for (const [name, color, desc] of PORT_LEGEND) {
      const row = document.createElement("div");
      row.className = "help-row";

      const left = document.createElement("div");
      left.style.cssText = "display:flex; align-items:center; gap:7px;";
      const dot = document.createElement("span");
      dot.style.cssText = `width:8px; height:8px; border-radius:50%; background:${color}; display:inline-block;`;
      const lbl = document.createElement("span");
      lbl.style.cssText = "font-family:var(--font-mono); color:var(--text-primary);";
      lbl.textContent = name;
      left.appendChild(dot);
      left.appendChild(lbl);

      const right = document.createElement("span");
      right.style.fontSize = "11px";
      right.textContent = desc;

      row.appendChild(left);
      row.appendChild(right);
      container.appendChild(row);
    }
  }

  _renderAbout(container) {
    const blocks = [
      ["Titan(0) / TitanNull", "v0.2.0 — Modular Operator, Media & Security Studio"],
      ["Engine Stack", "Clang C++20 (forkpty + Unix IPC) · Python FastAPI · Vanilla ES6 · xterm.js"],
      ["Extensibility", "Drop Python plugins into plugins/*_node.py, JSON blueprints into plugins/custom/, or save directly from the 'Custom' node."],
      ["Author", "DeadProxy-Terin (cross-platform Linux & Windows Desktop)"],
    ];
    for (const [k, v] of blocks) {
      const row = document.createElement("div");
      row.style.marginBottom = "8px";
      const title = document.createElement("div");
      title.style.cssText = "font-family:var(--font-mono); font-size:10.5px; color:var(--accent-primary);";
      title.textContent = k;
      const val = document.createElement("div");
      val.style.color = "var(--text-primary)";
      val.textContent = v;
      row.appendChild(title);
      row.appendChild(val);
      container.appendChild(row);
    }
  }
}