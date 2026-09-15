"""
Configuracion global de la suite de pruebas de JARVIS AI.
ARB-14 - Hardening de Gobernanza de Tests.

Garantiza:
- Autenticacion HTTP desactivada para toda la suite (JARVIS_AUTH_ENABLED=false).
- Limpieza del WorkspaceRegistry entre tests que lo soliciten.
- Todos los 321 tests existentes siguen pasando sin modificacion individual.
"""

import os
import pytest

# Desactivar autenticacion HTTP para toda la suite de tests.
# En produccion, JARVIS_AUTH_ENABLED=true (default del middleware).
os.environ.setdefault("JARVIS_AUTH_ENABLED", "false")


@pytest.fixture(autouse=False, scope="session")
def disable_auth():
    """Fixture explicita para tests que quieran documentar que requieren auth desactivada."""
    original = os.environ.get("JARVIS_AUTH_ENABLED")
    os.environ["JARVIS_AUTH_ENABLED"] = "false"
    yield
    if original is None:
        os.environ.pop("JARVIS_AUTH_ENABLED", None)
    else:
        os.environ["JARVIS_AUTH_ENABLED"] = original


@pytest.fixture(autouse=False)
def clean_workspace_registry():
    """
    Limpia el WorkspaceRegistry entre tests que lo soliciten explicitamente.
    Uso: def test_foo(clean_workspace_registry): ...
    """
    try:
        from jarvis.events.workspace_registry import WorkspaceRegistry
        WorkspaceRegistry.clear()
        yield
        WorkspaceRegistry.clear()
    except ImportError:
        yield