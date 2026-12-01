"""
Configuracion global de la suite de pruebas de JARVIS AI.
ARB-14 - Hardening de Gobernanza de Tests.

Garantiza:
- Autenticacion HTTP desactivada para toda la suite (JARVIS_AUTH_ENABLED=false).
- Limpieza del WorkspaceRegistry entre tests que lo soliciten.
- Todos los 321 tests existentes siguen pasando sin modificacion individual.
"""

import gc
import os
import shutil
from pathlib import Path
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


_DB_ENV_VARS = {
    "JARVIS_DB_PATH": "jarvis_events.db",
    "JARVIS_VECTOR_DB_PATH": "jarvis_vectors.db",
    "JARVIS_TELEMETRY_DB_PATH": "jarvis_telemetry.db",
}

_ROOT_LEAK_DB_PATTERNS = (
    "telemetry.db*",
    "vector.db*",
    "sqlite.db*",
    "jarvis_events.db*",
    "jarvis_vectors.db*",
    "jarvis_telemetry.db*",
    "test_cognitive_memory.db*",
)


@pytest.fixture(autouse=True, scope="session")
def _db_isolation(tmp_path_factory):
    """M1: Redirect all SQLite DB paths and workspace roots into a temporary
    directory for the duration of the test session. Prevents test-generated
    .db files and workspace artifacts from leaking into the project root.

    Note: Legacy tests that instantiate SystemConfiguration(infrastructure_mode="real")
    directly without calling SystemConfiguration.from_env() or passing explicit
    telemetry_db_path / vector_db_path (e.g. tests/test_phase18_governance.py and
    tests/test_phase18_quota.py) fall back to dataclass defaults ("telemetry.db",
    "vector.db") in cwd. Session teardown removes any such newly created files.
    """
    repo_root = Path(__file__).resolve().parent.parent
    preexisting_root_dbs = {
        p.resolve()
        for pattern in _ROOT_LEAK_DB_PATTERNS
        for p in repo_root.glob(pattern)
    }

    tmp_dir = tmp_path_factory.mktemp("jarvis_dbs", numbered=True)
    ws_root = tmp_dir / "workspaces"
    ws_root.mkdir(parents=True, exist_ok=True)

    env_overrides = {
        var: str(tmp_dir / var.lower().replace("jarvis_", "").replace("_path", ".db"))
        for var in _DB_ENV_VARS
    }
    env_overrides["JARVIS_WORKSPACE_ROOT"] = str(ws_root)

    originals = {k: os.environ.get(k) for k in env_overrides}
    for var, value in env_overrides.items():
        os.environ[var] = value

    yield

    for var, original in originals.items():
        if original is None:
            os.environ.pop(var, None)
        else:
            os.environ[var] = original

    gc.collect()
    for pattern in _ROOT_LEAK_DB_PATTERNS:
        for leftover in repo_root.glob(pattern):
            if leftover.is_file() and leftover.resolve() not in preexisting_root_dbs:
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass

    shutil.rmtree(tmp_dir, ignore_errors=True)