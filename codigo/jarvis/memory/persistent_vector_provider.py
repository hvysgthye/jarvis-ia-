"""
Persistent Vector Provider for ARB-11-A.

Implements durable storage for MemoryItems and embeddings using SQLite.
"""

import sqlite3
import json
import threading
from types import MappingProxyType
from typing import List, Optional, Tuple
from .contracts import LifecycleState, MemoryItem, MemoryType
from .vector_provider import VectorStorageProvider
from .embedding import EmbeddingProvider
from jarvis.events.exceptions import WorkspaceAccessDeniedException
from jarvis.events.workspace_registry import WorkspaceRegistry

_SELECT_COLUMNS = (
    "memory_id, workspace_id, memory_type, content, tags, metadata, "
    "timestamp, embedding, lifecycle_state"
)


class PersistentVectorProvider(VectorStorageProvider):
    def __init__(self, embedding_provider: EmbeddingProvider, db_path: str = "vector_memory.db"):
        super().__init__(embedding_provider)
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
                CREATE TABLE IF NOT EXISTS vector_memory (
                    memory_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    memory_type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL,
                    metadata TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    embedding TEXT NOT NULL,
                    lifecycle_state TEXT NOT NULL DEFAULT 'ACTIVE'
                )
            """)
            # Migracion idempotente si la tabla existia sin lifecycle_state
            cols = {row[1] for row in conn.execute("PRAGMA table_info(vector_memory)").fetchall()}
            if "lifecycle_state" not in cols:
                conn.execute("ALTER TABLE vector_memory ADD COLUMN lifecycle_state TEXT NOT NULL DEFAULT 'ACTIVE'")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_vmem_workspace ON vector_memory(workspace_id)")
            conn.commit()
        finally:
            conn.close()

    def _validate_workspace(self, workspace_id: Optional[str]) -> None:
        if workspace_id is None:
            raise WorkspaceAccessDeniedException("WORKSPACE MISSING")
        if not WorkspaceRegistry.is_authorized(workspace_id):
            raise WorkspaceAccessDeniedException("WORKSPACE ACCESS DENIED")

    def save(self, item: MemoryItem) -> None:
        self._validate_workspace(item.workspace_id)
        emb = self._embedding_provider.get_embedding(item.content)

        conn = self._get_conn()
        conn.execute(
            """INSERT OR REPLACE INTO vector_memory
               (memory_id, workspace_id, memory_type, content, tags, metadata, timestamp, embedding, lifecycle_state)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (item.memory_id, item.workspace_id, item.memory_type.value, item.content,
             json.dumps(item.tags), json.dumps(dict(item.metadata)), item.timestamp,
             json.dumps(emb), item.lifecycle_state.value)
        )

    def _row_to_item(self, row) -> Tuple[MemoryItem, List[float]]:
        if len(row) == 8:
            memory_id, workspace_id, mem_type, content, tags, metadata, timestamp, embedding = row
            lifecycle_state_val = LifecycleState.ACTIVE.value
        else:
            memory_id, workspace_id, mem_type, content, tags, metadata, timestamp, embedding, lifecycle_state_val = row
        item = MemoryItem(
            memory_id=memory_id,
            workspace_id=workspace_id,
            memory_type=MemoryType(mem_type),
            content=content,
            lifecycle_state=LifecycleState(lifecycle_state_val),
            tags=tuple(json.loads(tags)),
            metadata=MappingProxyType(json.loads(metadata)),
            timestamp=timestamp
        )
        return item, json.loads(embedding)

    def get_by_id(self, workspace_id: str, memory_id: str) -> Optional[MemoryItem]:
        self._validate_workspace(workspace_id)
        conn = self._get_conn()
        cursor = conn.execute(
            f"SELECT {_SELECT_COLUMNS} FROM vector_memory WHERE memory_id = ? AND workspace_id = ? AND lifecycle_state != 'DELETED'",
            (memory_id, workspace_id)
        )
        row = cursor.fetchone()
        if row:
            return self._row_to_item(row)[0]
        return None

    def list_by_workspace(self, workspace_id: str, memory_types: Optional[List[MemoryType]] = None) -> List[MemoryItem]:
        self._validate_workspace(workspace_id)
        conn = self._get_conn()
        cursor = conn.execute(
            f"SELECT {_SELECT_COLUMNS} FROM vector_memory WHERE workspace_id = ? AND lifecycle_state != 'DELETED'",
            (workspace_id,)
        )
        items = [self._row_to_item(row)[0] for row in cursor.fetchall()]
        if memory_types:
            items = [item for item in items if item.memory_type in memory_types]
        return items

    def update_lifecycle(self, workspace_id: str, memory_id: str, state: LifecycleState) -> None:
        self._validate_workspace(workspace_id)
        conn = self._get_conn()
        conn.execute(
            "UPDATE vector_memory SET lifecycle_state = ? WHERE memory_id = ? AND workspace_id = ?",
            (state.value, memory_id, workspace_id)
        )

    def search_similar(self, workspace_id: str, query_text: str, limit: int = 5, threshold: float = 0.7, memory_types: Optional[Tuple[MemoryType, ...]] = None) -> List[MemoryItem]:
        self._validate_workspace(workspace_id)
        query_emb = self._embedding_provider.get_embedding(query_text)

        conn = self._get_conn()
        cursor = conn.execute(
            f"SELECT {_SELECT_COLUMNS} FROM vector_memory WHERE workspace_id = ? AND lifecycle_state != 'DELETED'",
            (workspace_id,)
        )

        results = []
        for row in cursor.fetchall():
            item, emb = self._row_to_item(row)

            if memory_types and item.memory_type not in memory_types:
                continue

            sim = self._cosine_similarity(query_emb, emb)
            if sim >= threshold:
                results.append((sim, item))

        results.sort(key=lambda x: x[0], reverse=True)
        return [item for sim, item in results[:limit]]

    def close(self):
        if hasattr(self._local, "conn"):
            self._local.conn.close()
            delattr(self._local, "conn")
