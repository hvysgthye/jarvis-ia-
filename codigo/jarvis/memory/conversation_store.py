"""
Almacén persistente de historial conversacional multi-turno (ConversationStore).
Aislado estrictamente por (workspace_id, session_id).
"""

import os
import sqlite3
import threading
import time
import uuid
from typing import Dict, List, Optional, Tuple


class ConversationStore:
    """Gestiona turnos de conversación persistidos en SQLite (real) o RAM (mock)."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path
        self._lock = threading.RLock()
        self._memory_turns: Dict[Tuple[str, str], List[Dict[str, object]]] = {}
        self._local = threading.local()
        self._connections: List[sqlite3.Connection] = []
        self._closed = False
        if self.db_path:
            self._init_db()

    def _init_db(self) -> None:
        if self.db_path and self.db_path != ":memory:" and not str(self.db_path).startswith("file:"):
            parent = os.path.dirname(os.path.abspath(self.db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversation_turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    turn_id TEXT NOT NULL,
                    workspace_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    timestamp REAL NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_conv_ws_sess ON conversation_turns(workspace_id, session_id, id)"
            )
            conn.commit()
        finally:
            conn.close()

    def _get_conn(self) -> sqlite3.Connection:
        with self._lock:
            if self._closed:
                raise RuntimeError("ConversationStore is closed.")
            conn = getattr(self._local, "conn", None)
            if conn is None:
                conn = sqlite3.connect(self.db_path, isolation_level=None, check_same_thread=False)
                conn.execute("PRAGMA journal_mode=WAL")
                self._local.conn = conn
                self._connections.append(conn)
            return conn

    def append_turn(self, workspace_id: str, session_id: str, role: str, content: str) -> None:
        ws = (workspace_id or "").strip()
        sid = (session_id or "").strip()
        if not ws or not sid or not content:
            return
        now = time.time()
        with self._lock:
            if self.db_path:
                conn = self._get_conn()
                conn.execute(
                    "INSERT INTO conversation_turns (turn_id, workspace_id, session_id, role, content, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
                    (f"turn_{uuid.uuid4().hex[:8]}", ws, sid, role, str(content), now),
                )
            else:
                turns = self._memory_turns.setdefault((ws, sid), [])
                turns.append({"role": role, "content": str(content), "timestamp": now})

    def get_history(self, workspace_id: str, session_id: str, limit: int = 20) -> List[Dict[str, str]]:
        ws = (workspace_id or "").strip()
        sid = (session_id or "").strip()
        if not ws or not sid:
            return []
        safe_limit = max(1, int(limit))
        with self._lock:
            if self.db_path:
                conn = self._get_conn()
                rows = conn.execute(
                    """
                    SELECT role, content FROM (
                        SELECT id, role, content FROM conversation_turns
                        WHERE workspace_id = ? AND session_id = ?
                        ORDER BY id DESC LIMIT ?
                    ) ORDER BY id ASC
                    """,
                    (ws, sid, safe_limit),
                ).fetchall()
                return [{"role": str(r[0]), "content": str(r[1])} for r in rows]
            turns = self._memory_turns.get((ws, sid), [])
            return [{"role": str(t["role"]), "content": str(t["content"])} for t in turns[-safe_limit:]]

    def clear_session(self, workspace_id: str, session_id: str) -> None:
        ws = (workspace_id or "").strip()
        sid = (session_id or "").strip()
        with self._lock:
            if self.db_path:
                conn = self._get_conn()
                conn.execute(
                    "DELETE FROM conversation_turns WHERE workspace_id = ? AND session_id = ?",
                    (ws, sid),
                )
            else:
                self._memory_turns.pop((ws, sid), None)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for conn in self._connections:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            self._connections.clear()
            if hasattr(self._local, "conn"):
                delattr(self._local, "conn")
