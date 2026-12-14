"""
Suite P1 de Producción (Fase 4): Resiliencia 24/7, Aislamiento de Fallos con CircuitBreaker
Auto-Recuperable, Paginación SQL O(limit), Vectores BLOB float32, Cursores E2EE Durables
y Backup/Restore Atómico Multi-DB en Vivo sin WinError 32.
"""

import json
import os
from pathlib import Path
import sqlite3
import time
import uuid

from fastapi.testclient import TestClient
import pytest

from jarvis.agents.contracts import ToolEffectClass, ToolExecutionTrace
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.core.contracts import CoreRequest, CoreStatus
from jarvis.core.lifecycle import CoreState
from jarvis.events import SystemEvent, SystemEventBus
from jarvis.events.event_bus import CRITICAL_EVENTS
from jarvis.events.exceptions import (
    EventBusBackpressureException,
    EventStorageException,
    InvalidEventPayloadException,
)
from jarvis.events.persistent_event_store import PersistentEventStore
from jarvis.events.subscribers import EventSubscriber, SubscriberPool
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.cockpit_service import CockpitTelemetryService
from jarvis.gateway.proactive_monitor import ProactiveOmnichannelMonitor
from jarvis.memory.contracts import MemoryItem, MemoryType, PrivacyClassification
from jarvis.memory.device_keys import DeviceIdentity, DeviceKeyManager
from jarvis.memory.embedding import DeterministicEmbeddingProvider
from jarvis.memory.encrypted_sync import (
    EncryptedSyncTransport,
    SyncDeltaRecord,
    SyncSecurityError,
)
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
from jarvis.observability.logger import SQLiteLogger
from jarvis.persistence.backup import BackupManager
from jarvis.rag import DocumentFormat, LocalRAGStore
from jarvis.resilience.contracts import CircuitState
from jarvis.runtime import create_runtime_api_app
from jarvis.runtime.autonomy_daemon import AutonomyDaemonRunner


# ==============================================================================
# 1. Aislamiento por Misión + CircuitBreaker Auto-Recuperable (Sin Congelar Core)
# ==============================================================================


def test_01_core_engine_isolates_mission_faults_and_auto_recovers_storage_breaker(
    tmp_path: Path,
) -> None:
    ws_id = f"ws_resil_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    try:
        cfg = SystemConfiguration(
            environment="test",
            infrastructure_mode="mock",
            llm_provider="mock",
            default_workspace_id=ws_id,
        )
        c = DependencyContainer.build_default(cfg)
        core = c.resolve("CoreEngine")
        store = c.resolve("EventStore")
        core._storage_breaker._failure_threshold = 2
        core._storage_breaker._reset_timeout = 0.05
        core.start()

        # 1. Payload inválido (InvalidEventPayloadException) falla SOLO esa misión sin congelar CoreState.FAILED
        bus = c.resolve("SystemEventBus")
        orig_publish = bus.publish
        bad_injected = {"once": True}

        def _inject_bad_payload(evt):
            if bad_injected["once"] and evt.correlation_id == "req_bad_payload":
                bad_injected["once"] = False
                raise InvalidEventPayloadException("Payload contains forbidden dunder key: __proto__")
            return orig_publish(evt)

        bus.publish = _inject_bad_payload
        bad_req = CoreRequest(
            request_id="req_bad_payload",
            channel_id="api",
            user_id="u1",
            workspace_id=ws_id,
            message="hola",
            metadata={},
            timestamp=time.time(),
        )
        resp_bad = core.process(bad_req)
        bus.publish = orig_publish
        assert resp_bad.status == CoreStatus.ERROR
        assert resp_bad.error is not None
        assert resp_bad.error.code == "INVALID_EVENT_PAYLOAD"
        assert core.state != CoreState.FAILED

        # La misión siguiente válida funciona inmediatamente
        ok_resp = core.process(
            CoreRequest(
                request_id="req_ok_after_bad",
                channel_id="api",
                user_id="u1",
                workspace_id=ws_id,
                message="saluda",
                metadata={},
                timestamp=time.time(),
            )
        )
        assert ok_resp.status == CoreStatus.SUCCESS
        assert core.state != CoreState.FAILED

        # 2. Caída transitoria de almacenamiento abre CircuitBreaker (OPEN -> HALF_OPEN -> CLOSED)
        #    sin congelar jamás CoreState.FAILED
        orig_append = store.append

        def _failing_append(_evt):
            raise EventStorageException("disk busy transient")

        store.append = _failing_append
        r_f1 = core.process(
            CoreRequest(
                request_id="req_fail_1",
                channel_id="api",
                user_id="u1",
                workspace_id=ws_id,
                message="hola 1",
                metadata={},
                timestamp=time.time(),
            )
        )
        r_f2 = core.process(
            CoreRequest(
                request_id="req_fail_2",
                channel_id="api",
                user_id="u1",
                workspace_id=ws_id,
                message="hola 2",
                metadata={},
                timestamp=time.time(),
            )
        )
        assert r_f1.status == CoreStatus.ERROR
        assert r_f2.status == CoreStatus.ERROR
        assert core.state != CoreState.FAILED
        assert core.storage_circuit_breaker.state == CircuitState.OPEN

        # Esperar cooldown -> HALF_OPEN, restaurar store -> auto-recuperación a CLOSED
        time.sleep(0.08)
        assert core.storage_circuit_breaker.state == CircuitState.HALF_OPEN
        store.append = orig_append

        r_recovered = core.process(
            CoreRequest(
                request_id="req_recovered",
                channel_id="api",
                user_id="u1",
                workspace_id=ws_id,
                message="ya recuperado",
                metadata={},
                timestamp=time.time(),
            )
        )
        assert r_recovered.status == CoreStatus.SUCCESS
        assert core.storage_circuit_breaker.state == CircuitState.CLOSED
        assert core.state != CoreState.FAILED
        c.resolve("SystemEventBus").stop()
        c.shutdown_resources()
    finally:
        WorkspaceRegistry.unregister(ws_id)


