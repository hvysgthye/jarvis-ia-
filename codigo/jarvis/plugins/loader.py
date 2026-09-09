"""
Cargador y Registro Oficial de Plugins (PluginLoader, PluginRegistry).
Fase III — Programa C.
"""

from typing import Dict, List, Optional
from .contracts import PluginManifest, PluginState
from .sandbox import PluginSandbox


class PluginRegistry:
    """Registro del estado del ciclo de vida de los plugins."""

    def __init__(self):
        self._manifests: Dict[str, PluginManifest] = {}
        self._states: Dict[str, PluginState] = {}

    def register_plugin(self, manifest: PluginManifest) -> None:
        pid = manifest.metadata.plugin_id
        self._manifests[pid] = manifest
        self._states[pid] = PluginState.INSTALLED

    def get_state(self, plugin_id: str) -> Optional[PluginState]:
        return self._states.get(plugin_id)

    def set_state(self, plugin_id: str, state: PluginState) -> None:
        if plugin_id in self._manifests:
            self._states[plugin_id] = state


class PluginLoader:
    """Cargador de plugins subordinado al Sandbox."""

    def __init__(self, registry: PluginRegistry, sandbox: Optional[PluginSandbox] = None):
        self._registry = registry
        self._sandbox = sandbox or PluginSandbox()

    def load_plugin(self, manifest: PluginManifest) -> bool:
        if not self._sandbox.validate_manifest(manifest):
            return False

        pid = manifest.metadata.plugin_id
        self._registry.register_plugin(manifest)
        self._registry.set_state(pid, PluginState.LOADED)
        self._registry.set_state(pid, PluginState.ENABLED)
        return True
