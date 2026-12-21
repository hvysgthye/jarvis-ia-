"""
Pruebas de cierre de producción 24/7 (Track A):
1. Persistencia SQLite WAL de WhatsAppChannelAdapter (política + cola Copiloto) y bóveda OAuth tras reinicio completo de DependencyContainer.
2. Arranque/detención idempotente de ProactiveOmnichannelMonitor y BackupManager + sondas profundas CallableProbeHealthChecker en RuntimeEngine.
3. Respaldo online SQLite, listado, detección de corrupción, BackupManager.restore_sqlite y CLI `jarvis backup --restore`.
4. Endpoints RBAC (JARVIS_AUTH_ENABLED=true): 401 sin token, 403 workspace/permisos insuficientes, 200 operador/admin para monitor, backups y /api/v1/system/health/deep.
"""

import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Dict

from fastapi.testclient import TestClient

from jarvis.__main__ import main as cli_main
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, get_container
from jarvis.gateway.proactive_monitor import ProactiveOmnichannelMonitor
from jarvis.gateway.whatsapp_adapter import WhatsAppInboundMessageRequest
from jarvis.persistence.backup import BackupManager
from jarvis.runtime.engine import RuntimeEngine
from jarvis.security.contracts import Role, UserIdentity


def _make_real_config(tmp_path: Path, prefix: str = "prod247") -> SystemConfiguration:
    return SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=str(tmp_path / f"{prefix}_jarvis.db"),
        vector_db_path=str(tmp_path / f"{prefix}_vector.db"),
        telemetry_db_path=str(tmp_path / f"{prefix}_telemetry.db"),
    )