def test_02_recover_state_skips_rejected_preserves_user_id_and_keeps_awaiting_confirmation(
    tmp_path: Path,
) -> None:
    ws_id = f"ws_rec_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    try:
        db_path = str(tmp_path / "rec_events.db")
        cfg = SystemConfiguration(
            environment="test",
            infrastructure_mode="real",
            llm_provider="mock",
            default_workspace_id=ws_id,
            db_path=db_path,
            vector_db_path=str(tmp_path / "rec_vec.db"),
            telemetry_db_path=str(tmp_path / "rec_tel.db"),
        )
        c = DependencyContainer.build_default(cfg)
        store: PersistentEventStore = c.resolve("EventStore")
        now = time.time()

        # 1. Misión rechazada (terminal -> debe omitirse)
        store.append(
            SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex}",
                timestamp=now - 30,
                correlation_id="m_rejected",
                causation_id="m_rejected",
                aggregate_id="gateway",
                aggregate_type="GatewayAPI",
                event_type="MissionReceived",
                payload={"intent": "borrar algo", "metadata": {}},
                metadata={"user_id": "hector"},
                workspace_id=ws_id,
            )
        )
        store.append(
            SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex}",
                timestamp=now - 29,
                correlation_id="m_rejected",
                causation_id="m_rejected",
                aggregate_id="core",
                aggregate_type="CoreEngine",
                event_type="MissionRejected",
                payload={"reason": "operator denied"},
                metadata={"user_id": "hector"},
                workspace_id=ws_id,
            )
        )

        # 2. Misión esperando confirmación ADR-002 -> NO debe estrellar el lote ni auto-ejecutarse
        store.append(
            SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex}",
                timestamp=now - 20,
                correlation_id="m_awaiting",
                causation_id="m_awaiting",
                aggregate_id="gateway",
                aggregate_type="GatewayAPI",
                event_type="MissionReceived",
                payload={"intent": "ejecuta comando", "metadata": {}},
                metadata={"user_id": "hector"},
                workspace_id=ws_id,
            )
        )
        store.append(
            SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex}",
                timestamp=now - 19,
                correlation_id="m_awaiting",
                causation_id="m_awaiting",
                aggregate_id="core",
                aggregate_type="CoreEngine",
                event_type="ConfirmationRequested",
                payload={"reason": "ADR-002 required"},
                metadata={"user_id": "hector"},
                workspace_id=ws_id,
            )
        )

        # 3. Misión normal pendiente -> debe recuperarse preservando user_id="hector_real"
        store.append(
            SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex}",
                timestamp=now - 10,
                correlation_id="m_pending_ok",
                causation_id="m_pending_ok",
                aggregate_id="gateway",
                aggregate_type="GatewayAPI",
                event_type="MissionReceived",
                payload={"intent": "hola mundo recovery", "metadata": {}},
                metadata={"user_id": "hector_real"},
                workspace_id=ws_id,
            )
        )

        core = c.resolve("CoreEngine")
        core.start()
        report = core.recover_state(ws_id)
        assert "m_rejected" in report["skipped"]
        assert "m_awaiting" in report["awaiting_confirmation"]
        assert len(report["recovered"]) == 1
        assert report["recovered"][0]["mission_id"] == "m_pending_ok"
        assert report["recovered"][0]["status"] == "COMPLETED"
        assert report["recovered"][0]["user_id"] == "hector_real"

        c.resolve("SystemEventBus").stop()
        c.shutdown_resources()
    finally:
        WorkspaceRegistry.unregister(ws_id)


