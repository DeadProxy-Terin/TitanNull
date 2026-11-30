"""
Titan(0) Engagement Scope Guardrail
Validates targets (IPs, CIDRs, URLs, hostnames, BSSIDs) and enforces
scope checks across every HTTP redirect hop.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
import fnmatch
import ipaddress
import json
import re
import ssl
import urllib.request

from engine.config import settings

BSSID_PATTERN = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")


class ScopeViolationError(PermissionError):
    """Raised whenever a node or HTTP redirect targets an unauthorized address."""


@dataclass
class ScopeRules:
    """Active engagement scope configuration loaded from JSON."""

    engagement_name: str = "Local Sandbox Lab"
    strict_mode: bool = True
    allow_loopback: bool = True
    allowed_cidrs: list[str] = field(default_factory=list)
    allowed_domains: list[str] = field(default_factory=list)
    allowed_bssids: list[str] = field(default_factory=list)
    blocked_cidrs: list[str] = field(default_factory=lambda: ["169.254.169.254/32"])


class ScopeGuard:
    """Evaluates target strings against strict allowlists and hard blocklists."""

    def __init__(self, scope_file: Path | None = None) -> None:
        self.scope_file = scope_file or settings.default_scope_file
        self.rules = ScopeRules()
        self.load_from_file(self.scope_file)

    def load_from_file(self, path: Path) -> None:
        """Load scope rules from disk if the configuration file exists."""
        if not path.exists():
            return
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        self.update_rules(data)

    def update_rules(self, data: dict[str, Any]) -> None:
        """Replace in-memory scope rules from a dictionary payload."""
        self.rules = ScopeRules(
            engagement_name=str(data.get("engagement_name", self.rules.engagement_name)),
            strict_mode=bool(data.get("strict_mode", True)),
            allow_loopback=bool(data.get("allow_loopback", True)),
            allowed_cidrs=[str(x).strip() for x in data.get("allowed_cidrs", []) if str(x).strip()],
            allowed_domains=[str(x).strip().lower() for x in data.get("allowed_domains", []) if str(x).strip()],
            allowed_bssids=[str(x).strip().upper() for x in data.get("allowed_bssids", []) if str(x).strip()],
            blocked_cidrs=[str(x).strip() for x in data.get("blocked_cidrs", ["169.254.169.254/32"]) if str(x).strip()],
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize current scope rules for API responses and UI display."""
        return {
            "engagement_name": self.rules.engagement_name,
            "strict_mode": self.rules.strict_mode,
            "allow_loopback": self.rules.allow_loopback,
            "allowed_cidrs": list(self.rules.allowed_cidrs),
            "allowed_domains": list(self.rules.allowed_domains),
            "allowed_bssids": list(self.rules.allowed_bssids),
            "blocked_cidrs": list(self.rules.blocked_cidrs),
        }

    def validate_target(self, raw_target: str) -> str:
        """Validate an IP, CIDR, URL, hostname, or BSSID against active scope rules."""
        cleaned = self._extract_target_token(raw_target)
        if not cleaned:
            raise ScopeViolationError("Empty target provided to scope guardrail.")

        if BSSID_PATTERN.match(cleaned):
            normalized_mac = cleaned.upper()
            if not self.rules.strict_mode or normalized_mac in self.rules.allowed_bssids:
                return normalized_mac
            raise ScopeViolationError(f"BSSID '{normalized_mac}' is outside authorized scope.")

        net = self._try_parse_network(cleaned)
        if net is not None:
            self._check_network_rules(net, cleaned)
            return cleaned

        host = cleaned.lower()
        if not self.rules.strict_mode:
            return host

        for pattern in self.rules.allowed_domains:
            if fnmatch.fnmatchcase(host, pattern):
                return host

        raise ScopeViolationError(
            f"Target '{cleaned}' is not covered by allowed CIDRs or domains."
        )

    def validate_targets(self, targets: list[str]) -> list[str]:
        """Validate a batch of targets, failing fast on the first unauthorized entry."""
        return [self.validate_target(t) for t in targets]

    def _check_network_rules(
        self,
        target_net: ipaddress.IPv4Network | ipaddress.IPv6Network,
        raw_label: str,
    ) -> None:
        for blocked_str in self.rules.blocked_cidrs:
            blocked_net = self._try_parse_network(blocked_str)
            if blocked_net and blocked_net.version == target_net.version:
                if target_net.overlaps(blocked_net):
                    raise ScopeViolationError(
                        f"Target '{raw_label}' overlaps blocked CIDR '{blocked_str}'."
                    )

        if target_net.is_loopback and self.rules.allow_loopback:
            return

        if not self.rules.strict_mode:
            return

        for allowed_str in self.rules.allowed_cidrs:
            allowed_net = self._try_parse_network(allowed_str)
            if allowed_net and allowed_net.version == target_net.version:
                if target_net.subnet_of(allowed_net):
                    return

        raise ScopeViolationError(
            f"Network/IP '{raw_label}' is outside authorized CIDR ranges."
        )

    @staticmethod
    def _try_parse_network(value: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
        try:
            return ipaddress.ip_network(value, strict=False)
        except ValueError:
            return None

    @staticmethod
    def _extract_target_token(raw_target: str) -> str:
        text = raw_target.strip()
        if not text:
            return ""
        if "://" in text:
            parsed = urlparse(text)
            return parsed.hostname or ""
        if text.startswith("[") and "]" in text:
            return text[1 : text.index("]")]
        if text.count(":") == 1 and "/" not in text:
            return text.split(":", 1)[0].strip()
        return text


class ScopedRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Enforces ScopeGuard validation on every HTTP 3xx redirect destination."""

    def __init__(self, scope_guard: ScopeGuard) -> None:
        super().__init__()
        self.scope_guard = scope_guard

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urlparse(newurl)
        if parsed.scheme not in ("http", "https"):
            raise ScopeViolationError(f"Blocked redirect to non-HTTP scheme: {newurl}")
        self.scope_guard.validate_target(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def build_scoped_opener(
    scope_guard: ScopeGuard | None,
    ssl_context: ssl.SSLContext | None = None,
) -> urllib.request.OpenerDirector:
    """Build a urllib OpenerDirector that guards redirects when scope_guard is provided."""
    handlers: list[urllib.request.BaseHandler] = []
    if scope_guard is not None:
        handlers.append(ScopedRedirectHandler(scope_guard))
    if ssl_context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=ssl_context))
    return urllib.request.build_opener(*handlers)