def test_whatsapp_policy_pending_and_oauth_persist_across_container_restarts(tmp_path, monkeypatch):
    """Gate 1: Política WhatsApp, cola pendiente Copiloto y OAuth Vault sobreviven reinicios completos."""
    monkeypatch.setenv("JARVIS_WA_OWNER_PHONE", "5215510000001")
    monkeypatch.setenv("JARVIS_WA_WHITELIST", "5215510000002")
    monkeypatch.delenv("JARVIS_SECRET_MASTER_KEY", raising=False)

    ws_id = f"ws_wa_persist_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    cfg = _make_real_config(tmp_path, "wa_persist")

    c1 = DependencyContainer.build_default(cfg)
    try:
        wa1 = c1.resolve("WhatsAppChannelAdapter")
        assert wa1.get_policy_state().owner_phone == "5215510000001"

        # Verificar journal_mode=WAL en SQLite
        with sqlite3.connect(cfg.db_path) as check_conn:
            mode = check_conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert str(mode).lower() == "wal"

        # Actualizar política (debe ganar sobre env tras reinicio) y crear borrador Copiloto
        updated = wa1.update_policy(
            owner_phone="5215599998888",
            whitelist_phones=["5215577776666"],
            copilot_default=True,
            knowledge_workspace_id=ws_id,
        )
        assert updated.owner_phone == "5215599998888"

        inbound = wa1.process_inbound(
            WhatsAppInboundMessageRequest(
                sender_phone="5215544443333",
                sender_name="Cliente Nuevo",
                text="Necesito cotización de licencia anual.",
                workspace_id=ws_id,
            ),
            auto_send=False,
        )
        assert inbound.handled_action == "COPILOT_DRAFT_CREATED"
        draft_id = inbound.pending_item_id
        assert draft_id is not None
        assert len(wa1.list_pending()) == 1

        # Guardar secreto OAuth en bóveda cifrada
        vault1 = c1.resolve("SecretVault")
        vault1.set_secret("GOOGLE_ACCESS_TOKEN", "ya29.persisted-across-restart")
        vault1.set_secret("GOOGLE_CONNECTED_EMAIL", "ops@jarvis.ai")
    finally:
        c1.shutdown_resources()

    # Reinicio completo con env distinto/vacío: SQLite debe ganar sobre env
    monkeypatch.setenv("JARVIS_WA_OWNER_PHONE", "5215500000000")
    monkeypatch.delenv("JARVIS_WA_WHITELIST", raising=False)

    c2 = DependencyContainer.build_default(cfg)
    try:
        wa2 = c2.resolve("WhatsAppChannelAdapter")
        pol2 = wa2.get_policy_state()
        assert pol2.owner_phone == "5215599998888"
        assert pol2.whitelist_phones == ("5215577776666",)
        assert pol2.copilot_default is True
        assert pol2.knowledge_workspace_id == ws_id

        pending2 = wa2.list_pending()
        assert len(pending2) == 1
        assert pending2[0].item_id == draft_id
        assert pending2[0].recipient_phone == "5215544443333"

        oauth2 = c2.resolve("GoogleOAuthManager")
        st2 = oauth2.get_status()
        assert st2["auth_source"] == "oauth_vault"
        assert st2["connected_email"] == "ops@jarvis.ai"

        # Aprobar borrador y comprobar persistencia de transición de estado
        decision = wa2.decide_pending(draft_id, approved=True, auto_send=False)
        assert decision is not None
        assert decision.handled_action == "COPILOT_DRAFT_APPROVED"
        assert wa2.list_pending() == []
    finally:
        c2.shutdown_resources()

    c3 = DependencyContainer.build_default(cfg)
    try:
        wa3 = c3.resolve("WhatsAppChannelAdapter")
        assert wa3.list_pending() == []
    finally:
        c3.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_idempotent_monitor_and_backup_scheduler_and_runtime_deep_probes(tmp_path):
    """Gate 2: Arranque/detención idempotente de hilos en background y sondas I/O en RuntimeEngine."""
    cfg = _make_real_config(tmp_path, "idempotent")
    bm = BackupManager(db_path=cfg.db_path, backup_dir=str(tmp_path / "baks"), max_backups=3)
    monitor = ProactiveOmnichannelMonitor(interval_seconds=60.0)

    try:
        bm.start_periodic_backups(interval_seconds=60.0)
        t_bm_1 = bm._thread
        count_after_bm_1 = threading.active_count()
        bm.start_periodic_backups(interval_seconds=60.0)
        assert bm._thread is t_bm_1
        assert threading.active_count() == count_after_bm_1
        assert bm.get_scheduler_status()["running"] is True
        bm.stop_periodic_backups()
        assert bm.get_scheduler_status()["running"] is False
        assert t_bm_1 is not None and not t_bm_1.is_alive()

        monitor.start()
        t_mon_1 = monitor._thread
        count_after_mon_1 = threading.active_count()
        monitor.start()
        assert monitor._thread is t_mon_1
        assert threading.active_count() == count_after_mon_1
        assert monitor.get_status()["running"] is True
        monitor.stop()
        assert monitor.get_status()["running"] is False
        assert t_mon_1 is not None and not t_mon_1.is_alive()
    finally:
        bm.close()
        monitor.close()

    container = DependencyContainer.build_default(cfg)
    runtime = RuntimeEngine(container=container)
    runtime.bootstrap_and_start()
    try:
        report = runtime.generate_report()
        for probe_id in ("EventStoreSQLite", "MemoryEngineStorage", "ModelRouterProbe", "MCPRegistryProbe"):
            assert probe_id in report.health_map
            ch = report.health_map[probe_id]
            assert ch.details.get("check_mode") == "deep_io_probe"
            assert isinstance(ch.details.get("latency_ms"), float)
    finally:
        runtime.shutdown()


