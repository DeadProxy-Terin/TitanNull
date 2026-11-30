/**
 * Titan(0) TouchDesigner-Style Tabbed Operator Inspector
 * Compact inline [color][name] header, structured Value / Script / Config / I/O /
 * Output tabs, focus-preserving sync guards, no-code Custom mode filtering +
 * Save-to-Palette builder, live custom socket editing, and inline HTML5 media.
 */

import { state } from "../core/state.js";
import { MEDIA_TYPES } from "../graph/node_registry.js";

const AUDIO_EXTS = new Set(["wav", "mp3", "ogg", "flac", "aac", "m4a"]);
const VIDEO_EXTS = new Set(["mp4", "webm", "mkv", "mov"]);
const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "gif", "webp", "bmp"]);

const CUSTOM_MODE_FIELDS = {
  json_filter: new Set(["action_mode", "field_path", "match_expr", "pick_fields"]),
  regex_extract: new Set(["action_mode", "regex_pattern", "find_all"]),
  cli_command: new Set(["action_mode", "cli_binary", "cli_args"]),
  http_call: new Set(["action_mode", "http_method", "http_url", "kv_body"]),
  format_text: new Set(["action_mode", "text_template"]),
  python_script: new Set(["action_mode"]),
};

function toSafeHex(colorStr, fallback = "#5b8ec9") {
  return /^#[0-9a-fA-F]{6}$/.test(colorStr || "") ? colorStr : fallback;
}

function resolveParamGroup(param) {
  if (param.group === "value" || param.group === "script" || param.group === "config") {
    return param.group;
  }
  return param.field_type === "code" ? "script" : "value";
}

export class InspectorPanel {
  constructor(containerEl) {
    this.containerEl = containerEl;
    this.activeTab = "value";
    this._renderedNodeId = null;
    this._tunnelLogEl = null;
    this._watchedParentId = null;

    state.on("selection:changed", (node) => {
      if (node && node.id === this._renderedNodeId && this._isEditingField()) {
        return;
      }
      this.render(node);
    });
    state.on("node:status", ({ nodeId }) => {
      if (state.selectedNodeId === nodeId && !this._isEditingField()) {
        this.render(state.getNode(nodeId));
      }
    });
    state.on("node:output", ({ nodeId }) => {
      if (state.selectedNodeId === nodeId && !this._isEditingField()) {
        this.render(state.getNode(nodeId));
      }
    });
    state.on("node:log", ({ nodeId, entry }) => {
      if (this._tunnelLogEl && this._watchedParentId === nodeId) {
        this._appendLiveTunnelLine(this._tunnelLogEl, entry);
      }
    });

    this.render(null);
  }

  _isEditingField() {
    const active = document.activeElement;
    if (!active || !this.containerEl) return false;
    return (
      this.containerEl.contains(active) &&
      (active.tagName === "INPUT" || active.tagName === "TEXTAREA" || active.tagName === "SELECT")
    );
  }