# ==============================================================================
# 2. EventBus Backpressure Pre-Check, CRITICAL_EVENTS, UUID 128-bit y Paginación SQL
# ==============================================================================


def test_03_event_bus_critical_events_backpressure_no_orphan_and_uuid128(tmp_path: Path) -> None:
    assert "MissionReceived" in CRITICAL_EVENTS
    assert "ConfirmationRequested" in CRITICAL_EVENTS

    # Verificar que no quedan uuid.uuid4().hex[:8] en codigo/jarvis/
    repo_root = Path(__file__).resolve().parents[1]
    offenders = []
    for py_file in (repo_root / "codigo" / "jarvis").rglob("*.py"):
        if "uuid.uuid4().hex[:8]" in py_file.read_text(encoding="utf-8"):
            offenders.append(str(py_file))
    assert offenders == [], f"Quedaron UUIDs truncados [:8] en: {offenders}"

    # Verificar backpressure pre-persistencia (0 eventos huérfanos en SQLite si la cola está llena)
    ws_id = f"ws_bp_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    store = PersistentEventStore(db_path=str(tmp_path / "bp.db"))
    bus = SystemEventBus(store=store, num_partitions=1, max_queue_size=1)
    try:
        class _DummyFastSub(EventSubscriber):
            @property
            def pool_type(self) -> SubscriberPool:
                return SubscriberPool.FAST

            def handle_event(self, event) -> None:
                pass

        bus.subscribe("MissionReceived", _DummyFastSub())
        # Llenar manualmente la cola sin consumir
        bus._worker_threads = [object()]  # marcar como activo sin hilos drenando
        bus._fast_queues[0].put_nowait("blocker")

        evt = SystemEvent(
            event_id=f"evt_{uuid.uuid4().hex}",
            timestamp=time.time(),
            correlation_id="corr_bp_1",
            causation_id="corr_bp_1",
            aggregate_id="gateway",
            aggregate_type="GatewayAPI",
            event_type="MissionReceived",
            payload={"intent": "overflow"},
            metadata={},
            workspace_id=ws_id,
        )
        with pytest.raises(EventBusBackpressureException):
            bus.publish(evt)

        # Cero evento huérfano persistido en SQLite
        assert store.get(evt.event_id, workspace_id=ws_id) is None
    finally:
        bus._worker_threads = []
        store.close()
        WorkspaceRegistry.unregister(ws_id)


