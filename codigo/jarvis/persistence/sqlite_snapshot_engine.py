import sqlite3
import time
import uuid
import json
import threading
from typing import Any, Dict, Optional
from .contracts import SnapshotData
from .snapshot import SnapshotEngine

class SQLiteSnapshotEngine(SnapshotEngine):
    def __init__(self, db_path: str):
        super().__init__()
        self.db_path = db_path
        self._local = threading.local()
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn"):
            self._local.conn = sqlite3.connect(self.db_path, isolation_level=None)
            self._local.conn.execute("PRAGMA journal_mode=WAL")
        return self._local.conn

    def _init_db(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS mission_checkpoints (
                    checkpoint_id TEXT PRIMARY KEY,
                    runtime_id TEXT NOT NULL,
                    state_name TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    timestamp REAL NOT NULL
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_checkpoints_runtime ON mission_checkpoints(runtime_id)")
            conn.commit()
        finally:
            conn.close()

    def create_snapshot(self, runtime_id: str, state_name: str, payload: Dict[str, Any]) -> SnapshotData:
        snap_id = f"snap_{uuid.uuid4().hex[:8]}"
        timestamp = time.time()
        conn = self._get_conn()
        conn.execute(
            "INSERT INTO mission_checkpoints (checkpoint_id, runtime_id, state_name, payload, timestamp) VALUES (?, ?, ?, ?, ?)",
            (snap_id, runtime_id, state_name, json.dumps(payload), timestamp)
        )
        return SnapshotData(snapshot_id=snap_id, runtime_id=runtime_id, state_name=state_name, payload=payload, timestamp=timestamp)

    def get_snapshot(self, snapshot_id: str) -> Optional[SnapshotData]:
        conn = self._get_conn()
        cursor = conn.execute("SELECT * FROM mission_checkpoints WHERE checkpoint_id = ?", (snapshot_id,))
        row = cursor.fetchone()
        if row:
            return SnapshotData(snapshot_id=row[0], runtime_id=row[1], state_name=row[2], payload=json.loads(row[3]), timestamp=row[4])
        return None

    def get_latest_snapshot_by_runtime(self, runtime_id: str) -> Optional[SnapshotData]:
        conn = self._get_conn()
        cursor = conn.execute("SELECT * FROM mission_checkpoints WHERE runtime_id = ? ORDER BY timestamp DESC LIMIT 1", (runtime_id,))
        row = cursor.fetchone()
        if row:
            return SnapshotData(snapshot_id=row[0], runtime_id=row[1], state_name=row[2], payload=json.loads(row[3]), timestamp=row[4])
        return None
