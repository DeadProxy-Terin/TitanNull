/**
 * TitanNull Studio WebSocket Client
 * Maintains an auto-reconnecting bidirectional channel with /ws for live
 * graph execution updates and C++20 PTY terminal streaming.
 */

import { state } from "./state.js";

class StudioWSClient {
  constructor() {
    this._ws = null;
    this._handlers = new Map();
    this._reconnectDelay = 1000;
    this._pingTimer = null;
  }

  on(type, handler) {
    if (!this._handlers.has(type)) {
      this._handlers.set(type, new Set());
    }
    this._handlers.get(type).add(handler);
    return () => this._handlers.get(type)?.delete(handler);
  }

  connect() {
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${window.location.host}/ws`;

    this._ws = new WebSocket(url);

    this._ws.addEventListener("open", () => {
      this._reconnectDelay = 1000;
      state.wsConnected = true;
      this._updateBadge(true);
      this._emit("ws:open", null);

      clearInterval(this._pingTimer);
      this._pingTimer = setInterval(() => this.send({ type: "ping" }), 20000);
    });

    this._ws.addEventListener("message", (event) => {
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch {
        return;
      }
      if (msg && msg.type) {
        this._emit(msg.type, msg);
      }
    });

    this._ws.addEventListener("close", () => {
      state.wsConnected = false;
      this._updateBadge(false);
      clearInterval(this._pingTimer);
      this._emit("ws:close", null);

      setTimeout(() => this.connect(), this._reconnectDelay);
      this._reconnectDelay = Math.min(this._reconnectDelay * 1.5, 6000);
    });

    this._ws.addEventListener("error", () => {
      this._ws?.close();
    });
  }

  send(payload) {
    if (!this._ws || this._ws.readyState !== WebSocket.OPEN) {
      return false;
    }
    this._ws.send(JSON.stringify(payload));
    return true;
  }

  _emit(type, data) {
    const set = this._handlers.get(type);
    if (!set) return;
    for (const fn of set) {
      fn(data);
    }
  }

  _updateBadge(online) {
    const badge = document.getElementById("ws-status-badge");
    if (!badge) return;
    badge.textContent = online ? "WS: ONLINE" : "WS: OFFLINE";
    badge.className = online ? "badge badge-ok" : "badge badge-warn";
  }
}

export const wsClient = new StudioWSClient();