def test_04_sqlite_wal_indexes_sql_mission_pagination_and_ram_bounds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = f"ws_page_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    monkeypatch.setenv("JARVIS_MCP_ENABLED", "false")
    monkeypatch.setenv("JARVIS_AUTO_RECOVER_ON_BOOT", "false")

    db_path = str(tmp_path / "page_events.db")
    store = PersistentEventStore(db_path=db_path)
    try:
        conn = store._get_conn()
        assert str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) == 5000
        assert int(conn.execute("PRAGMA synchronous").fetchone()[0]) == 1  # NORMAL

        idx_names = {
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='system_events'"
            ).fetchall()
        }
        assert "idx_events_ws_corr" in idx_names
        assert "idx_events_ws_type_id" in idx_names

        # Insertar 35 misiones con timestamps crecientes
        base_ts = 1_700_000_000.0
        for i in range(35):
            mid = f"mission_{i:03d}"
            store.append(
                SystemEvent(
                    event_id=f"evt_{uuid.uuid4().hex}",
                    timestamp=base_ts + i * 2.0,
                    correlation_id=mid,
                    causation_id=mid,
                    aggregate_id="gateway",
                    aggregate_type="GatewayAPI",
                    event_type="MissionReceived",
                    payload={"intent": f"Intent #{i}"},
                    metadata={},
                    workspace_id=ws_id,
                )
            )
            store.append(
                SystemEvent(
                    event_id=f"evt_{uuid.uuid4().hex}",
                    timestamp=base_ts + i * 2.0 + 0.5,
                    correlation_id=mid,
                    causation_id=mid,
                    aggregate_id="core",
                    aggregate_type="CoreEngine",
                    event_type="MissionCompleted",
                    payload={"text_output": f"Done #{i}"},
                    metadata={},
                    workspace_id=ws_id,
                )
            )

        # Paginar vía list_mission_summaries (O(limit))
        seen = []
        cursor = None
        pages = 0
        while True:
            batch, next_cursor = store.list_mission_summaries(ws_id, limit=10, cursor=cursor)
            pages += 1
            seen.extend([m["mission_id"] for m in batch])
            if next_cursor is None:
                break
            cursor = next_cursor
        assert pages == 4
        assert len(seen) == 35
        assert len(set(seen)) == 35
        assert seen[0] == "mission_034"
        assert seen[-1] == "mission_000"
    finally:
        store.close()

    # Verificar paginación HTTP GET /api/v1/missions?limit=10&cursor=...
    cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="mock",
        default_workspace_id=ws_id,
        db_path=db_path,
        vector_db_path=str(tmp_path / "page_vec.db"),
        telemetry_db_path=str(tmp_path / "page_tel.db"),
    )
    api_app = create_runtime_api_app(config=cfg)
    try:
        with TestClient(api_app) as client:
            r1 = client.get("/api/v1/missions?limit=10", headers={"X-Workspace-ID": ws_id})
            assert r1.status_code == 200
            body1 = r1.json()
            assert len(body1["missions"]) == 10
            assert body1["next_cursor"] is not None

            r2 = client.get(
                f"/api/v1/missions?limit=10&cursor={body1['next_cursor']}",
                headers={"X-Workspace-ID": ws_id},
            )
            assert r2.status_code == 200
            body2 = r2.json()
            assert len(body2["missions"]) == 10
            ids1 = {m["mission_id"] for m in body1["missions"]}
            ids2 = {m["mission_id"] for m in body2["missions"]}
            assert ids1.isdisjoint(ids2)
    finally:
        WorkspaceRegistry.unregister(ws_id)

    # Verificar cotas RAM en CockpitTelemetryService, ProactiveOmnichannelMonitor y AutonomyDaemonRunner
    cockpit = CockpitTelemetryService(max_budgets=15, max_approvals=15, max_audit_entries=20)
    for i in range(35):
        cockpit.record_tool_trace(
            ToolExecutionTrace(
                tool_call_id=f"tc_{i}",
                mission_id="m1",
                worker_id="w1",
                tool_name="read_file",
                effect_class=ToolEffectClass.READ_ONLY,
                workspace_id="ws_bound",
                user_id="u1",
                sanitized_args={},
                args_digest="abc",
                sandbox_verdict="ALLOWED_OK",
                approval_request_id=None,
                exit_status=0,
                duration_ms=1.0,
            )
        )
    assert len(cockpit._tool_trace_log) == 20

    mon = ProactiveOmnichannelMonitor()
    assert mon._max_seen_emails == 5000
    daemon = AutonomyDaemonRunner(workspace_id="ws_bound", db_path=str(tmp_path / "aut_bound.db"))
    assert daemon._tick_durations_ms.maxlen == 1000


# ==============================================================================
# 3. Vectores BLOB float32 + Lectura Legacy JSON + blake2b (Cero MD5)
# ==============================================================================


