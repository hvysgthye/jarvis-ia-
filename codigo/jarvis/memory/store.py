import json
import os
import sqlite3
from abc import ABC, abstractmethod
from typing import List, Optional, Tuple
from contextlib import contextmanager

from .models import CognitiveMemory, MemoryType, Lifecycle

class IMemoryStore(ABC):
    @abstractmethod
    def upsert_projection(self, memory: CognitiveMemory, sequence_number: int) -> None:
        pass

    @abstractmethod
    def get_last_sequence_number(self) -> int:
        pass


class CognitiveMemoryStore(IMemoryStore):
    def __init__(self, db_path: str = "cognitive_memory.db"):
        self.db_path = db_path
        self._simulate_checkpoint_failure_for_test = False
        self._init_db()

    def _get_connection(self):
        if self.db_path and self.db_path != ":memory:" and not str(self.db_path).startswith("file:"):
            parent = os.path.dirname(os.path.abspath(self.db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        # We enforce WAL mode immediately
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self):
        import contextlib
        with contextlib.closing(self._get_connection()) as conn:
            # Table for memories
            conn.execute("""
            CREATE TABLE IF NOT EXISTS memories (
                memory_id TEXT PRIMARY KEY,
                proposal_event_id TEXT UNIQUE NOT NULL,
                workspace_id TEXT NOT NULL,
                correlation_id TEXT NOT NULL,
                causation_id TEXT NOT NULL,
                type TEXT NOT NULL,
                lifecycle TEXT NOT NULL,
                content TEXT NOT NULL,
                timestamp REAL NOT NULL
            )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_workspace ON memories(workspace_id)")

            # FTS5 virtual table
            conn.execute("""
            CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                content,
                memory_id UNINDEXED
            )
            """)

            # Projection checkpoint table
            conn.execute("""
            CREATE TABLE IF NOT EXISTS projection_checkpoint (
                projection_name TEXT PRIMARY KEY,
                projection_version INTEGER NOT NULL,
                last_sequence_number INTEGER NOT NULL
            )
            """)

    @contextmanager
    def _transaction(self, conn):
        # Ensure an explicit transaction boundary
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def upsert_projection(self, memory: CognitiveMemory, sequence_number: int) -> None:
        import contextlib
        with contextlib.closing(self._get_connection()) as conn:
            with self._transaction(conn):
                cursor = conn.cursor()
                cursor.execute("SELECT memory_id, content FROM memories WHERE proposal_event_id = ?", (memory.proposal_event_id,))
                existing_row = cursor.fetchone()

                if existing_row:
                    existing_memory_id, existing_content = existing_row
                    if existing_memory_id != memory.memory_id or existing_content != memory.content:
                        raise ValueError("Idempotency conflict: Incompatible payload for existing proposal_event_id")

                cursor.execute("""
                INSERT INTO memories (
                    memory_id, proposal_event_id, workspace_id, correlation_id, causation_id,
                    type, lifecycle, content, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(memory_id) DO UPDATE SET
                    lifecycle = excluded.lifecycle
                """, (
                    memory.memory_id, memory.proposal_event_id, memory.workspace_id,
                    memory.correlation_id, memory.causation_id, memory.type.value,
                    memory.lifecycle.value, memory.content, memory.timestamp
                ))

                # FTS5 synchronization without subqueries that return NULL
                cursor.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory.memory_id,))
                if memory.lifecycle != Lifecycle.FORGOTTEN:
                    cursor.execute("INSERT INTO memories_fts (memory_id, content) VALUES (?, ?)", (memory.memory_id, memory.content))

                if self._simulate_checkpoint_failure_for_test:
                    raise sqlite3.DatabaseError("Simulated checkpoint failure")

                cursor.execute("""
                INSERT INTO projection_checkpoint (projection_name, projection_version, last_sequence_number)
                VALUES ('cognitive_memory', 1, ?)
                ON CONFLICT(projection_name) DO UPDATE SET last_sequence_number = excluded.last_sequence_number
                """, (sequence_number,))

    def update_lifecycle(
        self,
        memory_id: str,
        new_lifecycle: Lifecycle,
        sequence_number: int,
        workspace_id: Optional[str] = None,
    ) -> None:
        import contextlib
        with contextlib.closing(self._get_connection()) as conn:
            with self._transaction(conn):
                cursor = conn.cursor()
                cursor.execute("SELECT lifecycle, content, workspace_id FROM memories WHERE memory_id = ?", (memory_id,))
                row = cursor.fetchone()
                if not row:
                    raise ValueError(f"Memory {memory_id} not found for lifecycle update")

                current_lifecycle = Lifecycle(row[0])
                content = row[1]
                stored_workspace_id = row[2]

                if workspace_id is not None and stored_workspace_id != workspace_id:
                    raise ValueError(f"Workspace mismatch for memory {memory_id}: expected {workspace_id}, found {stored_workspace_id}")

                if current_lifecycle == Lifecycle.FORGOTTEN:
                    raise ValueError("Invalid transition: Memory is already FORGOTTEN and cannot be mutated")

                cursor.execute("UPDATE memories SET lifecycle = ? WHERE memory_id = ?", (new_lifecycle.value, memory_id))

                cursor.execute("DELETE FROM memories_fts WHERE memory_id = ?", (memory_id,))
                if new_lifecycle != Lifecycle.FORGOTTEN:
                    cursor.execute("INSERT INTO memories_fts (memory_id, content) VALUES (?, ?)", (memory_id, content))

                cursor.execute("""
                INSERT INTO projection_checkpoint (projection_name, projection_version, last_sequence_number)
                VALUES ('cognitive_memory', 1, ?)
                ON CONFLICT(projection_name) DO UPDATE SET last_sequence_number = excluded.last_sequence_number
                """, (sequence_number,))

    def close(self) -> None:
        """Cierre idempotente del store (las conexiones se cierran por operacion)."""
        return None


    def get_last_sequence_number(self) -> int:
        import contextlib
        with contextlib.closing(self._get_connection()) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT last_sequence_number FROM projection_checkpoint WHERE projection_name = 'cognitive_memory'")
            row = cursor.fetchone()
            return row[0] if row else 0

    def get_canonical_state(self) -> dict:
        import contextlib
        with contextlib.closing(self._get_connection()) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM memories ORDER BY memory_id ASC")
            memories = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]

            cursor.execute("SELECT * FROM memories_fts ORDER BY memory_id ASC")
            fts = [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]

            return {
                "checkpoint": self.get_last_sequence_number(),
                "memories": memories,
                "fts": fts
            }
