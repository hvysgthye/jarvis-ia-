"""
Suite de regresión Oleada 4 (Concurrencia SQLite WAL y Seguridad de Backup/Snapshots P1):
- P1-1: Helper centralizado open_sqlite(timeout=15.0, busy_timeout=15000), WAL solo en init,
        PendingConfirmationStore.consume_and_verify en una sola transacción BEGIN IMMEDIATE,
        y try_vacuum_and_checkpoint sin fallo SQLITE_BUSY bajo lectores activos.
- P1-2: SQLiteSnapshotEngine con check_same_thread=False, protección con self._lock y cero fuga
        de conexiones de hilos efímeros (borrado limpio sin WinError 32 en Windows).
- P1-3: PersistentVectorProvider.save() atómico con BEGIN IMMEDIATE ... COMMIT/ROLLBACK y purga
        de vector_memory_vec en update_lifecycle(..., DELETED).
- P1-4: BackupManager.restore_bundle() valida os.path.realpath(target_path) contra rutas registradas,
        crea respaldo de rollback previo a Fase 2 revirtiendo fallos parciales, y api.py devuelve HTTP 503
        controlado ante (sqlite3.Error, OSError).
"""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid

from fastapi.testclient import TestClient
import pytest

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.core.confirmation_store import PendingConfirmationStore
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway import api as gateway_api
from jarvis.memory.contracts import LifecycleState, MemoryItem, MemoryType
from jarvis.memory.embedding import DeterministicEmbeddingProvider
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
from jarvis.persistence.backup import BackupManager
from jarvis.persistence.sqlite_snapshot_engine import SQLiteSnapshotEngine
from jarvis.persistence.sqlite_utils import open_sqlite, try_vacuum_and_checkpoint
from jarvis.rag import DocumentFormat, LocalRAGStore
from jarvis.security.contracts import Role, UserIdentity


# ==============================================================================
# P1-1: open_sqlite, WAL solo en init, BEGIN IMMEDIATE en consume_and_verify
# ==============================================================================


def test_p1_1_open_sqlite_busy_timeout_wal_init_and_nonblocking_vacuum(tmp_path: Path) -> None:
    db_path = str(tmp_path / "p1_utils.db")

    # Sin enable_wal: configura busy_timeout = 15000 sin forzar transición WAL
    c1 = open_sqlite(db_path, timeout=15.0, enable_wal=False)
    try:
        assert int(c1.execute("PRAGMA busy_timeout").fetchone()[0]) == 15000
    finally:
        c1.close()

    # Con enable_wal=True: habilita WAL una vez en init
    c2 = open_sqlite(db_path, timeout=15.0, enable_wal=True)
    try:
        assert str(c2.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        c2.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT)")
        c2.execute("INSERT INTO items (val) VALUES ('a')")
        c2.commit()
    finally:
        c2.close()

    # Lector concurrente sosteniendo transacción abierta: try_vacuum_and_checkpoint NO debe lanzar SQLITE_BUSY
    reader = open_sqlite(db_path, timeout=0.2, isolation_level=None)
    writer = open_sqlite(db_path, timeout=0.2, isolation_level=None)
    try:
        reader.execute("BEGIN DEFERRED")
        reader.execute("SELECT COUNT(*) FROM items").fetchone()
        # No debe lanzar sqlite3.OperationalError aunque VACUUM encuentre contención
        try_vacuum_and_checkpoint(writer, allow_vacuum=True)
    finally:
        if reader.in_transaction:
            reader.execute("ROLLBACK")
        reader.close()
        writer.close()


