"""
Titan(0) Runtime Configuration Module
Automatically supports both local git-repo development mode and system-wide
Linux package installations (/usr/share/titannull + XDG user directories).
"""

from dataclasses import dataclass
from pathlib import Path
import os
import shutil
import sys


def _resolve_base_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def _resolve_share_dir(base: Path) -> Path:
    env_share = os.getenv("TITAN_SHARE_DIR", "").strip()
    candidates = [
        Path(env_share) if env_share else None,
        base,
        Path(sys.prefix) / "share" / "titannull",
        Path("/usr/share/titannull"),
    ]
    for cand in candidates:
        if cand is not None and (cand / "web" / "index.html").is_file():
            return cand
    return base


def _resolve_core_binary(base: Path) -> Path:
    env_bin = os.getenv("TITAN_CORE_BIN", "").strip()
    if env_bin:
        return Path(env_bin)
    local_bin = base / "bin" / "titannull-core"
    if local_bin.is_file():
        return local_bin
    sys_bin = shutil.which("titannull-core")
    if sys_bin:
        return Path(sys_bin)
    return local_bin


@dataclass(frozen=True)
class TitanConfig:
    """Immutable configuration snapshot for the Titan(0) Python orchestrator."""

    base_dir: Path
    share_dir: Path
    bin_dir: Path
    config_dir: Path
    bus_dir: Path
    plugins_dir: Path
    user_custom_plugins_dir: Path
    web_dir: Path
    icon_file: Path

    core_binary: Path
    core_socket_path: str
    default_scope_file: Path

    host: str
    port: int
    default_shell: str

    @classmethod
    def load(cls) -> "TitanConfig":
        """Build runtime configuration with XDG fallback when installed read-only."""
        base = _resolve_base_dir()
        share = _resolve_share_dir(base)
        repo_writable = (base / "web" / "index.html").is_file() and os.access(base, os.W_OK)

        xdg_config = Path(os.getenv("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "titannull"
        xdg_cache = Path(os.getenv("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "titannull"

        default_bus = base / "_bus" if repo_writable else (xdg_cache / "_bus")
        default_custom_plugins = (
            base / "plugins" / "custom"
            if repo_writable
            else (xdg_config / "plugins" / "custom")
        )

        user_scope = xdg_config / "scope.json"
        bundled_scope = share / "config" / "default_scope.json"
        fallback_scope = user_scope if (not repo_writable and user_scope.is_file()) else bundled_scope

        uid = os.getuid() if hasattr(os, "getuid") else 0
        default_sock = f"/tmp/titannull_core_{uid}.sock"

        return cls(
            base_dir=base,
            share_dir=share,
            bin_dir=base / "bin",
            config_dir=share / "config",
            bus_dir=Path(os.getenv("TITAN_BUS_DIR", str(default_bus))),
            plugins_dir=base / "plugins",
            user_custom_plugins_dir=Path(
                os.getenv("TITAN_CUSTOM_PLUGINS_DIR", str(default_custom_plugins))
            ),
            web_dir=share / "web",
            icon_file=share / "TitanNull.png",
            core_binary=_resolve_core_binary(base),
            core_socket_path=os.getenv("TITAN_CORE_SOCKET", default_sock),
            default_scope_file=Path(os.getenv("TITAN_SCOPE_FILE", str(fallback_scope))),
            host=os.getenv("TITAN_HOST", "127.0.0.1"),
            port=int(os.getenv("TITAN_PORT", "8420")),
            default_shell=os.getenv("SHELL", "/bin/bash"),
        )

    def ensure_runtime_dirs(self) -> None:
        """Create required user-writable workspace directories."""
        self.bus_dir.mkdir(parents=True, exist_ok=True)
        self.user_custom_plugins_dir.mkdir(parents=True, exist_ok=True)


settings = TitanConfig.load()