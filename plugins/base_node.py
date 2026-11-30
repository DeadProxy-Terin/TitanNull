"""
Titan(0) Modular Node Plugin Contract
Defines typed sockets, grouped inspector parameters (value/script/config),
sideband tunnel support, and scope extraction hooks for all node plugins.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, ClassVar

from engine.bus import DataEnvelope, SharedBus
from engine.scope_guard import ScopeGuard


@dataclass(frozen=True)
class PortSpec:
    """Describes an input or output socket exposed on a node card."""

    name: str
    media_type: str = "json"
    required: bool = True
    description: str = ""


@dataclass(frozen=True)
class ParamSpec:
    """Describes an editable parameter routed to Value, Script, or Config tabs."""

    name: str
    label: str
    field_type: str = "string"  # "string", "int", "bool", "code", "select"
    default: Any = ""
    placeholder: str = ""
    options: list[str] = field(default_factory=list)
    group: str = ""  # "", "value", "script", or "config"

    def resolved_group(self) -> str:
        if self.group in ("value", "script", "config"):
            return self.group
        if self.field_type == "code":
            return "script"
        config_names = {
            "timeout",
            "verify_tls",
            "enforce_scope",
            "prepend_venv",
            "pass_stdin",
            "output_mode",
            "timing",
            "profile",
            "show_timestamps",
            "wrap_lines",
            "auto_scroll",
            "max_lines",
            "scope_target",
            "scope_targets",
            "workdir",
        }
        if self.name in config_names:
            return "config"
        return "value"


@dataclass(frozen=True)
class NodeMetadata:
    """Static descriptor serialized to the studio palette and inspector."""

    node_type: str
    title: str
    category: str
    description: str
    color: str = "#5b8ec9"
    inputs: list[PortSpec] = field(default_factory=list)
    outputs: list[PortSpec] = field(default_factory=list)
    params: list[ParamSpec] = field(default_factory=list)
    requires_scope_check: bool = False
    is_tunnel: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_type": self.node_type,
            "title": self.title,
            "category": self.category,
            "description": self.description,
            "color": self.color,
            "requires_scope_check": self.requires_scope_check,
            "is_tunnel": self.is_tunnel,
            "inputs": [
                {
                    "name": p.name,
                    "media_type": p.media_type,
                    "required": p.required,
                    "description": p.description,
                }
                for p in self.inputs
            ],
            "outputs": [
                {
                    "name": p.name,
                    "media_type": p.media_type,
                    "required": p.required,
                    "description": p.description,
                }
                for p in self.outputs
            ],
            "params": [
                {
                    "name": pr.name,
                    "label": pr.label,
                    "field_type": pr.field_type,
                    "default": pr.default,
                    "placeholder": pr.placeholder,
                    "options": pr.options,
                    "group": pr.resolved_group(),
                }
                for pr in self.params
            ],
        }


@dataclass
class ExecutionContext:
    """Runtime services injected into every node during DAG execution."""

    run_id: str
    node_id: str
    bus: SharedBus
    scope_guard: ScopeGuard
    log_callback: Callable[[str, str, str], Awaitable[None]]
    output_specs: dict[str, str] | None = None

    async def log(self, message: str, level: str = "info") -> None:
        """Emit a structured log line tagged with this node's ID."""
        await self.log_callback(self.node_id, message, level)


class BaseNode(ABC):
    """Abstract base class implemented by all modular Titan(0) node plugins."""

    metadata: ClassVar[NodeMetadata]

    def extract_targets(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
    ) -> list[str]:
        return []

    @abstractmethod
    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        """Execute node logic and return output DataEnvelopes keyed by output port name."""