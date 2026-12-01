"""
Pruebas Fase F: ARB-19 Gates 2-4, Gemini/Ollama Embeddings, SQLite FTS5 Hybrid RAG,
aislamiento multi-tenant y ConversationStore multi-turno persistente.
"""

import json
import time
import uuid
import httpx

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.core.contracts import CoreRequest, CoreStatus
from jarvis.events.contracts import SystemEvent
from jarvis.events.persistent_event_store import PersistentEventStore
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.memory.contracts import LifecycleState, MemoryItem, MemoryQuery, MemoryType
from jarvis.memory.conversation_store import ConversationStore
from jarvis.memory.embedding import DeterministicEmbeddingProvider, GeminiEmbeddingProvider, OllamaEmbeddingProvider
from jarvis.memory.engine import CognitiveMemoryEngine
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
from jarvis.memory.retriever import ContextRetriever
from jarvis.memory.store import CognitiveMemoryStore


def test_gemini_and_ollama_embedding_providers_via_mock_transport():
    def _gemini_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "AIzaEmbTest"
        return httpx.Response(200, json={"embedding": {"values": [0.1, 0.2, 0.3]}})

    gem = GeminiEmbeddingProvider(api_key="AIzaEmbTest", transport=httpx.MockTransport(_gemini_handler))
    assert gem.get_embedding("hola mundo") == [0.1, 0.2, 0.3]

    def _ollama_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "nomic-embed-text"
        return httpx.Response(200, json={"embeddings": [[0.4, 0.5, 0.6]]})

    oll = OllamaEmbeddingProvider(host_url="http://localhost:11434", transport=httpx.MockTransport(_ollama_handler))
    assert oll.get_embedding("hola mundo") == [0.4, 0.5, 0.6]


def test_arb19_persistent_event_store_get_events_after_rowid_and_replay(tmp_path):
    ws1 = f"ws_arb19_1_{uuid.uuid4().hex[:6]}"
    ws2 = f"ws_arb19_2_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws1)
    WorkspaceRegistry.register(ws2)

    ev_store = PersistentEventStore(db_path=str(tmp_path / "events.db"))
    cog_store = CognitiveMemoryStore(db_path=str(tmp_path / "cog.db"))
    try:
        ev1 = SystemEvent(
            event_id="p_1",
            timestamp=time.time(),
            correlation_id="c1",
            causation_id="k1",
            aggregate_id="memory",
            aggregate_type="MemoryEngine",
            event_type="CognitiveMemoryProposed",
            payload={"memory_id": "m1", "content": "Preferencia de tema oscuro", "type": "FACT"},
            metadata={},
            workspace_id=ws1,
        )
        ev2 = SystemEvent(
            event_id="a_1",
            timestamp=time.time(),
            correlation_id="c1",
            causation_id="k1",
            aggregate_id="memory",
            aggregate_type="MemoryEngine",
            event_type="CognitiveMemoryActivated",
            payload={"memory_id": "m1"},
            metadata={},
            workspace_id=ws1,
        )
        ev_other_ws = SystemEvent(
            event_id="p_ws2",
            timestamp=time.time(),
            correlation_id="c2",
            causation_id="k2",
            aggregate_id="memory",
            aggregate_type="MemoryEngine",
            event_type="CognitiveMemoryProposed",
            payload={"memory_id": "m2", "content": "Secreto de otro tenant", "type": "FACT"},
            metadata={},
            workspace_id=ws2,
        )
        ev_store.append(ev1)
        ev_store.append(ev2)
        ev_store.append(ev_other_ws)

        rows = ev_store.get_events_after_rowid(0, workspace_id=ws1)
        assert len(rows) == 2
        assert [r[1].event_id for r in rows] == ["p_1", "a_1"]

        engine = CognitiveMemoryEngine(cog_store)
        replayed = engine.replay_from_store(ev_store, workspace_id=ws1)
        assert replayed == 2
        state = cog_store.get_canonical_state()
        assert len(state["memories"]) == 1
        assert state["memories"][0]["lifecycle"] == "ACTIVE"
        assert state["memories"][0]["workspace_id"] == ws1
    finally:
        cog_store.close()
        ev_store.close()
        WorkspaceRegistry.unregister(ws1)
        WorkspaceRegistry.unregister(ws2)


