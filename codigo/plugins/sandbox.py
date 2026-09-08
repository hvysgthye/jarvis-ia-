"""
Sandbox de Aislamiento para Plugins (PluginSandbox).
Fase III — Programa C.
"""

from typing import Any, Dict, List
from .contracts import PluginManifest


class PluginSandbox:
    """Entorno de validación de permisos y frontera aislada para plugins."""

    def __init__(self, allowed_permissions: List[str] = None):
        self._allowed_permissions = allowed_permissions or ["read", "write", "execute"]

    def validate_manifest(self, manifest: PluginManifest) -> bool:
        if not manifest or not manifest.metadata.plugin_id:
            return False

        for perm in manifest.permissions:
            if perm != "*" and perm not in self._allowed_permissions:
                return False

        return True