def test_05_vector_float32_blob_storage_legacy_read_and_blake2b(tmp_path: Path) -> None:
    emb_src = (Path(__file__).resolve().parents[1] / "codigo" / "jarvis" / "memory" / "embedding.py").read_text(
        encoding="utf-8"
    )
    assert "hashlib.md5" not in emb_src
    assert "hashlib.blake2b" in emb_src

    ws_id = f"ws_vec_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    vec_db = str(tmp_path / "vec_f32.db")
    rag_db = str(tmp_path / "rag_f32.db")
    embedder = DeterministicEmbeddingProvider(dimensions=64)
    provider = PersistentVectorProvider(embedding_provider=embedder, db_path=vec_db)
    try:
        provider.save(
            MemoryItem(
                memory_id="mem_f32_1",
                workspace_id=ws_id,
                memory_type=MemoryType.SEMANTIC,
                content="arquitectura soberana jarvis sqlite float32",
                tags=("arquitectura",),
                metadata={},
                timestamp=time.time(),
            )
        )
        # Verificar almacenamiento físico BLOB float32 compacto (64 * 4 = 256 bytes) sin JSON redundante
        row = provider._get_conn().execute(
            "SELECT embedding, embedding_blob, embedding_dim FROM vector_memory WHERE memory_id = 'mem_f32_1'"
        ).fetchone()
        assert row[0] == ""
        assert isinstance(row[1], bytes) and len(row[1]) == 64 * 4
        assert int(row[2]) == 64

        # Insertar una fila legacy solo con JSON TEXT (embedding_blob IS NULL) y verificar lectura transparente
        legacy_vec = embedder.get_embedding("migracion legacy texto json antiguo")
        provider._get_conn().execute(
            """
            INSERT INTO vector_memory
                (memory_id, workspace_id, memory_type, content, tags, metadata, timestamp, embedding, lifecycle_state, embedding_blob, embedding_dim, embedding_model)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', NULL, 0, '')
            """,
            (
                "mem_legacy_1",
                ws_id,
                MemoryType.SEMANTIC.value,
                "migracion legacy texto json antiguo",
                "[]",
                "{}",
                time.time(),
                json.dumps(legacy_vec),
            ),
        )

        hits_blob = provider.search_similar(ws_id, "arquitectura soberana jarvis float32", limit=5, threshold=0.3)
        assert any(h.memory_id == "mem_f32_1" for h in hits_blob)

        hits_legacy = provider.search_similar(ws_id, "migracion legacy texto json antiguo", limit=5, threshold=0.3)
        assert any(h.memory_id == "mem_legacy_1" for h in hits_legacy)
    finally:
        provider.close()
        WorkspaceRegistry.unregister(ws_id)

    # Verificar BLOB float32 en LocalRAGStore
    rag = LocalRAGStore(rag_db, embedding_provider=embedder, embedding_model_id="det-64")
    rag.ingest_document(
        workspace_id="ws_rag_f32",
        user_id="hector",
        relative_path="docs/guia.md",
        content="JARVIS almacena vectores compactos float32 en BLOB SQLite para baja latencia.",
        doc_format=DocumentFormat.MARKDOWN,
    )
    conn = sqlite3.connect(rag_db)
    try:
        erow = conn.execute("SELECT vector_json, vector_blob, dimensions FROM rag_embeddings LIMIT 1").fetchone()
        assert erow[0] == ""
        assert isinstance(erow[1], bytes) and len(erow[1]) == 64 * 4
        assert int(erow[2]) == 64
    finally:
        conn.close()

    chunks = rag.query_hybrid(
        workspace_id="ws_rag_f32",
        user_id="hector",
        query_text="vectores compactos float32 BLOB SQLite",
        limit=3,
    )
    assert len(chunks) >= 1
    assert chunks[0].vector_score > 0.0


# ==============================================================================
# 4. Cursores E2EE Persistentes Tras Reinicio (sync_transport_cursors)
# ==============================================================================


