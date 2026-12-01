"""
Puente de capacidades MCP hacia BaseCapability (CapabilitySandbox + ADR-002)
y registro de clientes/herramientas MCP.
"""

import threading
from typing import Any, Dict, List
from jarvis.agents.capabilities.base import BaseCapability
from jarvis.agents.capabilities.contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest
from .client import MCPClient
from .contracts import MCPToolSpec, unfreeze_mcp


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

    def close(self) -> None:
        with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for client in clients:
            try:
                client.close()
            except Exception:
                pass
