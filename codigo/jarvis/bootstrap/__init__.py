"""
Subpaquete Bootstrap e Inyección de Dependencias Oficial de JARVIS AI.
"""

from .configuration import DatabaseRegistry, SystemConfiguration, load_dotenv_file
from .registry import Scope, ServiceRegistration
from .providers import SystemProviders
from .container import DependencyContainer, DependencyContainerException
from .app_factory import (
    create_api_app,
    reload_model_router_from_env,
    run_autonomy_daemon_tick,
)
from jarvis.gateway.api import (
    register_autonomy_tick_callback,
    register_container_factory,
    register_model_router_reloader,
)

# Registrar la fábrica oficial de contenedores y callbacks desde la raíz de composición (sin ciclo gateway -> bootstrap/runtime)
register_container_factory(DependencyContainer.build_default)
register_model_router_reloader(reload_model_router_from_env)
register_autonomy_tick_callback(run_autonomy_daemon_tick)

__all__ = [
    "DatabaseRegistry",
    "SystemConfiguration",
    "load_dotenv_file",
    "Scope",
    "ServiceRegistration",
    "SystemProviders",
    "DependencyContainer",
    "DependencyContainerException",
    "create_api_app",
]