def test_p1_1_concurrent_confirmation_store_and_rag_no_sqlite_busy(tmp_path: Path) -> None:
    conf_db = str(tmp_path / "confirm_conc.db")
    store = PendingConfirmationStore(db_path=conf_db)

    # 1. 12 hilos guardando y consumiendo planes distintos concurrentemente -> 0 SQLITE_BUSY
    def _save_and_consume(idx: int) -> str:
        mid = f"m_conc_{idx}"
        ws = f"ws_conc_{idx % 3}"
        store.save_pending_plan(
            mission_id=mid,
            workspace_id=ws,
            user_id="u1",
            channel_id="api",
            message=f"msg {idx}",
            target_capability="execute_python",
            intent_type="ACTION_EXECUTION",
            parameters={"i": idx},
            metadata={},
            reason="ADR-002",
        )
        res = store.consume_and_verify(
            mission_id=mid,
            workspace_id=ws,
            approved=True,
            decided_by="approver",
            decided_reason="ok",
        )
        assert res is not None
        return res.status

    with ThreadPoolExecutor(max_workers=12) as pool:
        statuses = list(pool.map(_save_and_consume, range(24)))
    assert all(s == "APPROVED" for s in statuses)

    # 2. Carrera de 8 hilos sobre el MISMO (workspace_id, mission_id): exactamente 1 gana, 7 reciben ValueError
    store.save_pending_plan(
        mission_id="m_race_single",
        workspace_id="ws_race",
        user_id="u1",
        channel_id="api",
        message="race plan",
        target_capability="execute_python",
        intent_type="ACTION_EXECUTION",
        parameters={},
        metadata={},
        reason="race",
    )

    def _race_consume(idx: int) -> str:
        try:
            res = store.consume_and_verify(
                mission_id="m_race_single",
                workspace_id="ws_race",
                approved=True,
                decided_by=f"approver_{idx}",
                decided_reason="race",
            )
            return "WON" if res is not None else "NONE"
        except ValueError:
            return "ALREADY_CONSUMED"

    with ThreadPoolExecutor(max_workers=8) as pool:
        race_results = list(pool.map(_race_consume, range(8)))
    assert race_results.count("WON") == 1
    assert race_results.count("ALREADY_CONSUMED") == 7

    # 3. Concurrencia de ingesta/consulta en LocalRAGStore sin SQLITE_BUSY
    rag = LocalRAGStore(
        str(tmp_path / "rag_conc.db"),
        embedding_provider=DeterministicEmbeddingProvider(dimensions=128),
    )

    def _rag_worker(idx: int) -> int:
        rag.ingest_document(
            workspace_id="ws_rag_c",
            user_id=f"user_{idx % 4}",
            relative_path=f"doc_{idx}.md",
            content=f"# Doc {idx}\nContenido concurrente CONC_TOKEN_{idx} para WAL.\n",
            doc_format=DocumentFormat.MARKDOWN,
        )
        hits = rag.query_hybrid(
            workspace_id="ws_rag_c",
            user_id=f"user_{idx % 4}",
            query_text=f"CONC_TOKEN_{idx}",
            limit=2,
        )
        return len(hits)

    with ThreadPoolExecutor(max_workers=6) as pool:
        hit_counts = list(pool.map(_rag_worker, range(12)))
    assert all(c >= 1 for c in hit_counts)


# ==============================================================================
# P1-2: SQLiteSnapshotEngine thread-safe sin fuga de conexiones en hilos efímeros
# ==============================================================================


def test_p1_2_sqlite_snapshot_engine_multithreaded_no_handle_leak(tmp_path: Path) -> None:
    snap_db = str(tmp_path / "snapshots_p12.db")
    engine = SQLiteSnapshotEngine(snap_db)

    def _snap_worker(idx: int) -> str:
        s = engine.create_snapshot(
            runtime_id=f"rt_{idx % 5}",
            state_name="RUNNING",
            payload={"step": idx},
        )
        loaded = engine.get_snapshot(s.snapshot_id)
        assert loaded is not None and loaded.payload["step"] == idx
        latest = engine.get_latest_snapshot_by_runtime(f"rt_{idx % 5}")
        assert latest is not None
        return s.snapshot_id

    with ThreadPoolExecutor(max_workers=10) as pool:
        snap_ids = list(pool.map(_snap_worker, range(30)))

    assert len(set(snap_ids)) == 30
    # Cero conexiones retenidas de hilos efímeros
    assert len(engine._connections) == 0

    engine.close()
    with pytest.raises(RuntimeError, match="closed"):
        engine.create_snapshot("rt_x", "RUNNING", {})

    # En Windows confirma que no quedan file handles abiertos bloqueando el archivo
    os.remove(snap_db)
    assert not os.path.exists(snap_db)


# ==============================================================================
# P1-3: PersistentVectorProvider.save() atómico y purga de vector_memory_vec
# ==============================================================================


