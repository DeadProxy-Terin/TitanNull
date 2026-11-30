"""
TitanNull Runtime Configuration Module
Centralizes filesystem paths, IPC socket addresses, and server defaults.
"""

from dataclasses import dataclass
from pathlib import Path
import os


def _resolve_base_dir() -> Path:
    """Resolve the repository root directory from engine/config.py."""
    return Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class TitanConfig:
    """Immutable configuration snapshot for the TitanNull Python orchestrator."""

    base_dir: Path
    bin_dir: Path
    config_dir: Path
    bus_dir: Path
    plugins_dir: Path
    web_dir: Path

    core_binary: Path
    core_socket_path: str
    default_scope_file: Path

    host: str
    port: int
    default_shell: str

    @classmethod
    def load(cls) -> "TitanConfig":
        """Build runtime configuration with optional environment variable overrides."""
        base = _resolve_base_dir()
        return cls(
            base_dir=base,
            bin_dir=base / "bin",
            config_dir=base / "config",
            bus_dir=Path(os.getenv("TITAN_BUS_DIR", str(base / "_bus"))),
            plugins_dir=base / "plugins",
            web_dir=base / "web",
            core_binary=base / "bin" / "titannull-core",
            core_socket_path=os.getenv("TITAN_CORE_SOCKET", "/tmp/titannull_core.sock"),
            default_scope_file=Path(
                os.getenv("TITAN_SCOPE_FILE", str(base / "config" / "default_scope.json"))
            ),
            host=os.getenv("TITAN_HOST", "127.0.0.1"),
            port=int(os.getenv("TITAN_PORT", "8420")),
            default_shell=os.getenv("SHELL", "/bin/bash"),
        )

    def ensure_runtime_dirs(self) -> None:
        """Create required ephemeral workspace directories such as the shared bus."""
        self.bus_dir.mkdir(parents=True, exist_ok=True)


# Singleton runtime configuration imported across engine modules
settings = TitanConfig.load()