"""
Almacén persistente de historial conversacional multi-turno (ConversationStore).
Aislado estrictamente por (workspace_id, session_id).
"""

from contextlib import contextmanager
import sqlite3
import threading
import time
import uuid
from typing import Dict, Iterator, List, Optional, Tuple


class ConversationStore:
    """Gestiona turnos de conversación persistidos en SQLite (real) o RAM (mock)."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path
        self._lock = threading.RLock()
        self._memory_turns: Dict[Tuple[str, str], List[Dict[str, object]]] = {}
        self._connections: List[sqlite3.Connection] = []
        self._mem_conn: Optional[sqlite3.Connection] = None
        self._is_memory = bool(db_path and (db_path == ":memory:" or str(db_path).startswith("file::memory:")))
        self._closed = False
        if self.db_path:
            self._init_db()

    def _init_db(self) -> None:
        from .sqlite_utils import open_sqlite

        conn = open_sqlite(
            self.db_path,
            timeout=15.0,
            check_same_thread=False,
            enable_wal=not self._is_memory,
        )
        if self._is_memory:
            self._mem_conn = conn
            should_close = False
        else:
            should_close = True
        try:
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
            if should_close:
                conn.close()

    @contextmanager
    def _op_conn(self) -> Iterator[sqlite3.Connection]:
        """Abre conexión acotada por operación (sin fugas de descriptores en hilos efímeros de Windows)."""
        if self._closed:
            raise RuntimeError("ConversationStore is closed.")
        from .sqlite_utils import open_sqlite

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
        with self._lock:
            if self._closed:
                raise RuntimeError("ConversationStore is closed.")
            from .sqlite_utils import open_sqlite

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

    def append_turn(self, workspace_id: str, session_id: str, role: str, content: str) -> None:
        ws = (workspace_id or "").strip()
        sid = (session_id or "").strip()
        if not ws or not sid or not content:
            return
        now = time.time()
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    conn.execute(
                        "INSERT INTO conversation_turns (turn_id, workspace_id, session_id, role, content, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
                        (f"turn_{uuid.uuid4().hex}", ws, sid, role, str(content), now),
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
                with self._op_conn() as conn:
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

    def get_history_detailed(self, workspace_id: str, session_id: str, limit: int = 50) -> List[Dict[str, object]]:
        ws = (workspace_id or "").strip()
        sid = (session_id or "").strip()
        if not ws or not sid:
            return []
        safe_limit = max(1, int(limit))
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    rows = conn.execute(
                        """
                        SELECT role, content, timestamp FROM (
                            SELECT id, role, content, timestamp FROM conversation_turns
                            WHERE workspace_id = ? AND session_id = ?
                            ORDER BY id DESC LIMIT ?
                        ) ORDER BY id ASC
                        """,
                        (ws, sid, safe_limit),
                    ).fetchall()
                return [
                    {"role": str(r[0]), "content": str(r[1]), "timestamp": float(r[2])}
                    for r in rows
                ]
            turns = self._memory_turns.get((ws, sid), [])
            return [
                {
                    "role": str(t["role"]),
                    "content": str(t["content"]),
                    "timestamp": float(t.get("timestamp", 0.0)),
                }
                for t in turns[-safe_limit:]
            ]

    def list_sessions(self, workspace_id: str, limit: int = 30) -> List[Dict[str, object]]:
        ws = (workspace_id or "").strip()
        if not ws:
            return []
        safe_limit = max(1, int(limit))
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    rows = conn.execute(
                        """
                        SELECT session_id, COUNT(*) AS turn_count, MAX(timestamp) AS updated_at, MAX(id) AS max_id
                        FROM conversation_turns
                        WHERE workspace_id = ?
                        GROUP BY session_id
                        ORDER BY updated_at DESC, max_id DESC
                        LIMIT ?
                        """,
                        (ws, safe_limit),
                    ).fetchall()
                    sessions: List[Dict[str, object]] = []
                    for sid, turn_count, updated_at, max_id in rows:
                        preview_row = conn.execute(
                            "SELECT content FROM conversation_turns WHERE id = ?",
                            (max_id,),
                        ).fetchone()
                        preview_raw = str(preview_row[0]) if preview_row else ""
                        sessions.append(
                            {
                                "session_id": str(sid),
                                "turn_count": int(turn_count),
                                "updated_at": float(updated_at or 0.0),
                                "preview": preview_raw.replace("\n", " ")[:120],
                            }
                        )
                return sessions

            mem_sessions: List[Dict[str, object]] = []
            for (item_ws, sid), turns in self._memory_turns.items():
                if item_ws != ws or not turns:
                    continue
                last = turns[-1]
                mem_sessions.append(
                    {
                        "session_id": str(sid),
                        "turn_count": len(turns),
                        "updated_at": float(last.get("timestamp", 0.0)),
                        "preview": str(last.get("content", "")).replace("\n", " ")[:120],
                    }
                )
            mem_sessions.sort(key=lambda item: float(item["updated_at"]), reverse=True)
            return mem_sessions[:safe_limit]

    def clear_session(self, workspace_id: str, session_id: str) -> None:
        ws = (workspace_id or "").strip()
        sid = (session_id or "").strip()
        with self._lock:
            if self.db_path:
                with self._op_conn() as conn:
                    conn.execute(
                        "DELETE FROM conversation_turns WHERE workspace_id = ? AND session_id = ?",
                        (ws, sid),
                    )
            else:
                self._memory_turns.pop((ws, sid), None)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if self._mem_conn is not None:
                try:
                    self._mem_conn.close()
                except sqlite3.Error:
                    pass
                self._mem_conn = None
            for conn in self._connections:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            self._connections.clear()
