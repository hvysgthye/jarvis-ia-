"""
Sandbox de Aislamiento para Plugins (PluginSandbox).
Fase III — Programa C + Hardening Fase B (TASK-B4) + Fase 3 (Fail-Closed en Producción).

En `JARVIS_ENV=production` (o `require_out_of_process=True`), la carga/ejecución de plugins
externos queda bloqueada fail-closed salvo que el plugin esté criptográficamente firmado
(HMAC-SHA256 con `JARVIS_PLUGIN_SIGNING_KEY`) y se ejecute fuera de proceso (`stdio` JSON-RPC)
bajo `LocalToolSandbox`.
"""

import hashlib
import hmac
import json
import os
import sys
import uuid
from typing import Any, Dict, List, Mapping, Optional

from jarvis.agents.contracts import SandboxExecutionRequest, SandboxExecutionResult
from jarvis.agents.tool_sandbox import LocalToolSandbox
from .contracts import PluginManifest


class PluginSandboxError(PermissionError):
    """Error fail-closed cuando un plugin viola las políticas de aislamiento o firma."""


class PluginSandbox:
    """Entorno de validación de permisos y ejecución fuera de proceso vía `LocalToolSandbox`."""

    def __init__(
        self,
        allowed_permissions: Optional[List[str]] = None,
        *,
        tool_sandbox: Optional[LocalToolSandbox] = None,
        signing_key: Optional[str] = None,
        require_out_of_process: Optional[bool] = None,
    ):
        raw = allowed_permissions if allowed_permissions is not None else ["read", "write", "execute"]
        self._allowed_permissions = [p for p in raw if p and p != "*"]
        self._tool_sandbox: LocalToolSandbox = tool_sandbox or LocalToolSandbox()
        self._signing_key = signing_key
        self._require_out_of_process = require_out_of_process

    @property
    def tool_sandbox(self) -> LocalToolSandbox:
        return self._tool_sandbox

    def is_production_mode(self) -> bool:
        if self._require_out_of_process is not None:
            return bool(self._require_out_of_process)
        return os.environ.get("JARVIS_ENV", "").strip().lower() == "production"

    @staticmethod
    def canonical_manifest_payload(manifest: PluginManifest) -> bytes:
        body = {
            "plugin_id": manifest.metadata.plugin_id,
            "name": manifest.metadata.name,
            "version": manifest.metadata.version,
            "author": manifest.metadata.author,
            "capabilities": sorted(str(c) for c in manifest.capabilities),
            "permissions": sorted(str(p) for p in manifest.permissions),
        }
        return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def verify_manifest_signature(
        self,
        manifest: PluginManifest,
        signing_key: Optional[str] = None,
    ) -> bool:
        """Verifica HMAC-SHA256 del manifiesto en tiempo constante."""
        key = signing_key or self._signing_key or os.environ.get("JARVIS_PLUGIN_SIGNING_KEY", "").strip()
        if not key or not manifest or not manifest.metadata or not manifest.signature:
            return False
        sig = manifest.signature
        meta = manifest.metadata
        if sig.plugin_id != meta.plugin_id or sig.version != meta.version or sig.author != meta.author:
            return False
        if not sig.hash_signature or not isinstance(sig.hash_signature, str):
            return False
        expected = hmac.new(
            key.encode("utf-8"),
            self.canonical_manifest_payload(manifest),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(sig.hash_signature, expected)

    def validate_manifest(
        self,
        manifest: PluginManifest,
        *,
        entrypoint_script: Optional[str] = None,
        workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
        signing_key: Optional[str] = None,
    ) -> bool:
        if not manifest or not manifest.metadata or not manifest.metadata.plugin_id:
            return False

        for perm in manifest.permissions:
            if not perm or perm == "*" or perm not in self._allowed_permissions:
                return False

        if self.is_production_mode():
            # Fail-closed en producción: exige firma criptográfica válida y ejecución aislada fuera de proceso.
            if not self.verify_manifest_signature(manifest, signing_key=signing_key):
                return False
            if not entrypoint_script or not isinstance(entrypoint_script, str):
                return False
            if not entrypoint_script.lower().endswith(".py"):
                return False
            if workspace_id and user_id:
                try:
                    self._tool_sandbox.resolve_safe_path(
                        workspace_id,
                        user_id,
                        entrypoint_script,
                        must_exist=True,
                    )
                except Exception:
                    return False

        return True

    def execute_out_of_process(
        self,
        manifest: PluginManifest,
        *,
        workspace_id: str,
        user_id: str,
        plugin_root: str,
        entrypoint_script: str,
        rpc_payload: Mapping[str, Any],
        signing_key: Optional[str] = None,
        privacy_scope: str = "LOCAL_ONLY",
        timeout_s: float = 5.0,
    ) -> Dict[str, Any]:
        """
        Ejecuta un plugin firmado fuera de proceso (`stdio` JSON-RPC) confinado en `LocalToolSandbox`.
        En producción rechaza fail-closed cualquier plugin sin firma HMAC válida.
        """
        self._tool_sandbox.register_workspace_root(workspace_id, user_id, plugin_root)
        if not self.validate_manifest(
            manifest,
            entrypoint_script=entrypoint_script,
            workspace_id=workspace_id,
            user_id=user_id,
            signing_key=signing_key,
        ):
            raise PluginSandboxError(
                f"Plugin '{getattr(getattr(manifest, 'metadata', None), 'plugin_id', 'unknown')}' "
                "rechazado fail-closed por PluginSandbox."
            )

        safe_script = self._tool_sandbox.resolve_safe_path(
            workspace_id,
            user_id,
            entrypoint_script,
            must_exist=True,
        )
        req = SandboxExecutionRequest(
            request_id=f"plg_{uuid.uuid4().hex[:12]}",
            workspace_id=workspace_id,
            user_id=user_id,
            tool_name=f"plugin:{manifest.metadata.plugin_id}",
            argv=(sys.executable, safe_script),
            target_path=safe_script,
            privacy_scope=privacy_scope,
            offline_mode=(privacy_scope.strip().upper() == "LOCAL_ONLY"),
            timeout_s=timeout_s,
        )
        stdin_json = json.dumps(dict(rpc_payload), ensure_ascii=False)
        res: SandboxExecutionResult = self._tool_sandbox.run_whitelisted_command(
            req,
            stdin_data=stdin_json,
        )
        if not res.allowed or res.exit_code != 0:
            raise PluginSandboxError(
                f"Ejecución aislada de plugin falló ({res.verdict}, exit={res.exit_code}): {res.error or res.stderr}"
            )
        try:
            parsed = json.loads(res.stdout.strip() or "{}")
        except json.JSONDecodeError as exc:
            raise PluginSandboxError(f"Respuesta JSON-RPC inválida desde plugin aislado: {exc}") from exc
        if not isinstance(parsed, dict):
            raise PluginSandboxError("Respuesta JSON-RPC de plugin debe ser un objeto JSON.")
        return parsed
