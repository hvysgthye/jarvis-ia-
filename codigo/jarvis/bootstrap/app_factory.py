"""
Fábrica desacoplada de la aplicación FastAPI del Gateway (Raíz de Composición).
Rompe la dependencia inversa gateway -> bootstrap (TASK-C1).
"""

import os
from typing import Optional
from fastapi import FastAPI
from jarvis.events.workspace_registry import WorkspaceRegistry
from .configuration import SystemConfiguration
from .container import DependencyContainer

_RESERVED_BOOT_WORKSPACES = frozenset({"system", "system_security"})


def _ensure_default_workspaces_registered() -> None:
    """Auto-registra de forma idempotente `default_workspace` (y JARVIS_WORKSPACE_ID si aplica)."""
    candidates = ["default_workspace"]
    env_ws = os.environ.get("JARVIS_WORKSPACE_ID", "").strip()
    if env_ws and env_ws not in _RESERVED_BOOT_WORKSPACES and env_ws not in candidates:
        candidates.append(env_ws)
    for ws in candidates:
        if not WorkspaceRegistry.is_authorized(ws):
            WorkspaceRegistry.register(ws)


def create_api_app(config: Optional[SystemConfiguration] = None) -> FastAPI:
    """Construye/configura la instancia FastAPI del Gateway conectada al DependencyContainer."""
    from jarvis.gateway.api import create_gateway_app

    _ensure_default_workspaces_registered()

    if config is None:
        return create_gateway_app(
            container_factory=lambda: DependencyContainer.build_default(
                config=SystemConfiguration.from_env()
            )
        )
    return create_gateway_app(container_factory=lambda: DependencyContainer.build_default(config=config))
