import time
import uuid

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.events.contracts import SystemEvent
from jarvis.events.persistent_event_store import PersistentEventStore
from jarvis.events.workspace_registry import WorkspaceRegistry


def test_gate_2_idempotency(tmp_path, monkeypatch):
    ws = "ws_gate_2"
    WorkspaceRegistry.register(ws)

    monkeypatch.setenv("JARVIS_INFRA_MODE", "real")
    monkeypatch.setenv("JARVIS_LLM_PROVIDER", "mock")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "jarvis_gate2.db"))
    monkeypatch.setenv("JARVIS_VECTOR_DB_PATH", str(tmp_path / "jarvis_gate2_vectors.db"))
    monkeypatch.setenv("JARVIS_TELEMETRY_DB_PATH", str(tmp_path / "jarvis_gate2_telemetry.db"))

    cfg = SystemConfiguration.from_env()
    container_a = DependencyContainer.build_default(config=cfg)
    container_b = None
    try:
        store_a = container_a.resolve("EventStore")
        mission_id = f"m_{uuid.uuid4().hex[:6]}"

        store_a.append(SystemEvent(
            event_id=f"MA_{mission_id}",
            timestamp=time.time(),
            correlation_id=mission_id,
            causation_id=mission_id,
            aggregate_id="core",
            aggregate_type="CoreEngine",
            event_type="MissionAccepted",
            payload={"intent": "Mision 2"},
            metadata={},
            workspace_id=ws,
            version="1.0",
        ))
        store_a.append(SystemEvent(
            event_id=f"AC_{mission_id}",
            timestamp=time.time(),
            correlation_id=mission_id,
            causation_id=mission_id,
            aggregate_id="core",
            aggregate_type="AgentEngine",
            event_type="AgentCompleted",
            payload={"output": "Done step 1"},
            metadata={},
            workspace_id=ws,
            version="1.0",
        ))
        container_a.shutdown_resources()

        container_b = DependencyContainer.build_default(config=cfg)
        core_b = container_b.resolve("CoreEngine")

        agent_calls = []
        original_execute = core_b._orchestrator._agent_engine.execute_task

        def tracked_execute(task_req):
            agent_calls.append(task_req)
            return original_execute(task_req)

        core_b._orchestrator._agent_engine.execute_task = tracked_execute

        res = core_b.recover_state(ws)
        assert len(res["recovered"]) == 1
        assert res["recovered"][0]["mission_id"] == mission_id
        assert res["recovered"][0]["status"] == "COMPLETED"
        assert len(agent_calls) == 1
    finally:
        if container_b is not None:
            container_b.shutdown_resources()
        else:
            container_a.shutdown_resources()
        WorkspaceRegistry.unregister(ws)


def test_gate_3_isolation(tmp_path, monkeypatch):
    ws_x = "ws_gate_3_X"
    ws_y = "ws_gate_3_Y"
    WorkspaceRegistry.register(ws_x)
    WorkspaceRegistry.register(ws_y)

    monkeypatch.setenv("JARVIS_INFRA_MODE", "real")
    monkeypatch.setenv("JARVIS_LLM_PROVIDER", "mock")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "jarvis_gate3.db"))
    monkeypatch.setenv("JARVIS_VECTOR_DB_PATH", str(tmp_path / "jarvis_gate3_vectors.db"))
    monkeypatch.setenv("JARVIS_TELEMETRY_DB_PATH", str(tmp_path / "jarvis_gate3_telemetry.db"))

    cfg = SystemConfiguration.from_env()
    container_x = DependencyContainer.build_default(config=cfg)
    container_y = DependencyContainer.build_default(config=cfg)
    try:
        store_x = container_x.resolve("EventStore")
        store_y = container_y.resolve("EventStore")

        store_x.append(SystemEvent(
            event_id="evt_x1",
            timestamp=time.time(),
            correlation_id="m_x",
            causation_id="m_x",
            aggregate_id="core",
            aggregate_type="Core",
            event_type="MissionAccepted",
            payload={"intent": "Mision en X"},
            metadata={},
            workspace_id=ws_x,
            version="1.0",
        ))
        store_y.append(SystemEvent(
            event_id="evt_y1",
            timestamp=time.time(),
            correlation_id="m_y",
            causation_id="m_y",
            aggregate_id="core",
            aggregate_type="Core",
            event_type="MissionAccepted",
            payload={"intent": "Mision en Y"},
            metadata={},
            workspace_id=ws_y,
            version="1.0",
        ))

        assert len(store_x.list(ws_x)) == 1
        assert len(store_y.list(ws_y)) == 1

        core_y = container_y.resolve("CoreEngine")
        res_y = core_y.recover_state(ws_y)
        assert len(res_y["recovered"]) == 1
        assert res_y["recovered"][0]["mission_id"] == "m_y"
    finally:
        container_x.shutdown_resources()
        container_y.shutdown_resources()
        WorkspaceRegistry.unregister(ws_x)
        WorkspaceRegistry.unregister(ws_y)


def test_gate_4_atomicity(tmp_path):
    """Verifica que PersistentEventStore opera en modo WAL con escritura atómica por evento."""
    ws = "ws_gate_4"
    WorkspaceRegistry.register(ws)
    store = PersistentEventStore(db_path=str(tmp_path / "jarvis_gate4.db"))
    try:
        conn = store._get_conn()
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode.lower() == "wal"

        evt = SystemEvent(
            event_id="evt_gate4_1",
            timestamp=time.time(),
            correlation_id="m_gate4",
            causation_id="m_gate4",
            aggregate_id="core",
            aggregate_type="CoreEngine",
            event_type="MissionAccepted",
            payload={"intent": "Atomicity check"},
            metadata={},
            workspace_id=ws,
            version="1.0",
        )
        store.append(evt)
        persisted = store.list(ws)
        assert len(persisted) == 1
        assert persisted[0].event_id == "evt_gate4_1"
    finally:
        store.close()
        WorkspaceRegistry.unregister(ws)
