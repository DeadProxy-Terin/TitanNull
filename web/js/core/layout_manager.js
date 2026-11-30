/**
 * Titan(0) Detachable & Persistent Panel Layout Manager
 * Enables smooth tear-off dragging via persistent document.body pointer capture,
 * floating resize, edge/double-click re-docking, separate OS window detachment,
 * localStorage layout persistence, and global shortcuts.
 */

const STORAGE_KEY = "titan0.layout.v1";

const DEFAULT_PANELS = {
  operators: {
    title: "Operators",
    dockSide: "left",
    visible: true,
    mode: "docked",
    floatX: 24,
    floatY: 56,
    floatW: 260,
    floatH: 520,
    winX: 80,
    winY: 90,
    winW: 290,
    winH: 640,
  },
  inspector: {
    title: "Inspector",
    dockSide: "right",
    visible: true,
    mode: "docked",
    floatX: 640,
    floatY: 56,
    floatW: 400,
    floatH: 430,
    winX: 980,
    winY: 90,
    winW: 430,
    winH: 560,
  },
  pty: {
    title: "PTY Shell",
    dockSide: "right",
    visible: true,
    mode: "docked",
    floatX: 520,
    floatY: 420,
    floatW: 480,
    floatH: 320,
    winX: 620,
    winY: 460,
    winW: 680,
    winH: 420,
  },
  log: {
    title: "Execution Log",
    dockSide: "right",
    visible: false,
    mode: "docked",
    floatX: 540,
    floatY: 450,
    floatW: 460,
    floatH: 280,
    winX: 660,
    winY: 480,
    winW: 620,
    winH: 380,
  },
};

export class LayoutManager {
  constructor(windowSync, callbacks = {}) {
    this.windowSync = windowSync;
    this.onPtyDockChange = callbacks.onPtyDockChange || null;
    this.onLayoutApplied = callbacks.onLayoutApplied || null;

    this.workspaceEl = document.getElementById("workspace");
    this.leftDockEl = document.getElementById("left-dock");
    this.rightDockEl = document.getElementById("right-dock");
    this.dropHintEl = document.getElementById("dock-drop-hint");
    this.tearoffPillEl = document.getElementById("tearoff-pill");

    this.panels = this._loadLayout();
    this.panelEls = {};
    this._browserPopups = new Map();
    this._zenSnapshot = null;

    for (const id of Object.keys(DEFAULT_PANELS)) {
      const el = document.getElementById(`panel-${id}`);
      if (el) {
        this.panelEls[id] = el;
        this._bindPanelDrag(id, el);
        this._bindFloatResizeObserver(id, el);
      }
    }

    this._bindShortcuts();
    this._bindWindowEvents();
    this.applyAll();
  }

  _hasNativeApi() {
    return Boolean(window.pywebview?.api?.open_panel_window);
  }

