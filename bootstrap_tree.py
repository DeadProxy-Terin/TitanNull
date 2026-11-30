#!/usr/bin/env python3
"""
TitanNull Project Skeleton Generator
Creates the modular directory tree and empty placeholder files without
overwriting any existing files.
"""

from pathlib import Path


# Define the complete modular file layout relative to the project root
PROJECT_FILES: list[str] = [
    ".gitignore",
    "Makefile",
    "requirements.txt",
    "config/default_scope.json",

    # Native Clang C++20 core
    "core/include/titan_types.hpp",
    "core/include/pty_session.hpp",
    "core/include/socket_server.hpp",
    "core/src/pty_session.cpp",
    "core/src/socket_server.cpp",
    "core/src/main.cpp",

    # Python orchestration engine
    "engine/__init__.py",
    "engine/config.py",
    "engine/scope_guard.py",
    "engine/bus.py",
    "engine/plugin_loader.py",
    "engine/graph_runner.py",
    "engine/core_client.py",
    "engine/server.py",

    # Modular node plugins
    "plugins/__init__.py",
    "plugins/base_node.py",
    "plugins/target_scope_node.py",
    "plugins/nmap_node.py",
    "plugins/python_bridge_node.py",

    # Pure HTML / CSS / Vanilla JS studio UI
    "web/index.html",
    "web/css/theme.css",
    "web/css/layout.css",
    "web/js/core/state.js",
    "web/js/core/ws_client.js",
    "web/js/graph/canvas.js",
    "web/js/graph/node_registry.js",
    "web/js/panels/inspector.js",
    "web/js/panels/scope_bar.js",
    "web/js/panels/terminal.js",
    "web/js/app.js",
]

DEFAULT_GITIGNORE = """# C++ / Clang build outputs
build/
bin/
*.o
*.out

# Python artifacts
__pycache__/
*.py[cod]
.venv/
venv/

# TitanNull runtime artifacts
_bus/
*.sock
"""


def main() -> None:
    """Create the TitanNull directory tree safely."""
    cwd = Path.cwd()
    # If already inside a folder named TitanNull, scaffold directly here
    root = cwd if cwd.name == "TitanNull" else cwd / "TitanNull"
    root.mkdir(parents=True, exist_ok=True)

    created_count = 0
    skipped_count = 0

    for rel_path in PROJECT_FILES:
        target = root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)

        if target.exists():
            skipped_count += 1
            continue

        if rel_path == ".gitignore":
            target.write_text(DEFAULT_GITIGNORE, encoding="utf-8")
        else:
            target.touch()

        created_count += 1

    print(f"[TitanNull] Scaffold complete at: {root}")
    print(f"[TitanNull] Created: {created_count} files | Skipped existing: {skipped_count} files")


if __name__ == "__main__":
    main()