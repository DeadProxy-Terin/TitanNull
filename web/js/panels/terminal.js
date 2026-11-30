/**
 * Titan(0) Interactive PTY Terminal & Execution Log Controller
 * Supports seamless attach/detach across torn-out OS windows so the underlying
 * C++20 PTY shell keeps running uninterrupted while panels move or hide.
 */

import { wsClient } from "../core/ws_client.js";

export class TerminalPanel {
  constructor(options = {}) {
    this.autoSpawnPty = options.autoSpawnPty ?? true;
    this.pendingAttachSid = options.attachSessionId ?? null;
    this.onSessionChange = options.onSessionChange || null;

    this.ptyEl = document.getElementById("pty-container");
    this.logEl = document.getElementById("exec-log");

    this.sessionId = null;
    this.term = null;
    this.fitAddon = null;

    this._initXterm();
    this._bindUI();
    this._bindWebSocket();
    this._bindResizeObserver();
  }

  _initXterm() {
    if (!this.ptyEl) return;
    if (typeof window.Terminal === "undefined" || typeof window.FitAddon === "undefined") {
      this.ptyEl.textContent =
        "xterm.js assets not found. Run 'make vendor' in terminal, then refresh.";
      return;
    }

    this.ptyEl.style.overflow = "hidden";
    this.ptyEl.style.padding = "4px 6px";

    this.term = new window.Terminal({
      cursorBlink: true,
      fontSize: 12,
      lineHeight: 1.25,
      scrollback: 3000,
      fontFamily: '"JetBrains Mono", "Fira Code", "Cascadia Code", ui-monospace, monospace',
      theme: {
        background: "#121419",
        foreground: "#d8dee9",
        cursor: "#5b8ec9",
        selectionBackground: "rgba(91, 142, 201, 0.30)",
        black: "#1b1e24",
        red: "#b85c6b",
        green: "#4f9d8a",
        yellow: "#c99a49",
        blue: "#5b8ec9",
        magenta: "#9d78b8",
        cyan: "#5b9eb8",
        white: "#d8dee9",
      },
    });

    this.fitAddon = new window.FitAddon.FitAddon();
    this.term.loadAddon(this.fitAddon);
    this.term.open(this.ptyEl);
    this.fitAddon.fit();

    this.term.onData((data) => {
      if (this.sessionId !== null) {
        wsClient.send({ type: "pty_input", session_id: this.sessionId, data });
      }
    });

    this.term.onResize(({ cols, rows }) => {
      if (this.sessionId !== null) {
        wsClient.send({ type: "pty_resize", session_id: this.sessionId, cols, rows });
      }
    });
  }

  _bindUI() {
    document.getElementById("btn-pty-spawn")?.addEventListener("click", () => {
      this.spawnNewSession();
    });
    document.getElementById("btn-pty-clear")?.addEventListener("click", () => {
      this.clearPty();
    });
    document.getElementById("btn-log-clear")?.addEventListener("click", () => {
      this.clearLog();
    });
  }

  _bindWebSocket() {
    wsClient.on("ws:open", () => {
      if (this.pendingAttachSid) {
        wsClient.send({ type: "pty_attach", session_id: this.pendingAttachSid });
      } else if (this.autoSpawnPty && this.sessionId === null) {
        this.spawnNewSession();
      }
    });

    wsClient.on("pty_spawned", (msg) => {
      this.sessionId = msg.session_id;
      this.pendingAttachSid = null;
      this.onSessionChange?.(this.sessionId);
      this.term?.reset();
      this.term?.writeln(
        `\x1b[34m[Titan(0) PTY] Session #${msg.session_id} (PID ${msg.pid})\x1b[0m`
      );
      this.fitAndFocus();
    });

    wsClient.on("pty_attached", (msg) => {
      this.sessionId = msg.session_id;
      this.pendingAttachSid = null;
      this.onSessionChange?.(this.sessionId);
      this.term?.writeln(`\r\n\x1b[34m[Titan(0) PTY] Re-attached session #${msg.session_id}\x1b[0m`);
      this.fitAndFocus();
    });

    wsClient.on("pty_detach_missing", () => {
      this.pendingAttachSid = null;
      this.sessionId = null;
      this.spawnNewSession();
    });

    wsClient.on("pty_output", (msg) => {
      if (msg.session_id !== this.sessionId || !msg.data_b64 || !this.term) return;
      const bin = atob(msg.data_b64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) {
        bytes[i] = bin.charCodeAt(i);
      }
      this.term.write(bytes);
    });

    wsClient.on("pty_close", (msg) => {
      if (msg.session_id !== this.sessionId) return;
      this.term?.writeln(
        `\r\n\x1b[33m[Titan(0) PTY] Session closed (exit=${msg.exit_code}). Click 'New' to restart.\x1b[0m`
      );
      this.sessionId = null;
      this.onSessionChange?.(null);
    });

    wsClient.on("pty_error", (msg) => {
      this.term?.writeln(`\r\n\x1b[31m[Titan(0) PTY Error] ${msg.message}\x1b[0m`);
    });
  }

  _bindResizeObserver() {
    if (!this.ptyEl || typeof ResizeObserver === "undefined") return;
    let timer = null;
    const observer = new ResizeObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        const rect = this.ptyEl.getBoundingClientRect();
        if (rect.width > 40 && rect.height > 40) {
          this.fitAddon?.fit();
        }
      }, 60);
    });
    observer.observe(this.ptyEl);
  }

  fitAndFocus() {
    requestAnimationFrame(() => {
      const rect = this.ptyEl?.getBoundingClientRect();
      if (rect && rect.width > 40 && rect.height > 40) {
        this.fitAddon?.fit();
        if (this.sessionId !== null && this.term) {
          wsClient.send({
            type: "pty_resize",
            session_id: this.sessionId,
            cols: this.term.cols,
            rows: this.term.rows,
          });
        }
        this.term?.focus();
      }
    });
  }

  spawnNewSession() {
    if (this.sessionId !== null) {
      wsClient.send({ type: "pty_close", session_id: this.sessionId });
      this.sessionId = null;
    }
    this.fitAddon?.fit();
    const cols = this.term?.cols || 80;
    const rows = this.term?.rows || 24;
    wsClient.send({ type: "pty_spawn", cols, rows });
  }

  attachExistingSession(sid) {
    if (!sid) {
      this.spawnNewSession();
      return;
    }
    this.pendingAttachSid = sid;
    if (wsClient.send({ type: "pty_attach", session_id: sid })) {
      this.pendingAttachSid = null;
    }
  }

  detachSession() {
    if (this.sessionId !== null) {
      wsClient.send({ type: "pty_detach", session_id: this.sessionId });
      this.sessionId = null;
    }
  }

  clearPty() {
    this.term?.clear();
  }

  clearLog() {
    if (this.logEl) this.logEl.innerHTML = "";
  }

  appendLog(message, level = "info") {
    if (!this.logEl) return;
    const line = document.createElement("div");
    const ts = new Date().toLocaleTimeString("en-GB", { hour12: false });
    line.textContent = `[${ts}] ${message}`;

    if (level === "error") line.style.color = "var(--accent-err)";
    else if (level === "warn") line.style.color = "var(--accent-warn)";
    else line.style.color = "var(--text-primary)";

    this.logEl.appendChild(line);
    this.logEl.scrollTop = this.logEl.scrollHeight;
  }
}