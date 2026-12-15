"""
Suite de regresión Oleada 1 (Seguridad y Resiliencia Backend P0):
- P0-1: LocalRAGStore -> provision_record_dek argumentos nombrados + master_key persistente derivada del vault + borrado ADR-016 real.
- P0-2: rag_chunks UNIQUE(workspace_id, user_id, document_id, source_id) + migración compatible para DBs v4 existentes + cero HTTP 500 cross-tenant.
- P0-10: Validación math.isfinite y rango float32 (<= 3.4e38) en pack_vector_f32 + saneamiento/acotado [-1.0, 1.0] en cosine_similarity_f32.
- P0-9: Parseo JSON seguro en OpenAICompatibleAdapter/OllamaAdapter (incl. generate_stream), degradación FTS5 BM25 ante fallo de embeddings,
        respuestas 502/503 controladas en voice/turn, memory/* y documents, y evento SSE `event: error` en _sse_generator.
"""

import base64
import json
import math
from pathlib import Path
import sqlite3
import struct
import time
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest

from jarvis.adapters.contracts import LLMRequest
from jarvis.adapters.local_runtime import LocalRuntimeContractError
from jarvis.adapters.ollama_adapter import OllamaAdapter
from jarvis.adapters.openai_compatible import (
    ChatCompletionMessage,
    OpenAICompatibleAdapter,
    OpenAICompatibleConfig,
    OpenAICompatibleRequest,
)
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway import api as gateway_api
from jarvis.gateway.intelligence_gateway import IntelligenceStreamEvent
from jarvis.memory.contracts import MemoryItem, MemoryType, PrivacyClassification
from jarvis.memory.embedding import (
    DeterministicEmbeddingProvider,
    EmbeddingProvider,
    cosine_similarity_f32,
    pack_vector_f32,
    unpack_vector_f32,
    vector_norm,
)
from jarvis.memory.migrations import MemorySchemaMigrator
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
from jarvis.rag import DocumentFormat, LocalRAGStore
from jarvis.security.secrets import FileBackedSecretProvider


class _FailingEmbeddingProvider(EmbeddingProvider):
    def get_embedding(self, text: str):
        raise RuntimeError("Ollama Embedding API failed: connection refused")


# ==============================================================================
# P0-1: DEK con argumentos nombrados + master_key persistente + borrado ADR-016
# ==============================================================================


def test_p0_1_rag_dek_scope_persistence_across_restart_and_real_adr016_deletion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("JARVIS_SECRET_MASTER_KEY", raising=False)
    monkeypatch.delenv("JARVIS_SECRET_MASTER_KEY_FILE", raising=False)
    monkeypatch.setenv("JARVIS_ENV", "test")

    db_path = tmp_path / "rag_p01.db"
    vault = FileBackedSecretProvider(vault_path=tmp_path / "oauth_vault.json")
    store = LocalRAGStore(
        str(db_path),
        embedding_provider=DeterministicEmbeddingProvider(dimensions=128),
        secret_vault=vault,
    )

    doc1 = store.ingest_document(
        workspace_id="ws_p01",
        user_id="alice",
        relative_path="docs/uno.md",
        content="# Uno\nSecreto testigo ALPHA_WITNESS_P01_001 para validar ADR-016.\n",
        doc_format=DocumentFormat.MARKDOWN,
    )
    doc2 = store.ingest_document(
        workspace_id="ws_p01",
        user_id="alice",
        relative_path="docs/dos.md",
        content="# Dos\nDocumento hermano que debe sobrevivir al borrado.\n",
        doc_format=DocumentFormat.MARKDOWN,
    )

    # Verificar filas reales en memory_record_keys (no invertidas ni sobrescritas)
    conn = sqlite3.connect(str(db_path))
    try:
        rows = conn.execute(
            "SELECT workspace_id, memory_id, user_id FROM memory_record_keys ORDER BY memory_id"
        ).fetchall()
    finally:
        conn.close()

    assert len(rows) == 2
    assert ("ws_p01", doc1.document_id, "alice") in rows
    assert ("ws_p01", doc2.document_id, "alice") in rows

    # Simular reinicio del proceso: reabrir vault y LocalRAGStore desde disco
    vault_restarted = FileBackedSecretProvider(vault_path=tmp_path / "oauth_vault.json")
    store_restarted = LocalRAGStore(
        str(db_path),
        embedding_provider=DeterministicEmbeddingProvider(dimensions=128),
        secret_vault=vault_restarted,
    )

    dek1 = store_restarted._governance.get_record_dek("ws_p01", doc1.document_id)
    dek2 = store_restarted._governance.get_record_dek("ws_p01", doc2.document_id)
    assert dek1 is not None and len(dek1) == 32
    assert dek2 is not None and len(dek2) == 32
    assert dek1 != dek2

    # Borrado físico verificable ADR-016 sobre doc1
    report = store_restarted.hard_delete_document(
        workspace_id="ws_p01",
        user_id="alice",
        document_id=doc1.document_id,
        witness_strings=("ALPHA_WITNESS_P01_001",),
    )
    assert report.verified_clean is True
    assert report.dek_rotated_or_destroyed is True
    assert store_restarted._governance.get_record_dek("ws_p01", doc1.document_id) is None

    # doc2 mantiene su DEK intacta y descifrable
    assert store_restarted._governance.get_record_dek("ws_p01", doc2.document_id) == dek2

    conn = sqlite3.connect(str(db_path))
    try:
        rem_rows = conn.execute("SELECT workspace_id, memory_id FROM memory_record_keys").fetchall()
    finally:
        conn.close()
    assert rem_rows == [("ws_p01", doc2.document_id)]


