"""
Persistent Vector + FTS5 Hybrid RAG Provider (ARB-11-A / Fase F).

Combina similitud coseno vectorial + ranking léxico FTS5 BM25 con Reciprocal Rank Fusion
aislado estrictamente por workspace_id y filtrado por lifecycle_state != 'DELETED'.
"""

from contextlib import contextmanager
import heapq
import json
import logging
import re
import sqlite3
import threading
from types import MappingProxyType
from typing import Dict, Iterator, List, Optional, Tuple

from jarvis.events.exceptions import WorkspaceAccessDeniedException
from jarvis.events.workspace_registry import WorkspaceRegistry
from .sqlite_utils import open_sqlite
from .contracts import LifecycleState, MemoryItem, MemoryType
from .embedding import (
    EmbeddingProvider,
    cosine_similarity_f32,
    pack_vector_f32,
    try_load_sqlite_vec,
    unpack_vector_f32,
    vector_norm,
)
from .vector_provider import VectorStorageProvider

_logger = logging.getLogger(__name__)

_SELECT_COLUMNS = (
    "memory_id, workspace_id, memory_type, content, tags, metadata, "
    "timestamp, embedding, lifecycle_state, embedding_blob, embedding_dim, embedding_model"
)
_FTS_TOKEN_RE = re.compile(r"[0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ_]+")
_VECTOR_SCAN_BATCH_SIZE = 256


