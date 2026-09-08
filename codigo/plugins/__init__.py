"""
Subpaquete del Sistema Oficial de Plugins (codigo/plugins/).
Fase III — Programa C.
"""

from .contracts import (
    PluginState,
    PluginMetadata,
    PluginSignature,
    PluginManifest,
    PluginEvent,
)
from .sandbox import PluginSandbox
from .loader import PluginRegistry, PluginLoader

__all__ = [
    "PluginState",
    "PluginMetadata",
    "PluginSignature",
    "PluginManifest",
    "PluginEvent",
    "PluginSandbox",
    "PluginRegistry",
    "PluginLoader",
]
