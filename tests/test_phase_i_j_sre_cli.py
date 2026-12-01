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

            auth_metrics = client.get("/metrics", headers={"Authorization": f"Bearer {token_a}"})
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
    from jarvis.mcp.contracts import MCPCallResult, MCPServerConfig, MCPToolSpec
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
