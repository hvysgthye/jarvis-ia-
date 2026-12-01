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
