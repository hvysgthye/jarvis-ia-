import json
import os
import sqlite3
import time

from fastapi.testclient import TestClient

from jarvis.__main__ import main as cli_main
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.contracts import SystemEvent
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, get_container
from jarvis.observability.contracts import LogLevel
from jarvis.observability.logger import EnterpriseLogger, SQLiteLogger
from jarvis.observability.metrics import MetricsEngine
from jarvis.persistence.backup import BackupManager
from jarvis.runtime.contracts import ComponentHealth, HealthStatus
from jarvis.runtime.supervisor import SystemSupervisor
from jarvis.security.contracts import Role, UserIdentity


def test_observability_secret_redaction_and_json_stdout(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JARVIS_LOG_JSON", "true")
    logger = EnterpriseLogger(min_level=LogLevel.INFO)
    logger.log(
        LogLevel.INFO,
        "Auth Bearer eyJhbGciOiJIUzI1NiJ9.abc123 key=AIzaSyDummyGoogleKey1234567890 GEMINI_API_KEY=supersecretval",
        extra={"api_key": "raw_secret", "token": "tok_secret", "note": "Bearer another_tok"},
    )
    entries = logger.get_logs()
    assert len(entries) == 1
    msg = entries[0].message
    assert "eyJhbGciOi" not in msg
    assert "AIzaSyDummy" not in msg
    assert "supersecretval" not in msg
    assert "[REDACTED]" in msg
    assert entries[0].extra["api_key"] == "[REDACTED]"
    assert entries[0].extra["token"] == "[REDACTED]"
    assert "another_tok" not in entries[0].extra["note"]

    captured = capsys.readouterr().out.strip()
    parsed = json.loads(captured.splitlines()[-1])
    assert parsed["level"] == "INFO"
    assert "supersecretval" not in parsed["message"]

    db_file = str(tmp_path / "tel.db")
    sq_logger = SQLiteLogger(db_path=db_file)
    try:
        sq_logger.log(LogLevel.WARNING, "GEMINI_API_KEY=secret_in_sqlite", extra={"secret": "xyz"})
    finally:
        sq_logger.shutdown()

    conn = sqlite3.connect(db_file)
    try:
        row = conn.execute("SELECT message, extra FROM system_logs").fetchone()
        assert row is not None
        assert "secret_in_sqlite" not in row[0]
        assert "xyz" not in row[1]
    finally:
        conn.close()


def test_prometheus_export_and_gateway_sre_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_METRICS_PUBLIC", "false")

    metrics = MetricsEngine()
    metrics.record_metric("jarvis.missions.latency", 42.5, unit="ms", tags={"workspace": "ws_sre"})
    prom_text = metrics.export_prometheus()
    assert "# TYPE jarvis_missions_latency gauge" in prom_text
    assert 'jarvis_missions_latency{workspace="ws_sre"} 42.5' in prom_text

    WorkspaceRegistry.register("ws_sre_a")
    WorkspaceRegistry.register("ws_sre_b")
    cfg = SystemConfiguration(
        infrastructure_mode="real",
        db_path=str(tmp_path / "events.db"),
        vector_db_path=str(tmp_path / "vector.db"),
        telemetry_db_path=str(tmp_path / "tel.db"),
    )
    container = DependencyContainer.build_default(config=cfg)
    bus = container.resolve("SystemEventBus")
    core = container.resolve("CoreEngine")
    session_mgr = container.resolve("SessionManager")
    identity_a = UserIdentity(
        user_id="user_a",
        username="user_a",
        role=Role.OPERATOR,
        permissions=["read", "execute"],
        metadata={"workspace_id": "ws_sre_a", "workspaces": ["ws_sre_a"]},
    )
    token_a = session_mgr.create_session(identity_a)
    auditor_tok = session_mgr.create_session(
        UserIdentity(
            user_id="auditor_sre",
            username="auditor_sre",
            role=Role.AUDITOR,
            permissions=["read", "audit"],
            metadata={"workspace_id": "ws_sre_a", "workspaces": ["ws_sre_a"]},
        )
    )

    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            live = client.get("/healthz")
            assert live.status_code == 200
            assert live.json()["status"] == "ok"

            ready = client.get("/readyz")
            assert ready.status_code == 200
            assert ready.json()["status"] == "ready"
            assert ready.json()["core_state"] == "READY"

            unauth_metrics = client.get("/metrics")
            assert unauth_metrics.status_code == 401

            # P1-5: /metrics expone métricas globales -> exige permiso audit/admin
            op_metrics = client.get("/metrics", headers={"Authorization": f"Bearer {token_a}"})
            assert op_metrics.status_code == 403

            auth_metrics = client.get("/metrics", headers={"Authorization": f"Bearer {auditor_tok}"})
            assert auth_metrics.status_code == 200
            assert "jarvis_core_ready 1.0" in auth_metrics.text
            assert "jarvis_eventbus_running 1.0" in auth_metrics.text

            store = container.resolve("EventStore")
            store.append(
                SystemEvent(
                    event_id="evt_a1",
                    timestamp=time.time(),
                    correlation_id="MISSION_A",
                    causation_id="MISSION_A",
                    aggregate_id="gateway",
                    aggregate_type="GatewayAPI",
                    event_type="MissionReceived",
                    payload={"intent": "Audit ws_sre_a"},
                    metadata={},
                    workspace_id="ws_sre_a",
                )
            )
            store.append(
                SystemEvent(
                    event_id="evt_b1",
                    timestamp=time.time(),
                    correlation_id="MISSION_B",
                    causation_id="MISSION_B",
                    aggregate_id="gateway",
                    aggregate_type="GatewayAPI",
                    event_type="MissionReceived",
                    payload={"intent": "Secret ws_sre_b"},
                    metadata={},
                    workspace_id="ws_sre_b",
                )
            )

            missions_resp = client.get(
                "/api/v1/missions",
                headers={"Authorization": f"Bearer {token_a}", "X-Workspace-ID": "ws_sre_a"},
            )
            assert missions_resp.status_code == 200
            ids = [m["mission_id"] for m in missions_resp.json()["missions"]]
            assert "MISSION_A" in ids
            assert "MISSION_B" not in ids

            cross_resp = client.get(
                "/api/v1/missions",
                headers={"Authorization": f"Bearer {token_a}", "X-Workspace-ID": "ws_sre_b"},
            )
            assert cross_resp.status_code == 403

            status_resp = client.get(
                "/api/v1/system/status",
                headers={"Authorization": f"Bearer {token_a}", "X-Workspace-ID": "ws_sre_a"},
            )
            assert status_resp.status_code == 200
            sys_body = status_resp.json()
            assert sys_body["core_state"] == "READY"
            assert sys_body["llm"]["router_active"] is True

            core.shutdown()
            not_ready = client.get("/readyz")
            assert not_ready.status_code == 503
    finally:
        app.dependency_overrides.clear()
        if bus.is_running:
            bus.stop()
        container.resolve("EventStore").close()


def test_backup_manager_online_sqlite_restore_and_retention(tmp_path):
    src_db = str(tmp_path / "jarvis_main.db")
    backup_dir = str(tmp_path / "backups")
    restored_db = str(tmp_path / "restored.db")

    conn = sqlite3.connect(src_db)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, label TEXT NOT NULL)")
        conn.execute("INSERT INTO items (label) VALUES ('checkpoint_one')")
        conn.commit()
    finally:
        conn.close()

    mgr = BackupManager(db_path=src_db, backup_dir=backup_dir, max_backups=2)
    b1 = mgr.backup_sqlite()
    b2 = mgr.backup_sqlite()
    b3 = mgr.backup_sqlite()

    assert os.path.exists(b3)
    assert mgr.verify_sqlite_integrity(b3) is True
    retained = [f for f in os.listdir(backup_dir) if f.endswith(".db")]
    assert len(retained) == 2
    assert not os.path.exists(b1)
    assert os.path.exists(b2)

    mgr.restore_sqlite(b3, restored_db)
    assert mgr.verify_sqlite_integrity(restored_db) is True
    rconn = sqlite3.connect(restored_db)
    try:
        rows = rconn.execute("SELECT label FROM items").fetchall()
        assert rows == [("checkpoint_one",)]
    finally:
        rconn.close()


