"""
Fábrica desacoplada de la aplicación FastAPI del Gateway (Raíz de Composición).
Rompe la dependencia inversa gateway -> bootstrap (TASK-C1).
"""

import os
from typing import Any, Optional
from fastapi import FastAPI
from jarvis.events.workspace_registry import WorkspaceRegistry
from .configuration import SystemConfiguration
from .container import DependencyContainer
from .providers import SystemProviders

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


def reload_model_router_from_env(container: Any) -> bool:
    """Recarga en caliente los adaptadores y breakers de ModelRouter desde las variables de entorno."""
    router = container.resolve("ModelRouter")
    cfg = getattr(container, "config", None)
    if getattr(cfg, "infrastructure_mode", "mock") != "real" or not hasattr(router, "_adapters"):
        return False
    fresh_router = SystemProviders.provide_model_router(SystemConfiguration.from_env())
    if hasattr(fresh_router, "_adapters"):
        router._adapters = list(fresh_router._adapters)
        router._breakers = dict(fresh_router._breakers)
        return True
    return False


def run_autonomy_daemon_tick(container: Any) -> int:
    """Ejecuta un tick seguro de AutonomyDaemonRunner si su estado actual es RUNNING."""
    runner = container.resolve("AutonomyDaemonRunner")
    raw_state = getattr(runner, "state", getattr(runner, "_state", None))
    state_name = str(getattr(raw_state, "value", raw_state) or "").upper()
    if state_name == "RUNNING":
        runner.run_once([], lambda _c: None)
        return 1
    return 0


def create_api_app(config: Optional[SystemConfiguration] = None) -> FastAPI:
    """Construye/configura la instancia FastAPI del Gateway conectada al DependencyContainer."""
    from jarvis.gateway.api import create_gateway_app

    _ensure_default_workspaces_registered()

    if config is None:
        return create_gateway_app(
            container_factory=lambda: DependencyContainer.build_default(
                config=SystemConfiguration.from_env()
            ),
            model_router_reloader=reload_model_router_from_env,
            autonomy_tick_callback=run_autonomy_daemon_tick,
        )
    return create_gateway_app(
        container_factory=lambda: DependencyContainer.build_default(config=config),
        model_router_reloader=reload_model_router_from_env,
        autonomy_tick_callback=run_autonomy_daemon_tick,
    )
