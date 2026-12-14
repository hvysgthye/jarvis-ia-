import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional
import uuid
from .contracts import SnapshotData
from .snapshot import SnapshotEngine
import logging

_logger = logging.getLogger(__name__)


class SQLiteSnapshotEngine(SnapshotEngine):
    def __init__(self, db_path: str):
        super().__init__()
        self.db_path = db_path
        self._local = threading.local()
        self._lock = threading.RLock()
        self._connections: List[sqlite3.Connection] = []
        self._closed = False
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        with self._lock:
            if self._closed:
                raise RuntimeError("SQLiteSnapshotEngine is closed.")
            conn = getattr(self._local, "conn", None)
            if conn is None:
                conn = sqlite3.connect(self.db_path, isolation_level=None, timeout=5.0)
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute("PRAGMA busy_timeout = 5000")
                conn.execute("PRAGMA synchronous = NORMAL")
                self._local.conn = conn
                self._connections.append(conn)
            return conn

    def _init_db(self):
        if self.db_path and self.db_path != ":memory:" and not str(self.db_path).startswith("file:"):
            parent = os.path.dirname(os.path.abspath(self.db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA synchronous = NORMAL")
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
            conn.commit()
        finally:
            conn.close()

    def create_snapshot(self, runtime_id: str, state_name: str, payload: Dict[str, Any]) -> SnapshotData:
        snap_id = f"snap_{uuid.uuid4().hex}"
        timestamp = time.time()
        conn = self._get_conn()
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
        conn = self._get_conn()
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
        conn = self._get_conn()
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
        """Cierra de forma determinista todas las conexiones SQLite thread-local abiertas."""
        with self._lock:
            self._closed = True
            for conn in self._connections:
                try:
                    conn.close()
                except Exception as _exc:  # noqa: BLE001
                    _logger.debug("Suppressed non-fatal exception: %s", _exc)
            self._connections.clear()
            if hasattr(self._local, "conn"):
                delattr(self._local, "conn")
