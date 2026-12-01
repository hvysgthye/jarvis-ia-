"""
Sandbox de Aislamiento para Plugins (PluginSandbox).
Fase III — Programa C + Hardening Fase B (TASK-B4).
"""

from typing import List, Optional
from .contracts import PluginManifest


class PluginSandbox:
    """Entorno de validación de permisos y frontera aislada para plugins (sin wildcard '*')."""

    def __init__(self, allowed_permissions: Optional[List[str]] = None):
        raw = allowed_permissions if allowed_permissions is not None else ["read", "write", "execute"]
        self._allowed_permissions = [p for p in raw if p and p != "*"]

    def validate_manifest(self, manifest: PluginManifest) -> bool:
        if not manifest or not manifest.metadata or not manifest.metadata.plugin_id:
            return False

        for perm in manifest.permissions:
            if not perm or perm == "*" or perm not in self._allowed_permissions:
                return False

        return True