  render(node) {
    if (!this.containerEl) return;
    this._tunnelLogEl = null;
    this._watchedParentId = null;
    this._renderedNodeId = node ? node.id : null;

    if (!node) {
      this.containerEl.innerHTML = "";
      const empty = document.createElement("div");
      empty.style.cssText = "padding:12px; color:var(--text-muted); font-family:var(--font-mono); font-size:11px;";
      empty.textContent = "No operator selected.";
      this.containerEl.appendChild(empty);
      return;
    }

    const meta = state.catalogByType[node.type];
    if (!meta) return;

    const status = state.nodeStatuses[node.id] || "idle";
    const defaultColor = toSafeHex(meta.color);
    const activeColor = toSafeHex(node.color, defaultColor);

    this.containerEl.innerHTML = "";

    // 1. Compact [Color][Name][Status][Reset][Del] top bar
    const topBar = document.createElement("div");
    topBar.className = "insp-top-bar";

    const colorPicker = document.createElement("input");
    colorPicker.type = "color";
    colorPicker.className = "insp-color-box";
    colorPicker.value = activeColor;
    colorPicker.addEventListener("input", () => {
      state.updateNodeVisual(node.id, { color: colorPicker.value });
    });

    const nameInput = document.createElement("input");
    nameInput.type = "text";
    nameInput.className = "insp-name-input";
    nameInput.value = node.label || "";
    nameInput.placeholder = meta.title;
    nameInput.addEventListener("input", () => {
      state.updateNodeVisual(node.id, { label: nameInput.value });
    });

    const statusTag = document.createElement("span");
    statusTag.className = "badge";
    statusTag.textContent = status.toUpperCase();

    const resetBtn = document.createElement("button");
    resetBtn.type = "button";
    resetBtn.className = "btn";
    resetBtn.style.padding = "3px 6px";
    resetBtn.title = "Reset appearance";
    resetBtn.textContent = "↺";
    resetBtn.addEventListener("click", () => {
      nameInput.value = "";
      colorPicker.value = defaultColor;
      state.updateNodeVisual(node.id, { label: "", color: "" });
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger";
    delBtn.style.padding = "3px 7px";
    delBtn.title = "Delete operator";
    delBtn.textContent = "×";
    delBtn.addEventListener("click", () => state.removeNode(node.id));

    topBar.appendChild(colorPicker);
    topBar.appendChild(nameInput);
    topBar.appendChild(statusTag);
    topBar.appendChild(resetBtn);
    topBar.appendChild(delBtn);
    this.containerEl.appendChild(topBar);

    // 2. Group parameters cleanly and filter mode-specific Custom fields
    const hasActionMode = (meta.params || []).some((p) => p.name === "action_mode");
    const activeActionMode = String(node.params?.action_mode || "json_filter");
    const allowedValueSet = hasActionMode ? CUSTOM_MODE_FIELDS[activeActionMode] : null;

    const grouped = { value: [], script: [], config: [] };
    for (const p of meta.params || []) {
      const grp = resolveParamGroup(p);
      if (grp === "value" && allowedValueSet && !allowedValueSet.has(p.name)) {
        continue;
      }
      grouped[grp].push(p);
    }

    const outputsCount = Object.keys(state.nodeOutputs[node.id] || {}).length;
    const tabs = [
      { id: "value", label: grouped.value.length ? `Value (${grouped.value.length})` : "Value" },
      { id: "script", label: grouped.script.length ? `Script (${grouped.script.length})` : "Script" },
      { id: "config", label: "Config" },
      { id: "io", label: node.use_custom_io ? "I/O*" : "I/O" },
      { id: "output", label: outputsCount ? `Output (${outputsCount})` : "Output" },
    ];

    const tabBar = document.createElement("div");
    tabBar.className = "insp-tabs";

    const tabBody = document.createElement("div");
    tabBody.className = "insp-tab-body";

    for (const t of tabs) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `insp-tab-btn${this.activeTab === t.id ? " active" : ""}`;
      btn.textContent = t.label;
      btn.addEventListener("click", () => {
        this.activeTab = t.id;
        this.render(state.getNode(node.id));
      });
      tabBar.appendChild(btn);
    }

    this.containerEl.appendChild(tabBar);
    this.containerEl.appendChild(tabBody);

    // 3. Render active tab body
    if (this.activeTab === "value") {
      this._renderParamList(tabBody, node, grouped.value, "No value parameters.", hasActionMode);
      if (hasActionMode) {
        this._renderCustomBuilderFooter(tabBody, node, meta, nameInput, activeColor);
      }
    } else if (this.activeTab === "script") {
      if (hasActionMode && activeActionMode !== "python_script") {
        const note = document.createElement("div");
        note.style.cssText =
          "margin-bottom:8px; padding:6px; background:var(--bg-input); border:1px solid var(--border-subtle); " +
          "border-radius:3px; font-family:var(--font-mono); font-size:10.5px; color:var(--text-muted);";
        note.textContent = "Note: Active Action Mode is no-code. Set Action Mode to 'python_script' in Value tab to execute this script.";
        tabBody.appendChild(note);
      }
      this._renderParamList(tabBody, node, grouped.script, "No script parameters.", false);
    } else if (this.activeTab === "config") {
      if (meta.is_tunnel) {
        this._renderTunnelTargetBox(tabBody, node);
      }
      this._renderParamList(
        tabBody,
        node,
        grouped.config,
        meta.is_tunnel ? "" : "No config parameters.",
        false
      );
      this._renderOperatorInfoFooter(tabBody, node, meta);
    } else if (this.activeTab === "io") {
      this._renderIOTab(tabBody, node, meta);
    } else if (this.activeTab === "output") {
      this._renderOutputTab(tabBody, node, meta);
    }
  }

  _renderParamList(container, node, paramsList, emptyMsg, refreshOnModeChange) {
    if (!paramsList || paramsList.length === 0) {
      if (emptyMsg) {
        const msg = document.createElement("div");
        msg.style.cssText = "color:var(--text-muted); font-family:var(--font-mono); font-size:11px;";
        msg.textContent = emptyMsg;
        container.appendChild(msg);
      }
      return;
    }

    for (const param of paramsList) {
      const field = document.createElement("div");
      field.className = "form-field";

      const label = document.createElement("label");
      label.textContent = param.label;
      field.appendChild(label);

      const currentVal = node.params[param.name] ?? param.default;

      if (param.field_type === "bool") {
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.checked = Boolean(currentVal);
        cb.addEventListener("change", () =>
          state.updateNodeParam(node.id, param.name, cb.checked)
        );
        field.appendChild(cb);
      } else if (param.field_type === "select") {
        const sel = document.createElement("select");
        for (const opt of param.options || []) {
          const optionEl = document.createElement("option");
          optionEl.value = opt;
          optionEl.textContent = opt;
          if (opt === currentVal) optionEl.selected = true;
          sel.appendChild(optionEl);
        }
        sel.addEventListener("change", () => {
          state.updateNodeParam(node.id, param.name, sel.value);
          if (refreshOnModeChange && param.name === "action_mode") {
            this.render(state.getNode(node.id));
          }
        });
        field.appendChild(sel);
      } else if (param.field_type === "code") {
        const ta = document.createElement("textarea");
        ta.value = String(currentVal);
        ta.spellcheck = false;
        ta.addEventListener("input", () =>
          state.updateNodeParam(node.id, param.name, ta.value)
        );
        ta.addEventListener("keydown", (ev) => {
          if (ev.key === "Tab") {
            ev.preventDefault();
            const start = ta.selectionStart;
            const end = ta.selectionEnd;
            ta.value = ta.value.slice(0, start) + "    " + ta.value.slice(end);
            ta.selectionStart = ta.selectionEnd = start + 4;
            state.updateNodeParam(node.id, param.name, ta.value);
          }
        });
        field.appendChild(ta);
      } else {
        const inp = document.createElement("input");
        inp.type = param.field_type === "int" ? "number" : "text";
        inp.value = String(currentVal);
        if (param.placeholder) inp.placeholder = param.placeholder;
        inp.addEventListener("input", () => {
          const val = param.field_type === "int" ? Number(inp.value || 0) : inp.value;
          state.updateNodeParam(node.id, param.name, val);
        });
        field.appendChild(inp);
      }

      container.appendChild(field);
    }
  }

  _renderCustomBuilderFooter(container, node, meta, nameInput, activeColor) {
    const box = document.createElement("div");
    box.style.cssText =
      "margin-top:12px; padding:8px; background:var(--bg-input); " +
      "border:1px solid var(--border-subtle); border-radius:var(--radius-sm);";

    const catRow = document.createElement("div");
    catRow.className = "form-field";
    catRow.style.marginBottom = "8px";
    const catLbl = document.createElement("label");
    catLbl.textContent = "Palette Category";
    const catInput = document.createElement("input");
    catInput.type = "text";
    catInput.value = meta.category || "Custom Nodes";
    catRow.appendChild(catLbl);
    catRow.appendChild(catInput);

    const btnRow = document.createElement("div");
    btnRow.style.cssText = "display:flex; gap:6px; align-items:center;";

    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn btn-primary";
    saveBtn.style.flex = "1";
    saveBtn.textContent = "Save to Palette";

    const statusMsg = document.createElement("div");
    statusMsg.style.cssText = "margin-top:6px; font-family:var(--font-mono); font-size:10.5px; color:var(--text-muted);";

    saveBtn.addEventListener("click", async () => {
      const saveTitle = nameInput.value.trim();
      if (!saveTitle) {
        statusMsg.style.color = "var(--accent-warn)";
        statusMsg.textContent = "Enter a custom operator name at the top first.";
        nameInput.focus();
        return;
      }

      const ports = state.getEffectivePorts(node);
      const resp = await fetch("/api/nodes/custom", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: saveTitle,
          category: catInput.value.trim() || "Custom Nodes",
          color: activeColor,
          params: { ...node.params },
          inputs: ports.inputs,
          outputs: ports.outputs,
          is_tunnel: Boolean(meta.is_tunnel),
        }),
      });

      if (resp.ok) {
        const data = await resp.json();
        state.setCatalog(data.nodes || []);
        statusMsg.style.color = "var(--accent-ok)";
        statusMsg.textContent = `Saved '${saveTitle}' to Operators palette.`;
        state.emit("toast:info", `Saved custom operator '${saveTitle}' (${data.saved}).`);
      } else {
        const err = await resp.json().catch(() => ({}));
        statusMsg.style.color = "var(--accent-err)";
        statusMsg.textContent = err.detail || "Failed saving blueprint.";
      }
    });

    btnRow.appendChild(saveBtn);

    if (node.type.startsWith("user_")) {
      const rmBlueprintBtn = document.createElement("button");
      rmBlueprintBtn.type = "button";
      rmBlueprintBtn.className = "btn btn-danger";
      rmBlueprintBtn.textContent = "Delete Preset";
      rmBlueprintBtn.addEventListener("click", async () => {
        const resp = await fetch(`/api/nodes/custom/${encodeURIComponent(node.type)}`, {
          method: "DELETE",
        });
        if (resp.ok) {
          const data = await resp.json();
          state.setCatalog(data.nodes || []);
          statusMsg.style.color = "var(--accent-warn)";
          statusMsg.textContent = "Preset removed from palette.";
          state.emit("toast:info", `Removed custom preset '${node.type}'.`);
        }
      });
      btnRow.appendChild(rmBlueprintBtn);
    }

    box.appendChild(catRow);
    box.appendChild(btnRow);
    box.appendChild(statusMsg);
    container.appendChild(box);
  }

  _renderOperatorInfoFooter(container, node, meta) {
    const info = document.createElement("div");
    info.style.cssText =
      "margin-top:12px; padding-top:8px; border-top:1px solid var(--border-subtle); " +
      "font-family:var(--font-mono); font-size:10.5px; color:var(--text-muted);";
    info.textContent = `id=${node.id} | type=${meta.node_type} | cat=${meta.category}`;
    container.appendChild(info);
  }

  _renderTunnelTargetBox(container, node) {
    const currentTarget = state.getTunnelTarget(node.id) || "";
    const box = document.createElement("div");
    box.className = "form-field";

    const label = document.createElement("label");
    label.textContent = "Tunnel Parent";
    box.appendChild(label);

    const row = document.createElement("div");
    row.style.cssText = "display:flex; gap:5px; align-items:center;";

    const select = document.createElement("select");
    const noneOpt = document.createElement("option");
    noneOpt.value = "";
    noneOpt.textContent = "-- Unattached --";
    select.appendChild(noneOpt);

    for (const candidate of state.nodes) {
      if (candidate.id === node.id) continue;
      const cMeta = state.catalogByType[candidate.type];
      if (cMeta?.is_tunnel) continue;
      const opt = document.createElement("option");
      opt.value = candidate.id;
      opt.textContent = `${candidate.label?.trim() || cMeta?.title || candidate.type} (${candidate.id})`;
      if (candidate.id === currentTarget) opt.selected = true;
      select.appendChild(opt);
    }

    select.addEventListener("change", () => {
      if (select.value) state.setTunnel(node.id, select.value);
      else state.removeTunnelByNode(node.id);
    });

    row.appendChild(select);
    if (currentTarget) {
      const detachBtn = document.createElement("button");
      detachBtn.type = "button";
      detachBtn.className = "btn btn-danger";
      detachBtn.style.padding = "4px 8px";
      detachBtn.textContent = "Detach";
      detachBtn.addEventListener("click", () => state.removeTunnelByNode(node.id));
      row.appendChild(detachBtn);
    }

    box.appendChild(row);
    container.appendChild(box);
  }

  _renderIOTab(container, node, meta) {
    const toggleRow = document.createElement("label");
    toggleRow.style.cssText =
      "display:flex; align-items:center; gap:7px; margin-bottom:10px; cursor:pointer; font-family:var(--font-mono); font-size:11.5px;";

    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = Boolean(node.use_custom_io);
    cb.addEventListener("change", () => {
      state.setUseCustomIO(node.id, cb.checked);
    });

    const cbText = document.createElement("span");
    cbText.textContent = "Use custom in/out";
    toggleRow.appendChild(cb);
    toggleRow.appendChild(cbText);
    container.appendChild(toggleRow);

    if (!node.use_custom_io) {
      const renderStaticGroup = (title, ports) => {
        const h = document.createElement("div");
        h.className = "pane-section-title";
        h.style.margin = "8px 0 5px 0";
        h.textContent = title;
        container.appendChild(h);

        if (!ports.length) {
          const none = document.createElement("div");
          none.style.cssText = "color:var(--text-muted); font-family:var(--font-mono); font-size:11px; margin-bottom:6px;";
          none.textContent = "None";
          container.appendChild(none);
          return;
        }
        for (const p of ports) {
          const item = document.createElement("div");
          item.style.cssText =
            "display:flex; justify-content:space-between; padding:4px 6px; margin-bottom:3px; " +
            "background:var(--bg-input); border:1px solid var(--border-subtle); border-radius:3px; font-family:var(--font-mono); font-size:11px;";
          const n = document.createElement("span");
          n.textContent = p.name;
          const t = document.createElement("span");
          t.style.color = "var(--text-muted)";
          t.textContent = p.media_type;
          item.appendChild(n);
          item.appendChild(t);
          container.appendChild(item);
        }
      };
      renderStaticGroup("Default Inputs", meta.inputs || []);
      renderStaticGroup("Default Outputs", meta.outputs || []);
      return;
    }

    const renderEditableGroup = (title, listKey, defaultPrefix) => {
      const header = document.createElement("div");
      header.style.cssText = "display:flex; justify-content:space-between; align-items:center; margin:8px 0 6px 0;";
      const h = document.createElement("span");
      h.className = "pane-section-title";
      h.textContent = title;

      const addBtn = document.createElement("button");
      addBtn.type = "button";
      addBtn.className = "btn";
      addBtn.style.cssText = "padding:2px 7px; font-size:10.5px;";
      addBtn.textContent = "+ Add";
      addBtn.addEventListener("click", () => {
        const curIn = [...(node.custom_inputs || [])];
        const curOut = [...(node.custom_outputs || [])];
        const targetArr = listKey === "custom_inputs" ? curIn : curOut;
        let idx = targetArr.length + 1;
        while (targetArr.some((p) => p.name === `${defaultPrefix}_${idx}`)) idx++;
        targetArr.push({ name: `${defaultPrefix}_${idx}`, media_type: "any", required: false });
        state.updateCustomPorts(node.id, curIn, curOut);
        this.render(state.getNode(node.id));
      });

      header.appendChild(h);
      header.appendChild(addBtn);
      container.appendChild(header);

      const list = node[listKey] || [];
      for (let i = 0; i < list.length; i++) {
        const port = list[i];
        const row = document.createElement("div");
        row.className = "io-port-row";

        const nameInp = document.createElement("input");
        nameInp.type = "text";
        nameInp.value = port.name;
        nameInp.placeholder = "port_name";
        nameInp.addEventListener("input", () => {
          port.name = nameInp.value.trim() || `${defaultPrefix}_${i + 1}`;
          state.updateCustomPorts(node.id, node.custom_inputs, node.custom_outputs);
        });

        const typeSel = document.createElement("select");
        for (const mtype of MEDIA_TYPES) {
          const opt = document.createElement("option");
          opt.value = mtype;
          opt.textContent = mtype;
          if (mtype === port.media_type) opt.selected = true;
          typeSel.appendChild(opt);
        }
        typeSel.addEventListener("change", () => {
          port.media_type = typeSel.value;
          state.updateCustomPorts(node.id, node.custom_inputs, node.custom_outputs);
        });

        const rmBtn = document.createElement("button");
        rmBtn.type = "button";
        rmBtn.className = "btn btn-danger";
        rmBtn.style.padding = "3px 7px";
        rmBtn.textContent = "×";
        rmBtn.addEventListener("click", () => {
          const curIn = [...(node.custom_inputs || [])];
          const curOut = [...(node.custom_outputs || [])];
          if (listKey === "custom_inputs") curIn.splice(i, 1);
          else curOut.splice(i, 1);
          state.updateCustomPorts(node.id, curIn, curOut);
          this.render(state.getNode(node.id));
        });

        row.appendChild(nameInp);
        row.appendChild(typeSel);
        row.appendChild(rmBtn);
        container.appendChild(row);
      }
    };

    renderEditableGroup("Custom Inputs", "custom_inputs", "in");
    renderEditableGroup("Custom Outputs", "custom_outputs", "out");
  }

  _renderOutputTab(container, node, meta) {
    if (meta.is_tunnel) {
      const targetId = state.getTunnelTarget(node.id);
      if (targetId) {
        const heading = document.createElement("div");
        heading.className = "pane-section-title";
        heading.style.marginBottom = "6px";
        heading.textContent = `Tunnel Stream (${targetId})`;
        container.appendChild(heading);

        const logBox = document.createElement("div");
        logBox.className = "envelope-box";
        this._tunnelLogEl = logBox;
        this._watchedParentId = targetId;

        const existing = state.nodeLogs[targetId] || [];
        if (existing.length === 0) {
          logBox.textContent = "Waiting for parent execution...";
        } else {
          for (const entry of existing) {
            this._appendLiveTunnelLine(logBox, entry);
          }
        }
        container.appendChild(logBox);
      }
    }

    const outputs = state.nodeOutputs[node.id];
    if (!outputs || Object.keys(outputs).length === 0) {
      if (!meta.is_tunnel) {
        const empty = document.createElement("div");
        empty.style.cssText = "color:var(--text-muted); font-family:var(--font-mono); font-size:11px;";
        empty.textContent = "No output captured yet. Execute graph to inspect.";
        container.appendChild(empty);
      }
      return;
    }

    for (const [portName, env] of Object.entries(outputs)) {
      const mediaWidget = this._buildMediaPreviewElement(env);
      if (mediaWidget) {
        const wrap = document.createElement("div");
        wrap.style.marginBottom = "10px";
        const cap = document.createElement("div");
        cap.style.cssText = "font-family:var(--font-mono); font-size:10.5px; color:var(--text-secondary); margin-bottom:4px;";
        cap.textContent = `${portName} · ${env.artifact_name || env.media_type}`;
        wrap.appendChild(cap);
        wrap.appendChild(mediaWidget);
        container.appendChild(wrap);
      }

      const box = document.createElement("div");
      box.className = "envelope-box";
      const bodyText =
        typeof env.preview === "string"
          ? env.preview
          : JSON.stringify(env.preview, null, 2);
      box.textContent = `[${portName} · ${env.media_type}]\n${env.artifact_path || ""}\n\n${bodyText}`;
      container.appendChild(box);
    }
  }

  _buildMediaPreviewElement(env) {
    if (!env.run_id || !env.artifact_name) return null;
    const url = `/api/bus/${encodeURIComponent(env.run_id)}/${encodeURIComponent(env.artifact_name)}`;
    const ext = env.artifact_name.split(".").pop()?.toLowerCase() || "";

    if (env.media_type === "audio" || AUDIO_EXTS.has(ext)) {
      const audio = document.createElement("audio");
      audio.controls = true;
      audio.src = url;
      audio.style.width = "100%";
      return audio;
    }
    if (env.media_type === "video" || VIDEO_EXTS.has(ext)) {
      const video = document.createElement("video");
      video.controls = true;
      video.src = url;
      video.style.cssText = "width:100%; max-height:200px; background:#000; border-radius:3px;";
      return video;
    }
    if (env.media_type === "image" || IMAGE_EXTS.has(ext)) {
      const img = document.createElement("img");
      img.src = url;
      img.style.cssText = "max-width:100%; max-height:200px; border-radius:3px; border:1px solid var(--border-subtle);";
      return img;
    }
    return null;
  }

  _appendLiveTunnelLine(container, entry) {
    if (container.textContent === "Waiting for parent execution...") {
      container.textContent = "";
    }
    const row = document.createElement("div");
    row.textContent = `[${entry.ts}] ${entry.message}`;
    if (entry.level === "error") row.style.color = "var(--accent-err)";
    else if (entry.level === "warn") row.style.color = "var(--accent-warn)";
    container.appendChild(row);
    container.scrollTop = container.scrollHeight;
  }
}