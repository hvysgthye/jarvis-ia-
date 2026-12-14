import logging
from pathlib import Path
import sqlite3
import threading
import time
from typing import Optional

_logger = logging.getLogger(__name__)


class WorkspaceRegistry:
    """Registro estricto y thread-safe de workspaces autorizados con persistencia opcional en SQLite."""

    _authorized_workspaces = {"system"}
    _lock = threading.RLock()
    _db_path: Optional[str] = None

    @classmethod
    def _connect(cls, db_path: str) -> sqlite3.Connection:
        conn = sqlite3.connect(db_path, timeout=5.0)
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    @classmethod
    def _ensure_schema(cls, db_path: str) -> None:
        conn = cls._connect(db_path)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS authorized_workspaces (
                    workspace_id TEXT PRIMARY KEY,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO authorized_workspaces (workspace_id, created_at) VALUES (?, ?)",
                ("system", time.time()),
            )
            conn.commit()
        finally:
            conn.close()

    @classmethod
    def _db_available(cls) -> Optional[str]:
        db_path = cls._db_path
        if not db_path or db_path == ":memory:":
            return None
        parent = Path(db_path).parent
        if not parent.exists():
            _logger.warning(
                "WorkspaceRegistry persistence directory vanished (%s); detaching SQLite persistence.",
                parent,
            )
            cls._db_path = None
            return None
        return db_path

    @classmethod
    def configure_persistence(cls, db_path: Optional[str]) -> None:
        """Configura respaldo SQLite para workspaces autorizados y carga los existentes."""
        with cls._lock:
            cls._db_path = db_path
            if not db_path or db_path == ":memory:":
                return
            parent = Path(db_path).parent
            if not parent.exists():
                parent.mkdir(parents=True, exist_ok=True)
            cls._ensure_schema(db_path)
            conn = cls._connect(db_path)
            try:
                rows = conn.execute("SELECT workspace_id FROM authorized_workspaces").fetchall()
                for (ws_id,) in rows:
                    cls._authorized_workspaces.add(ws_id)
            finally:
                conn.close()

    @classmethod
    def reload(cls) -> None:
        """Recarga el conjunto de workspaces autorizados desde SQLite (preservando 'system')."""
        with cls._lock:
            cls._authorized_workspaces = {"system"}
            db_path = cls._db_available()
            if not db_path:
                return
            cls._ensure_schema(db_path)
            conn = cls._connect(db_path)
            try:
                rows = conn.execute("SELECT workspace_id FROM authorized_workspaces").fetchall()
                for (ws_id,) in rows:
                    cls._authorized_workspaces.add(ws_id)
            finally:
                conn.close()

    @classmethod
    def register(cls, workspace_id: str) -> None:
        if not workspace_id or not isinstance(workspace_id, str) or not workspace_id.strip():
            raise ValueError("workspace_id must be a non-empty string")
        with cls._lock:
            cls._authorized_workspaces.add(workspace_id)
            db_path = cls._db_available()
            if db_path:
                cls._ensure_schema(db_path)
                conn = cls._connect(db_path)
                try:
                    conn.execute(
                        "INSERT OR IGNORE INTO authorized_workspaces (workspace_id, created_at) VALUES (?, ?)",
                        (workspace_id, time.time()),
                    )
                    conn.commit()
                finally:
                    conn.close()

    @classmethod
    def unregister(cls, workspace_id: str) -> None:
        """Elimina un workspace del registro.

        Invariantes:
        - 'system' no puede desregistrarse; la llamada es no-op silencioso.
        - Si el workspace no existe, la llamada es no-op (idempotente).
        """
        if workspace_id == "system":
            return
        with cls._lock:
            cls._authorized_workspaces.discard(workspace_id)
            db_path = cls._db_available()
            if db_path:
                cls._ensure_schema(db_path)
                conn = cls._connect(db_path)
                try:
                    conn.execute(
                        "DELETE FROM authorized_workspaces WHERE workspace_id = ?",
                        (workspace_id,),
                    )
                    conn.commit()
                finally:
                    conn.close()

    @classmethod
    def is_authorized(cls, workspace_id: str) -> bool:
        with cls._lock:
            return workspace_id in cls._authorized_workspaces

    @classmethod
    def list_authorized(cls, include_reserved: bool = False) -> list:
        """Devuelve la lista ordenada de workspaces autorizados."""
        reserved = {"system", "system_security"}
        with cls._lock:
            items = sorted(cls._authorized_workspaces)
        if include_reserved:
            return items
        return [ws for ws in items if ws not in reserved]

    @classmethod
    def clear(cls) -> None:
        with cls._lock:
            cls._authorized_workspaces = {"system"}
