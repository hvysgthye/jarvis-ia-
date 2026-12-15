"""
Almacén RAG Local Verificable particionado por (workspace_id, user_id) (Fase 14 — ADR-029).

Invariantes garantizadas:
- Migración automática y determinista a esquema SQLite v4 (`rag_documents`, `rag_chunks`,
  `rag_chunks_fts`, `rag_embeddings`).
- Aislamiento estricto fail-closed por `(workspace_id, user_id)`.
- Exclusión fail-closed de sincronización/egreso de red para `PrivacyClassification.LOCAL_ONLY`.
- Búsqueda híbrida 100% local: FTS5 BM25 + similitud coseno local + fusión RRF.
- Etiquetado pasivo y detección de prompt injection indirecto (`THREAT-012`).
- Verificación criptográfica fail-closed `verify_source_citation(source_id, workspace_id, user_id)`
  exigida antes de emitir cualquier afirmación `FACT`.
- Borrado físico verificable `hard_delete_document(...)` conforme a `ADR-016`
  (`PRAGMA secure_delete = ON`, FTS5 `rebuild`, `VACUUM`, `PRAGMA wal_checkpoint(TRUNCATE)`,
  tombstone sin contenido y escaneo binario de `.db` y `.db-wal` con `DeletedLeakRate == 0.00`).
"""

import hashlib
import heapq
import json
import logging
import os
import re
import sqlite3
import threading
import time
from typing import Dict, List, Optional, Sequence, Tuple, Union
import uuid

from jarvis.memory.contracts import DeletionVerificationReport, PrivacyClassification
from jarvis.memory.embedding import (
    DeterministicEmbeddingProvider,
    EmbeddingProvider,
    cosine_similarity_f32,
    pack_vector_f32,
    try_load_sqlite_vec,
    vector_norm,
)
from jarvis.memory.governance import MemoryGovernanceController, TombstoneRecord
from jarvis.memory.migrations import MemorySchemaMigrator
from jarvis.memory.sqlite_utils import open_sqlite, try_vacuum_and_checkpoint
from jarvis.rag.chunker import (
    CHUNKER_VERSION,
    assess_prompt_injection,
    chunk_document,
    compute_chunk_sha256,
    compute_doc_sha256,
    frame_untrusted_chunk,
    parse_source_id,
)
from jarvis.rag.contracts import (
    DocumentFormat,
    IngestedDocument,
    RAGRetrievedChunk,
    SourceVerificationResult,
)
from jarvis.rag.exceptions import RAGScopeViolationError, SourceCitationError
from jarvis.security.secrets import EncodedSecretProvider, derive_vault_subkey

_logger = logging.getLogger(__name__)
_RAG_GOVERNANCE_HKDF_SALT = b"jarvis-rag-governance-hkdf-salt-v1"
_RAG_GOVERNANCE_HKDF_INFO = b"jarvis-rag-governance-dek-aes256-v1"
_FTS_TOKEN_RE = re.compile(r"[0-9A-Za-zÁÉÍÓÚÜÑáéíóúüñ_]{2,}")
_RAG_VECTOR_BATCH_SIZE = 256


def _validate_scope(workspace_id: str, user_id: str) -> Tuple[str, str]:
    ws = workspace_id.strip() if isinstance(workspace_id, str) else ""
    uid = user_id.strip() if isinstance(user_id, str) else ""
    if not ws or not uid:
        raise RAGScopeViolationError("workspace_id and user_id must be non-empty strings.")
    if any(ord(c) < 32 for c in ws) or any(ord(c) < 32 for c in uid):
        raise RAGScopeViolationError("workspace_id and user_id cannot contain control characters.")
    return ws, uid


def _build_fts_query(query_text: str) -> str:
    tokens = _FTS_TOKEN_RE.findall(query_text)
    unique_tokens: List[str] = []
    seen = set()
    for tok in tokens:
        lower = tok.lower()
        if lower not in seen:
            seen.add(lower)
            unique_tokens.append(f'"{lower}"')
    return " OR ".join(unique_tokens[:16])


