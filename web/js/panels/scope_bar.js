/**
 * TitanNull Engagement Scope Guardrail Panel & Modal Controller
 * Displays active scope status in the topbar and lets operators edit CIDR,
 * domain, BSSID, and blocklist guardrails in real time.
 */

import { state } from "../core/state.js";

function parseListInput(rawText) {
  return rawText
    .split(/[\n,]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export class ScopeBarPanel {
  constructor(onLog) {
    this.onLog = onLog;
    this.modalEl = document.getElementById("scope-modal");
    this.summaryEl = document.getElementById("scope-summary");

    this.fields = {
      name: document.getElementById("scope-name"),
      strict: document.getElementById("scope-strict"),
      loopback: document.getElementById("scope-loopback"),
      cidrs: document.getElementById("scope-cidrs"),
      domains: document.getElementById("scope-domains"),
      bssids: document.getElementById("scope-bssids"),
      blocked: document.getElementById("scope-blocked"),
    };

    document.getElementById("scope-pill-btn")?.addEventListener("click", () => this.openModal());
    document.getElementById("btn-scope-cancel")?.addEventListener("click", () => this.closeModal());
    document.getElementById("btn-scope-save")?.addEventListener("click", () => this.saveScope());
  }

  async fetchScope() {
    const resp = await fetch("/api/scope");
    if (!resp.ok) return;
    const data = await resp.json();
    this.applyScopeState(data);
  }

  applyScopeState(scopeData) {
    state.scope = scopeData;
    if (this.summaryEl) {
      const modeLabel = scopeData.strict_mode ? "STRICT" : "OPEN";
      this.summaryEl.textContent = `${scopeData.engagement_name} [${modeLabel}]`;
    }
  }

  openModal() {
    const s = state.scope;
    if (!s || !this.modalEl) return;

    this.fields.name.value = s.engagement_name || "";
    this.fields.strict.checked = Boolean(s.strict_mode);
    this.fields.loopback.checked = Boolean(s.allow_loopback);
    this.fields.cidrs.value = (s.allowed_cidrs || []).join("\n");
    this.fields.domains.value = (s.allowed_domains || []).join("\n");
    this.fields.bssids.value = (s.allowed_bssids || []).join(", ");
    this.fields.blocked.value = (s.blocked_cidrs || []).join(", ");

    this.modalEl.classList.remove("hidden");
  }

  closeModal() {
    this.modalEl?.classList.add("hidden");
  }

  async saveScope() {
    const payload = {
      engagement_name: this.fields.name.value.trim() || "Custom Engagement",
      strict_mode: this.fields.strict.checked,
      allow_loopback: this.fields.loopback.checked,
      allowed_cidrs: parseListInput(this.fields.cidrs.value),
      allowed_domains: parseListInput(this.fields.domains.value),
      allowed_bssids: parseListInput(this.fields.bssids.value),
      blocked_cidrs: parseListInput(this.fields.blocked.value),
    };

    const resp = await fetch("/api/scope", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (resp.ok) {
      const updated = await resp.json();
      this.applyScopeState(updated);
      this.closeModal();
      this.onLog?.(`ScopeGuard updated: ${updated.engagement_name}`, "info");
    } else {
      this.onLog?.("Failed to update ScopeGuard rules.", "error");
    }
  }
}