  _loadLayout() {
    const base = structuredClone(DEFAULT_PANELS);
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return base;
      const saved = JSON.parse(raw);
      for (const id of Object.keys(base)) {
        if (saved[id] && typeof saved[id] === "object") {
          Object.assign(base[id], saved[id]);
        }
      }
    } catch {
      // Ignore corrupt saved layout
    }
    return base;
  }

  _saveLayout() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(this.panels));
    } catch {
      // Storage unavailable
    }
  }

  getPanelState(panelId) {
    return this.panels[panelId];
  }

  togglePanel(panelId) {
    const p = this.panels[panelId];
    if (!p) return;
    this.setPanelVisible(panelId, !p.visible);
  }

  setPanelVisible(panelId, visible) {
    const p = this.panels[panelId];
    if (!p) return;
    p.visible = Boolean(visible);
    this._saveLayout();

    if (p.mode === "window") {
      if (p.visible) {
        this._openOrShowDetachedWindow(panelId);
      } else {
        this._hideDetachedWindow(panelId);
      }
    }

    this.applyAll();
  }

  toggleZenCanvas() {
    if (this._zenSnapshot) {
      for (const [id, wasVisible] of Object.entries(this._zenSnapshot)) {
        this.setPanelVisible(id, wasVisible);
      }
      this._zenSnapshot = null;
      return;
    }

    this._zenSnapshot = {};
    for (const [id, p] of Object.entries(this.panels)) {
      this._zenSnapshot[id] = p.visible;
      if (p.visible) this.setPanelVisible(id, false);
    }
  }

  applyAll() {
    let hasLeftDocked = false;
    let hasRightDocked = false;

    for (const [id, p] of Object.entries(this.panels)) {
      const el = this.panelEls[id];
      if (!el) continue;

      const dockParent = p.dockSide === "left" ? this.leftDockEl : this.rightDockEl;
      const isVisibleHere = p.visible && p.mode !== "window";

      el.classList.toggle("is-hidden", !isVisibleHere);

      if (p.mode === "floating") {
        el.classList.add("is-floating");
        if (el.parentElement !== document.body) {
          document.body.appendChild(el);
        }
        el.style.left = `${p.floatX}px`;
        el.style.top = `${p.floatY}px`;
        el.style.width = `${p.floatW}px`;
        el.style.height = `${p.floatH}px`;
      } else {
        el.classList.remove("is-floating");
        el.style.left = "";
        el.style.top = "";
        el.style.width = "";
        el.style.height = "";
        if (dockParent && el.parentElement !== dockParent) {
          dockParent.appendChild(el);
        }
        if (p.visible && p.mode === "docked") {
          if (p.dockSide === "left") hasLeftDocked = true;
          else hasRightDocked = true;
        }
      }

      const toggleBtn = document.querySelector(`.hud-panel-toggle[data-panel="${id}"]`);
      if (toggleBtn) {
        toggleBtn.classList.toggle("btn-primary", p.visible);
      }

      if (p.visible && p.mode === "window" && !this._isDetachedOpen(id)) {
        this._openOrShowDetachedWindow(id);
      }
    }

    this.workspaceEl?.classList.toggle("left-collapsed", !hasLeftDocked);
    this.workspaceEl?.classList.toggle("right-collapsed", !hasRightDocked);
    this.onLayoutApplied?.(this.panels);
  }

  _isDetachedOpen(panelId) {
    const pop = this._browserPopups.get(panelId);
    return Boolean(pop && !pop.closed);
  }

  async _openOrShowDetachedWindow(panelId) {
    const p = this.panels[panelId];
    if (!p) return;

    const sidParam =
      panelId === "pty" && this.windowSync.activePtySessionId
        ? `&sid=${this.windowSync.activePtySessionId}`
        : "";
    const relUrl = `/panel.html?panel=${encodeURIComponent(panelId)}${sidParam}`;

    if (panelId === "pty") {
      this.onPtyDockChange?.("window");
    }

    if (this._hasNativeApi()) {
      await window.pywebview.api.open_panel_window(
        panelId,
        `Titan(0) — ${p.title}`,
        relUrl,
        p.winX,
        p.winY,
        p.winW,
        p.winH
      );
      return;
    }

    const existing = this._browserPopups.get(panelId);
    if (existing && !existing.closed) {
      existing.focus();
      return;
    }

    const features = `popup=yes,left=${Math.round(p.winX)},top=${Math.round(p.winY)},width=${Math.round(p.winW)},height=${Math.round(p.winH)}`;
    const popup = window.open(relUrl, `titan0_panel_${panelId}`, features);
    if (popup) {
      this._browserPopups.set(panelId, popup);
    } else {
      p.mode = "floating";
      this._saveLayout();
      this.applyAll();
    }
  }

  async _hideDetachedWindow(panelId) {
    if (this._hasNativeApi()) {
      await window.pywebview.api.hide_panel_window(panelId);
      return;
    }
    this.windowSync.post("panel:hide", { panelId });
    this._browserPopups.delete(panelId);
  }

  _redockPanel(panelId) {
    const p = this.panels[panelId];
    if (!p) return;
    p.mode = "docked";
    p.visible = true;
    this._browserPopups.delete(panelId);
    this._saveLayout();
    this.applyAll();
    if (panelId === "pty") {
      this.onPtyDockChange?.("docked");
    }
  }

  _bindPanelDrag(panelId, panelEl) {
    const header = panelEl.querySelector(".panel-header");
    if (!header) return;

    header.addEventListener("dblclick", (ev) => {
      if (ev.target.closest("button, input, select")) return;
      const p = this.panels[panelId];
      if (p && p.mode === "floating") {
        p.mode = "docked";
        this._saveLayout();
        this.applyAll();
      }
    });

    header.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 0 || ev.target.closest("button, input, select")) return;
      ev.preventDefault();

      const startRect = panelEl.getBoundingClientRect();
      const startX = ev.clientX;
      const startY = ev.clientY;
      const offsetX = ev.clientX - startRect.left;
      const offsetY = ev.clientY - startRect.top;
      let dragging = false;

      // Capture on document.body (which is never re-parented) so fast drags
      // never lose tracking when moving panelEl out of its dock container.
      try {
        document.body.setPointerCapture(ev.pointerId);
      } catch {
        // Ignore if pointer already inactive
      }

      const onMove = (moveEv) => {
        const dist = Math.hypot(moveEv.clientX - startX, moveEv.clientY - startY);
        if (!dragging && dist < 5) return;

        const p = this.panels[panelId];
        if (!dragging) {
          dragging = true;
          if (p.mode === "docked") {
            p.mode = "floating";
            p.floatW = Math.max(220, Math.round(startRect.width));
            p.floatH = Math.max(160, Math.round(startRect.height));
            p.floatX = Math.round(startRect.left);
            p.floatY = Math.round(startRect.top);
            this.applyAll();
          }
        }

        const nx = Math.round(moveEv.clientX - offsetX);
        const ny = Math.max(38, Math.round(moveEv.clientY - offsetY));
        p.floatX = nx;
        p.floatY = ny;
        panelEl.style.left = `${nx}px`;
        panelEl.style.top = `${ny}px`;

        const isOutside =
          moveEv.clientX < -8 ||
          moveEv.clientY < -8 ||
          moveEv.clientX > window.innerWidth + 8 ||
          moveEv.clientY > window.innerHeight + 8;

        if (isOutside) {
          this.dropHintEl?.classList.add("hidden");
          if (this.tearoffPillEl) {
            this.tearoffPillEl.classList.remove("hidden");
            this.tearoffPillEl.style.left = `${Math.min(window.innerWidth - 210, Math.max(8, moveEv.clientX - 90))}px`;
            this.tearoffPillEl.style.top = `${Math.min(window.innerHeight - 34, Math.max(44, moveEv.clientY - 14))}px`;
          }
          return;
        }

        this.tearoffPillEl?.classList.add("hidden");
        const nearLeft = p.dockSide === "left" && moveEv.clientX < 44;
        const nearRight = p.dockSide === "right" && moveEv.clientX > window.innerWidth - 52;

        if (this.dropHintEl) {
          if (nearLeft) {
            this.dropHintEl.style.left = "4px";
            this.dropHintEl.style.right = "";
            this.dropHintEl.style.width = "224px";
            this.dropHintEl.classList.remove("hidden");
          } else if (nearRight) {
            this.dropHintEl.style.left = "";
            this.dropHintEl.style.right = "4px";
            this.dropHintEl.style.width = "396px";
            this.dropHintEl.classList.remove("hidden");
          } else {
            this.dropHintEl.classList.add("hidden");
          }
        }
      };

      const onUp = (upEv) => {
        window.removeEventListener("pointermove", onMove, true);
        window.removeEventListener("pointerup", onUp, true);
        window.removeEventListener("pointercancel", onUp, true);
        try {
          if (document.body.hasPointerCapture(upEv.pointerId)) {
            document.body.releasePointerCapture(upEv.pointerId);
          }
        } catch {
          // Ignore
        }

        this.dropHintEl?.classList.add("hidden");
        this.tearoffPillEl?.classList.add("hidden");

        if (!dragging) return;

        const p = this.panels[panelId];
        const isOutside =
          upEv.clientX < -8 ||
          upEv.clientY < -8 ||
          upEv.clientX > window.innerWidth + 8 ||
          upEv.clientY > window.innerHeight + 8;

        if (isOutside) {
          p.mode = "window";
          p.visible = true;
          p.winX = Math.max(0, Math.round(upEv.screenX - Math.round(p.winW / 2)));
          p.winY = Math.max(0, Math.round(upEv.screenY - 22));
          this._saveLayout();
          this.applyAll();
          this._openOrShowDetachedWindow(panelId);
          return;
        }

        const nearLeft = p.dockSide === "left" && upEv.clientX < 44;
        const nearRight = p.dockSide === "right" && upEv.clientX > window.innerWidth - 52;
        if (nearLeft || nearRight) {
          p.mode = "docked";
        }

        this._saveLayout();
        this.applyAll();
      };

      window.addEventListener("pointermove", onMove, true);
      window.addEventListener("pointerup", onUp, true);
      window.addEventListener("pointercancel", onUp, true);
    });
  }

  _bindFloatResizeObserver(panelId, panelEl) {
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      const p = this.panels[panelId];
      if (!p || p.mode !== "floating" || !p.visible) return;
      if (panelEl.style.width && panelEl.style.height) {
        p.floatW = Math.round(parseFloat(panelEl.style.width));
        p.floatH = Math.round(parseFloat(panelEl.style.height));
        this._saveLayout();
      }
    });
    ro.observe(panelEl);
  }

  handleShortcutKey(ev) {
    const key = ev.key.toLowerCase();
    if (ev.ctrlKey && !ev.altKey && !ev.shiftKey) {
      if (key === "b") {
        ev.preventDefault();
        ev.stopPropagation();
        this.togglePanel("operators");
        return true;
      }
      if (key === "o") {
        ev.preventDefault();
        ev.stopPropagation();
        this.togglePanel("inspector");
        return true;
      }
      if (key === "t" || ev.key === "`") {
        ev.preventDefault();
        ev.stopPropagation();
        this.togglePanel("pty");
        return true;
      }
    }
    if (ev.altKey && !ev.ctrlKey) {
      if (key === "t") {
        ev.preventDefault();
        ev.stopPropagation();
        this.togglePanel("pty");
        return true;
      }
      if (key === "l") {
        ev.preventDefault();
        ev.stopPropagation();
        this.togglePanel("log");
        return true;
      }
      if (key === "f") {
        ev.preventDefault();
        ev.stopPropagation();
        this.toggleZenCanvas();
        return true;
      }
    }
    return false;
  }

  _bindShortcuts() {
    window.addEventListener("keydown", (ev) => this.handleShortcutKey(ev), true);

    for (const btn of document.querySelectorAll(".hud-panel-toggle[data-panel]")) {
      btn.addEventListener("click", () => this.togglePanel(btn.dataset.panel));
    }
  }

  _bindWindowEvents() {
    this.windowSync.on("panel:redock", ({ panelId }) => {
      this._redockPanel(panelId);
    });

    this.windowSync.on("panel:bounds", ({ panelId, x, y, w, h }) => {
      const p = this.panels[panelId];
      if (!p) return;
      p.winX = x;
      p.winY = y;
      p.winW = w;
      p.winH = h;
      this._saveLayout();
    });

    this.windowSync.on("panel:shortcut", ({ action }) => {
      if (action === "operators" || action === "inspector" || action === "pty" || action === "log") {
        this.togglePanel(action);
      } else if (action === "zen") {
        this.toggleZenCanvas();
      }
    });

    window.addEventListener("titan:child-closed", (ev) => {
      if (ev.detail) this._redockPanel(ev.detail);
    });
  }
}