def test_sqlite_backup_corruption_restore_and_cli(tmp_path, capsys):
    """Gate 3: Respaldo online SQLite, corrupción, restore_sqlite y CLI `jarvis backup --restore`."""
    ws_id = f"ws_bak_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    cfg = _make_real_config(tmp_path, "backup_restore")
    backup_dir = tmp_path / "backups"

    c1 = DependencyContainer.build_default(cfg)
    try:
        wa = c1.resolve("WhatsAppChannelAdapter")
        wa.update_policy(owner_phone="5215588887777", whitelist_phones=["5215566665555"])
        bm: BackupManager = c1.resolve("BackupManager")
        bak_path = bm.backup_sqlite(backup_dir=str(backup_dir))
        assert bm.verify_sqlite_integrity(bak_path) is True

        listed = bm.list_sqlite_backups(backup_dir=str(backup_dir))
        assert len(listed) == 1
        assert listed[0]["filename"] == Path(bak_path).name
        assert listed[0]["integrity_ok"] is True
    finally:
        c1.shutdown_resources()

    # Corromper físicamente la base de datos activa
    Path(cfg.db_path).write_bytes(b"CORRUPTED_NON_SQLITE_BYTES" * 32)
    assert BackupManager.verify_sqlite_integrity(cfg.db_path) is False

    # Restaurar mediante método de BackupManager
    bm_restore = BackupManager(db_path=cfg.db_path, backup_dir=str(backup_dir))
    bm_restore.restore_sqlite(bak_path, cfg.db_path)
    assert BackupManager.verify_sqlite_integrity(cfg.db_path) is True

    # Verificar restauración también vía CLI `jarvis backup --restore` sobre nueva ruta
    cli_target_db = str(tmp_path / "cli_restored.db")
    Path(cli_target_db).write_bytes(b"BROKEN_HEADER")
    rc = cli_main(["backup", "--restore", bak_path, "--db-path", cli_target_db])
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["integrity_ok"] is True
    assert cli_out["target_db"] == cli_target_db

    restored_cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=cli_target_db,
        vector_db_path=cfg.vector_db_path,
        telemetry_db_path=cfg.telemetry_db_path,
    )
    c2 = DependencyContainer.build_default(restored_cfg)
    try:
        wa_restored = c2.resolve("WhatsAppChannelAdapter")
        pol = wa_restored.get_policy_state()
        assert pol.owner_phone == "5215588887777"
        assert pol.whitelist_phones == ("5215566665555",)
    finally:
        c2.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_production_gateway_endpoints_rbac_and_deep_health(tmp_path, monkeypatch):
    """Gate 4: RBAC estricto (401/403/200) en monitor, backups y /api/v1/system/health/deep."""
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    ws_allowed = f"ws_247_ok_{uuid.uuid4().hex[:6]}"
    ws_other = f"ws_247_other_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_allowed)
    WorkspaceRegistry.register(ws_other)

    cfg = _make_real_config(tmp_path, "gateway_rbac")
    container = DependencyContainer.build_default(cfg)
    sess_mgr = container.resolve("SessionManager")

    admin_tok = sess_mgr.create_session(
        UserIdentity(
            user_id="usr_admin_247",
            username="admin247",
            role=Role.ADMIN,
            permissions=["read", "write", "execute", "approve", "audit", "admin"],
            metadata={"workspaces": [ws_allowed]},
        )
    )
    operator_tok = sess_mgr.create_session(
        UserIdentity(
            user_id="usr_op_247",
            username="op247",
            role=Role.OPERATOR,
            permissions=["read", "write", "execute"],
            metadata={"workspaces": [ws_allowed]},
        )
    )
    guest_tok = sess_mgr.create_session(
        UserIdentity(
            user_id="usr_guest_247",
            username="guest247",
            role=Role.GUEST,
            permissions=["read"],
            metadata={"workspaces": [ws_allowed]},
        )
    )

    admin_headers: Dict[str, str] = {
        "Authorization": f"Bearer {admin_tok}",
        "X-Workspace-ID": ws_allowed,
    }
    op_headers: Dict[str, str] = {
        "Authorization": f"Bearer {operator_tok}",
        "X-Workspace-ID": ws_allowed,
    }
    guest_headers: Dict[str, str] = {
        "Authorization": f"Bearer {guest_tok}",
        "X-Workspace-ID": ws_allowed,
    }

    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            # 401 sin token
            assert client.post("/api/v1/integrations/omnicanal/monitor/start", headers={"X-Workspace-ID": ws_allowed}).status_code == 401
            assert client.get("/api/v1/system/backups", headers={"X-Workspace-ID": ws_allowed}).status_code == 401
            assert client.post("/api/v1/system/backups", headers={"X-Workspace-ID": ws_allowed}).status_code == 401
            assert client.get("/api/v1/system/health/deep", headers={"X-Workspace-ID": ws_allowed}).status_code == 401

            # 403 workspace no autorizado para el operador
            assert client.get(
                "/api/v1/system/health/deep",
                headers={"Authorization": f"Bearer {operator_tok}", "X-Workspace-ID": ws_other},
            ).status_code == 403

            # 403 permiso admin insuficiente para guest y operator en endpoints globales (P1-5)
            assert client.post("/api/v1/integrations/omnicanal/monitor/start", headers=guest_headers).status_code == 403
            assert client.post("/api/v1/system/backups", headers=guest_headers).status_code == 403
            assert client.post("/api/v1/integrations/omnicanal/monitor/start", headers=op_headers).status_code == 403
            assert client.get("/api/v1/system/backups", headers=op_headers).status_code == 403
            assert client.post("/api/v1/system/backups", headers=op_headers).status_code == 403

            # 200 monitor start/stop (admin)
            r_start = client.post("/api/v1/integrations/omnicanal/monitor/start", headers=admin_headers)
            assert r_start.status_code == 200
            assert r_start.json()["running"] is True
            assert r_start.json()["action"] == "start"

            r_stop = client.post("/api/v1/integrations/omnicanal/monitor/stop", headers=admin_headers)
            assert r_stop.status_code == 200
            assert r_stop.json()["running"] is False
            assert r_stop.json()["action"] == "stop"

            # 200 backups create & list (admin)
            r_bak_create = client.post("/api/v1/system/backups", headers=admin_headers)
            assert r_bak_create.status_code == 200
            bak_body = r_bak_create.json()
            assert bak_body["integrity_ok"] is True
            assert any(b["filename"] == bak_body["backup_file"] for b in bak_body["backups"])

            r_bak_list = client.get("/api/v1/system/backups", headers=admin_headers)
            assert r_bak_list.status_code == 200
            assert len(r_bak_list.json()["backups"]) >= 1
            assert "scheduler" in r_bak_list.json()

            # 200 deep health probes
            r_deep = client.get("/api/v1/system/health/deep", headers=op_headers)
            assert r_deep.status_code == 200
            deep_body = r_deep.json()
            assert deep_body["workspace_id"] == ws_allowed
            assert deep_body["status"] in ("healthy", "degraded")
            probe_map = {p["component"]: p for p in deep_body["probes"]}
            expected_components = {
                "EventStore",
                "MemoryEngine",
                "CoreEngine",
                "SystemEventBus",
                "ModelRouter",
                "MCPRegistry",
                "BackupManager",
                "ProactiveOmnichannelMonitor",
            }
            assert expected_components.issubset(set(probe_map.keys()))
            for comp in expected_components:
                assert isinstance(probe_map[comp]["latency_ms"], float)
                assert probe_map[comp]["status"] in ("healthy", "degraded", "unhealthy")
                assert isinstance(probe_map[comp]["details"], dict)
    finally:
        app.dependency_overrides.clear()
        if hasattr(app.state, "container"):
            delattr(app.state, "container")
        container.shutdown_resources()
        WorkspaceRegistry.unregister(ws_allowed)
        WorkspaceRegistry.unregister(ws_other)