class PersistentVectorProvider(VectorStorageProvider):
    def __init__(self, embedding_provider: EmbeddingProvider, db_path: str = "vector_memory.db"):
        super().__init__(embedding_provider)
        self.db_path = db_path
        self._lock = threading.RLock()
        self._connections: List[sqlite3.Connection] = []
        self._mem_conn: Optional[sqlite3.Connection] = None
        self._is_memory = db_path == ":memory:" or str(db_path).startswith("file::memory:")
        self._closed = False
        self._fts_enabled = True
        self._vec0_enabled = False
        self._vec0_dim = 0
        self._embedding_model_id = str(
            getattr(embedding_provider, "model", None) or type(embedding_provider).__name__
        )
        self._init_db()

    def _configure_conn(self, conn: sqlite3.Connection) -> bool:
        return try_load_sqlite_vec(conn)

    @contextmanager
    def _op_conn(self) -> Iterator[sqlite3.Connection]:
        """Abre conexión acotada por operación (sin acumular handles de hilos efímeros en Windows)."""
        if self._closed:
            raise RuntimeError("PersistentVectorProvider is closed.")
        if self._is_memory:
            if self._mem_conn is None:
                conn = open_sqlite(
                    self.db_path,
                    timeout=15.0,
                    isolation_level=None,
                    check_same_thread=False,
                    enable_wal=False,
                )
                if self._configure_conn(conn):
                    self._vec0_enabled = True
                self._mem_conn = conn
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
            if self._vec0_enabled:
                self._configure_conn(conn)
            yield conn
        finally:
            conn.close()

    def _get_conn(self) -> sqlite3.Connection:
        with self._lock:
            if self._closed:
                raise RuntimeError("PersistentVectorProvider is closed.")
            if self._is_memory:
                if self._mem_conn is None:
                    conn = open_sqlite(
                        self.db_path,
                        timeout=15.0,
                        isolation_level=None,
                        check_same_thread=False,
                        enable_wal=False,
                    )
                    if self._configure_conn(conn):
                        self._vec0_enabled = True
                    self._mem_conn = conn
                return self._mem_conn
            conn = open_sqlite(
                self.db_path,
                timeout=15.0,
                isolation_level=None,
                check_same_thread=False,
                enable_wal=False,
            )
            if self._configure_conn(conn):
                self._vec0_enabled = True
            self._connections.append(conn)
            return conn

    def _init_db(self) -> None:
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
            self._vec0_enabled = self._configure_conn(conn)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS vector_memory (
                    memory_id TEXT PRIMARY KEY,
                    workspace_id TEXT NOT NULL,
                    memory_type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL,
                    metadata TEXT NOT NULL,
                    timestamp REAL NOT NULL,
                    embedding TEXT NOT NULL DEFAULT '',
                    lifecycle_state TEXT NOT NULL DEFAULT 'ACTIVE',
                    embedding_blob BLOB,
                    embedding_dim INTEGER NOT NULL DEFAULT 0,
                    embedding_model TEXT NOT NULL DEFAULT ''
                )
            """)
            cols = {row[1] for row in conn.execute("PRAGMA table_info(vector_memory)").fetchall()}
            if "lifecycle_state" not in cols:
                conn.execute("ALTER TABLE vector_memory ADD COLUMN lifecycle_state TEXT NOT NULL DEFAULT 'ACTIVE'")
            if "embedding_blob" not in cols:
                conn.execute("ALTER TABLE vector_memory ADD COLUMN embedding_blob BLOB")
            if "embedding_dim" not in cols:
                conn.execute("ALTER TABLE vector_memory ADD COLUMN embedding_dim INTEGER NOT NULL DEFAULT 0")
            if "embedding_model" not in cols:
                conn.execute("ALTER TABLE vector_memory ADD COLUMN embedding_model TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_vmem_workspace ON vector_memory(workspace_id)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_vmem_ws_model_dim "
                "ON vector_memory(workspace_id, lifecycle_state, embedding_model, embedding_dim)"
            )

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
            if should_close:
                conn.close()

    def _ensure_vec0_table(self, conn: sqlite3.Connection, dim: int) -> bool:
        if not self._vec0_enabled or dim <= 0:
            return False
        if self._vec0_dim == dim:
            return True
        try:
            conn.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS vector_memory_vec USING vec0("
                f"memory_id TEXT PRIMARY KEY, embedding float[{int(dim)}])"
            )
            self._vec0_dim = dim
            return True
        except sqlite3.OperationalError:
            self._vec0_enabled = False
            return False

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
        emb_blob = pack_vector_f32(emb)
        emb_dim = len(emb)

        with self._lock:
            with self._op_conn() as conn:
                vec0_ready = emb_dim > 0 and self._ensure_vec0_table(conn, emb_dim)
                conn.execute("BEGIN IMMEDIATE")
                try:
                    conn.execute(
                        """INSERT OR REPLACE INTO vector_memory
                           (memory_id, workspace_id, memory_type, content, tags, metadata,
                            timestamp, embedding, lifecycle_state, embedding_blob, embedding_dim, embedding_model)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            item.memory_id,
                            item.workspace_id,
                            item.memory_type.value,
                            item.content,
                            json.dumps(item.tags),
                            json.dumps(dict(item.metadata)),
                            item.timestamp,
                            "",
                            item.lifecycle_state.value,
                            sqlite3.Binary(emb_blob),
                            emb_dim,
                            self._embedding_model_id,
                        ),
                    )
                    if vec0_ready:
                        try:
                            conn.execute("DELETE FROM vector_memory_vec WHERE memory_id = ?", (item.memory_id,))
                            if item.lifecycle_state != LifecycleState.DELETED:
                                conn.execute(
                                    "INSERT INTO vector_memory_vec (memory_id, embedding) VALUES (?, ?)",
                                    (item.memory_id, sqlite3.Binary(emb_blob)),
                                )
                        except sqlite3.OperationalError as vec_exc:
                            _logger.warning("Skipping optional vector_memory_vec sync for '%s': %s", item.memory_id, vec_exc)
                    self._sync_fts(conn, item.memory_id, item.workspace_id, item.content, item.lifecycle_state)
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise

    def _row_to_item(self, row) -> Tuple[MemoryItem, List[float]]:
        if len(row) == 8:
            memory_id, workspace_id, mem_type, content, tags, metadata, timestamp, embedding = row
            lifecycle_state_val = LifecycleState.ACTIVE.value
            embedding_blob = None
        elif len(row) == 9:
            memory_id, workspace_id, mem_type, content, tags, metadata, timestamp, embedding, lifecycle_state_val = row
            embedding_blob = None
        else:
            (
                memory_id,
                workspace_id,
                mem_type,
                content,
                tags,
                metadata,
                timestamp,
                embedding,
                lifecycle_state_val,
                embedding_blob,
                _emb_dim,
                _emb_model,
            ) = row[:12]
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
        vec = unpack_vector_f32(embedding_blob) if embedding_blob is not None else unpack_vector_f32(embedding)
        return item, vec

    def get_by_id(self, workspace_id: str, memory_id: str) -> Optional[MemoryItem]:
        self._validate_workspace(workspace_id)
        with self._lock:
            with self._op_conn() as conn:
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
            with self._op_conn() as conn:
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
            with self._op_conn() as conn:
                has_vec_table = (
                    conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'vector_memory_vec'"
                    ).fetchone()
                    is not None
                )
                conn.execute("BEGIN IMMEDIATE")
                try:
                    conn.execute(
                        "UPDATE vector_memory SET lifecycle_state = ? WHERE memory_id = ? AND workspace_id = ?",
                        (state.value, memory_id, workspace_id),
                    )
                    if state == LifecycleState.DELETED and has_vec_table:
                        try:
                            conn.execute("DELETE FROM vector_memory_vec WHERE memory_id = ?", (memory_id,))
                        except sqlite3.OperationalError as vec_exc:
                            _logger.warning("Failed purging vector_memory_vec for '%s': %s", memory_id, vec_exc)
                    if self._fts_enabled:
                        row = conn.execute(
                            "SELECT content FROM vector_memory WHERE memory_id = ? AND workspace_id = ?",
                            (memory_id, workspace_id),
                        ).fetchone()
                        content = row[0] if row else ""
                        self._sync_fts(conn, memory_id, workspace_id, content, state)
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise

    def search_similar(
        self,
        workspace_id: str,
        query_text: str,
        limit: int = 5,
        threshold: float = 0.7,
        memory_types: Optional[Tuple[MemoryType, ...]] = None,
    ) -> List[MemoryItem]:
        """
        Búsqueda vectorial por bloques con pre-filtro SQL por `(workspace_id, model, dim)` sobre
        BLOB `float32` compacto (y aceleración nativa `sqlite-vec` si la extensión está presente).
        """
        self._validate_workspace(workspace_id)
        top_k = max(1, int(limit))
        query_emb = self._embedding_provider.get_embedding(query_text)
        q_dim = len(query_emb)
        q_norm = vector_norm(query_emb)
        if q_dim == 0 or q_norm <= 0.0:
            return []

        where_clauses = [
            "workspace_id = ?",
            "lifecycle_state != 'DELETED'",
            "(embedding_dim = ? OR embedding_dim = 0)",
            "(embedding_model = ? OR embedding_model = '')",
        ]
        params: List[object] = [workspace_id, q_dim, self._embedding_model_id]
        if memory_types:
            mt_vals = [m.value for m in memory_types]
            placeholders = ",".join("?" for _ in mt_vals)
            where_clauses.append(f"memory_type IN ({placeholders})")
            params.extend(mt_vals)

        sql = (
            "SELECT memory_id, embedding_blob, embedding FROM vector_memory "
            f"WHERE {' AND '.join(where_clauses)}"
        )

        top_heap: List[Tuple[float, str]] = []
        with self._lock:
            with self._op_conn() as conn:
                cur = conn.execute(sql, tuple(params))
                while True:
                    batch = cur.fetchmany(_VECTOR_SCAN_BATCH_SIZE)
                    if not batch:
                        break
                    for mid, emb_blob, legacy_json in batch:
                        sim = cosine_similarity_f32(query_emb, q_norm, emb_blob, legacy_json)
                        if sim >= threshold:
                            if len(top_heap) < top_k:
                                heapq.heappush(top_heap, (sim, str(mid)))
                            elif sim > top_heap[0][0]:
                                heapq.heapreplace(top_heap, (sim, str(mid)))

                if not top_heap:
                    return []

                ranked = sorted(top_heap, key=lambda x: (-x[0], x[1]))
                hit_ids = [mid for _, mid in ranked]
                placeholders = ",".join("?" for _ in hit_ids)
                full_rows = conn.execute(
                    f"SELECT {_SELECT_COLUMNS} FROM vector_memory WHERE workspace_id = ? AND memory_id IN ({placeholders})",
                    (workspace_id, *hit_ids),
                ).fetchall()

        by_id = {str(r[0]): self._row_to_item(r)[0] for r in full_rows}
        return [by_id[mid] for mid in hit_ids if mid in by_id]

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
            with self._op_conn() as conn:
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

        try:
            vec_hits = self.search_similar(
                workspace_id=workspace_id,
                query_text=query_text,
                limit=max(limit * 2, 10),
                threshold=threshold,
                memory_types=memory_types,
            )
        except Exception as exc:  # noqa: BLE001
            _logger.warning(
                "Vector search failed during PersistentVectorProvider.search_hybrid; degrading to FTS5 BM25: %s",
                exc,
            )
            vec_hits = []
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