def test_p1_3_persistent_vector_provider_atomic_save_and_vec0_purge(tmp_path: Path) -> None:
    ws_id = f"ws_p13_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    db_path = str(tmp_path / "vec_p13.db")
    provider = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(dimensions=32),
        db_path=db_path,
    )
    try:
        # 1. Atomicity de save(): si _sync_fts falla, vector_memory debe hacer ROLLBACK completo
        orig_sync_fts = provider._sync_fts

        def _failing_fts(*_args, **_kwargs):
            raise sqlite3.OperationalError("Simulated FTS5 write failure")

        provider._sync_fts = _failing_fts  # type: ignore[method-assign]
        with pytest.raises(sqlite3.OperationalError, match="Simulated FTS5"):
            provider.save(
                MemoryItem(
                    memory_id="mem_atomic_fail",
                    workspace_id=ws_id,
                    memory_type=MemoryType.SEMANTIC,
                    content="No debe quedar huérfano tras fallo en FTS",
                    tags=(),
                    timestamp=time.time(),
                )
            )
        provider._sync_fts = orig_sync_fts  # type: ignore[method-assign]
        assert provider.get_by_id(ws_id, "mem_atomic_fail") is None

        # 2. Purga de vector_memory_vec en update_lifecycle(..., DELETED)
        item_ok = MemoryItem(
            memory_id="mem_vec_purge_01",
            workspace_id=ws_id,
            memory_type=MemoryType.SEMANTIC,
            content="Recuerdo indexado en vector_memory_vec que debe purgarse al borrar",
            tags=("p13",),
            timestamp=time.time(),
        )
        provider.save(item_ok)

        # Garantizar presencia de fila en vector_memory_vec (si sqlite-vec no está instalado, crear tabla compatible)
        conn = provider._get_conn()
        has_vec = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'vector_memory_vec'"
        ).fetchone()
        if not has_vec:
            conn.execute("CREATE TABLE vector_memory_vec (memory_id TEXT PRIMARY KEY, embedding BLOB)")
            conn.execute(
                "INSERT INTO vector_memory_vec (memory_id, embedding) VALUES (?, ?)",
                (item_ok.memory_id, sqlite3.Binary(b"\x00" * 16)),
            )
        before_cnt = int(
            conn.execute(
                "SELECT COUNT(*) FROM vector_memory_vec WHERE memory_id = ?",
                (item_ok.memory_id,),
            ).fetchone()[0]
        )
        assert before_cnt == 1

        # Ejecutar update_lifecycle(..., DELETED) -> purga vector_memory_vec y vector_memory_fts atómicamente
        provider.update_lifecycle(ws_id, item_ok.memory_id, LifecycleState.DELETED)
        after_vec_cnt = int(
            conn.execute(
                "SELECT COUNT(*) FROM vector_memory_vec WHERE memory_id = ?",
                (item_ok.memory_id,),
            ).fetchone()[0]
        )
        after_fts_cnt = int(
            conn.execute(
                "SELECT COUNT(*) FROM vector_memory_fts WHERE memory_id = ?",
                (item_ok.memory_id,),
            ).fetchone()[0]
        )
        assert after_vec_cnt == 0
        assert after_fts_cnt == 0
        assert provider.get_by_id(ws_id, item_ok.memory_id) is None
    finally:
        provider.close()
        WorkspaceRegistry.unregister(ws_id)


# ==============================================================================
# P1-4: BackupManager.restore_bundle allowlist, rollback parcial y HTTP 503
# ==============================================================================


def _seed_simple_db(db_path: Path, table_val: str) -> None:
    conn = open_sqlite(str(db_path), enable_wal=True)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        conn.execute("INSERT OR REPLACE INTO kv (k, v) VALUES ('state', ?)", (table_val,))
        conn.commit()
    finally:
        conn.close()


def _read_simple_db(db_path: Path) -> str:
    conn = open_sqlite(str(db_path))
    try:
        row = conn.execute("SELECT v FROM kv WHERE k = 'state'").fetchone()
        return str(row[0]) if row else ""
    finally:
        conn.close()


