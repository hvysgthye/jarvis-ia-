"""
Subpaquete oficial de Cliente MCP (Model Context Protocol JSON-RPC 2.0) de JARVIS IA.
"""

from .bridge import MCPRegistry, MCPToolCapabilityBridge
from .client import MCPClient
from .contracts import MCPCallResult, MCPResourceSpec, MCPServerConfig, MCPToolSpec
from .server import JarvisMCPServer
from .transports import BaseMCPTransport, StdioMCPTransport, StreamableHTTPMCPTransport

__all__ = [
    "MCPServerConfig",
    "MCPToolSpec",
    "MCPResourceSpec",
    "MCPCallResult",
    "BaseMCPTransport",
    "StdioMCPTransport",
    "StreamableHTTPMCPTransport",
    "MCPClient",
    "MCPToolCapabilityBridge",
    "MCPRegistry",
    "JarvisMCPServer",
]
