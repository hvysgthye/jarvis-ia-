"""
Contratos Inmutables del Sistema Oficial de Plugins (codigo/plugins/).
Fase III — Programa C.
"""

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Dict, List, Optional


class PluginState(Enum):
    INSTALLED = auto()
    LOADED = auto()
    ENABLED = auto()
    DISABLED = auto()
    UNINSTALLED = auto()


@dataclass(frozen=True)
class PluginMetadata:
    """Metadatos de identificación del plugin."""
    plugin_id: str
    name: str
    version: str
    author: str
    description: str = ""


@dataclass(frozen=True)
class PluginSignature:
    """Firma digital de integridad del plugin."""
    plugin_id: str
    version: str
    hash_signature: str
    author: str
    permissions: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class PluginManifest:
    """Manifiesto constitucional de capacidades del plugin."""
    metadata: PluginMetadata
    signature: PluginSignature
    capabilities: List[str] = field(default_factory=list)
    permissions: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class PluginEvent:
    """Evento del ciclo de vida de un plugin."""
    event_id: str
    event_type: str  # e.g. "PluginLoaded", "PluginFailed", "PluginUpdated", "PluginRemoved"
    plugin_id: str
    details: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = 0.0
