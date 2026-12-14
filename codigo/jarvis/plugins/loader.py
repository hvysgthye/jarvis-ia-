"""
Cargador y Registro Oficial de Plugins (PluginLoader, PluginRegistry).
Fase III — Programa C + Verificación de Firmas HMAC Fase B (TASK-B4).
"""

import hashlib
import hmac
import json
import os
from typing import Dict, Optional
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
    """Cargador de plugins subordinado al Sandbox y validación de firmas."""

    def __init__(
        self,
        registry: PluginRegistry,
        sandbox: Optional[PluginSandbox] = None,
        signing_key: Optional[str] = None,
        require_valid_signature: bool = False,
    ):
        self._registry = registry
        self._sandbox = sandbox or PluginSandbox()
        self._signing_key = signing_key
        self._require_valid_signature = require_valid_signature

    @staticmethod
    def _canonical_payload(manifest: PluginManifest) -> bytes:
        body = {
            "plugin_id": manifest.metadata.plugin_id,
            "name": manifest.metadata.name,
            "version": manifest.metadata.version,
            "author": manifest.metadata.author,
            "capabilities": sorted(str(c) for c in manifest.capabilities),
            "permissions": sorted(str(p) for p in manifest.permissions),
        }
        return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")

    @classmethod
    def sign_manifest(cls, manifest: PluginManifest, secret_key: str) -> str:
        """Genera firma HMAC-SHA256 determinista para un manifiesto de plugin."""
        if not secret_key:
            raise ValueError("secret_key must be non-empty")
        return hmac.new(
            secret_key.encode("utf-8"),
            cls._canonical_payload(manifest),
            hashlib.sha256,
        ).hexdigest()

    @classmethod
    def verify_signature(cls, manifest: PluginManifest, secret_key: str) -> bool:
        """Verifica integridad y autenticidad del manifiesto con HMAC-SHA256 en tiempo constante."""
        if not secret_key or not manifest or not manifest.signature or not manifest.signature.hash_signature:
            return False
        expected = cls.sign_manifest(manifest, secret_key)
        return hmac.compare_digest(str(manifest.signature.hash_signature), expected)

    def _validate_signature(self, manifest: PluginManifest) -> bool:
        sig = manifest.signature
        meta = manifest.metadata
        if sig is None or meta is None:
            return False
        if not sig.hash_signature or not isinstance(sig.hash_signature, str) or not sig.hash_signature.strip():
            return False
        if sig.plugin_id != meta.plugin_id or sig.version != meta.version or sig.author != meta.author:
            return False

        effective_key = self._signing_key or os.environ.get("JARVIS_PLUGIN_SIGNING_KEY")
        is_prod = os.environ.get("JARVIS_ENV", "").strip().lower() == "production"
        if effective_key or self._require_valid_signature or is_prod:
            if not effective_key:
                return False
            return self.verify_signature(manifest, effective_key)
        return True

    def load_plugin(
        self,
        manifest: PluginManifest,
        *,
        entrypoint_script: Optional[str] = None,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> bool:
        effective_key = self._signing_key or os.environ.get("JARVIS_PLUGIN_SIGNING_KEY")
        if not self._sandbox.validate_manifest(
            manifest,
            entrypoint_script=entrypoint_script,
            workspace_id=workspace_id,
            user_id=user_id,
            signing_key=effective_key,
        ):
            return False
        if not self._validate_signature(manifest):
            return False

        pid = manifest.metadata.plugin_id
        self._registry.register_plugin(manifest)
        self._registry.set_state(pid, PluginState.LOADED)
        self._registry.set_state(pid, PluginState.ENABLED)
        return True