def test_fts5_hybrid_rag_isolation_and_soft_delete(tmp_path):
    ws1 = f"ws_rag_1_{uuid.uuid4().hex[:6]}"
    ws2 = f"ws_rag_2_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws1)
    WorkspaceRegistry.register(ws2)

    provider = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(),
        db_path=str(tmp_path / "vec_rag.db"),
    )
    try:
        item_keep = MemoryItem(
            memory_id="mem_keep",
            workspace_id=ws1,
            memory_type=MemoryType.PERMANENT,
            content="Protocolo de despliegue con Kubernetes y uvicorn en puerto 8000",
            lifecycle_state=LifecycleState.ACTIVE,
            timestamp=time.time(),
        )
        item_forget = MemoryItem(
            memory_id="mem_forget",
            workspace_id=ws1,
            memory_type=MemoryType.PERMANENT,
            content="Credencial temporal de despliegue obsoleta en puerto 8000",
            lifecycle_state=LifecycleState.ACTIVE,
            timestamp=time.time(),
        )
        item_other = MemoryItem(
            memory_id="mem_other",
            workspace_id=ws2,
            memory_type=MemoryType.PERMANENT,
            content="Protocolo privado Kubernetes de otro workspace",
            lifecycle_state=LifecycleState.ACTIVE,
            timestamp=time.time(),
        )
        provider.save(item_keep)
        provider.save(item_forget)
        provider.save(item_other)

        provider.update_lifecycle(ws1, "mem_forget", LifecycleState.DELETED)

        bm25 = provider.search_bm25(ws1, "Kubernetes despliegue?")
        assert [m.memory_id for m in bm25] == ["mem_keep"]

        retriever = ContextRetriever(provider)
        res = retriever.retrieve(MemoryQuery(workspace_id=ws1, query_text="Kubernetes uvicorn", limit=5))
        ids = [m.memory_id for m in res.items]
        assert "mem_keep" in ids
        assert "mem_forget" not in ids
        assert "mem_other" not in ids
    finally:
        provider.close()
        WorkspaceRegistry.unregister(ws1)
        WorkspaceRegistry.unregister(ws2)


def test_conversation_store_persistence_and_core_multiturn_wiring(tmp_path):
    ws = f"ws_conv_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws)
    db_file = str(tmp_path / "conv_events.db")

    conv = ConversationStore(db_path=db_file)
    conv.append_turn(ws, "sess_1", "user", "Mi nombre es JARVIS")
    conv.append_turn(ws, "sess_1", "assistant", "Entendido")
    conv.append_turn("ws_other", "sess_1", "user", "Dato ajeno")
    conv.close()

    # Reabrir y verificar persistencia + aislamiento cross-tenant
    conv2 = ConversationStore(db_path=db_file)
    try:
        hist = conv2.get_history(ws, "sess_1")
        assert len(hist) == 2
        assert hist[0]["content"] == "Mi nombre es JARVIS"
    finally:
        conv2.close()

    # Flujo completo en DependencyContainer + CoreEngine con session_id
    cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=str(tmp_path / "full_ev.db"),
        vector_db_path=str(tmp_path / "full_vec.db"),
        telemetry_db_path=str(tmp_path / "full_tel.db"),
    )
    c = DependencyContainer.build_default(cfg)
    core = c.resolve("CoreEngine")
    core.start()
    try:
        r1 = core.process(
            CoreRequest(
                request_id="req_turn_1",
                channel_id="cli",
                user_id="u1",
                workspace_id=ws,
                message="Primer turno de conversación",
                metadata={"session_id": "sess_e2e"},
                timestamp=time.time(),
            )
        )
        assert r1.status == CoreStatus.SUCCESS
        conv_store = c.resolve("ConversationStore")
        turns = conv_store.get_history(ws, "sess_e2e")
        assert len(turns) == 2
        assert turns[0]["role"] == "user"
        assert turns[1]["role"] == "assistant"
    finally:
        c.resolve("SystemEventBus").stop()
        c.shutdown_resources()
        WorkspaceRegistry.unregister(ws)
