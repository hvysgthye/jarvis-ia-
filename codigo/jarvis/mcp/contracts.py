"""
Contratos inmutables del Cliente MCP (Model Context Protocol JSON-RPC 2.0).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Dict, Optional, Tuple


def _freeze_mcp(val: Any) -> Any:
    if isinstance(val, MappingProxyType):
        return MappingProxyType({str(k): _freeze_mcp(v) for k, v in val.items()})
    if isinstance(val, Mapping):
        return MappingProxyType({str(k): _freeze_mcp(v) for k, v in val.items()})
    if isinstance(val, (list, tuple)):
        return tuple(_freeze_mcp(item) for item in val)
    return val


def unfreeze_mcp(val: Any) -> Any:
    """Convierte estructuras MCP congeladas (MappingProxyType/tuple) a dict/list nativos."""
    if isinstance(val, Mapping):
        return {str(k): unfreeze_mcp(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [unfreeze_mcp(item) for item in val]
    return val


@dataclass(frozen=True)
class MCPServerConfig:
    """Configuración inmutable de un servidor MCP (stdio o http)."""

    name: str
    transport: str = "stdio"  # "stdio" o "http"
    command: Tuple[str, ...] = ()
    url: str = ""
    env: Mapping[str, str] = field(default_factory=dict)
    headers: Mapping[str, str] = field(default_factory=dict)
    requires_confirmation: bool = True
    timeout_seconds: float = 15.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "command", tuple(self.command or ()))
        object.__setattr__(self, "env", _freeze_mcp(self.env or {}))
        object.__setattr__(self, "headers", _freeze_mcp(self.headers or {}))


@dataclass(frozen=True)
class MCPToolSpec:
    """Definición inmutable de una herramienta descubierta en un servidor MCP."""

    server_name: str
    name: str
    description: str = ""
    input_schema: Mapping[str, Any] = field(default_factory=dict)
    requires_confirmation: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "input_schema", _freeze_mcp(self.input_schema or {}))


@dataclass(frozen=True)
class MCPResourceSpec:
    """Definición inmutable de un recurso expuesto por un servidor MCP."""

    server_name: str
    uri: str
    name: str = ""
    description: str = ""
    mime_type: Optional[str] = None


@dataclass(frozen=True)
class MCPCallResult:
    """Resultado inmutable de una invocación JSON-RPC MCP."""

    success: bool
    output_text: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)
    error_message: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "data", _freeze_mcp(self.data or {}))