def test_06_e2ee_sync_cursors_persist_across_restart(tmp_path: Path) -> None:
    ws_id = "ws_e2ee_persist"
    db_a = str(tmp_path / "node_a_cursors.db")
    db_b = str(tmp_path / "node_b_cursors.db")

    id_a = DeviceIdentity(device_id="dev_a")
    id_b = DeviceIdentity(device_id="dev_b")
    shared_wek = os.urandom(32)

    def _build_pair():
        km_a = DeviceKeyManager(workspace_id=ws_id, user_id="hector", identity=id_a, initial_wek=shared_wek)
        km_b = DeviceKeyManager(workspace_id=ws_id, user_id="hector", identity=id_b, initial_wek=shared_wek)
        km_a.register_verified_peer(
            device_id=id_b.device_id,
            user_id="hector",
            ed25519_public_key=id_b.ed25519_public_bytes,
            x25519_public_key=id_b.x25519_public_bytes,
            sas_code="SAS-OK",
        )
        km_b.register_verified_peer(
            device_id=id_a.device_id,
            user_id="hector",
            ed25519_public_key=id_a.ed25519_public_bytes,
            x25519_public_key=id_a.x25519_public_bytes,
            sas_code="SAS-OK",
        )
        return (
            EncryptedSyncTransport(km_a, cursor_db_path=db_a),
            EncryptedSyncTransport(km_b, cursor_db_path=db_b),
        )

    # Sesión 1 antes de reinicio
    tx_a1, tx_b1 = _build_pair()
    env1 = tx_a1.pack_delta_batch(
        records=[
            SyncDeltaRecord(
                memory_id="m1",
                workspace_id=ws_id,
                memory_type=MemoryType.SEMANTIC,
                content="dato sincronizado 1",
                privacy_classification=PrivacyClassification.PRIVATE,
            )
        ]
    )
    dec1 = tx_b1.receive_delta_batch(env1)
    assert dec1.seq_end == 1
    assert tx_a1.outbound_seq == 1
    assert tx_b1.get_peer_cursor("dev_a") == (1, 1)

    # Reinicio simulado: nuevas instancias cargan cursores desde SQLite WAL
    tx_a2, tx_b2 = _build_pair()
    assert tx_a2.outbound_seq == 1
    assert tx_b2.get_peer_cursor("dev_a") == (1, 1)

    # 1. Reenviar env1 tras reinicio es bloqueado como replay real
    with pytest.raises(SyncSecurityError, match="Replay detectado"):
        tx_b2.receive_delta_batch(env1)

    # 2. Nuevo lote desde A2 continúa en seq_start=2 (cero falsos rechazos post-reinicio)
    env2 = tx_a2.pack_delta_batch(
        records=[
            SyncDeltaRecord(
                memory_id="m2",
                workspace_id=ws_id,
                memory_type=MemoryType.SEMANTIC,
                content="dato sincronizado 2",
                privacy_classification=PrivacyClassification.PRIVATE,
            )
        ]
    )
    assert env2.seq_start == 2
    dec2 = tx_b2.receive_delta_batch(env2)
    assert dec2.seq_end == 2
    assert tx_b2.get_peer_cursor("dev_a") == (1, 2)


# ==============================================================================
# 5. Backup y Restore Atómico Multi-DB en Vivo (0 WinError 32, sin Master Key)
# ==============================================================================


