"""
Puente de capacidades MCP hacia BaseCapability (CapabilitySandbox + ADR-002)
y registro de clientes/herramientas MCP.
"""

import json
import logging
import os
import sys
import threading
from typing import Callable, Dict, List, Optional
from jarvis.agents.capabilities.base import BaseCapability
from jarvis.agents.capabilities.contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest
from .client import MCPClient
from .contracts import MCPServerConfig, MCPToolSpec, unfreeze_mcp

_mcp_logger = logging.getLogger(__name__)


class MCPToolCapabilityBridge(BaseCapability):
    """Expone una herramienta MCP remota como BaseCapability gobernada por sandbox y ADR-002."""

    def __init__(self, client: MCPClient, tool_spec: MCPToolSpec):
        self._client = client
        self._tool_spec = tool_spec

    @property
    def capability_name(self) -> str:
        return f"mcp:{self._tool_spec.server_name}:{self._tool_spec.name}"

    @property
    def requires_confirmation(self) -> bool:
        return bool(self._tool_spec.requires_confirmation)

    @property
    def tool_spec(self) -> MCPToolSpec:
        return self._tool_spec

    def execute(self, request: AgentTaskRequest) -> CapabilityResult:
        params = dict(request.parameters or {})
        arguments = dict(params.get("arguments") or params)
        call_res = self._client.call_tool(self._tool_spec.name, arguments)
        if not call_res.success:
            return CapabilityResult(
                success=False,
                output_text=call_res.output_text,
                error_message=call_res.error_message or f"Fallo en MCP tool '{self._tool_spec.name}'",
                data={"server": self._tool_spec.server_name, "tool": self._tool_spec.name},
            )
        return CapabilityResult(
            success=True,
            output_text=call_res.output_text,
            data={
                "provider_name": "mcp_bridge",
                "server": self._tool_spec.server_name,
                "tool": self._tool_spec.name,
                "mcp_result": unfreeze_mcp(call_res.data),
            },
        )


class MCPRegistry:
    """Registro central de clientes y capacidades MCP descubiertas con cierre limpio."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: Dict[str, MCPClient] = {}
        self._tools: Dict[str, MCPToolSpec] = {}

    def register_client(self, client: MCPClient, discover: bool = True) -> List[MCPToolCapabilityBridge]:
        bridges: List[MCPToolCapabilityBridge] = []
        with self._lock:
            self._clients[client.config.name] = client
        if discover:
            tools = client.list_tools()
            with self._lock:
                for spec in tools:
                    cap_name = f"mcp:{spec.server_name}:{spec.name}"
                    self._tools[cap_name] = spec
                    bridges.append(MCPToolCapabilityBridge(client, spec))
        return bridges

    def list_tools(self) -> List[MCPToolSpec]:
        with self._lock:
            return list(self._tools.values())

    def list_servers(self) -> List[str]:
        with self._lock:
            return sorted(self._clients.keys())

    def load_from_config_file(
        self,
        config_path: str,
        register_capability: Optional[Callable[[BaseCapability], None]] = None,
        extra_env: Optional[Dict[str, str]] = None,
    ) -> List[MCPToolCapabilityBridge]:
        """Carga servidores MCP habilitados desde JSON declarativo con degradación segura ante fallos."""
        if not config_path or not os.path.isfile(config_path):
            return []
        with open(config_path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        entries = raw.get("servers") if isinstance(raw, dict) else raw
        if not isinstance(entries, list):
            return []

        registered: List[MCPToolCapabilityBridge] = []
        for entry in entries:
            if not isinstance(entry, dict) or not entry.get("enabled", False):
                continue
            name = str(entry.get("name") or "").strip()
            if not name:
                continue
            raw_cmd = entry.get("command") or ()
            resolved_cmd = tuple(
                sys.executable if str(part) == "${PYTHON}" else str(part)
                for part in raw_cmd
            )
            env_map = dict(entry.get("env") or {})
            if extra_env:
                for k, v in extra_env.items():
                    env_map.setdefault(str(k), str(v))
            cfg = MCPServerConfig(
                name=name,
                transport=str(entry.get("transport", "stdio")).strip().lower(),
                command=resolved_cmd,
                url=str(entry.get("url", "") or ""),
                env=env_map,
                headers=dict(entry.get("headers") or {}),
                requires_confirmation=bool(entry.get("requires_confirmation", True)),
                timeout_seconds=float(entry.get("timeout_seconds", 15.0)),
            )
            try:
                client = MCPClient(cfg)
                bridges = self.register_client(client, discover=True)
                for br in bridges:
                    if callable(register_capability):
                        register_capability(br)
                    registered.append(br)
            except Exception as exc:  # noqa: BLE001
                _mcp_logger.warning("No se pudo iniciar servidor MCP '%s': %s", name, exc)
        return registered

    def close(self) -> None:
        with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for client in clients:
            try:
                client.close()
            except Exception as _exc:
                _mcp_logger.debug("Suppressed non-fatal exception: %s", _exc)