def test_interactive_login_session_survives_container_restart_while_bootstrap_token_rotates(tmp_path, monkeypatch):
    """Gate 1 + Gate 4: Sesión interactiva `/api/v1/auth/login` sobrevive reinicio aunque rote `JARVIS_API_TOKEN`."""
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_API_TOKEN", "bootstrap_token_v1_secret_123456")
    monkeypatch.setenv("JARVIS_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("JARVIS_ADMIN_PASSWORD", "StrongPassword!2026")
    ws_id = f"ws_sess_{uuid.uuid4().hex[:6]}"
    monkeypatch.setenv("JARVIS_AUTHORIZED_WORKSPACES", ws_id)

    cfg = _make_real_config(tmp_path, "login_restart")
    c1 = DependencyContainer.build_default(cfg)
    app.dependency_overrides[get_container] = lambda: c1
    try:
        with TestClient(app) as client:
            r_login = client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": "StrongPassword!2026"},
            )
            assert r_login.status_code == 200
            interactive_token = r_login.json()["access_token"]
            assert interactive_token.startswith("sess_")

            r_ok_1 = client.get(
                "/api/v1/system/backups",
                headers={"Authorization": f"Bearer {interactive_token}", "X-Workspace-ID": ws_id},
            )
            assert r_ok_1.status_code == 200
    finally:
        app.dependency_overrides.clear()
        if hasattr(app.state, "container"):
            delattr(app.state, "container")
        c1.shutdown_resources()

    # Reiniciar contenedor rotando JARVIS_API_TOKEN sobre la misma DB SQLite
    monkeypatch.setenv("JARVIS_API_TOKEN", "bootstrap_token_v2_rotated_654321")
    c2 = DependencyContainer.build_default(cfg)
    app.dependency_overrides[get_container] = lambda: c2
    try:
        with TestClient(app) as client:
            r_old_boot = client.get(
                "/api/v1/system/backups",
                headers={"Authorization": "Bearer bootstrap_token_v1_secret_123456", "X-Workspace-ID": ws_id},
            )
            assert r_old_boot.status_code == 401

            r_new_boot = client.get(
                "/api/v1/system/backups",
                headers={"Authorization": "Bearer bootstrap_token_v2_rotated_654321", "X-Workspace-ID": ws_id},
            )
            assert r_new_boot.status_code == 200

            r_persist = client.get(
                "/api/v1/system/backups",
                headers={"Authorization": f"Bearer {interactive_token}", "X-Workspace-ID": ws_id},
            )
            assert r_persist.status_code == 200
    finally:
        app.dependency_overrides.clear()
        if hasattr(app.state, "container"):
            delattr(app.state, "container")
        c2.shutdown_resources()
        WorkspaceRegistry.unregister(ws_id)