def test_p1_4_restore_bundle_rejects_unregistered_target_and_rolls_back_partial_failure(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    backup_dir = tmp_path / "backups"
    data_dir.mkdir(parents=True, exist_ok=True)

    main_db = data_dir / "jarvis.db"
    extra_db = data_dir / "vector.db"
    vault_file = data_dir / "oauth_vault.json"

    _seed_simple_db(main_db, "BACKUP_V1")
    _seed_simple_db(extra_db, "BACKUP_V1")
    vault_file.write_text(json.dumps({"k": "VAULT_V1"}), encoding="utf-8")

    bm = BackupManager(
        db_path=str(main_db),
        backup_dir=str(backup_dir),
        extra_db_paths={"vector": str(extra_db)},
        vault_path=str(vault_file),
    )
    bundle = bm.create_multi_db_bundle()
    bundle_dir = Path(bundle["path"])

    # 1. Rechazar ruta arbitraria inyectada en manifest.json (original_path fuera de rutas registradas)
    evil_target = tmp_path / "outside_arbitrary_overwrite.json"
    tampered_bundle = tmp_path / "evil_bundle"
    import shutil
    shutil.copytree(bundle_dir, tampered_bundle)
    manifest_path = tampered_bundle / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for entry in manifest["files"]:
        if entry["kind"] == "oauth_vault":
            entry["original_path"] = str(evil_target)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="Unregistered restore target"):
        bm.restore_bundle(str(tampered_bundle))
    assert not evil_target.exists()

    # 2. Fallo parcial en Fase 2 (2ª DB SQLite falla) -> rollback automático restaura vault y 1ª DB a estado vivo previo
    _seed_simple_db(main_db, "LIVE_V2")
    _seed_simple_db(extra_db, "LIVE_V2")
    vault_file.write_text(json.dumps({"k": "VAULT_V2"}), encoding="utf-8")

    orig_live_restore = bm._live_restore_sqlite
    call_counter = {"n": 0}

    def _fail_on_second_db(src_file: str, target_path: str) -> None:
        call_counter["n"] += 1
        if call_counter["n"] == 2:
            raise sqlite3.OperationalError("Simulated disk I/O error on 2nd SQLite DB")
        orig_live_restore(src_file, target_path)

    bm._live_restore_sqlite = _fail_on_second_db  # type: ignore[method-assign]
    try:
        with pytest.raises(sqlite3.OperationalError, match="Simulated disk I/O"):
            bm.restore_bundle(str(bundle_dir))
    finally:
        bm._live_restore_sqlite = orig_live_restore  # type: ignore[method-assign]

    # Verificar que TODO volvió íntegro a LIVE_V2 / VAULT_V2 (cero split-brain)
    assert _read_simple_db(main_db) == "LIVE_V2"
    assert _read_simple_db(extra_db) == "LIVE_V2"
    assert json.loads(vault_file.read_text(encoding="utf-8")) == {"k": "VAULT_V2"}

    # 3. Restore normal sin fallo sigue funcionando y regresa todo a BACKUP_V1 / VAULT_V1
    ok_report = bm.restore_bundle(str(bundle_dir))
    assert ok_report["integrity_ok"] is True
    assert _read_simple_db(main_db) == "BACKUP_V1"
    assert _read_simple_db(extra_db) == "BACKUP_V1"
    assert json.loads(vault_file.read_text(encoding="utf-8")) == {"k": "VAULT_V1"}


def test_p1_4_api_backup_restore_maps_storage_errors_to_503(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_id = f"ws_p14_api_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_BACKUP_DIR", str(tmp_path / "backups"))

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="mock",
        default_workspace_id=ws_id,
        db_path=str(data_dir / "jarvis.db"),
        vector_db_path=str(data_dir / "vector_memory.db"),
        telemetry_db_path=str(data_dir / "telemetry.db"),
    )
    container = DependencyContainer.build_default(cfg)
    bm = container.resolve("BackupManager")
    bundle = bm.create_multi_db_bundle()
    bundle_id = bundle["bundle_id"]

    session_mgr = container.resolve("SessionManager")
    admin_tok = session_mgr.create_session(
        UserIdentity(
            user_id="admin_p14",
            username="admin_p14",
            role=Role.ADMIN,
            permissions=["*"],
            metadata={"workspaces": [ws_id]},
        )
    )

    def _boom_sqlite(_bundle_path: str):
        raise sqlite3.OperationalError("database is locked during restore")

    orig_restore = bm.restore_bundle
    bm.restore_bundle = _boom_sqlite  # type: ignore[method-assign]

    orig_overrides = dict(gateway_api.app.dependency_overrides)
    gateway_api.app.dependency_overrides[gateway_api.get_container] = lambda: container
    try:
        client = TestClient(gateway_api.app, raise_server_exceptions=False)
        res = client.post(
            "/api/v1/system/backups/restore",
            json={"bundle_id": bundle_id},
            headers={"X-Workspace-ID": ws_id, "Authorization": f"Bearer {admin_tok}"},
        )
        assert res.status_code == 503
    finally:
        bm.restore_bundle = orig_restore  # type: ignore[method-assign]
        gateway_api.app.dependency_overrides.clear()
        gateway_api.app.dependency_overrides.update(orig_overrides)
        container.resolve("EventStore").close()
        WorkspaceRegistry.unregister(ws_id)
