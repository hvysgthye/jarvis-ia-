"""
Cliente oficial del protocolo MCP (Model Context Protocol JSON-RPC 2.0).
"""

from typing import Any, Dict, List, Optional
from .contracts import MCPCallResult, MCPResourceSpec, MCPServerConfig, MCPToolSpec
from .transports import BaseMCPTransport, StdioMCPTransport, StreamableHTTPMCPTransport


class MCPClient:
    """Cliente MCP capaz de operar sobre transporte stdio o HTTP JSON-RPC 2.0."""

    def __init__(
        self,
        config: MCPServerConfig,
        transport: Optional[BaseMCPTransport] = None,
    ):
        self._config = config
        if transport is not None:
            self._transport = transport
        elif config.transport == "stdio":
            self._transport = StdioMCPTransport(
                command=config.command,
                env=config.env,
                timeout_seconds=config.timeout_seconds,
            )
        elif config.transport in ("http", "streamable_http"):
            self._transport = StreamableHTTPMCPTransport(
                url=config.url,
                headers=config.headers,
                timeout_seconds=config.timeout_seconds,
            )
        else:
            raise ValueError(f"Transporte MCP no soportado: '{config.transport}'")
        self._initialized = False
        self._server_info: Dict[str, Any] = {}

    @property
    def config(self) -> MCPServerConfig:
        return self._config

    @property
    def server_info(self) -> Dict[str, Any]:
        return dict(self._server_info)

    def initialize(self) -> Dict[str, Any]:
        res = self._transport.send_request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "jarvis-ia", "version": "1.0.0"},
            },
        )
        self._transport.send_notification("notifications/initialized", {})
        self._initialized = True
        self._server_info = dict(res or {})
        return dict(self._server_info)

    def _ensure_initialized(self) -> None:
        if not self._initialized:
            self.initialize()

    def list_tools(self) -> List[MCPToolSpec]:
        self._ensure_initialized()
        res = self._transport.send_request("tools/list", {})
        raw_tools = (res or {}).get("tools") or []
        tools: List[MCPToolSpec] = []
        for item in raw_tools:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            tools.append(
                MCPToolSpec(
                    server_name=self._config.name,
                    name=str(item["name"]),
                    description=str(item.get("description", "")),
                    input_schema=item.get("inputSchema") or {},
                    requires_confirmation=self._config.requires_confirmation,
                )
            )
        return tools

    def call_tool(self, tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> MCPCallResult:
        self._ensure_initialized()
        try:
            res = self._transport.send_request(
                "tools/call",
                {"name": tool_name, "arguments": dict(arguments or {})},
            )
            content_list = (res or {}).get("content") or []
            texts = [
                str(block.get("text", ""))
                for block in content_list
                if isinstance(block, dict) and block.get("text") is not None
            ]
            output_text = "\n".join(texts).strip()
            is_error = bool((res or {}).get("isError", False))
            if is_error:
                return MCPCallResult(
                    success=False,
                    output_text=output_text,
                    data=res or {},
                    error_message=output_text or f"Tool MCP '{tool_name}' reportó error.",
                )
            return MCPCallResult(
                success=True,
                output_text=output_text or "OK",
                data=res or {},
            )
        except Exception as exc:  # noqa: BLE001
            return MCPCallResult(
                success=False,
                output_text="",
                data={},
                error_message=str(exc),
            )

    def list_resources(self) -> List[MCPResourceSpec]:
        self._ensure_initialized()
        res = self._transport.send_request("resources/list", {})
        raw = (res or {}).get("resources") or []
        out: List[MCPResourceSpec] = []
        for item in raw:
            if not isinstance(item, dict) or not item.get("uri"):
                continue
            out.append(
                MCPResourceSpec(
                    server_name=self._config.name,
                    uri=str(item["uri"]),
                    name=str(item.get("name", "")),
                    description=str(item.get("description", "")),
                    mime_type=item.get("mimeType"),
                )
            )
        return out

    def read_resource(self, uri: str) -> MCPCallResult:
        self._ensure_initialized()
        try:
            res = self._transport.send_request("resources/read", {"uri": uri})
            contents = (res or {}).get("contents") or []
            texts = [str(c.get("text", "")) for c in contents if isinstance(c, dict) and c.get("text") is not None]
            return MCPCallResult(success=True, output_text="\n".join(texts), data=res or {})
        except Exception as exc:  # noqa: BLE001
            return MCPCallResult(success=False, output_text="", data={}, error_message=str(exc))

    def close(self) -> None:
        self._transport.close()