def test_system_supervisor_watchdog_detects_unhealthy_and_stops():
    class FlakyChecker:
        component_id = "DemoSubsystem"

        def check_health(self) -> ComponentHealth:
            return ComponentHealth(
                component_id="DemoSubsystem",
                status=HealthStatus.UNHEALTHY,
                details={"reason": "synthetic probe failure"},
                timestamp=time.time(),
            )

    supervisor = SystemSupervisor()
    supervisor.register_checker(FlakyChecker())
    seen = []
    supervisor.start_watchdog(interval_seconds=0.05, on_unhealthy=lambda cid, h: seen.append((cid, h.status)))
    try:
        deadline = time.time() + 1.0
        while not seen and time.time() < deadline:
            time.sleep(0.02)
        assert supervisor.watchdog_running is True
        assert supervisor.critical_errors_count >= 1
        assert seen[0][0] == "DemoSubsystem"
    finally:
        supervisor.stop_watchdog()

    assert supervisor.watchdog_running is False


def test_cli_health_mission_and_backup_subcommands(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JARVIS_INFRA_MODE", "mock")
    monkeypatch.setenv("JARVIS_LLM_PROVIDER", "mock")
    db_path = str(tmp_path / "cli_events.db")
    bak_dir = str(tmp_path / "cli_backups")

    rc_health = cli_main(["health", "--json"])
    assert rc_health == 0
    health_payload = json.loads(capsys.readouterr().out)
    assert health_payload["global_status"] == "RUNNING"
    assert health_payload["degraded_components"] == []

    rc_mission = cli_main(
        ["mission", "--workspace", "ws_cli", "--intent", "Resumen rápido de estado", "--db-path", db_path, "--json"]
    )
    assert rc_mission == 0
    mission_payload = json.loads(capsys.readouterr().out)
    assert mission_payload["status"] == "SUCCESS"
    assert mission_payload["text_output"]

    rc_backup = cli_main(["backup", "--db-path", db_path, "--out-dir", bak_dir, "--max-backups", "3"])
    assert rc_backup == 0
    bak_payload = json.loads(capsys.readouterr().out)
    assert bak_payload["integrity_ok"] is True
    assert os.path.exists(bak_payload["backup_file"])

    rc_verify = cli_main(["backup", "--verify", bak_payload["backup_file"]])
    assert rc_verify == 0
    verify_payload = json.loads(capsys.readouterr().out)
    assert verify_payload["integrity_ok"] is True


def test_cli_token_and_workspace_bootstrap_end_to_end(tmp_path, monkeypatch, capsys):
    db_path = str(tmp_path / "shared_auth.db")
    assert cli_main(["workspace", "add", "ws_prod_e2e", "--db-path", db_path, "--json"]) == 0
    ws_add_out = json.loads(capsys.readouterr().out)
    assert ws_add_out["workspace_id"] == "ws_prod_e2e"

    assert cli_main(["workspace", "list", "--db-path", db_path, "--json"]) == 0
    ws_list_out = json.loads(capsys.readouterr().out)
    assert "ws_prod_e2e" in ws_list_out["workspaces"]

    assert (
        cli_main(
            [
                "token",
                "create",
                "--user",
                "ops_user",
                "--role",
                "OPERATOR",
                "--workspaces",
                "ws_prod_e2e",
                "--db-path",
                db_path,
                "--json",
            ]
        )
        == 0
    )
    tok_out = json.loads(capsys.readouterr().out)
    minted_token = tok_out["token"]
    assert minted_token.startswith("sess_")

    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_INFRA_MODE", "real")
    monkeypatch.setenv("JARVIS_LLM_PROVIDER", "mock")
    cfg = SystemConfiguration(
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=db_path,
        vector_db_path=str(tmp_path / "vec.db"),
        telemetry_db_path=str(tmp_path / "tel.db"),
    )
    container = DependencyContainer.build_default(config=cfg)
    bus = container.resolve("SystemEventBus")
    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            headers = {"Authorization": f"Bearer {minted_token}", "X-Workspace-ID": "ws_prod_e2e"}
            post_resp = client.post("/api/v1/missions", json={"intent": "Audit health"}, headers=headers)
            assert post_resp.status_code == 202
            missions_resp = client.get("/api/v1/missions", headers=headers)
            assert missions_resp.status_code == 200
            status_resp = client.get("/api/v1/system/status", headers=headers)
            assert status_resp.status_code == 200
    finally:
        app.dependency_overrides.clear()
        if bus.is_running:
            bus.stop()
        container.resolve("EventStore").close()


def test_gateway_login_bootstrap_token_and_workspace_admin_endpoints(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_API_TOKEN", "bootstrap_admin_secret_token_999")
    monkeypatch.setenv("JARVIS_ADMIN_USERNAME", "root_ops")
    monkeypatch.setenv("JARVIS_ADMIN_PASSWORD", "StrongPassword!123")
    monkeypatch.setenv("JARVIS_AUTHORIZED_WORKSPACES", "ws_boot_1")

    cfg = SystemConfiguration(
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=str(tmp_path / "admin_events.db"),
        vector_db_path=str(tmp_path / "admin_vec.db"),
        telemetry_db_path=str(tmp_path / "admin_tel.db"),
    )
    container = DependencyContainer.build_default(config=cfg)
    bus = container.resolve("SystemEventBus")
    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            bad_login = client.post("/api/v1/auth/login", json={"username": "root_ops", "password": "wrong"})
            assert bad_login.status_code == 401

            good_login = client.post(
                "/api/v1/auth/login",
                json={"username": "root_ops", "password": "StrongPassword!123"},
            )
            assert good_login.status_code == 200
            access_token = good_login.json()["access_token"]
            assert access_token.startswith("sess_")

            boot_headers = {"Authorization": "Bearer bootstrap_admin_secret_token_999"}
            reserved = client.post("/api/v1/workspaces", json={"workspace_id": "system"}, headers=boot_headers)
            assert reserved.status_code == 403

            created = client.post("/api/v1/workspaces", json={"workspace_id": "ws_boot_2"}, headers=boot_headers)
            assert created.status_code == 201
            assert created.json()["workspace_id"] == "ws_boot_2"

            listed = client.get("/api/v1/workspaces", headers={"Authorization": f"Bearer {access_token}"})
            assert listed.status_code == 200
            ws_names = listed.json()["workspaces"]
            assert "ws_boot_1" in ws_names
            assert "ws_boot_2" in ws_names
    finally:
        app.dependency_overrides.clear()
        if bus.is_running:
            bus.stop()
        container.resolve("EventStore").close()


def test_gateway_metrics_and_system_status_wire_router_and_mcp(tmp_path, monkeypatch):
    from jarvis.adapters.contracts import LLMRequest
    from jarvis.adapters.mock_adapter import MockLLMAdapter
    from jarvis.adapters.model_router import ModelRouter
    from jarvis.mcp.client import MCPClient
    from jarvis.mcp.contracts import MCPServerConfig
    from jarvis.mcp.transports import BaseMCPTransport

    class _FakeTransport(BaseMCPTransport):
        def send_request(self, method: str, params=None):
            if method == "initialize":
                return {"serverInfo": {"name": "docs-mcp"}}
            if method == "tools/list":
                return {"tools": [{"name": "search_docs", "description": "Search"}]}
            return {}

        def close(self) -> None:
            return None

    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    monkeypatch.setenv("JARVIS_METRICS_PUBLIC", "true")
    WorkspaceRegistry.register("ws_tel")

    cfg = SystemConfiguration(
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=str(tmp_path / "tel_events.db"),
        vector_db_path=str(tmp_path / "tel_vec.db"),
        telemetry_db_path=str(tmp_path / "tel_tel.db"),
    )
    container = DependencyContainer.build_default(config=cfg)
    router = ModelRouter([MockLLMAdapter()])
    router.generate(LLMRequest(prompt="ping telemetry", workspace_id="ws_tel"))
    container.register_instance("ModelRouter", router)

    mcp_reg = container.resolve("MCPRegistry")
    fake_client = MCPClient(MCPServerConfig(name="docs-mcp", transport="stdio", command=("echo",)), transport=_FakeTransport())
    mcp_reg.register_client(fake_client, discover=True)

    bus = container.resolve("SystemEventBus")
    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            metrics_resp = client.get("/metrics")
            assert metrics_resp.status_code == 200
            assert 'jarvis_llm_tokens_total{workspace="ws_tel"}' in metrics_resp.text
            assert 'jarvis_llm_cost_usd_total{workspace="ws_tel"}' in metrics_resp.text

            status_resp = client.get("/api/v1/system/status", headers={"X-Workspace-ID": "ws_tel"})
            assert status_resp.status_code == 200
            body = status_resp.json()
            assert body["llm"]["providers"][0]["role"] == "primary"
            assert body["llm"]["workspace_usage"]["calls"] >= 1
            assert body["mcp_servers"] == ["docs-mcp"]
            assert "docs-mcp:search_docs" in body["mcp_tools"]
    finally:
        app.dependency_overrides.clear()
        if bus.is_running:
            bus.stop()
        container.resolve("EventStore").close()


def test_cli_chat_once_and_serve_invokes_uvicorn(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JARVIS_INFRA_MODE", "mock")
    monkeypatch.setenv("JARVIS_LLM_PROVIDER", "mock")
    db_path = str(tmp_path / "chat_events.db")

    rc_chat = cli_main(["chat", "--workspace", "ws_chat", "--once", "Hola turno 1", "--db-path", db_path])
    assert rc_chat == 0
    assert "[SUCCESS]" in capsys.readouterr().out

    called = {}

    def _fake_uvicorn_run(app_obj, host="127.0.0.1", port=8000, log_level="info"):
        called["app"] = app_obj
        called["host"] = host
        called["port"] = port

    monkeypatch.setattr("uvicorn.run", _fake_uvicorn_run)
    rc_serve = cli_main(["serve", "--host", "127.0.0.1", "--port", "8099"])
    assert rc_serve == 0
    assert called["host"] == "127.0.0.1"
    assert called["port"] == 8099
    assert called["app"] is app


def test_env_alignment_and_honest_health_checker(monkeypatch):
    from jarvis.memory.embedding import GeminiEmbeddingProvider, OllamaEmbeddingProvider
    from jarvis.runtime.health import GenericComponentHealthChecker

    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11435")
    monkeypatch.setenv("JARVIS_GEMINI_EMBEDDING_MODEL", "custom-gemini-emb")
    monkeypatch.setenv("JARVIS_OLLAMA_EMBEDDING_MODEL", "custom-ollama-emb")

    cfg = SystemConfiguration.from_env()
    assert cfg.ollama_host == "http://127.0.0.1:11435"

    g_emb = GeminiEmbeddingProvider(api_key="test-key")
    o_emb = OllamaEmbeddingProvider()
    assert g_emb.model == "custom-gemini-emb"
    assert o_emb.host_url == "http://127.0.0.1:11435"
    assert o_emb.model == "custom-ollama-emb"

    class _StateObj:
        def __init__(self, state):
            self.state = state

    class _BusObj:
        def __init__(self, running: bool):
            self.is_running = running

    assert GenericComponentHealthChecker("stopped_comp", _StateObj("CoreState.SHUTDOWN")).check_health().status == HealthStatus.UNHEALTHY
    assert GenericComponentHealthChecker("down_bus", _BusObj(False)).check_health().status == HealthStatus.UNHEALTHY
    assert GenericComponentHealthChecker("up_bus", _BusObj(True)).check_health().status == HealthStatus.HEALTHY
    bound_res = GenericComponentHealthChecker("plain", object()).check_health()
    assert bound_res.details["check_mode"] == "instance_bound"


def test_create_runtime_api_app_reads_from_env_and_starts_watchdog(tmp_path, monkeypatch, capsys):
    from jarvis.runtime import create_runtime_api_app

    boot_db = str(tmp_path / "boot_env.db")
    vec_db = str(tmp_path / "vec_env.db")
    tel_db = str(tmp_path / "tel_env.db")

    monkeypatch.setenv("JARVIS_INFRA_MODE", "real")
    monkeypatch.setenv("JARVIS_LLM_PROVIDER", "mock")
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_DB_PATH", boot_db)
    monkeypatch.setenv("JARVIS_VECTOR_DB_PATH", vec_db)
    monkeypatch.setenv("JARVIS_TELEMETRY_DB_PATH", tel_db)
    monkeypatch.setenv("JARVIS_WATCHDOG_ENABLED", "true")
    monkeypatch.setenv("JARVIS_WATCHDOG_INTERVAL", "0.05")
    monkeypatch.setenv("JARVIS_AUTHORIZED_WORKSPACES", "ws_live")
    monkeypatch.setenv("JARVIS_API_TOKEN", "boot_tok_secret_123456")

    app.dependency_overrides.clear()
    api_app = create_runtime_api_app()
    captured_runtime = None
    try:
        with TestClient(api_app) as client:
            captured_runtime = api_app.state.runtime
            assert captured_runtime.state.name == "RUNNING"
            assert captured_runtime.container.config.db_path == boot_db
            assert captured_runtime.container.config.infrastructure_mode == "real"
            assert captured_runtime._supervisor.watchdog_running is True

            assert (
                cli_main(
                    [
                        "token",
                        "create",
                        "--user",
                        "live_op",
                        "--role",
                        "OPERATOR",
                        "--workspaces",
                        "ws_live",
                        "--db-path",
                        boot_db,
                        "--json",
                    ]
                )
                == 0
            )
            cli_token = json.loads(capsys.readouterr().out)["token"]
            headers = {"Authorization": f"Bearer {cli_token}", "X-Workspace-ID": "ws_live"}

            post_resp = client.post("/api/v1/missions", json={"intent": "Estado del sistema"}, headers=headers)
            assert post_resp.status_code == 202
            mission_id = post_resp.json()["correlation_id"]

            deadline = time.time() + 3.0
            found = None
            while time.time() < deadline:
                list_resp = client.get("/api/v1/missions", headers=headers)
                assert list_resp.status_code == 200
                matches = [m for m in list_resp.json()["missions"] if m["mission_id"] == mission_id]
                if matches and matches[0]["status"] == "COMPLETED" and matches[0]["last_output"]:
                    found = matches[0]
                    break
                time.sleep(0.03)
            assert found is not None
            assert isinstance(found["last_output"], str) and len(found["last_output"]) > 0

        assert captured_runtime is not None
        assert captured_runtime.state.name == "STOPPED"
        assert captured_runtime._supervisor.watchdog_running is False
    finally:
        if hasattr(api_app.state, "container"):
            delattr(api_app.state, "container")


def test_bootstrap_token_rotation_logout_and_sqlite_cleanup(tmp_path, monkeypatch, capsys):
    from jarvis.security.identity import SessionManager

    db_path = str(tmp_path / "rot_auth.db")
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_INFRA_MODE", "real")
    monkeypatch.setenv("JARVIS_LLM_PROVIDER", "mock")
    monkeypatch.setenv("JARVIS_AUTHORIZED_WORKSPACES", "ws_rot")
    monkeypatch.setenv("JARVIS_API_TOKEN", "old_bootstrap_secret_token_1111")

    cfg = SystemConfiguration(
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=db_path,
        vector_db_path=str(tmp_path / "rot_vec.db"),
        telemetry_db_path=str(tmp_path / "rot_tel.db"),
    )
    c1 = DependencyContainer.build_default(config=cfg)
    assert c1.resolve("SessionManager").validate_session("old_bootstrap_secret_token_1111") is not None
    c1.resolve("EventStore").close()
    if c1.resolve("SystemEventBus").is_running:
        c1.resolve("SystemEventBus").stop()

    # Rotar token en entorno: el anterior debe invalidarse en SQLite en el siguiente build_default
    monkeypatch.setenv("JARVIS_API_TOKEN", "new_bootstrap_secret_token_2222")
    c2 = DependencyContainer.build_default(config=cfg)
    sess2 = c2.resolve("SessionManager")
    assert sess2.validate_session("old_bootstrap_secret_token_1111") is None
    assert sess2.validate_session("new_bootstrap_secret_token_2222") is not None

    # Probar logout via Gateway y revocación vía CLI
    temp_tok = sess2.create_session(
        UserIdentity(
            user_id="usr_logout",
            username="logout_user",
            role=Role.OPERATOR,
            permissions=["read", "execute"],
            metadata={"workspaces": ["ws_rot"]},
        ),
        ttl_seconds=60.0,
    )
    cli_revoke_tok = sess2.create_session(
        UserIdentity(
            user_id="usr_cli_rev",
            username="cli_rev_user",
            role=Role.OPERATOR,
            permissions=["read"],
            metadata={"workspaces": ["ws_rot"]},
        ),
        ttl_seconds=60.0,
    )

    bus2 = c2.resolve("SystemEventBus")
    app.dependency_overrides[get_container] = lambda: c2
    try:
        with TestClient(app) as client:
            unauth_logout = client.post("/api/v1/auth/logout")
            assert unauth_logout.status_code == 401

            ok_logout = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {temp_tok}"})
            assert ok_logout.status_code == 200
            assert ok_logout.json()["status"] == "revoked"
            assert sess2.validate_session(temp_tok) is None

        assert cli_main(["token", "revoke", "--token", cli_revoke_tok, "--db-path", db_path, "--json"]) == 0
        rev_out = json.loads(capsys.readouterr().out)
        assert rev_out["status"] == "revoked"
        assert sess2.validate_session(cli_revoke_tok) is None

        # Expirar fila directamente en SQLite y verificar cleanup_expired() sobre RAM + SQLite
        exp_tok = sess2.create_session(
            UserIdentity(
                user_id="usr_exp",
                username="exp_user",
                role=Role.GUEST,
                permissions=["read"],
                metadata={"workspaces": ["ws_rot"]},
            ),
            ttl_seconds=60.0,
        )
        conn = sqlite3.connect(db_path)
        try:
            conn.execute(
                "UPDATE auth_sessions SET expires_at = ? WHERE token_hash = ?",
                (time.time() - 10.0, SessionManager._hash_token(exp_tok)),
            )
            conn.commit()
        finally:
            conn.close()

        fresh_sess_mgr = SessionManager(db_path=db_path)
        cleaned_count = fresh_sess_mgr.cleanup_expired()
        assert cleaned_count >= 1
        conn = sqlite3.connect(db_path)
        try:
            row = conn.execute(
                "SELECT 1 FROM auth_sessions WHERE token_hash = ?",
                (SessionManager._hash_token(exp_tok),),
            ).fetchone()
            assert row is None
        finally:
            conn.close()
    finally:
        app.dependency_overrides.clear()
        if bus2.is_running:
            bus2.stop()
        c2.resolve("EventStore").close()


def test_mission_user_id_workspace_telemetry_and_websockets_dep(tmp_path, monkeypatch):
    from jarvis.adapters.mock_adapter import MockLLMAdapter
    from jarvis.adapters.model_router import ModelRouter
    from jarvis.cognition.engine import CognitiveEngine
    from jarvis.core.contracts import ExecutionPlan, EnrichedContext, IntentType, ParsedIntent

    pyproject_text = open("pyproject.toml", encoding="utf-8").read()
    req_text = open("requirements.txt", encoding="utf-8").read()
    assert "websockets" in pyproject_text
    assert "websockets" in req_text

    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    WorkspaceRegistry.register("ws_e2e_cog")
    cfg = SystemConfiguration(
        infrastructure_mode="real",
        llm_provider="mock",
        db_path=str(tmp_path / "cog_events.db"),
        vector_db_path=str(tmp_path / "cog_vec.db"),
        telemetry_db_path=str(tmp_path / "cog_tel.db"),
    )
    container = DependencyContainer.build_default(config=cfg)
    router = ModelRouter([MockLLMAdapter()])
    cog = CognitiveEngine(adapter=router)
    core = container.resolve("CoreEngine")
    core._orchestrator._cognitive_engine = cog

    captured_user_ids = []
    orig_process = core.process

    def _spy_process(req):
        captured_user_ids.append(req.user_id)
        return orig_process(req)

    core.process = _spy_process

    session_mgr = container.resolve("SessionManager")
    tok = session_mgr.create_session(
        UserIdentity(
            user_id="real_op_42",
            username="op42",
            role=Role.OPERATOR,
            permissions=["read", "execute"],
            metadata={"workspaces": ["ws_e2e_cog"]},
        )
    )
    bus = container.resolve("SystemEventBus")
    app.dependency_overrides[get_container] = lambda: container
    try:
        with TestClient(app) as client:
            headers = {"Authorization": f"Bearer {tok}", "X-Workspace-ID": "ws_e2e_cog"}
            post_resp = client.post("/api/v1/missions", json={"intent": "Hola JARVIS"}, headers=headers)
            assert post_resp.status_code == 202

            deadline = time.time() + 3.0
            while not captured_user_ids and time.time() < deadline:
                time.sleep(0.02)
            assert captured_user_ids == ["real_op_42"]

        plan = ExecutionPlan(
            plan_id="p_cog",
            intent=ParsedIntent(intent_type=IntentType.QUERY, confidence=0.9, target_capability="LLM_CAPABILITY"),
            assigned_target="LLM_CAPABILITY",
        )
        ctx = EnrichedContext(workspace_id="ws_e2e_cog", user_id="real_op_42")
        core._orchestrator.execute_plan(plan, ctx)
        ws_usage = router.get_workspace_usage("ws_e2e_cog")
        assert ws_usage["calls"] >= 2
        assert ws_usage["total_tokens"] > 0
    finally:
        app.dependency_overrides.clear()
        if bus.is_running:
            bus.stop()
        container.resolve("EventStore").close()


def test_live_gemini_adapter_e2e_preserves_output_and_json_mode(tmp_path, monkeypatch):
    import httpx
    from jarvis.adapters.gemini_adapter import GeminiAdapter
    from jarvis.bootstrap.providers import SystemProviders
    from jarvis.runtime import create_runtime_api_app

    nested_events_db = str(tmp_path / "nested_a" / "sub" / "events.db")
    nested_vec_db = str(tmp_path / "nested_b" / "sub" / "vectors.db")
    nested_tel_db = str(tmp_path / "nested_c" / "sub" / "telemetry.db")

    expected_answer = "JARVIS IA opera con arquitectura hexagonal gobernada y aislamiento multi-tenant."
    recorded_payloads = []
    reflection_calls = {"count": 0}

    def _gemini_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        recorded_payloads.append(body)
        contents = body.get("contents") or []
        last_parts = (contents[-1].get("parts") or [{}]) if contents else [{}]
        prompt_text = str(last_parts[0].get("text") or "")

        for line in prompt_text.splitlines():
            if line.startswith("Contexto:"):
                ctx_json = line[len("Contexto:"):].strip()
                ctx_obj = json.loads(ctx_json)
                assert "workspace_id" not in ctx_obj

        gen_cfg = body.get("generationConfig") or {}
        if "hypothesis_description" in prompt_text:
            assert gen_cfg.get("responseMimeType") == "application/json"
            text_reply = (
                "```json\n"
                + json.dumps(
                    {
                        "hypothesis_description": "Responder consulta directa con Gemini",
                        "confidence": 0.96,
                        "target_capability": "LLM_CAPABILITY",
                        "parameters": {},
                        "rationale": "Consulta general dirigida al modelo real",
                    }
                )
                + "\n```"
            )
            usage = {"promptTokenCount": 30, "candidatesTokenCount": 25, "totalTokenCount": 55}
        elif "what_worked" in prompt_text:
            assert gen_cfg.get("responseMimeType") == "application/json"
            reflection_calls["count"] += 1
            if reflection_calls["count"] == 1:
                text_reply = json.dumps(
                    {
                        "what_worked": ["Respuesta precisa de Gemini"],
                        "what_failed": [],
                        "improvements_suggested": [],
                        "patterns_identified": ["SUCCESS"],
                    }
                )
            else:
                text_reply = "Reflexión libre sin esquema estricto"
            usage = {"promptTokenCount": 20, "candidatesTokenCount": 12, "totalTokenCount": 32}
        else:
            text_reply = expected_answer
            usage = {"promptTokenCount": 42, "candidatesTokenCount": 18, "totalTokenCount": 60}

        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": text_reply}]}, "finishReason": "STOP"}],
                "usageMetadata": usage,
            },
        )

    transport = httpx.MockTransport(_gemini_handler)
    monkeypatch.setattr(
        SystemProviders,
        "_build_single_adapter",
        staticmethod(
            lambda provider_name, cfg: GeminiAdapter(
                api_key="AIzaSyFakeTestKeyForMockTransport12345",
                default_model=cfg.gemini_model,
                transport=transport,
            )
        ),
    )
    from jarvis.memory.embedding import GeminiEmbeddingProvider

    emb_transport = httpx.MockTransport(
        lambda _req: httpx.Response(200, json={"embedding": {"values": [0.1, 0.2, 0.3, 0.4]}})
    )
    monkeypatch.setattr(
        SystemProviders,
        "provide_embedding_provider",
        staticmethod(
            lambda _cfg: GeminiEmbeddingProvider(
                api_key="AIzaSyFakeTestKeyForMockTransport12345",
                transport=emb_transport,
            )
        ),
    )

    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setenv("JARVIS_INFRA_MODE", "real")
    monkeypatch.setenv("JARVIS_LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeTestKeyForMockTransport12345")
    monkeypatch.setenv("JARVIS_DB_PATH", nested_events_db)
    monkeypatch.setenv("JARVIS_VECTOR_DB_PATH", nested_vec_db)
    monkeypatch.setenv("JARVIS_TELEMETRY_DB_PATH", nested_tel_db)
    monkeypatch.setenv("JARVIS_AUTHORIZED_WORKSPACES", "ws_gemini_live")
    monkeypatch.setenv("JARVIS_API_TOKEN", "gemini_e2e_token_secret_12345")

    app.dependency_overrides.clear()
    api_app = create_runtime_api_app()
    try:
        with TestClient(api_app) as client:
            headers = {
                "Authorization": "Bearer gemini_e2e_token_secret_12345",
                "X-Workspace-ID": "ws_gemini_live",
            }
            for idx in (1, 2):
                post_resp = client.post(
                    "/api/v1/missions",
                    json={
                        "intent": f"Explica la arquitectura de JARVIS #{idx}",
                        "metadata": {"session_id": "sess_live_1"},
                    },
                    headers=headers,
                )
                assert post_resp.status_code == 202
                mission_id = post_resp.json()["correlation_id"]

                deadline = time.time() + 4.0
                found = None
                while time.time() < deadline:
                    list_resp = client.get("/api/v1/missions", headers=headers)
                    assert list_resp.status_code == 200
                    matches = [m for m in list_resp.json()["missions"] if m["mission_id"] == mission_id]
                    if matches and matches[0]["status"] == "COMPLETED" and matches[0]["last_output"]:
                        found = matches[0]
                        break
                    time.sleep(0.03)
                assert found is not None, f"Misión #{idx} no completó a tiempo"
                assert found["last_output"] == expected_answer
                assert "Procesado exitosamente" not in found["last_output"]

                if idx == 1:
                    ticket_resp = client.post(
                        "/api/v1/auth/ws-ticket",
                        json={"workspace_id": "ws_gemini_live", "mission_id": mission_id},
                        headers=headers,
                    )
                    assert ticket_resp.status_code == 200
                    ws_ticket = ticket_resp.json()["ticket"]
                    ws_events = []
                    with client.websocket_connect(
                        f"/api/v1/ws/missions/{mission_id}?workspace_id=ws_gemini_live&ticket={ws_ticket}"
                    ) as ws:
                        while True:
                            frame = ws.receive_json()
                            ws_events.append(frame)
                            if frame.get("event_type") == "MissionCompleted":
                                break
                    completed_frames = [f for f in ws_events if f.get("event_type") == "MissionCompleted"]
                    assert completed_frames
                    assert completed_frames[-1]["payload"]["text_output"] == expected_answer

            conv_store = api_app.state.container.resolve("ConversationStore")
            history = conv_store.get_history("ws_gemini_live", "sess_live_1")
            assert any(t["role"] == "assistant" and t["content"] == expected_answer for t in history)

        assert reflection_calls["count"] == 2
        assert len(recorded_payloads) >= 6
        assert os.path.isfile(nested_events_db)
        assert os.path.isfile(nested_vec_db)
        assert os.path.isfile(nested_tel_db)
    finally:
        WorkspaceRegistry.configure_persistence(None)
        if hasattr(api_app.state, "container"):
            delattr(api_app.state, "container")


def test_dotenv_loader_and_ollama_json_mode_and_host_env(tmp_path, monkeypatch):
    import httpx
    from jarvis.adapters.contracts import LLMRequest
    from jarvis.adapters.ollama_adapter import OllamaAdapter

    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "# Comentario de prueba\n"
        'export JARVIS_GEMINI_MODEL="gemini-2.5-pro"\n'
        "OLLAMA_HOST='http://127.0.0.1:11435' # inline comment\n"
        "JARVIS_API_TOKEN=preset_should_win_token_12345\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("JARVIS_API_TOKEN", "os_env_priority_token_99999")
    monkeypatch.delenv("JARVIS_GEMINI_MODEL", raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.delenv("JARVIS_OLLAMA_HOST", raising=False)

    cfg = SystemConfiguration.from_env(dotenv_path=str(dotenv_file))
    assert cfg.gemini_model == "gemini-2.5-pro"
    assert cfg.ollama_host == "http://127.0.0.1:11435"
    assert os.environ["JARVIS_API_TOKEN"] == "os_env_priority_token_99999"

    seen_requests = []

    def _ollama_handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((str(request.url), json.loads(request.content.decode("utf-8"))))
        return httpx.Response(200, json={"response": '{"ok": true}', "prompt_eval_count": 5, "eval_count": 4})

    adapter = OllamaAdapter(transport=httpx.MockTransport(_ollama_handler))
    res = adapter.generate(LLMRequest(prompt="Dame JSON", response_format="json"))
    assert res.success is True
    assert res.text_output == '{"ok": true}'
    assert seen_requests[0][0] == "http://127.0.0.1:11435/api/generate"
    assert seen_requests[0][1].get("format") == "json"


def test_vertex_express_aq_key_routing_and_redaction(monkeypatch):
    import httpx
    from jarvis.adapters.contracts import LLMRequest
    from jarvis.adapters.gemini_adapter import GeminiAdapter
    from jarvis.memory.embedding import GeminiEmbeddingProvider

    monkeypatch.setenv("JARVIS_GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.delenv("JARVIS_GEMINI_BASE_URL", raising=False)

    fake_aq_key = "AQ.Ab8RN6FakeExpressKeySample1234567890"
    logger = EnterpriseLogger(min_level=LogLevel.INFO)
    logger.info(f"Fallo usando clave {fake_aq_key}")
    msg = logger.get_logs()[-1].message
    assert "AQ." not in msg
    assert "[REDACTED_GOOGLE_KEY]" in msg

    captured_urls = []

    def _express_handler(request: httpx.Request) -> httpx.Response:
        captured_urls.append(str(request.url))
        if str(request.url).endswith(":embedContent"):
            body = json.loads(request.content.decode("utf-8"))
            if "aiplatform.googleapis.com" in str(request.url):
                assert "model" not in body
            else:
                assert body.get("model") == "models/gemini-embedding-001"
            return httpx.Response(200, json={"embedding": {"values": [0.25, 0.75]}})
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "Express OK"}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 2, "totalTokenCount": 6},
            },
        )

    transport = httpx.MockTransport(_express_handler)
    adapter = GeminiAdapter(api_key=fake_aq_key, transport=transport)
    res = adapter.generate(LLMRequest(prompt="Hola"))
    assert res.success is True
    assert res.text_output == "Express OK"
    assert captured_urls[0] == "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"

    emb = GeminiEmbeddingProvider(api_key=fake_aq_key, transport=transport)
    assert emb.get_embedding("hola") == [0.25, 0.75]
    assert captured_urls[1] == "https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:embedContent"

    monkeypatch.setenv("JARVIS_GEMINI_BASE_URL", "https://aiplatform.googleapis.com/v1/publishers/google")
    v_adapter = GeminiAdapter(api_key=fake_aq_key, transport=transport)
    assert v_adapter.generate(LLMRequest(prompt="Hola")).success is True
    assert captured_urls[2] == "https://aiplatform.googleapis.com/v1/publishers/google/models/gemini-3.5-flash-lite:generateContent"

    v_emb = GeminiEmbeddingProvider(api_key=fake_aq_key, transport=transport)
    assert v_emb.get_embedding("hola") == [0.25, 0.75]
    assert captured_urls[3] == "https://aiplatform.googleapis.com/v1/publishers/google/models/gemini-embedding-001:embedContent"
