"""
Titan(0) Dynamic Plugin Registry
Discovers and loads both Python BaseNode modules (plugins/*_node.py) and
user-defined declarative blueprints (plugins/custom/*.json) on startup or reload.
"""

from pathlib import Path
import importlib
import inspect

from engine.config import settings
from engine.custom_node_factory import load_custom_blueprints
from plugins.base_node import BaseNode


class PluginRegistry:
    """Discovers, validates, and instantiates modular Titan(0) node plugins."""

    def __init__(self, plugins_dir: Path | None = None) -> None:
        self.plugins_dir = plugins_dir or settings.plugins_dir
        self._nodes: dict[str, type[BaseNode]] = {}
        self.reload()

    def reload(self) -> None:
        """Scan plugins/*_node.py and plugins/custom/*.json for node plugins."""
        discovered: dict[str, type[BaseNode]] = {}
        if not self.plugins_dir.exists():
            self._nodes = discovered
            return

        for file_path in sorted(self.plugins_dir.glob("*_node.py")):
            if file_path.name == "base_node.py":
                continue

            module_name = f"plugins.{file_path.stem}"
            module = importlib.import_module(module_name)
            module = importlib.reload(module)

            for _, obj in inspect.getmembers(module, inspect.isclass):
                if (
                    issubclass(obj, BaseNode)
                    and obj is not BaseNode
                    and hasattr(obj, "metadata")
                ):
                    discovered[obj.metadata.node_type] = obj

        custom_dir = self.plugins_dir / "custom"
        discovered.update(load_custom_blueprints(custom_dir))

        self._nodes = discovered

    def get_node_class(self, node_type: str) -> type[BaseNode]:
        if node_type not in self._nodes:
            raise KeyError(f"Unknown node_type '{node_type}'.")
        return self._nodes[node_type]

    def create_instance(self, node_type: str) -> BaseNode:
        cls = self.get_node_class(node_type)
        return cls()

    def list_catalog(self) -> list[dict]:
        items = [cls.metadata.to_dict() for cls in self._nodes.values()]
        return sorted(items, key=lambda item: (item["category"], item["title"]))