class LocalRAGStore:
    """Almacén local-first de documentos, chunks verificables y búsqueda híbrida."""

    def __init__(
        self,
        db_path: str,
        *,
        embedding_provider: Optional[EmbeddingProvider] = None,
        tombstone_journal_path: Optional[str] = None,
        embedding_model_id: Optional[str] = None,
        governance_master_key: Optional[bytes] = None,
        secret_vault: Optional[EncodedSecretProvider] = None,
    ):
        if not db_path or db_path == ":memory:" or str(db_path).startswith("file:"):
            raise ValueError("LocalRAGStore requiere una ruta de archivo SQLite persistente.")
        self.db_path = os.path.abspath(db_path)
        self._lock = threading.RLock()
        if embedding_provider is None:
            infra_mode = os.environ.get("JARVIS_INFRA_MODE", "").strip().lower()
            if infra_mode == "real":
                raise RuntimeError(
                    "Fallback silencioso a DeterministicEmbeddingProvider prohibido cuando "
                    "JARVIS_INFRA_MODE=real; inyecte un EmbeddingProvider real explícito."
                )
            self._embedding_provider: EmbeddingProvider = DeterministicEmbeddingProvider(dimensions=128)
        else:
            self._embedding_provider = embedding_provider

        if embedding_model_id and embedding_model_id.strip():
            self._embedding_model_id = embedding_model_id.strip()
        else:
            self._embedding_model_id = str(
                getattr(self._embedding_provider, "model", None)
                or (
                    "deterministic-local-128"
                    if isinstance(self._embedding_provider, DeterministicEmbeddingProvider)
                    else type(self._embedding_provider).__name__
                )
            )
        self.tombstone_journal_path = (
            os.path.abspath(tombstone_journal_path)
            if tombstone_journal_path
            else f"{self.db_path}.tombstones.jsonl"
        )

        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        init_conn = open_sqlite(
            self.db_path,
            timeout=15.0,
            enable_wal=True,
            secure_delete=True,
        )
        try:
            init_conn.commit()
        finally:
            init_conn.close()

        MemorySchemaMigrator(self.db_path).migrate_v3_to_v4()
        self._ensure_blob_vector_schema()
        resolved_master_key = (
            bytes(governance_master_key)
            if governance_master_key is not None
            else derive_vault_subkey(
                os.path.dirname(self.db_path),
                salt=_RAG_GOVERNANCE_HKDF_SALT,
                info=_RAG_GOVERNANCE_HKDF_INFO,
                length=32,
                secret_vault=secret_vault,
            )
        )
        self._governance = MemoryGovernanceController(
            db_path=self.db_path,
            tombstone_journal_path=self.tombstone_journal_path,
            master_key=resolved_master_key,
        )

    def _ensure_blob_vector_schema(self) -> None:
        conn = self._connect()
        try:
            cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(rag_embeddings)").fetchall()}
            if "vector_blob" not in cols:
                conn.execute("ALTER TABLE rag_embeddings ADD COLUMN vector_blob BLOB")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_rag_emb_ws_uid_model_dim "
                "ON rag_embeddings(workspace_id, user_id, model_id, dimensions)"
            )
            conn.commit()
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = open_sqlite(
            self.db_path,
            timeout=15.0,
            enable_wal=False,
            foreign_keys=True,
            secure_delete=True,
        )
        try_load_sqlite_vec(conn)
        return conn

    def _append_tombstone_journal(self, record: TombstoneRecord) -> None:
        os.makedirs(os.path.dirname(self.tombstone_journal_path), exist_ok=True)
        payload = {
            "tombstone_id": record.tombstone_id,
            "memory_id": record.memory_id,
            "workspace_id": record.workspace_id,
            "deleted_at": record.deleted_at,
            "epoch": record.epoch,
        }
        with open(self.tombstone_journal_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, separators=(",", ":")) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def ingest_document(
        self,
        *,
        workspace_id: str,
        user_id: str,
        relative_path: str,
        content: Union[str, bytes],
        doc_format: DocumentFormat,
        privacy_classification: PrivacyClassification = PrivacyClassification.PRIVATE,
        dek_epoch: int = 1,
        max_chars: int = 900,
        max_lines: int = 40,
    ) -> IngestedDocument:
        """Ingesta determinista de un documento local con particionado estricto y defensa THREAT-012."""
        ws, uid = _validate_scope(workspace_id, user_id)
        rel = relative_path.strip() if isinstance(relative_path, str) else ""
        if not rel:
            raise ValueError("relative_path must be a non-empty string.")

        raw_bytes = content.encode("utf-8") if isinstance(content, str) else bytes(content)
        doc_sha256 = compute_doc_sha256(raw_bytes)
        doc_key_material = f"{ws}:{uid}:{rel}:{doc_sha256}".encode("utf-8")
        document_id = f"doc_{hashlib.sha256(doc_key_material).hexdigest()[:24]}"

        chunks = chunk_document(
            raw_bytes,
            doc_format=doc_format,
            doc_sha256=doc_sha256,
            document_id=document_id,
            max_chars=max_chars,
            max_lines=max_lines,
        )

        now = time.time()
        chunk_rows: List[Tuple[object, ...]] = []
        fts_rows: List[Tuple[object, ...]] = []
        emb_rows: List[Tuple[object, ...]] = []
        injection_alerts: List[str] = []

        for chunk in chunks:
            assessment = assess_prompt_injection(chunk.content, chunk.source_id)
            if assessment.flagged:
                for pat in assessment.matched_patterns:
                    alert = f"{chunk.source_id}:{pat}"
                    injection_alerts.append(alert)

            vector = self._embedding_provider.get_embedding(chunk.content)
            chunk_rows.append(
                (
                    chunk.chunk_id,
                    chunk.source_id,
                    document_id,
                    ws,
                    uid,
                    chunk.chunk_index,
                    chunk.chunk_sha256,
                    chunk.page_start,
                    chunk.page_end,
                    chunk.line_start,
                    chunk.line_end,
                    chunk.heading_path,
                    chunk.content,
                    1 if assessment.flagged else 0,
                    json.dumps(list(assessment.matched_patterns)),
                    now,
                )
            )
            fts_rows.append((chunk.source_id, document_id, ws, uid, chunk.content))
            emb_rows.append(
                (
                    chunk.chunk_id,
                    chunk.source_id,
                    document_id,
                    ws,
                    uid,
                    self._embedding_model_id,
                    len(vector),
                    "",
                    sqlite3.Binary(pack_vector_f32(vector)),
                    now,
                )
            )

        with self._lock:
            self._governance.provision_record_dek(
                workspace_id=ws,
                memory_id=document_id,
                user_id=uid,
                dek_epoch=dek_epoch,
                privacy_classification=privacy_classification,
            )

            conn = self._connect()
            try:
                with conn:
                    conn.execute(
                        "DELETE FROM rag_embeddings WHERE workspace_id = ? AND user_id = ? AND document_id = ?",
                        (ws, uid, document_id),
                    )
                    conn.execute(
                        "DELETE FROM rag_chunks_fts WHERE workspace_id = ? AND user_id = ? AND document_id = ?",
                        (ws, uid, document_id),
                    )
                    conn.execute(
                        "DELETE FROM rag_chunks WHERE workspace_id = ? AND user_id = ? AND document_id = ?",
                        (ws, uid, document_id),
                    )

                    conn.execute(
                        """
                        INSERT OR REPLACE INTO rag_documents (
                            document_id, workspace_id, user_id, relative_path, doc_format,
                            doc_sha256, chunker_version, privacy_classification,
                            dek_epoch, chunk_count, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            document_id,
                            ws,
                            uid,
                            rel,
                            doc_format.value,
                            doc_sha256,
                            CHUNKER_VERSION,
                            privacy_classification.value,
                            int(dek_epoch),
                            len(chunks),
                            now,
                            now,
                        ),
                    )

                    conn.executemany(
                        """
                        INSERT INTO rag_chunks (
                            chunk_id, source_id, document_id, workspace_id, user_id,
                            chunk_index, chunk_sha256, page_start, page_end,
                            line_start, line_end, heading_path, content,
                            untrusted_flagged, injection_signals, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        chunk_rows,
                    )
                    conn.executemany(
                        """
                        INSERT INTO rag_chunks_fts (
                            source_id, document_id, workspace_id, user_id, content
                        ) VALUES (?, ?, ?, ?, ?)
                        """,
                        fts_rows,
                    )
                    conn.executemany(
                        """
                        INSERT INTO rag_embeddings (
                            chunk_id, source_id, document_id, workspace_id, user_id,
                            model_id, dimensions, vector_json, vector_blob, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        emb_rows,
                    )
            finally:
                conn.close()

        return IngestedDocument(
            document_id=document_id,
            workspace_id=ws,
            user_id=uid,
            relative_path=rel,
            doc_format=doc_format,
            doc_sha256=doc_sha256,
            chunker_version=CHUNKER_VERSION,
            privacy_classification=privacy_classification,
            chunk_count=len(chunks),
            source_ids=tuple(c.source_id for c in chunks),
            injection_alerts=tuple(injection_alerts),
            created_at=now,
        )

    def is_sync_eligible(self, workspace_id: str, user_id: str, document_id: str) -> bool:
        """Exclusión fail-closed de sincronización/egreso para documentos LOCAL_ONLY o tombstoned."""
        ws, uid = _validate_scope(workspace_id, user_id)
        with self._lock:
            conn = self._connect()
            try:
                tomb = conn.execute(
                    "SELECT 1 FROM memory_tombstones WHERE workspace_id = ? AND memory_id = ? LIMIT 1",
                    (ws, document_id),
                ).fetchone()
                if tomb is not None:
                    return False
                row = conn.execute(
                    """
                    SELECT privacy_classification FROM rag_documents
                    WHERE document_id = ? AND workspace_id = ? AND user_id = ?
                    """,
                    (document_id, ws, uid),
                ).fetchone()
                if row is None:
                    return False
                return str(row[0]) != PrivacyClassification.LOCAL_ONLY.value
            finally:
                conn.close()

    def query_hybrid(
        self,
        *,
        workspace_id: str,
        user_id: str,
        query_text: str,
        limit: int = 5,
        rrf_k: int = 60,
        include_local_only: bool = True,
    ) -> Tuple[RAGRetrievedChunk, ...]:
        """Recuperación híbrida 100% local (FTS5 BM25 + coseno vectorial + RRF) aislada por scope."""
        ws, uid = _validate_scope(workspace_id, user_id)
        q_clean = query_text.strip() if isinstance(query_text, str) else ""
        if not q_clean or limit <= 0:
            return ()

        try:
            query_vec = self._embedding_provider.get_embedding(q_clean)
        except Exception as exc:  # noqa: BLE001
            _logger.warning(
                "Embedding provider failed during LocalRAGStore.query_hybrid; degrading to lexical FTS5 BM25: %s",
                exc,
            )
            query_vec = []
        fts_expr = _build_fts_query(q_clean)

        with self._lock:
            conn = self._connect()
            try:
                tombstoned_docs = {
                    str(row[0])
                    for row in conn.execute(
                        "SELECT memory_id FROM memory_tombstones WHERE workspace_id = ?",
                        (ws,),
                    ).fetchall()
                }

                # 1. Ranking léxico FTS5 BM25 estrictamente filtrado por (workspace_id, user_id)
                lexical_scores: Dict[str, float] = {}
                lexical_order: List[str] = []
                if fts_expr:
                    try:
                        fts_rows = conn.execute(
                            """
                            SELECT f.source_id, f.document_id, bm25(rag_chunks_fts) AS rank_score,
                                   d.privacy_classification
                            FROM rag_chunks_fts f
                            JOIN rag_documents d
                              ON d.document_id = f.document_id
                             AND d.workspace_id = f.workspace_id
                             AND d.user_id = f.user_id
                            WHERE rag_chunks_fts MATCH ?
                              AND f.workspace_id = ?
                              AND f.user_id = ?
                            ORDER BY rank_score ASC, f.source_id ASC
                            LIMIT ?
                            """,
                            (fts_expr, ws, uid, max(limit * 4, 20)),
                        ).fetchall()
                    except sqlite3.OperationalError:
                        fts_rows = []

                    for sid, doc_id, bm25_val, priv in fts_rows:
                        if str(doc_id) in tombstoned_docs:
                            continue
                        if not include_local_only and str(priv) == PrivacyClassification.LOCAL_ONLY.value:
                            continue
                        sid_s = str(sid)
                        # bm25() en SQLite retorna valores negativos (más negativo = más relevante)
                        lexical_scores[sid_s] = 1.0 / (1.0 + max(0.0, float(bm25_val))) if float(bm25_val) >= 0 else 1.0 + abs(float(bm25_val))
                        lexical_order.append(sid_s)

                # 2. Ranking vectorial local por bloques sobre BLOB float32 pre-filtrado por (ws, uid, model_id, dim)
                q_dim = len(query_vec)
                q_norm = vector_norm(query_vec)
                vector_scores: Dict[str, float] = {}
                if q_dim > 0 and q_norm > 0.0:
                    vec_top_k = max(limit * 4, 24)
                    vec_heap: List[Tuple[float, str]] = []

                    def _scan_embeddings(filter_model: bool) -> int:
                        scanned = 0
                        if filter_model:
                            cur = conn.execute(
                                """
                                SELECT e.source_id, e.document_id, e.vector_blob, e.vector_json, d.privacy_classification
                                FROM rag_embeddings e
                                JOIN rag_documents d
                                  ON d.document_id = e.document_id
                                 AND d.workspace_id = e.workspace_id
                                 AND d.user_id = e.user_id
                                WHERE e.workspace_id = ? AND e.user_id = ?
                                  AND e.model_id = ? AND e.dimensions = ?
                                """,
                                (ws, uid, self._embedding_model_id, q_dim),
                            )
                        else:
                            cur = conn.execute(
                                """
                                SELECT e.source_id, e.document_id, e.vector_blob, e.vector_json, d.privacy_classification
                                FROM rag_embeddings e
                                JOIN rag_documents d
                                  ON d.document_id = e.document_id
                                 AND d.workspace_id = e.workspace_id
                                 AND d.user_id = e.user_id
                                WHERE e.workspace_id = ? AND e.user_id = ?
                                  AND e.dimensions = ?
                                """,
                                (ws, uid, q_dim),
                            )
                        while True:
                            batch = cur.fetchmany(_RAG_VECTOR_BATCH_SIZE)
                            if not batch:
                                break
                            for sid, doc_id, vec_blob, vec_json, priv in batch:
                                scanned += 1
                                if str(doc_id) in tombstoned_docs:
                                    continue
                                if not include_local_only and str(priv) == PrivacyClassification.LOCAL_ONLY.value:
                                    continue
                                sim = cosine_similarity_f32(query_vec, q_norm, vec_blob, vec_json)
                                if sim > 0.0:
                                    sid_s = str(sid)
                                    if len(vec_heap) < vec_top_k:
                                        heapq.heappush(vec_heap, (sim, sid_s))
                                    elif sim > vec_heap[0][0]:
                                        heapq.heapreplace(vec_heap, (sim, sid_s))
                        return scanned

                    if _scan_embeddings(filter_model=True) == 0:
                        _scan_embeddings(filter_model=False)
                    for sim_val, sid_s in vec_heap:
                        vector_scores[sid_s] = max(vector_scores.get(sid_s, 0.0), sim_val)

                vector_order = [
                    sid
                    for sid, _ in sorted(
                        vector_scores.items(),
                        key=lambda kv: (-kv[1], kv[0]),
                    )
                ]

                # 3. Fusión RRF determinista
                lex_rank = {sid: rank for rank, sid in enumerate(lexical_order, start=1)}
                vec_rank = {sid: rank for rank, sid in enumerate(vector_order, start=1)}
                candidate_ids = set(lex_rank.keys()) | set(vec_rank.keys())
                if not candidate_ids:
                    return ()

                rrf_scores: Dict[str, float] = {}
                for sid in candidate_ids:
                    score = 0.0
                    if sid in lex_rank:
                        score += 1.0 / (rrf_k + lex_rank[sid])
                    if sid in vec_rank:
                        score += 1.0 / (rrf_k + vec_rank[sid])
                    rrf_scores[sid] = score

                top_sids = [
                    sid
                    for sid, _ in sorted(
                        rrf_scores.items(),
                        key=lambda kv: (-kv[1], kv[0]),
                    )[:limit]
                ]

                placeholders = ",".join("?" for _ in top_sids)
                meta_rows = conn.execute(
                    f"""
                    SELECT c.source_id, c.document_id, c.workspace_id, c.user_id,
                           d.relative_path, d.doc_format,
                           c.line_start, c.line_end, c.page_start, c.page_end,
                           c.heading_path, c.content, c.untrusted_flagged, c.injection_signals
                    FROM rag_chunks c
                    JOIN rag_documents d
                      ON d.document_id = c.document_id
                     AND d.workspace_id = c.workspace_id
                     AND d.user_id = c.user_id
                    WHERE c.workspace_id = ? AND c.user_id = ?
                      AND c.source_id IN ({placeholders})
                    """,
                    (ws, uid, *top_sids),
                ).fetchall()

                row_map = {str(r[0]): r for r in meta_rows}
                results: List[RAGRetrievedChunk] = []
                for sid in top_sids:
                    row = row_map.get(sid)
                    if row is None:
                        continue
                    content = str(row[11])
                    try:
                        patterns = tuple(str(p) for p in json.loads(str(row[13])))
                    except json.JSONDecodeError:
                        patterns = ()
                    results.append(
                        RAGRetrievedChunk(
                            source_id=sid,
                            document_id=str(row[1]),
                            workspace_id=str(row[2]),
                            user_id=str(row[3]),
                            relative_path=str(row[4]),
                            doc_format=DocumentFormat(str(row[5])),
                            line_start=int(row[6]),
                            line_end=int(row[7]),
                            page_start=int(row[8]) if row[8] is not None else None,
                            page_end=int(row[9]) if row[9] is not None else None,
                            heading_path=str(row[10]),
                            content=content,
                            framed_untrusted_context=frame_untrusted_chunk(content, sid),
                            lexical_score=round(lexical_scores.get(sid, 0.0), 6),
                            vector_score=round(vector_scores.get(sid, 0.0), 6),
                            rrf_score=round(rrf_scores.get(sid, 0.0), 6),
                            injection_flagged=bool(row[12]),
                            injection_patterns=patterns,
                        )
                    )
                return tuple(results)
            finally:
                conn.close()

    def verify_source_citation(
        self,
        source_id: str,
        workspace_id: str,
        user_id: str,
    ) -> SourceVerificationResult:
        """
        Verificación criptográfica fail-closed requerida antes de emitir cualquier afirmación FACT.
        Comprueba formato, pertenencia a (workspace_id, user_id), ausencia de tombstone y
        recalcula SHA-256 real del chunk almacenado contra el digest embebido en `source_id`.
        """
        ws, uid = _validate_scope(workspace_id, user_id)
        parsed = parse_source_id(source_id)
        if parsed is None:
            return SourceVerificationResult(
                valid=False,
                source_id=str(source_id),
                workspace_id=ws,
                user_id=uid,
                document_id=None,
                relative_path=None,
                chunk_sha256=None,
                reason="INVALID_SOURCE_ID_FORMAT",
            )

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT c.document_id, d.relative_path, d.doc_sha256,
                           c.chunk_sha256, c.line_start, c.line_end,
                           c.page_start, c.page_end, c.content
                    FROM rag_chunks c
                    JOIN rag_documents d
                      ON d.document_id = c.document_id
                     AND d.workspace_id = c.workspace_id
                     AND d.user_id = c.user_id
                    WHERE c.source_id = ? AND c.workspace_id = ? AND c.user_id = ?
                    """,
                    (parsed.raw, ws, uid),
                ).fetchone()

                if row is None:
                    return SourceVerificationResult(
                        valid=False,
                        source_id=parsed.raw,
                        workspace_id=ws,
                        user_id=uid,
                        document_id=None,
                        relative_path=None,
                        chunk_sha256=None,
                        reason="SOURCE_NOT_FOUND_OR_OUT_OF_SCOPE",
                    )

                doc_id = str(row[0])
                tomb = conn.execute(
                    """
                    SELECT 1 FROM memory_tombstones
                    WHERE workspace_id = ? AND (memory_id = ? OR memory_id = ?)
                    LIMIT 1
                    """,
                    (ws, doc_id, parsed.raw),
                ).fetchone()
                if tomb is not None:
                    return SourceVerificationResult(
                        valid=False,
                        source_id=parsed.raw,
                        workspace_id=ws,
                        user_id=uid,
                        document_id=doc_id,
                        relative_path=str(row[1]),
                        chunk_sha256=str(row[3]),
                        reason="SOURCE_TOMBSTONED",
                    )

                doc_sha256 = str(row[2])
                stored_chunk_sha256 = str(row[3])
                line_start = int(row[4])
                line_end = int(row[5])
                page_start = int(row[6]) if row[6] is not None else None
                page_end = int(row[7]) if row[7] is not None else None
                content = str(row[8])

                recomputed_chunk_sha256 = compute_chunk_sha256(content)
                hashes_match = (
                    recomputed_chunk_sha256 == stored_chunk_sha256
                    and recomputed_chunk_sha256[:16] == parsed.chunk_hash16
                    and doc_sha256[:16] == parsed.doc_hash16
                    and line_start == parsed.line_start
                    and line_end == parsed.line_end
                    and page_start == parsed.page_start
                    and page_end == parsed.page_end
                )
                if not hashes_match:
                    return SourceVerificationResult(
                        valid=False,
                        source_id=parsed.raw,
                        workspace_id=ws,
                        user_id=uid,
                        document_id=doc_id,
                        relative_path=str(row[1]),
                        chunk_sha256=recomputed_chunk_sha256,
                        reason="CRYPTOGRAPHIC_HASH_MISMATCH",
                        line_start=line_start,
                        line_end=line_end,
                        page_start=page_start,
                        page_end=page_end,
                    )

                return SourceVerificationResult(
                    valid=True,
                    source_id=parsed.raw,
                    workspace_id=ws,
                    user_id=uid,
                    document_id=doc_id,
                    relative_path=str(row[1]),
                    chunk_sha256=recomputed_chunk_sha256,
                    reason="VERIFIED",
                    line_start=line_start,
                    line_end=line_end,
                    page_start=page_start,
                    page_end=page_end,
                    excerpt=content[:200],
                )
            finally:
                conn.close()

    def require_verified_fact_source(
        self,
        source_id: str,
        workspace_id: str,
        user_id: str,
    ) -> SourceVerificationResult:
        """Exige fail-closed que `source_id` sea criptográficamente válido antes de emitir un FACT."""
        result = self.verify_source_citation(source_id, workspace_id, user_id)
        if not result.valid:
            raise SourceCitationError(
                f"FACT rejected fail-closed for source_id='{source_id}': {result.reason}"
            )
        return result

    @staticmethod
    def _scan_binary_occurrences(db_path: str, witness_strings: Sequence[str]) -> int:
        if not witness_strings:
            return 0
        needles: List[bytes] = []
        for w in witness_strings:
            if w:
                needles.append(w.encode("utf-8"))
                needles.append(w.encode("utf-16-le"))
        if not needles:
            return 0
        total = 0
        for target in (db_path, f"{db_path}-wal"):
            if not os.path.exists(target):
                continue
            with open(target, "rb") as fh:
                raw = fh.read()
            for needle in needles:
                total += raw.count(needle)
        return total

    @staticmethod
    def _wal_is_truncated(db_path: str) -> bool:
        wal_path = f"{db_path}-wal"
        if not os.path.exists(wal_path):
            return True
        return os.path.getsize(wal_path) == 0

    def hard_delete_document(
        self,
        *,
        workspace_id: str,
        user_id: str,
        document_id: str,
        epoch: Optional[int] = None,
        witness_strings: Sequence[str] = (),
    ) -> DeletionVerificationReport:
        """
        Ejecuta borrado físico verificable de un documento RAG conforme a ADR-016 y ADR-029:
        - PRAGMA secure_delete = ON
        - Purga en rag_embeddings, rag_chunks_fts (+ rebuild), rag_chunks, rag_documents y DEK
        - Emisión de TombstoneRecord sin contenido ni PII en SQLite y journal externo
        - VACUUM + PRAGMA wal_checkpoint(TRUNCATE)
        - Verificación de 0 filas, 0 hits FTS5, WAL truncado y 0 bytes testigo en .db / .db-wal
        """
        ws, uid = _validate_scope(workspace_id, user_id)
        if not document_id or not isinstance(document_id, str):
            raise ValueError("document_id must be a non-empty string.")

        deleted_at = time.time()
        tombstone_id = f"tomb_{uuid.uuid4().hex[:12]}"

        with self._lock:
            conn = self._connect()
            try:
                other_owner = conn.execute(
                    """
                    SELECT workspace_id, user_id FROM rag_documents
                    WHERE document_id = ? AND (workspace_id != ? OR user_id != ?)
                    LIMIT 1
                    """,
                    (document_id, ws, uid),
                ).fetchone()
                if other_owner is not None:
                    raise RAGScopeViolationError(
                        "Cannot delete a RAG document belonging to another (workspace_id, user_id)."
                    )

                effective_epoch = int(epoch) if epoch is not None else 1
                doc_row = conn.execute(
                    """
                    SELECT dek_epoch FROM rag_documents
                    WHERE document_id = ? AND workspace_id = ? AND user_id = ?
                    """,
                    (document_id, ws, uid),
                ).fetchone()
                if doc_row is not None and epoch is None:
                    effective_epoch = int(doc_row[0])

                with conn:
                    conn.execute(
                        "DELETE FROM rag_embeddings WHERE workspace_id = ? AND user_id = ? AND document_id = ?",
                        (ws, uid, document_id),
                    )
                    conn.execute(
                        "DELETE FROM rag_chunks_fts WHERE workspace_id = ? AND user_id = ? AND document_id = ?",
                        (ws, uid, document_id),
                    )
                    conn.execute(
                        "DELETE FROM rag_chunks WHERE workspace_id = ? AND user_id = ? AND document_id = ?",
                        (ws, uid, document_id),
                    )
                    conn.execute(
                        "DELETE FROM rag_documents WHERE workspace_id = ? AND user_id = ? AND document_id = ?",
                        (ws, uid, document_id),
                    )
                    conn.execute(
                        """
                        DELETE FROM memory_record_keys
                        WHERE (workspace_id = ? AND memory_id = ?)
                           OR (workspace_id = ? AND memory_id = ?)
                        """,
                        (ws, document_id, document_id, ws),
                    )
                    conn.execute("INSERT INTO rag_chunks_fts(rag_chunks_fts) VALUES('rebuild')")
                    conn.execute(
                        """
                        INSERT INTO memory_tombstones
                            (tombstone_id, memory_id, workspace_id, deleted_at, epoch)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (tombstone_id, document_id, ws, deleted_at, effective_epoch),
                    )

                try_vacuum_and_checkpoint(conn, allow_vacuum=True)
                secure_delete_enabled = bool(conn.execute("PRAGMA secure_delete").fetchone()[0])

                # Verificación post-purga en SQLite
                rem_docs = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM rag_documents WHERE workspace_id = ? AND user_id = ? AND document_id = ?",
                        (ws, uid, document_id),
                    ).fetchone()[0]
                )
                rem_chunks = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM rag_chunks WHERE workspace_id = ? AND user_id = ? AND document_id = ?",
                        (ws, uid, document_id),
                    ).fetchone()[0]
                )
                rem_emb = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM rag_embeddings WHERE workspace_id = ? AND user_id = ? AND document_id = ?",
                        (ws, uid, document_id),
                    ).fetchone()[0]
                )
                rem_fts = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM rag_chunks_fts WHERE workspace_id = ? AND user_id = ? AND document_id = ?",
                        (ws, uid, document_id),
                    ).fetchone()[0]
                )
                rem_dek = int(
                    conn.execute(
                        """
                        SELECT COUNT(*) FROM memory_record_keys
                        WHERE (workspace_id = ? AND memory_id = ?)
                           OR (workspace_id = ? AND memory_id = ?)
                        """,
                        (ws, document_id, document_id, ws),
                    ).fetchone()[0]
                )
                tomb_count = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM memory_tombstones WHERE workspace_id = ? AND memory_id = ?",
                        (ws, document_id),
                    ).fetchone()[0]
                )
            finally:
                conn.close()

            record = TombstoneRecord(
                tombstone_id=tombstone_id,
                memory_id=document_id,
                workspace_id=ws,
                deleted_at=deleted_at,
                epoch=effective_epoch,
            )
            self._append_tombstone_journal(record)

            wal_truncated = self._wal_is_truncated(self.db_path)
            binary_hits = self._scan_binary_occurrences(self.db_path, witness_strings)

            rows_clean = (rem_docs == 0) and (rem_chunks == 0) and (rem_emb == 0)
            fts5_purged = rem_fts == 0
            dek_destroyed = rem_dek == 0
            tombstone_emitted = tomb_count > 0
            verified_clean = (
                rows_clean
                and fts5_purged
                and dek_destroyed
                and secure_delete_enabled
                and wal_truncated
                and tombstone_emitted
                and binary_hits == 0
            )

            return DeletionVerificationReport(
                memory_id=document_id,
                workspace_id=ws,
                dek_rotated_or_destroyed=dek_destroyed,
                secure_delete_enabled=secure_delete_enabled,
                fts5_purged=fts5_purged,
                wal_checkpoint_truncated=wal_truncated,
                tombstone_emitted=tombstone_emitted,
                tombstone_epoch=effective_epoch,
                deleted_at=deleted_at,
                verified_clean=verified_clean,
            )
