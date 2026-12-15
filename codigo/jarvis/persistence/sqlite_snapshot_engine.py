from contextlib import contextmanager
import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, Iterator, List, Optional
import uuid
from .contracts import SnapshotData
from .snapshot import SnapshotEngine
from .sqlite_utils import open_sqlite
import logging

_logger = logging.getLogger(__name__)


class SQLiteSnapshotEngine(SnapshotEngine):
    def __init__(self, db_path: str):
        super().__init__()
        self.db_path = db_path
        self._lock = threading.RLock()
        self._connections: List[sqlite3.Connection] = []
        self._mem_conn: Optional[sqlite3.Connection] = None
        self._closed = False
        self._is_memory = db_path == ":memory:" or str(db_path).startswith("file::memory:")
        self._init_db()

    @contextmanager
    def _op_conn(self) -> Iterator[sqlite3.Connection]:
        """Abre conexión acotada por operación (sin acumular handles de hilos efímeros en Windows)."""
        if self._closed:
            raise RuntimeError("SQLiteSnapshotEngine is closed.")
        if self._is_memory:
            if self._mem_conn is None:
                self._mem_conn = open_sqlite(
                    self.db_path,
                    timeout=15.0,
                    isolation_level=None,
                    check_same_thread=False,
                    enable_wal=False,
                )
            yield self._mem_conn
            return

        conn = open_sqlite(
            self.db_path,
            timeout=15.0,
            isolation_level=None,
            check_same_thread=False,
            enable_wal=False,
        )
        try:
            yield conn
        finally:
            conn.close()

    def _get_conn(self) -> sqlite3.Connection:
        """Compatibilidad: retorna conexión con `check_same_thread=False` bajo lock (evitar en hilos efímeros)."""
        with self._lock:
            if self._closed:
                raise RuntimeError("SQLiteSnapshotEngine is closed.")
            if self._is_memory:
                if self._mem_conn is None:
                    self._mem_conn = open_sqlite(
                        self.db_path,
                        timeout=15.0,
                        isolation_level=None,
                        check_same_thread=False,
                        enable_wal=False,
                    )
                return self._mem_conn
            conn = open_sqlite(
                self.db_path,
                timeout=15.0,
                isolation_level=None,
                check_same_thread=False,
                enable_wal=False,
            )
            self._connections.append(conn)
            return conn

    def _init_db(self):
        with self._lock:
            if self._is_memory:
                conn = open_sqlite(
                    self.db_path,
                    timeout=15.0,
                    isolation_level=None,
                    check_same_thread=False,
                    enable_wal=False,
                )
                self._mem_conn = conn
                should_close = False
            else:
                conn = open_sqlite(
                    self.db_path,
                    timeout=15.0,
                    check_same_thread=False,
                    enable_wal=True,
                )
                should_close = True
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS mission_checkpoints (
                        checkpoint_id TEXT PRIMARY KEY,
                        runtime_id TEXT NOT NULL,
                        state_name TEXT NOT NULL,
                        payload TEXT NOT NULL,
                        timestamp REAL NOT NULL
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_checkpoints_runtime ON mission_checkpoints(runtime_id)")
                if should_close:
                    conn.commit()
            finally:
                if should_close:
                    conn.close()

    def create_snapshot(self, runtime_id: str, state_name: str, payload: Dict[str, Any]) -> SnapshotData:
        snap_id = f"snap_{uuid.uuid4().hex}"
        timestamp = time.time()
        with self._lock:
            with self._op_conn() as conn:
                conn.execute(
                    "INSERT INTO mission_checkpoints (checkpoint_id, runtime_id, state_name, payload, timestamp) VALUES (?, ?, ?, ?, ?)",
                    (snap_id, runtime_id, state_name, json.dumps(payload), timestamp),
                )
        return SnapshotData(
            snapshot_id=snap_id,
            runtime_id=runtime_id,
            state_name=state_name,
            payload=payload,
            timestamp=timestamp,
        )

    def get_snapshot(self, snapshot_id: str) -> Optional[SnapshotData]:
        with self._lock:
            with self._op_conn() as conn:
                cursor = conn.execute("SELECT * FROM mission_checkpoints WHERE checkpoint_id = ?", (snapshot_id,))
                row = cursor.fetchone()
        if row:
            return SnapshotData(
                snapshot_id=row[0],
                runtime_id=row[1],
                state_name=row[2],
                payload=json.loads(row[3]),
                timestamp=row[4],
            )
        return None

    def get_latest_snapshot_by_runtime(self, runtime_id: str) -> Optional[SnapshotData]:
        with self._lock:
            with self._op_conn() as conn:
                cursor = conn.execute(
                    "SELECT * FROM mission_checkpoints WHERE runtime_id = ? ORDER BY timestamp DESC LIMIT 1",
                    (runtime_id,),
                )
                row = cursor.fetchone()
        if row:
            return SnapshotData(
                snapshot_id=row[0],
                runtime_id=row[1],
                state_name=row[2],
                payload=json.loads(row[3]),
                timestamp=row[4],
            )
        return None

    def close(self) -> None:
        """Cierra de forma determinista todas las conexiones SQLite abiertas bajo lock."""
        with self._lock:
            self._closed = True
            if self._mem_conn is not None:
                try:
                    self._mem_conn.close()
                except Exception as _exc:  # noqa: BLE001
                    _logger.debug("Suppressed non-fatal exception: %s", _exc)
                self._mem_conn = None
            for conn in self._connections:
                try:
                    conn.close()
                except Exception as _exc:  # noqa: BLE001
                    _logger.debug("Suppressed non-fatal exception: %s", _exc)
            self._connections.clear()
