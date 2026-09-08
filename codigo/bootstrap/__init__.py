"""
Subpaquete Bootstrap e Inyección de Dependencias Oficial de JARVIS AI.
"""

from .configuration import SystemConfiguration
from .registry import Scope, ServiceRegistration
from .providers import SystemProviders
from .container import DependencyContainer, DependencyContainerException

__all__ = [
    "SystemConfiguration",
    "Scope",
    "ServiceRegistration",
    "SystemProviders",
    "DependencyContainer",
    "DependencyContainerException",
]
