"""
Registro Canónico Único de Bases SQLite Operativas (DatabaseRegistry — ARCH-03).

Centraliza las 10 bases de datos SQLite operativas bajo un único directorio de datos
configurable (`data/` por defecto o `JARVIS_DATA_DIR`), evitando rutas split-brain
entre la raíz del repositorio, `data/`, Docker y servidores auxiliares (MCP).
"""

from dataclasses import dataclass
import os
from types import MappingProxyType
from typing import Dict, Mapping, Optional, Tuple


CANONICAL_DB_FILENAMES: Mapping[str, str] = MappingProxyType(
    {
        "events": "jarvis_events.db",
        "vector": "jarvis_vectors.db",
        "telemetry": "jarvis_telemetry.db",
        "rag": "rag_local.db",
        "sync_outbox": "sync_outbox.db",
        "autonomy": "autonomy.db",
        "approvals": "jarvis_approvals.db",
        "notifications": "jarvis_notifications.db",
        "cognitive_memory": "jarvis_cognitive_memory.db",
        "secrets": "jarvis_secrets.db",
    }
)

CANONICAL_DB_ENV_VARS: Mapping[str, str] = MappingProxyType(
    {
        "events": "JARVIS_DB_PATH",
        "vector": "JARVIS_VECTOR_DB_PATH",
        "telemetry": "JARVIS_TELEMETRY_DB_PATH",
        "rag": "JARVIS_RAG_DB_PATH",
        "sync_outbox": "JARVIS_SYNC_OUTBOX_DB_PATH",
        "autonomy": "JARVIS_AUTONOMY_DB_PATH",
        "approvals": "JARVIS_APPROVALS_DB_PATH",
        "notifications": "JARVIS_NOTIFICATIONS_DB_PATH",
        "cognitive_memory": "JARVIS_COGNITIVE_MEMORY_DB_PATH",
        "secrets": "JARVIS_SECRETS_DB_PATH",
    }
)

CANONICAL_DB_NAMES: Tuple[str, ...] = tuple(CANONICAL_DB_FILENAMES.keys())


def _is_in_memory_sqlite(path: str) -> bool:
    clean = (path or "").strip()
    return clean == ":memory:" or clean.startswith("file::memory:")


def _join_data_path(data_dir: str, filename: str) -> str:
    clean_dir = (data_dir or "data").strip().rstrip("/\\") or "data"
    if clean_dir == "data":
        return f"data/{filename}"
    return os.path.normpath(os.path.join(clean_dir, filename))


@dataclass(frozen=True)
class DatabaseRegistry:
    """Registro inmutable y canónico de las 10 bases SQLite operativas de JARVIS IA."""

    data_dir: str = "data"
    events: str = "data/jarvis_events.db"
    vector: str = "data/jarvis_vectors.db"
    telemetry: str = "data/jarvis_telemetry.db"
    rag: str = "data/rag_local.db"
    sync_outbox: str = "data/sync_outbox.db"
    autonomy: str = "data/autonomy.db"
    approvals: str = "data/jarvis_approvals.db"
    notifications: str = "data/jarvis_notifications.db"
    cognitive_memory: str = "data/jarvis_cognitive_memory.db"
    secrets: str = "data/jarvis_secrets.db"

    @classmethod
    def from_data_dir(
        cls,
        data_dir: str = "data",
        overrides: Optional[Mapping[str, Optional[str]]] = None,
    ) -> "DatabaseRegistry":
        """Construye un registro canónico completo bajo `data_dir` aplicando overrides explícitos."""
        clean_dir = (data_dir or "data").strip() or "data"
        ov = overrides or {}
        resolved: Dict[str, str] = {}
        for name, filename in CANONICAL_DB_FILENAMES.items():
            raw_override = (ov.get(name) or "").strip() if ov.get(name) else ""
            resolved[name] = raw_override if raw_override else _join_data_path(clean_dir, filename)
        return cls(data_dir=clean_dir, **resolved)

    @classmethod
    def from_env(
        cls,
        default_data_dir: str = "data",
        env: Optional[Mapping[str, str]] = None,
    ) -> "DatabaseRegistry":
        """Resuelve el registro canónico desde `JARVIS_DATA_DIR` y las variables `JARVIS_*_DB_PATH`."""
        source = os.environ if env is None else env
        raw_data_dir = str(source.get("JARVIS_DATA_DIR", "") or "").strip()
        raw_events = str(source.get("JARVIS_DB_PATH", "") or "").strip()

        if raw_data_dir:
            anchor_dir = raw_data_dir
        elif raw_events and not _is_in_memory_sqlite(raw_events) and not raw_events.startswith("file:"):
            parent = os.path.dirname(raw_events)
            anchor_dir = parent if parent else default_data_dir
        else:
            anchor_dir = default_data_dir

        overrides: Dict[str, Optional[str]] = {}
        for name, env_var in CANONICAL_DB_ENV_VARS.items():
            val = str(source.get(env_var, "") or "").strip()
            if val:
                overrides[name] = val

        return cls.from_data_dir(data_dir=anchor_dir, overrides=overrides)

    def as_dict(self) -> Dict[str, str]:
        """Devuelve un diccionario ordenado con las 10 bases SQLite registradas."""
        return {name: str(getattr(self, name)) for name in CANONICAL_DB_NAMES}

    def extra_dbs(self) -> Dict[str, str]:
        """Devuelve las 9 bases SQLite auxiliares (todas excepto `events`)."""
        return {name: str(getattr(self, name)) for name in CANONICAL_DB_NAMES if name != "events"}

    def normalized_dict(self) -> Dict[str, str]:
        """Devuelve todas las bases físicas con ruta absoluta normalizada (omitiendo `:memory:`)."""
        out: Dict[str, str] = {}
        for name, path in self.as_dict().items():
            if path and not _is_in_memory_sqlite(path):
                out[name] = os.path.normpath(os.path.abspath(path))
        return out