def test_database_registry_unified_paths_and_backup_manager_covers_all_10_sqlite_dbs(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """ARCH-03: DatabaseRegistry unifica las 10 DBs SQLite y BackupManager respalda/restaura todas en manifest.json."""
    import os
    from jarvis.bootstrap.configuration import DatabaseRegistry
    from jarvis.events.persistent_event_store import PersistentEventStore
    from jarvis.mcp.local_server import resolve_local_mcp_vector_db
    from jarvis.memory.store import CognitiveMemoryStore
    from jarvis.persistence.database_registry import CANONICAL_DB_ENV_VARS, CANONICAL_DB_FILENAMES

    # 1. Defaults canónicos consistentes en configuration.py, local_server.py, PersistentEventStore y CognitiveMemoryStore
    for env_var in (*CANONICAL_DB_ENV_VARS.values(), "JARVIS_DATA_DIR"):
        monkeypatch.delenv(env_var, raising=False)

    cfg_default = SystemConfiguration.from_env()
    reg_default = cfg_default.database_registry
    assert set(reg_default.as_dict().keys()) == set(CANONICAL_DB_FILENAMES.keys())
    assert len(reg_default.as_dict()) == 10
    for name, fname in CANONICAL_DB_FILENAMES.items():
        assert reg_default.as_dict()[name] == f"data/{fname}"

    import inspect

    assert inspect.signature(PersistentEventStore.__init__).parameters["db_path"].default == "data/jarvis_events.db"
    assert (
        inspect.signature(CognitiveMemoryStore.__init__).parameters["db_path"].default
        == "data/jarvis_cognitive_memory.db"
    )

    fake_repo = tmp_path / "repo_fake"
    mcp_vec = resolve_local_mcp_vector_db(fake_repo)
    assert os.path.normpath(mcp_vec) == os.path.normpath(str(fake_repo / "data" / "jarvis_vectors.db"))

    # 2. BackupManager conectado vía DependencyContainer respalda las 10 DBs activas sin mezclar raíz con data/
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(data_dir))
    monkeypatch.setenv("JARVIS_INFRA_MODE", "real")
    monkeypatch.setenv("JARVIS_LLM_PROVIDER", "mock")

    cfg_real = SystemConfiguration.from_env()
    reg_real = cfg_real.database_registry
    assert isinstance(reg_real, DatabaseRegistry)
    for name, db_path in reg_real.as_dict().items():
        assert os.path.dirname(os.path.abspath(db_path)) == os.path.abspath(str(data_dir))
        with sqlite3.connect(db_path) as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS sentinel (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            conn.execute("INSERT OR REPLACE INTO sentinel (k, v) VALUES ('state', ?)", (f"V1_{name}",))
            conn.commit()

    container = DependencyContainer.build_default(cfg_real)
    try:
        bm: BackupManager = container.resolve("BackupManager")
        bundle = bm.create_multi_db_bundle(backup_dir=str(tmp_path / "backups"))
        assert bundle["integrity_ok"] is True

        manifest_path = Path(bundle["path"]) / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        sqlite_entries = [e for e in manifest["files"] if e["kind"] == "sqlite_db"]
        manifest_labels = {e["label"] for e in sqlite_entries}

        assert manifest_labels == set(CANONICAL_DB_FILENAMES.keys())
        assert len(sqlite_entries) == 10
        expected_dir = os.path.normcase(os.path.normpath(os.path.abspath(str(data_dir))))
        for entry in sqlite_entries:
            orig_norm = os.path.normpath(os.path.abspath(entry["original_path"]))
            assert entry["original_path"] == orig_norm
            assert os.path.normcase(os.path.dirname(orig_norm)) == expected_dir

        # Mutar las 10 DBs y verificar restauración completa desde el bundle
        for name, db_path in reg_real.as_dict().items():
            with sqlite3.connect(db_path) as conn:
                conn.execute("UPDATE sentinel SET v = ? WHERE k = 'state'", (f"MUTATED_{name}",))
                conn.commit()

        restored = bm.restore_bundle(bundle["path"])
        assert restored["integrity_ok"] is True
        assert restored["restored_count"] >= 10
        for name, db_path in reg_real.as_dict().items():
            with sqlite3.connect(db_path) as conn:
                val = conn.execute("SELECT v FROM sentinel WHERE k = 'state'").fetchone()[0]
                assert val == f"V1_{name}"
    finally:
        container.shutdown_resources()
        WorkspaceRegistry.configure_persistence(None)
