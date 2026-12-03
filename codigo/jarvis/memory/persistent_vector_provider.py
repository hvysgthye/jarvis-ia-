"""
Persistent Vector + FTS5 Hybrid RAG Provider (ARB-11-A / Fase F).

Combina similitud coseno vectorial + ranking léxico FTS5 BM25 con Reciprocal Rank Fusion
aislado estrictamente por workspace_id y filtrado por lifecycle_state != 'DELETED'.
"""

import json
import os
import re
import sqlite3
import threading
from types import MappingProxyType
from typing import Dict, List, Optional, Tuple

from jarvis.events.exceptions import WorkspaceAccessDeniedException
from jarvis.events.workspace_registry import WorkspaceRegistry
from .contracts import LifecycleState, MemoryItem, MemoryType
from .embedding import EmbeddingProvider
from .vector_provider import VectorStorageProvider

_SELECT_COLUMNS = (
    "memory_id, workspace_id, memory_type, content, tags, metadata, "
    "timestamp, embedding, lifecycle_state"
)
_FTS_TOKEN_RE = re.compile(r"[0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ_]+")


class PersistentVectorProvider(VectorStorageProvider):
    def __init__(self, embedding_provider: EmbeddingProvider, db_path: str = "vector_memory.db"):
        super().__init__(embedding_provider)
        self.db_path = db_path
        self._local = threading.local()
        self._lock = threading.RLock()
        self._connections: List[sqlite3.Connection] = []
        self._closed = False
        self._fts_enabled = True
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        with self._lock:
            if self._closed:
                raise RuntimeError("PersistentVectorProvider is closed.")
            if not hasattr(self._local, "conn"):
                conn = sqlite3.connect(self.db_path, isolation_level=None, check_same_thread=False)
                conn.execute("PRAGMA journal_mode=WAL")
                self._local.conn = conn
                self._connections.append(conn)
            return self._local.conn

    def _init_db(self) -> None:
        if self.db_path and self.db_path != ":memory:" and not str(self.db_path).startswith("file:"):
            parent = os.path.dirname(os.path.abspath(self.db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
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
            cols = {row[1] for row in conn.execute("PRAGMA table_info(vector_memory)").fetchall()}
            if "lifecycle_state" not in cols:
                conn.execute("ALTER TABLE vector_memory ADD COLUMN lifecycle_state TEXT NOT NULL DEFAULT 'ACTIVE'")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_vmem_workspace ON vector_memory(workspace_id)")

            try:
                conn.execute("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS vector_memory_fts USING fts5(
                        content,
                        memory_id UNINDEXED,
                        workspace_id UNINDEXED
                    )
                """)
            except sqlite3.OperationalError:
                self._fts_enabled = False
            conn.commit()
        finally:
            conn.close()

    def _validate_workspace(self, workspace_id: Optional[str]) -> None:
        if workspace_id is None:
            raise WorkspaceAccessDeniedException("WORKSPACE MISSING")
        if not WorkspaceRegistry.is_authorized(workspace_id):
            raise WorkspaceAccessDeniedException("WORKSPACE ACCESS DENIED")

    def _sync_fts(self, conn: sqlite3.Connection, memory_id: str, workspace_id: str, content: str, state: LifecycleState) -> None:
        if not self._fts_enabled:
            return
        conn.execute("DELETE FROM vector_memory_fts WHERE memory_id = ?", (memory_id,))
        if state == LifecycleState.ACTIVE and content:
            conn.execute(
                "INSERT INTO vector_memory_fts (content, memory_id, workspace_id) VALUES (?, ?, ?)",
                (content, memory_id, workspace_id),
            )

    def save(self, item: MemoryItem) -> None:
        self._validate_workspace(item.workspace_id)
        emb = self._embedding_provider.get_embedding(item.content)

        with self._lock:
            conn = self._get_conn()
            conn.execute(
                """INSERT OR REPLACE INTO vector_memory
                   (memory_id, workspace_id, memory_type, content, tags, metadata, timestamp, embedding, lifecycle_state)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item.memory_id,
                    item.workspace_id,
                    item.memory_type.value,
                    item.content,
                    json.dumps(item.tags),
                    json.dumps(dict(item.metadata)),
                    item.timestamp,
                    json.dumps(emb),
                    item.lifecycle_state.value,
                ),
            )
            self._sync_fts(conn, item.memory_id, item.workspace_id, item.content, item.lifecycle_state)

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
            timestamp=timestamp,
        )
        return item, json.loads(embedding)

    def get_by_id(self, workspace_id: str, memory_id: str) -> Optional[MemoryItem]:
        self._validate_workspace(workspace_id)
        with self._lock:
            conn = self._get_conn()
            cursor = conn.execute(
                f"SELECT {_SELECT_COLUMNS} FROM vector_memory WHERE memory_id = ? AND workspace_id = ? AND lifecycle_state != 'DELETED'",
                (memory_id, workspace_id),
            )
            row = cursor.fetchone()
        if row:
            return self._row_to_item(row)[0]
        return None

    def list_by_workspace(self, workspace_id: str, memory_types: Optional[List[MemoryType]] = None) -> List[MemoryItem]:
        self._validate_workspace(workspace_id)
        with self._lock:
            conn = self._get_conn()
            cursor = conn.execute(
                f"SELECT {_SELECT_COLUMNS} FROM vector_memory WHERE workspace_id = ? AND lifecycle_state != 'DELETED'",
                (workspace_id,),
            )
            rows = cursor.fetchall()
        items = [self._row_to_item(row)[0] for row in rows]
        if memory_types:
            items = [item for item in items if item.memory_type in memory_types]
        return items

    def update_lifecycle(self, workspace_id: str, memory_id: str, state: LifecycleState) -> None:
        self._validate_workspace(workspace_id)
        with self._lock:
            conn = self._get_conn()
            conn.execute(
                "UPDATE vector_memory SET lifecycle_state = ? WHERE memory_id = ? AND workspace_id = ?",
                (state.value, memory_id, workspace_id),
            )
            if self._fts_enabled:
                row = conn.execute(
                    "SELECT content FROM vector_memory WHERE memory_id = ? AND workspace_id = ?",
                    (memory_id, workspace_id),
                ).fetchone()
                content = row[0] if row else ""
                self._sync_fts(conn, memory_id, workspace_id, content, state)

    def search_similar(
        self,
        workspace_id: str,
        query_text: str,
        limit: int = 5,
        threshold: float = 0.7,
        memory_types: Optional[Tuple[MemoryType, ...]] = None,
    ) -> List[MemoryItem]:
        self._validate_workspace(workspace_id)
        query_emb = self._embedding_provider.get_embedding(query_text)

        with self._lock:
            conn = self._get_conn()
            rows = conn.execute(
                f"SELECT {_SELECT_COLUMNS} FROM vector_memory WHERE workspace_id = ? AND lifecycle_state != 'DELETED'",
                (workspace_id,),
            ).fetchall()

        results = []
        for row in rows:
            item, emb = self._row_to_item(row)
            if memory_types and item.memory_type not in memory_types:
                continue
            sim = self._cosine_similarity(query_emb, emb)
            if sim >= threshold:
                results.append((sim, item))

        results.sort(key=lambda x: x[0], reverse=True)
        return [item for _sim, item in results[:limit]]

    def search_bm25(
        self,
        workspace_id: str,
        query_text: str,
        limit: int = 10,
        memory_types: Optional[Tuple[MemoryType, ...]] = None,
    ) -> List[MemoryItem]:
        """Búsqueda léxica FTS5 BM25 aislada por workspace_id sobre memorias ACTIVE."""
        self._validate_workspace(workspace_id)
        if not self._fts_enabled or not query_text:
            return []

        tokens = [tok for tok in _FTS_TOKEN_RE.findall(query_text) if len(tok) >= 2]
        if not tokens:
            return []
        fts_query = " OR ".join(f'"{tok}"' for tok in tokens[:12])

        with self._lock:
            conn = self._get_conn()
            try:
                rows = conn.execute(
                    f"""
                    SELECT v.{_SELECT_COLUMNS.replace(', ', ', v.')}
                    FROM vector_memory_fts f
                    JOIN vector_memory v ON v.memory_id = f.memory_id
                    WHERE f.content MATCH ?
                      AND f.workspace_id = ?
                      AND v.workspace_id = ?
                      AND v.lifecycle_state = 'ACTIVE'
                    ORDER BY bm25(vector_memory_fts) ASC
                    LIMIT ?
                    """,
                    (fts_query, workspace_id, workspace_id, max(1, int(limit) * 2)),
                ).fetchall()
            except sqlite3.OperationalError:
                return []

        items = [self._row_to_item(row)[0] for row in rows]
        if memory_types:
            items = [item for item in items if item.memory_type in memory_types]
        return items[:limit]

    def search_hybrid(
        self,
        workspace_id: str,
        query_text: str,
        limit: int = 5,
        threshold: float = 0.001,
        memory_types: Optional[Tuple[MemoryType, ...]] = None,
        rrf_k: int = 60,
    ) -> List[MemoryItem]:
        """Recuperación híbrida RAG combinando similitud vectorial + FTS5 BM25 mediante RRF."""
        self._validate_workspace(workspace_id)
        if not query_text:
            return []

        vec_hits = self.search_similar(
            workspace_id=workspace_id,
            query_text=query_text,
            limit=max(limit * 2, 10),
            threshold=threshold,
            memory_types=memory_types,
        )
        bm25_hits = self.search_bm25(
            workspace_id=workspace_id,
            query_text=query_text,
            limit=max(limit * 2, 10),
            memory_types=memory_types,
        )

        scores: Dict[str, float] = {}
        by_id: Dict[str, MemoryItem] = {}

        for rank, item in enumerate(vec_hits, start=1):
            by_id[item.memory_id] = item
            scores[item.memory_id] = scores.get(item.memory_id, 0.0) + (1.0 / (rrf_k + rank))

        for rank, item in enumerate(bm25_hits, start=1):
            by_id[item.memory_id] = item
            scores[item.memory_id] = scores.get(item.memory_id, 0.0) + (1.0 / (rrf_k + rank))

        ranked_ids = sorted(scores.keys(), key=lambda mid: scores[mid], reverse=True)
        return [by_id[mid] for mid in ranked_ids[:limit]]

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
