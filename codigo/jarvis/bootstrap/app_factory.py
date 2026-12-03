"""
Fábrica desacoplada de la aplicación FastAPI del Gateway (Raíz de Composición).
Rompe la dependencia inversa gateway -> bootstrap (TASK-C1).
"""

from typing import Optional
from fastapi import FastAPI
from .configuration import SystemConfiguration
from .container import DependencyContainer


def create_api_app(config: Optional[SystemConfiguration] = None) -> FastAPI:
    """Construye/configura la instancia FastAPI del Gateway conectada al DependencyContainer."""
    from jarvis.gateway.api import create_gateway_app

    if config is None:
        return create_gateway_app(
            container_factory=lambda: DependencyContainer.build_default(
                config=SystemConfiguration.from_env()
            )
        )
    return create_gateway_app(container_factory=lambda: DependencyContainer.build_default(config=config))