def test_p0_1_production_requires_master_key_and_derives_deterministically(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JARVIS_ENV", "production")
    monkeypatch.delenv("JARVIS_SECRET_MASTER_KEY", raising=False)
    monkeypatch.delenv("JARVIS_SECRET_MASTER_KEY_FILE", raising=False)

    with pytest.raises(ValueError, match="JARVIS_SECRET_MASTER_KEY"):
        LocalRAGStore(
            str(tmp_path / "prod_fail.db"),
            embedding_provider=DeterministicEmbeddingProvider(dimensions=128),
        )

    monkeypatch.setenv("JARVIS_SECRET_MASTER_KEY", "prod-master-key-super-secret-0123456789")
    db_path = tmp_path / "prod_ok.db"
    s1 = LocalRAGStore(
        str(db_path),
        embedding_provider=DeterministicEmbeddingProvider(dimensions=128),
    )
    doc = s1.ingest_document(
        workspace_id="ws_prod",
        user_id="bob",
        relative_path="plan.md",
        content="# Plan\nContenido productivo.\n",
        doc_format=DocumentFormat.MARKDOWN,
    )
    s2 = LocalRAGStore(
        str(db_path),
        embedding_provider=DeterministicEmbeddingProvider(dimensions=128),
    )
    assert s2._governance.get_record_dek("ws_prod", doc.document_id) is not None


# ==============================================================================
# P0-2: UNIQUE compuesto en rag_chunks + migración compatible de v4 legacy
# ==============================================================================


def test_p0_2_legacy_v4_migration_replaces_global_source_id_unique_and_allows_cross_tenant_ingestion(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "legacy_v4.db"
    # Crear una base v4 legacy con `source_id TEXT NOT NULL UNIQUE`
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute(
            """
            CREATE TABLE vector_memory (
                memory_id TEXT PRIMARY KEY,
                workspace_id TEXT NOT NULL,
                content TEXT NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()

    migrator = MemorySchemaMigrator(str(db_path))
    migrator.migrate_v3_to_v4()

    # Sobrescribir rag_chunks simulando una base v4 creada ANTES del parche (UNIQUE global en source_id)
    conn = sqlite3.connect(str(db_path))
    try:
        with conn:
            conn.execute("DROP TABLE rag_chunks")
            conn.execute(
                """
                CREATE TABLE rag_chunks (
                    chunk_id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL UNIQUE,
                    document_id TEXT NOT NULL,
                    workspace_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    chunk_sha256 TEXT NOT NULL,
                    page_start INTEGER,
                    page_end INTEGER,
                    line_start INTEGER NOT NULL,
                    line_end INTEGER NOT NULL,
                    heading_path TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    untrusted_flagged INTEGER NOT NULL DEFAULT 0,
                    injection_signals TEXT NOT NULL DEFAULT '[]',
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO rag_chunks (
                    chunk_id, source_id, document_id, workspace_id, user_id,
                    chunk_index, chunk_sha256, page_start, page_end,
                    line_start, line_end, heading_path, content,
                    untrusted_flagged, injection_signals, created_at
                ) VALUES (
                    'chk_legacy_1', 'rag:sha256:aaaaaaaaaaaaaaaa:bbbbbbbbbbbbbbbb:L1-1',
                    'doc_legacy_1', 'ws_legacy', 'u_legacy',
                    0, 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',
                    NULL, NULL, 1, 1, '', 'legacy content', 0, '[]', 1700000000.0
                )
                """
            )
        assert MemorySchemaMigrator._rag_chunks_has_legacy_global_unique(conn) is True
    finally:
        conn.close()

    # Re-ejecutar migrate_v3_to_v4 debe detectar la restricción global y reconstruir preservando los datos
    rep = migrator.migrate_v3_to_v4()
    assert rep.already_applied is False
    assert rep.integrity_ok is True

    # Segunda ejecución debe ser idempotente
    rep_again = migrator.migrate_v3_to_v4()
    assert rep_again.already_applied is True

    conn = sqlite3.connect(str(db_path))
    try:
        assert MemorySchemaMigrator._rag_chunks_has_legacy_global_unique(conn) is False
        assert MemorySchemaMigrator._rag_chunks_has_scoped_unique(conn) is True
        preserved = conn.execute("SELECT content FROM rag_chunks WHERE chunk_id = 'chk_legacy_1'").fetchone()
        assert preserved == ("legacy content",)
    finally:
        conn.close()

    # Dos tenants distintos pueden ingerir exactamente el mismo documento sin IntegrityError
    store = LocalRAGStore(
        str(db_path),
        embedding_provider=DeterministicEmbeddingProvider(dimensions=128),
    )
    same_md = "# Política Compartida\nRegla idéntica para dos workspaces aislados.\n"
    d_a = store.ingest_document(
        workspace_id="ws_tenant_a",
        user_id="user_a",
        relative_path="policy.md",
        content=same_md,
        doc_format=DocumentFormat.MARKDOWN,
    )
    d_b = store.ingest_document(
        workspace_id="ws_tenant_b",
        user_id="user_b",
        relative_path="policy.md",
        content=same_md,
        doc_format=DocumentFormat.MARKDOWN,
    )
    assert d_a.source_ids == d_b.source_ids
    assert d_a.document_id != d_b.document_id
    assert store.verify_source_citation(d_a.source_ids[0], "ws_tenant_a", "user_a").valid is True
    assert store.verify_source_citation(d_b.source_ids[0], "ws_tenant_b", "user_b").valid is True

    # Borrar el documento del tenant A no afecta al tenant B
    store.hard_delete_document(workspace_id="ws_tenant_a", user_id="user_a", document_id=d_a.document_id)
    assert store.verify_source_citation(d_a.source_ids[0], "ws_tenant_a", "user_a").valid is False
    assert store.verify_source_citation(d_b.source_ids[0], "ws_tenant_b", "user_b").valid is True


def test_p0_2_http_documents_endpoint_allows_same_content_across_tenants(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_a = f"ws_p02_a_{uuid.uuid4().hex[:6]}"
    ws_b = f"ws_p02_b_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_a)
    WorkspaceRegistry.register(ws_b)
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")

    rag_store = LocalRAGStore(
        str(tmp_path / "rag_http_p02.db"),
        embedding_provider=DeterministicEmbeddingProvider(dimensions=128),
    )
    orig_overrides = dict(gateway_api.app.dependency_overrides)
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: object()
    gateway_api.register_rag_store(rag_store)
    try:
        client = TestClient(gateway_api.app)
        body = {
            "relative_path": "shared/doc.md",
            "doc_format": "markdown",
            "content": "# Manual\nTexto idéntico ingerido por dos tenants.\n",
        }
        r_a = client.post(
            "/v1/intelligence/documents",
            json=body,
            headers={"X-Workspace-ID": ws_a, "X-User-ID": "user_a"},
        )
        r_b = client.post(
            "/v1/intelligence/documents",
            json=body,
            headers={"X-Workspace-ID": ws_b, "X-User-ID": "user_b"},
        )
        assert r_a.status_code == 201, r_a.text
        assert r_b.status_code == 201, r_b.text
        assert r_a.json()["source_ids"] == r_b.json()["source_ids"]
        assert r_a.json()["document_id"] != r_b.json()["document_id"]
    finally:
        gateway_api.register_rag_store(None)
        gateway_api.app.dependency_overrides.clear()
        gateway_api.app.dependency_overrides.update(orig_overrides)
        WorkspaceRegistry.unregister(ws_a)
        WorkspaceRegistry.unregister(ws_b)


# ==============================================================================
# P0-10: Validación float32 (NaN/Inf/overflow) y clamping [-1.0, 1.0]
# ==============================================================================


def test_p0_10_pack_vector_f32_rejects_non_finite_and_overflow() -> None:
    with pytest.raises(ValueError):
        pack_vector_f32([0.1, float("nan"), 0.2])
    with pytest.raises(ValueError):
        pack_vector_f32([float("inf"), 1.0])
    with pytest.raises(ValueError):
        pack_vector_f32([float("-inf"), 1.0])
    with pytest.raises(ValueError):
        pack_vector_f32([3.5e38])
    with pytest.raises(ValueError):
        pack_vector_f32([-3.5e38])

    valid_blob = pack_vector_f32([3.4e38, -3.4e38, 0.0, 1.25])
    unpacked = unpack_vector_f32(valid_blob)
    assert len(unpacked) == 4
    assert all(math.isfinite(v) for v in unpacked)


def test_p0_10_cosine_similarity_f32_handles_corrupt_blobs_and_clamps_range() -> None:
    nan_blob = struct.pack("<2f", float("nan"), 1.0)
    inf_blob = struct.pack("<2f", float("inf"), 1.0)
    valid_blob = pack_vector_f32([1.0, 0.0])

    assert cosine_similarity_f32([1.0, 0.0], 1.0, nan_blob) == 0.0
    assert cosine_similarity_f32([1.0, 0.0], 1.0, inf_blob) == 0.0
    assert cosine_similarity_f32([float("nan"), 1.0], 1.0, valid_blob) == 0.0
    assert cosine_similarity_f32([1.0, 0.0], float("nan"), valid_blob) == 0.0
    assert cosine_similarity_f32([1.0, 0.0], float("inf"), valid_blob) == 0.0
    assert vector_norm([float("nan"), 1.0]) == 0.0
    assert vector_norm([1e300, 1e300]) == 0.0

    # Simular deriva numérica > 1.0 y < -1.0 -> debe acotarse estrictamente a [-1.0, 1.0]
    sim_pos = cosine_similarity_f32([1.0, 0.0], 0.5, valid_blob)
    sim_neg = cosine_similarity_f32([-1.0, 0.0], 0.5, valid_blob)
    assert sim_pos == 1.0
    assert sim_neg == -1.0


# ==============================================================================
# P0-9: JSON seguro en adaptadores, FTS5 fallback, 502/503 en API y SSE error
# ==============================================================================


def test_p0_9_openai_compatible_malformed_json_in_chat_and_stream() -> None:
    req = OpenAICompatibleRequest(
        messages=(ChatCompletionMessage(role="user", content="hola"),),
        privacy_scope="LOCAL_ONLY",
        workspace_id="ws_p09",
    )

    # 1. chat_complete recibe HTML 200 -> RuntimeError controlado (no JSONDecodeError)
    adp_html = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://127.0.0.1:11434", max_retries=0),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, text="<html>bad gateway</html>")),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(RuntimeError, match="JSON malformada"):
        adp_html.chat_complete(req)

    # 2. chat_complete recibe lista JSON en vez de objeto -> RuntimeError controlado
    adp_list = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://127.0.0.1:11434", max_retries=0),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=["unexpected"])),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(RuntimeError, match="se esperaba objeto"):
        adp_list.chat_complete(req)

    # 3. stream_chat_complete recibe chunk SSE corrupto -> RuntimeError controlado
    adp_sse_bad = OpenAICompatibleAdapter(
        OpenAICompatibleConfig(base_url="http://127.0.0.1:11434", max_retries=0),
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, content=b"data: {not-valid-json\n\n")
        ),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(RuntimeError, match="Chunk SSE JSON malformado"):
        list(adp_sse_bad.stream_chat_complete(req))


def test_p0_9_ollama_adapter_malformed_json_and_stream_errors() -> None:
    llm_req = LLMRequest(prompt="hola", parameters={"model": "llama3"})

    # 1. generate() con JSON malformado -> LLMResponse(success=False) cuando raise_on_error=False
    adp_gen = OllamaAdapter(
        host_url="http://127.0.0.1:11434",
        max_retries=0,
        raise_on_error=False,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, text="not-json")),
    )
    resp = adp_gen.generate(llm_req)
    assert resp.success is False
    assert "JSON malformada" in (resp.error_message or "")

    # 2. generate_stream() con NDJSON malformado -> RuntimeError controlado
    adp_stream_bad = OllamaAdapter(
        host_url="http://127.0.0.1:11434",
        max_retries=0,
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=b"{corrupt\n")),
    )
    with pytest.raises(RuntimeError, match="NDJSON malformado"):
        list(adp_stream_bad.generate_stream(llm_req))

    # 3. generate_stream() ante caída de red -> RuntimeError controlado (no httpx.ConnectError crudo)
    def _connect_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    adp_stream_net = OllamaAdapter(
        host_url="http://127.0.0.1:11434",
        max_retries=0,
        transport=httpx.MockTransport(_connect_fail),
    )
    with pytest.raises(RuntimeError, match="Error de comunicación en streaming"):
        list(adp_stream_net.generate_stream(llm_req))


def test_p0_9_rag_and_vector_provider_degrade_to_fts5_bm25_on_embedding_failure(
    tmp_path: Path,
) -> None:
    # 1. LocalRAGStore: ingesta con proveedor sano, luego fallo total de embeddings en query_hybrid -> FTS5 BM25
    rag = LocalRAGStore(
        str(tmp_path / "rag_fts_fallback.db"),
        embedding_provider=DeterministicEmbeddingProvider(dimensions=64),
    )
    rag.ingest_document(
        workspace_id="ws_fts",
        user_id="hector",
        relative_path="notes/krypton.md",
        content="# Protocolo\nEl identificador exclusivo KRYPTON_BM25_TOKEN activa el modo seguro.\n",
        doc_format=DocumentFormat.MARKDOWN,
    )
    rag._embedding_provider = _FailingEmbeddingProvider()
    hits = rag.query_hybrid(
        workspace_id="ws_fts",
        user_id="hector",
        query_text="KRYPTON_BM25_TOKEN",
        limit=3,
    )
    assert len(hits) == 1
    assert "KRYPTON_BM25_TOKEN" in hits[0].content
    assert hits[0].lexical_score > 0.0
    assert hits[0].vector_score == 0.0

    # 2. PersistentVectorProvider: guarda con proveedor sano, luego fallo de embeddings en search_hybrid -> FTS5 BM25
    ws_vec = f"ws_vec_fts_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_vec)
    vec_provider = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(dimensions=64),
        db_path=str(tmp_path / "vec_fts_fallback.db"),
    )
    try:
        vec_provider.save(
            MemoryItem(
                memory_id="mem_fts_01",
                workspace_id=ws_vec,
                memory_type=MemoryType.SEMANTIC,
                content="Nota persistida con clave ZEPPELIN_LEXICAL_MATCH para prueba de degradación.",
                tags=("resiliencia",),
                timestamp=time.time(),
            )
        )
        vec_provider.embedding_provider = _FailingEmbeddingProvider()
        mem_hits = vec_provider.search_hybrid(
            workspace_id=ws_vec,
            query_text="ZEPPELIN_LEXICAL_MATCH",
            limit=3,
        )
        assert len(mem_hits) == 1
        assert mem_hits[0].memory_id == "mem_fts_01"
    finally:
        vec_provider.close()
        WorkspaceRegistry.unregister(ws_vec)


def test_p0_9_api_controlled_502_503_and_sse_error_event(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = f"ws_p09_api_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")

    class _BrokenMemoryEngine:
        def query_context(self, _query):
            raise RuntimeError("Ollama embedding backend unreachable")

        def evaluate_and_store(self, *_args, **_kwargs):
            raise RuntimeError("Ollama embedding backend unreachable")

        def forget(self, *_args, **_kwargs):
            raise sqlite3.OperationalError("database is locked")

    class _MiniContainer:
        def __init__(self) -> None:
            self._mem = _BrokenMemoryEngine()

        def resolve(self, token: str):
            if token == "MemoryEngine":
                return self._mem
            raise KeyError(token)

    class _FailingVoicePipeline:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        def run_turn(self, **_kwargs):
            raise self._exc

    class _CrashingStreamGateway:
        def stream_chat(self, _req, *, cancel_event=None):
            def _gen():
                yield IntelligenceStreamEvent(event="meta", data={"request_id": "igws_crash"})
                raise RuntimeError("mid-stream provider crash")

            return _gen()

    failing_rag = LocalRAGStore(
        str(tmp_path / "rag_failing_ingest.db"),
        embedding_provider=_FailingEmbeddingProvider(),
    )

    orig_overrides = dict(gateway_api.app.dependency_overrides)
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: _MiniContainer()
    gateway_api.register_rag_store(failing_rag)
    try:
        client = TestClient(gateway_api.app, raise_server_exceptions=False)
        headers = {"X-Workspace-ID": ws_id, "X-User-ID": "u_test"}

        # 1. /api/v1/memory/search y POST /api/v1/memory -> 503 controlado (nunca 500)
        r_mem_search = client.get("/api/v1/memory/search", params={"q": "test"}, headers=headers)
        assert r_mem_search.status_code == 503

        r_mem_create = client.post("/api/v1/memory", json={"content": "dato importante"}, headers=headers)
        assert r_mem_create.status_code == 503

        r_mem_del = client.delete("/api/v1/memory/mem_1", headers=headers)
        assert r_mem_del.status_code == 503

        # 2. /v1/intelligence/documents ante fallo de embeddings -> 503 controlado (nunca 500)
        r_doc = client.post(
            "/v1/intelligence/documents",
            json={
                "relative_path": "doc.md",
                "doc_format": "markdown",
                "content": "# Doc\nTexto de prueba.\n",
            },
            headers=headers,
        )
        assert r_doc.status_code == 503
        assert r_doc.json()["detail"]["state"] == "BLOCKED"

        # 2b. PDF con texto fuera de latin-1 -> 400 controlado (nunca 500)
        r_pdf_enc = client.post(
            "/v1/intelligence/documents",
            json={
                "relative_path": "bad.pdf",
                "doc_format": "pdf",
                "content": "Texto con euro € no latin-1",
            },
            headers=headers,
        )
        assert r_pdf_enc.status_code == 400

        # 3. /v1/intelligence/voice/turn ante LocalRuntimeContractError y RuntimeError -> 502 controlado (nunca 500)
        pcm_b64 = base64.b64encode(b"\x00\x00" * 160).decode("ascii")
        gateway_api.register_voice_pipeline(
            _FailingVoicePipeline(
                LocalRuntimeContractError("Ollama returned malformed JSON", reason_code="CONTRACT_FAIL", backend="ollama")
            )
        )
        r_voice_contract = client.post(
            "/v1/intelligence/voice/turn",
            json={"pcm_base64": pcm_b64, "push_to_talk": True},
            headers=headers,
        )
        assert r_voice_contract.status_code == 502
        assert r_voice_contract.json()["detail"]["state"] == "FAIL"
        assert r_voice_contract.json()["detail"]["reason_code"] == "CONTRACT_FAIL"

        gateway_api.register_voice_pipeline(_FailingVoicePipeline(RuntimeError("Ollama timeout")))
        r_voice_rt = client.post(
            "/v1/intelligence/voice/turn",
            json={"pcm_base64": pcm_b64, "push_to_talk": True},
            headers=headers,
        )
        assert r_voice_rt.status_code == 502

        # 4. /v1/intelligence/chat/stream emite `event: error` si falla mid-stream en _sse_generator
        gateway_api.register_intelligence_gateway(_CrashingStreamGateway())  # type: ignore[arg-type]
        r_sse = client.post(
            "/v1/intelligence/chat/stream",
            json={"messages": [{"role": "user", "content": "hola"}]},
            headers=headers,
        )
        assert r_sse.status_code == 200
        body = r_sse.text
        assert "event: meta" in body
        assert "event: error" in body
        assert "SSE_STREAM_INTERNAL_ERROR" in body
    finally:
        gateway_api.register_voice_pipeline(None)
        gateway_api.register_intelligence_gateway(None)
        gateway_api.register_rag_store(None)
        gateway_api.app.dependency_overrides.clear()
        gateway_api.app.dependency_overrides.update(orig_overrides)
        WorkspaceRegistry.unregister(ws_id)
