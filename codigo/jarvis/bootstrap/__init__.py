"""
Subpaquete Bootstrap e Inyección de Dependencias Oficial de JARVIS AI.
"""

from .configuration import SystemConfiguration, load_dotenv_file
from .registry import Scope, ServiceRegistration
from .providers import SystemProviders
from .container import DependencyContainer, DependencyContainerException
from .app_factory import create_api_app
from jarvis.gateway.api import register_container_factory

# Registrar la fábrica oficial de contenedores desde la raíz de composición (sin ciclo gateway -> bootstrap)
register_container_factory(DependencyContainer.build_default)

__all__ = [
    "SystemConfiguration",
    "load_dotenv_file",
    "Scope",
    "ServiceRegistration",
    "SystemProviders",
    "DependencyContainer",
    "DependencyContainerException",
    "create_api_app",
]