def test_07_multidb_backup_and_live_restore_without_winerror32_and_excludes_master_key(
    tmp_path: Path,
) -> None:
    ws_id = f"ws_bak_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)

    data_dir = tmp_path / "live_data"
    data_dir.mkdir()
    jarvis_db = str(data_dir / "jarvis.db")
    vector_db = str(data_dir / "vector.db")
    telemetry_db = str(data_dir / "telemetry.db")
    rag_db = str(data_dir / "rag_local.db")
    vault_file = str(data_dir / "oauth_vault.json")
    forbidden_key_file = data_dir / ".vault_key"
    forbidden_key_file.write_text("NEVER_BACKUP_THIS_KEY", encoding="utf-8")
    Path(vault_file).write_text(json.dumps({"oauth:google:ws:u1": "enc_v1"}), encoding="utf-8")

    # Abrir conexiones VIVAS sobre las 4 bases SQLite simultáneamente
    ev_store = PersistentEventStore(db_path=jarvis_db)
    vec_store = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(dimensions=32),
        db_path=vector_db,
    )
    tel_logger = SQLiteLogger(db_path=telemetry_db)
    rag_store = LocalRAGStore(rag_db, embedding_provider=DeterministicEmbeddingProvider(dimensions=32))

    try:
        ev_store.append(
            SystemEvent(
                event_id="evt_before_backup",
                timestamp=time.time(),
                correlation_id="corr_before",
                causation_id="corr_before",
                aggregate_id="core",
                aggregate_type="CoreEngine",
                event_type="MissionCompleted",
                payload={"text_output": "estado original"},
                metadata={},
                workspace_id=ws_id,
            )
        )
        vec_store.save(
            MemoryItem(
                memory_id="mem_before_backup",
                workspace_id=ws_id,
                memory_type=MemoryType.SEMANTIC,
                content="recuerdo original antes del backup",
                tags=(),
                metadata={},
                timestamp=time.time(),
            )
        )
        tel_logger.info("log_original_antes_backup")
        time.sleep(0.12)
        rag_store.ingest_document(
            workspace_id=ws_id,
            user_id="hector",
            relative_path="manual.md",
            content="Contenido original del manual antes del backup.",
            doc_format=DocumentFormat.MARKDOWN,
        )

        bm = BackupManager(
            db_path=jarvis_db,
            backup_dir=str(tmp_path / "backups"),
            extra_db_paths={"vector": vector_db, "telemetry": telemetry_db, "rag": rag_db},
            vault_path=vault_file,
        )

        # 1. Crear bundle multi-DB con TODAS las conexiones abiertas
        bundle = bm.create_multi_db_bundle()
        assert bundle["integrity_ok"] is True
        bundle_dir = bundle["path"]
        file_labels = {f["label"] for f in bundle["files"]}
        assert {"jarvis", "vector", "telemetry", "rag", "oauth_vault"}.issubset(file_labels)
        # Jamás incluir .vault_key / master key
        assert all(".vault_key" not in f["name"] for f in bundle["files"])
        assert not any(p.name == ".vault_key" for p in Path(bundle_dir).iterdir())

        # Listado usa integrity_ok cacheado desde manifest.json
        listed = bm.list_sqlite_backups()
        assert any(item["kind"] == "multi_db_bundle" and item["integrity_ok"] is True for item in listed)

        # 2. Mutar las bases vivas y el vault después del respaldo
        ev_store.append(
            SystemEvent(
                event_id="evt_after_backup_corrupt",
                timestamp=time.time(),
                correlation_id="corr_after",
                causation_id="corr_after",
                aggregate_id="core",
                aggregate_type="CoreEngine",
                event_type="MissionCompleted",
                payload={"text_output": "mutacion posterior"},
                metadata={},
                workspace_id=ws_id,
            )
        )
        vec_store.save(
            MemoryItem(
                memory_id="mem_after_backup",
                workspace_id=ws_id,
                memory_type=MemoryType.SEMANTIC,
                content="recuerdo posterior que debe desaparecer",
                tags=(),
                metadata={},
                timestamp=time.time(),
            )
        )
        Path(vault_file).write_text(json.dumps({"oauth:google:ws:u1": "CORRUPTED"}), encoding="utf-8")

        # 3. Verificación anti-tampering: alterar un byte en un archivo del bundle provoca rechazo fail-closed
        tampered_dir = tmp_path / "tampered_bundle"
        import shutil
        shutil.copytree(bundle_dir, tampered_dir)
        vault_in_bundle = next(p for p in tampered_dir.iterdir() if p.name.startswith("vault__"))
        vault_in_bundle.write_text('{"tampered": true}', encoding="utf-8")
        with pytest.raises(ValueError, match="SHA-256 mismatch"):
            bm.restore_bundle(str(tampered_dir))

        # 4. Restaurar bundle EN VIVO con todas las conexiones SQLite abiertas (0 WinError 32!)
        restore_report = bm.restore_bundle(bundle_dir)
        assert restore_report["integrity_ok"] is True
        assert restore_report["restored_count"] >= 5

        # Verificar que las 4 bases vivas y el vault regresaron exactamente al estado pre-mutación
        assert ev_store.get("evt_before_backup", workspace_id=ws_id) is not None
        assert ev_store.get("evt_after_backup_corrupt", workspace_id=ws_id) is None
        assert vec_store.get_by_id(ws_id, "mem_before_backup") is not None
        assert vec_store.get_by_id(ws_id, "mem_after_backup") is None
        assert json.loads(Path(vault_file).read_text(encoding="utf-8")) == {"oauth:google:ws:u1": "enc_v1"}
    finally:
        tel_logger._shutdown()
        vec_store.close()
        ev_store.close()
        WorkspaceRegistry.unregister(ws_id)
