import io
import logging
import os
import sys
import threading
import time
import uuid
import pytest
from fastapi.testclient import TestClient

from jarvis.agents.capabilities.base import BaseCapability
from jarvis.agents.capabilities.contracts import CapabilityResult
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext, ToolResult
from jarvis.agents.state import ExecutionState
from jarvis.agents.step_engine import StepEngine
from jarvis.agents.tool_registry import BaseTool, ToolRegistry
from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.core.contracts import CoreRequest, CoreStatus, EnrichedContext, ExecutionPlan, IntentType, ParsedIntent
from jarvis.core.lifecycle import CoreState
from jarvis.events.contracts import SystemEvent
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.event_store import InMemoryEventStore
from jarvis.events.exceptions import EventStorageException
from jarvis.events.persistent_event_store import PersistentEventStore
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, get_container
from jarvis.gateway.contracts import GatewayStatus, InboundChannelRequest
from jarvis.memory.contracts import MemoryQuery
from jarvis.observability.contracts import TraceContext
from jarvis.observability.logger import SQLiteLogger
from jarvis.runtime.engine import RuntimeEngine, RuntimeState


def _cleanup_workspace(ws_id: str) -> None:
    WorkspaceRegistry._authorized_workspaces.discard(ws_id)


# ==============================================================================
# TASK-A1: Error propagation in Orchestrator/CoreEngine & real capabilities
# ==============================================================================


def test_task_a1_unknown_capability_returns_error_and_emits_mission_failed():
    """TASK-A1: Capacidad inexistente NO debe devolver SUCCESS ni emitir MissionCompleted."""
    ws_id = f"ws_a1_err_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = DependencyContainer.build_default(SystemConfiguration(infrastructure_mode="mock"))
    runtime = RuntimeEngine(container=container)
    try:
        runtime.bootstrap_and_start()
        gateway = container.resolve("GatewayEngine")
        store = container.resolve("EventStore")

        req = InboundChannelRequest(
            channel_id="cli",
            channel_user_id="user_a1",
            raw_message="Ejecutar capacidad inexistente",
            workspace_id=ws_id,
            channel_metadata={"target": "NON_EXISTENT_CAPABILITY"},
        )
        resp = gateway.process_channel_request(req)

        assert resp.status == GatewayStatus.ERROR
        assert resp.error is not None
        assert resp.error.code == "CAPABILITY_EXECUTION_FAILED"
        assert "Procesado exitosamente" not in resp.text_output

        time.sleep(0.1)
        events = store.get_events_by_correlation(resp.request_id, ws_id)
        event_types = [e.event_type for e in events]
        assert "AgentFailed" in event_types
        assert "MissionFailed" in event_types
        assert "MissionCompleted" not in event_types
    finally:
        if runtime.state != RuntimeState.STOPPED:
            runtime.shutdown()
        _cleanup_workspace(ws_id)


def test_task_a1_standard_query_executes_real_llm_capability():
    """TASK-A1: Consulta estándar debe ejecutar LLM_CAPABILITY real y completar la misión."""
    ws_id = f"ws_a1_ok_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = DependencyContainer.build_default(SystemConfiguration(infrastructure_mode="mock"))
    runtime = RuntimeEngine(container=container)
    try:
        runtime.bootstrap_and_start()
        gateway = container.resolve("GatewayEngine")
        store = container.resolve("EventStore")

        req = InboundChannelRequest(
            channel_id="cli",
            channel_user_id="user_a1",
            raw_message="¿Cómo funciona la arquitectura oficial?",
            workspace_id=ws_id,
        )
        resp = gateway.process_channel_request(req)

        assert resp.status == GatewayStatus.SUCCESS
        assert "Procesado exitosamente" in resp.text_output
        assert resp.data.get("target") == "LLM_CAPABILITY"
        assert resp.data.get("success") is True

        time.sleep(0.1)
        events = store.get_events_by_correlation(resp.request_id, ws_id)
        event_types = [e.event_type for e in events]
        assert "CapabilityExecutionCompleted" in event_types
        assert "AgentCompleted" in event_types
        assert "MissionCompleted" in event_types
        assert "MissionFailed" not in event_types
    finally:
        if runtime.state != RuntimeState.STOPPED:
            runtime.shutdown()
        _cleanup_workspace(ws_id)


def test_task_a1_capability_failure_emits_mission_failed_and_preserves_data():
    """TASK-A1: Si una capacidad falla (success=False), CoreEngine emite MissionFailed y preserva data."""
    ws_id = f"ws_a1_fail_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = DependencyContainer.build_default(SystemConfiguration(infrastructure_mode="mock"))
    core = container.resolve("CoreEngine")
    bus = container.resolve("SystemEventBus")
    store = container.resolve("EventStore")
    bus.start()
    core.start()
    try:
        # LLM_CAPABILITY simula error cuando prompt incluye 'simular_error'
        req = CoreRequest(
            request_id=f"req_{uuid.uuid4().hex[:8]}",
            user_id="user_a1",
            workspace_id=ws_id,
            message="Por favor simular_error en LLM",
        )
        resp = core.process(req)

        assert resp.status == CoreStatus.ERROR
        assert resp.error is not None
        assert resp.error.code == "CAPABILITY_EXECUTION_FAILED"
        assert resp.data.get("success") is False
        assert "Procesado exitosamente" not in resp.text_output

        time.sleep(0.1)
        events = store.get_events_by_correlation(req.request_id, ws_id)
        event_types = [e.event_type for e in events]
        assert "CapabilityExecutionFailed" in event_types
        assert "AgentFailed" in event_types
        assert "MissionFailed" in event_types
        assert "MissionCompleted" not in event_types
    finally:
        core.shutdown()
        bus.stop()
        _cleanup_workspace(ws_id)


def test_task_a1_recover_state_failed_capability_emits_mission_failed():
    """TASK-A1: recover_state debe emitir MissionFailed si la misión recuperada falla."""
    ws_id = f"ws_a1_rec_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = DependencyContainer.build_default(SystemConfiguration(infrastructure_mode="mock"))
    core = container.resolve("CoreEngine")
    bus = container.resolve("SystemEventBus")
    store = container.resolve("EventStore")
    bus.start()
    try:
        mission_id = f"m_rec_fail_{uuid.uuid4().hex[:6]}"
        store.append(
            SystemEvent(
                event_id=f"MA_{mission_id}",
                timestamp=time.time(),
                correlation_id=mission_id,
                causation_id=mission_id,
                aggregate_id="core",
                aggregate_type="CoreEngine",
                event_type="MissionAccepted",
                payload={
                    "intent": "reintentar capacidad rota",
                    "metadata": {"target": "NON_EXISTENT_CAPABILITY"},
                },
                metadata={},
                workspace_id=ws_id,
            )
        )

        report = core.recover_state(workspace_id=ws_id)
        assert len(report["recovered"]) == 1
        assert report["recovered"][0]["mission_id"] == mission_id
        assert report["recovered"][0]["status"] == "FAILED"

        events = store.get_events_by_correlation(mission_id, ws_id)
        event_types = [e.event_type for e in events]
        assert "MissionRecoveryTriggered" in event_types
        assert "MissionFailed" in event_types
        assert "MissionCompleted" not in event_types
    finally:
        bus.stop()
        _cleanup_workspace(ws_id)


# ==============================================================================
# TASK-A2: Auto memory read/write, StepEngine.error_message, start_step guard
# ==============================================================================


class _FailingTestTool(BaseTool):
    def __init__(self):
        super().__init__(
            tool_id="tool_fail_a2",
            name="FailingTestTool",
            description="Tool determinista que falla para pruebas A2",
            requires_confirmation=False,
        )

    def execute(self, workspace_id: str, parameters: dict) -> ToolResult:
        return ToolResult(
            call_id="call_fail_a2",
            tool_name=self.name,
            success=False,
            output_text="",
            error_message="Fallo controlado de herramienta A2",
        )


def test_task_a2_step_engine_tool_failure_emits_tool_failed_with_error_message():
    """TASK-A2: Fallo de BaseTool no debe lanzar AttributeError y debe emitir ToolFailed con error_message."""
    ws_id = f"ws_a2_tool_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    store = InMemoryEventStore()
    bus = SystemEventBus(store=store)
    bus.start()
    try:
        registry = ToolRegistry()
        registry.register(_FailingTestTool())
        step_engine = StepEngine(registry, event_bus=bus)

        req = AgentTaskRequest(
            task_id="task_a2_tool",
            mission_id="mission_a2_tool",
            agent_type="test_agent",
            objective="Ejecutar tool fallida",
            execution_context=ExecutionContext(
                workspace_id=ws_id,
                user_id="user_a2",
                permitted_tools=["tool_fail_a2"],
                max_steps=5,
            ),
        )
        step_res, _ = step_engine.execute_step(req, ExecutionState(task_id="task_a2_tool"), "tool_fail_a2", {})
        assert step_res.success is False
        assert step_res.tool_result is not None
        assert step_res.tool_result.error_message == "Fallo controlado de herramienta A2"

        events = store.get_events_by_correlation("mission_a2_tool", ws_id)
        tool_failed = next(e for e in events if e.event_type == "ToolFailed")
        assert tool_failed.causation_id == "task_a2_tool"
        assert tool_failed.payload["error"] == "Fallo controlado de herramienta A2"
    finally:
        bus.stop()
        _cleanup_workspace(ws_id)


def test_task_a2_orchestrator_guard_when_start_step_reaches_max_steps():
    """TASK-A2: Orchestrator no debe crashear cuando start_step >= max_steps (last_result is None)."""
    ws_id = f"ws_a2_guard_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = DependencyContainer.build_default(SystemConfiguration(infrastructure_mode="mock"))
    core = container.resolve("CoreEngine")
    bus = container.resolve("SystemEventBus")
    bus.start()
    try:
        intent = ParsedIntent(
            intent_type=IntentType.QUERY,
            confidence=0.95,
            target_capability="LLM_CAPABILITY",
            entities={"raw_message": "mision ya ejecutada en 3 pasos"},
        )
        plan = ExecutionPlan(
            plan_id="plan_a2_guard",
            intent=intent,
            assigned_target="LLM_CAPABILITY",
            steps=["s1", "s2", "s3"],
        )
        ctx = EnrichedContext(
            workspace_id=ws_id,
            user_id="user_a2",
            session_metadata={"start_step": 3, "correlation_id": "m_a2_guard", "causation_id": "c_a2_guard"},
        )
        res = core._orchestrator.execute_plan(plan, ctx)
        assert res.success is True
        assert res.data["steps_completed"] == 3
        assert res.data["plan_id"] == "plan_a2_guard"
    finally:
        bus.stop()
        _cleanup_workspace(ws_id)


def test_task_a2_memory_automatic_roundtrip_agent_completed_to_orchestrator():
    """TASK-A2: Flujo automático AgentCompleted -> MemorySubscriber -> MemoryEngine -> Orchestrator."""
    ws_id = f"ws_a2_mem_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = DependencyContainer.build_default(SystemConfiguration(infrastructure_mode="mock"))
    runtime = RuntimeEngine(container=container)
    observed_snippets = []

    class _MemoryEchoCapability(BaseCapability):
        @property
        def capability_name(self) -> str:
            return "A2_MEMORY_ROUNDTRIP_CAP"

        def execute(self, request: AgentTaskRequest) -> CapabilityResult:
            observed_snippets.append(list(request.execution_context.active_memory_snippets))
            return CapabilityResult(
                success=True,
                output_text="Arquitectura Proyecto Hermes usa PostgreSQL 16 y Kafka",
            )

    try:
        runtime.bootstrap_and_start()
        agent_engine = container.resolve("AgentEngine")
        agent_engine.register_capability(_MemoryEchoCapability())
        core = container.resolve("CoreEngine")
        memory_engine = container.resolve("MemoryEngine")
        store = container.resolve("EventStore")

        # 1. Primera misión: la salida del agente debe propagarse en AgentCompleted["output"]
        req1 = CoreRequest(
            request_id=f"req1_{uuid.uuid4().hex[:6]}",
            user_id="user_a2",
            workspace_id=ws_id,
            message="Consultar arquitectura Proyecto Hermes",
            metadata={"target": "A2_MEMORY_ROUNDTRIP_CAP"},
        )
        resp1 = core.process(req1)
        assert resp1.status == CoreStatus.SUCCESS

        # Esperar drenaje del EventBus hacia MemorySubscriber -> MemoryWritten
        deadline = time.time() + 2.0
        mem_written = []
        while time.time() < deadline:
            mem_written = [e for e in store.list(ws_id) if e.event_type == "MemoryWritten"]
            if mem_written:
                break
            time.sleep(0.02)
        assert len(mem_written) >= 1, "MemorySubscriber no persistió la salida de AgentCompleted"

        stored = memory_engine.query_context(MemoryQuery(workspace_id=ws_id, query_text="Hermes PostgreSQL"))
        assert any("Proyecto Hermes usa PostgreSQL 16" in it.content for it in stored.items)

        # 2. Segunda misión: Orchestrator debe consultar MemoryQuery con str y pasar el snippet al agente
        req2 = CoreRequest(
            request_id=f"req2_{uuid.uuid4().hex[:6]}",
            user_id="user_a2",
            workspace_id=ws_id,
            message="Qué base de datos usa Proyecto Hermes PostgreSQL",
            metadata={"target": "A2_MEMORY_ROUNDTRIP_CAP"},
        )
        resp2 = core.process(req2)
        assert resp2.status == CoreStatus.SUCCESS
        assert len(observed_snippets) == 2
        assert any("Proyecto Hermes usa PostgreSQL 16" in snip for snip in observed_snippets[1])

        mem_reads = [e for e in store.list(ws_id) if e.event_type == "MemoryRead"]
        assert any(isinstance(e.payload.get("query"), str) and "Hermes" in e.payload.get("query", "") for e in mem_reads)
    finally:
        if runtime.state != RuntimeState.STOPPED:
            runtime.shutdown()
        _cleanup_workspace(ws_id)


def test_task_a2_memory_query_failure_logs_warning_and_continues(caplog):
    """TASK-A2: Error en MemoryEngine al consultar contexto no se silencia con pass y mantiene fail-safe."""
    ws_id = f"ws_a2_warn_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    container = DependencyContainer.build_default(SystemConfiguration(infrastructure_mode="mock"))
    core = container.resolve("CoreEngine")
    bus = container.resolve("SystemEventBus")
    bus.start()
    core.start()
    try:
        mem_engine = container.resolve("MemoryEngine")

        def _broken_query(_query):
            raise RuntimeError("Fallo simulado de lectura en memoria")

        mem_engine.query_context = _broken_query

        with caplog.at_level(logging.WARNING, logger="jarvis.core.orchestrator"):
            resp = core.process(
                CoreRequest(
                    request_id=f"req_warn_{uuid.uuid4().hex[:6]}",
                    user_id="user_a2",
                    workspace_id=ws_id,
                    message="Consulta resiliente ante fallo de memoria",
                )
            )
        assert resp.status == CoreStatus.SUCCESS
        assert any("Fallo al consultar memoria" in rec.message for rec in caplog.records)
    finally:
        core.shutdown()
        bus.stop()
        _cleanup_workspace(ws_id)


# ==============================================================================
# TASK-A3: FastAPI lifespan Core startup & SQLiteLogger deadlock fix
# ==============================================================================


def test_task_a3_fastapi_lifespan_starts_core_and_completes_mission():
    """TASK-A3: FastAPI lifespan debe iniciar CoreEngine y EventBus y completar misiones sin arranque manual."""
    ws_id = f"ws_a3_api_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    fresh_container = DependencyContainer.build_default(SystemConfiguration(infrastructure_mode="mock"))
    core = fresh_container.resolve("CoreEngine")
    bus = fresh_container.resolve("SystemEventBus")

    assert core.state == CoreState.UNINITIALIZED
    assert bus.is_running is False

    app.dependency_overrides[get_container] = lambda: fresh_container
    try:
        with TestClient(app) as client:
            assert core.state == CoreState.READY
            assert bus.is_running is True

            post_resp = client.post(
                "/api/v1/missions",
                json={"intent": "Ejecutar consulta por lifespan"},
                headers={"X-Workspace-ID": ws_id},
            )
            assert post_resp.status_code == 202
            mission_id = post_resp.json()["correlation_id"]

            deadline = time.time() + 3.0
            final_status = None
            while time.time() < deadline:
                get_resp = client.get(
                    f"/api/v1/missions/{mission_id}",
                    headers={"X-Workspace-ID": ws_id},
                )
                assert get_resp.status_code == 200
                final_status = get_resp.json()["status"]
                if final_status in ("COMPLETED", "FAILED", "REJECTED"):
                    break
                time.sleep(0.05)

            assert final_status == "COMPLETED"
            store = fresh_container.resolve("EventStore")
            event_types = [e.event_type for e in store.get_events_by_correlation(mission_id, ws_id)]
            assert "MissionRejected" not in event_types
            assert "MissionCompleted" in event_types

        assert core.state == CoreState.SHUTDOWN
        assert bus.is_running is False
    finally:
        app.dependency_overrides.clear()
        if core.state != CoreState.SHUTDOWN:
            core.shutdown()
        if bus.is_running:
            bus.stop()
        _cleanup_workspace(ws_id)


def test_task_a3_sqlite_logger_no_deadlock_after_insert_failure(tmp_path):
    """TASK-A3: SQLiteLogger no debe quedar en deadlock en get_logs_by_trace() tras fallo SQL."""
    db_path = str(tmp_path / "logs_a3.db")
    slogger = SQLiteLogger(db_path=db_path)
    tc = TraceContext(trace_id=f"tr_a3_{uuid.uuid4().hex[:6]}", span_id="sp_1", correlation_id="m_a3")

    old_stderr = sys.stderr
    buf = io.StringIO()
    try:
        sys.stderr = buf
        # Viola NOT NULL constraint (message TEXT NOT NULL) -> INSERT falla en worker
        slogger.info(None, trace_ctx=tc)  # type: ignore[arg-type]
        # Log válido posterior en el mismo trace
        slogger.info("log valido tras fallo SQL", trace_ctx=tc)

        result_holder = {}
        finished = threading.Event()

        def _fetch():
            result_holder["logs"] = slogger.get_logs_by_trace(tc.trace_id)
            finished.set()

        t = threading.Thread(target=_fetch, daemon=True)
        t.start()
        t.join(timeout=3.0)
    finally:
        sys.stderr = old_stderr
        slogger._shutdown()

    stderr_out = buf.getvalue()
    assert finished.is_set(), "DEADLOCK DETECTED: SQLiteLogger.get_logs_by_trace() se bloqueó tras fallo INSERT"
    assert "[SQLiteLogger]" in stderr_out
    assert len(result_holder["logs"]) == 1
    assert result_holder["logs"][0].message == "log valido tras fallo SQL"


def test_task_a2_persistent_event_store_close_releases_worker_thread_handles(tmp_path):
    """PersistentEventStore.close() debe cerrar conexiones de todos los hilos y bloquear usos posteriores."""
    db_path = str(tmp_path / "mt_events.db")
    ws_id = f"ws_a2_mt_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    store = PersistentEventStore(db_path=db_path)
    try:
        ev1 = SystemEvent(
            event_id=f"ev_main_{uuid.uuid4().hex[:6]}",
            timestamp=time.time(),
            correlation_id="corr_mt",
            causation_id="corr_mt",
            aggregate_id="core",
            aggregate_type="CoreEngine",
            event_type="MissionAccepted",
            payload={"intent": "main thread"},
            metadata={},
            workspace_id=ws_id,
        )
        store.append(ev1)

        worker_exc = []

        def _worker():
            try:
                ev2 = SystemEvent(
                    event_id=f"ev_w_{uuid.uuid4().hex[:6]}",
                    timestamp=time.time(),
                    correlation_id="corr_mt",
                    causation_id=ev1.event_id,
                    aggregate_id="memory",
                    aggregate_type="MemoryEngine",
                    event_type="MemoryWritten",
                    payload={"memory_id": "mem_1"},
                    metadata={},
                    workspace_id=ws_id,
                )
                store.append(ev2)
            except Exception as exc:  # noqa: BLE001
                worker_exc.append(exc)

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        t.join(timeout=3.0)
        assert not t.is_alive()
        assert not worker_exc

        store.close()

        with pytest.raises(EventStorageException):
            store.append(
                SystemEvent(
                    event_id=f"ev_after_{uuid.uuid4().hex[:6]}",
                    timestamp=time.time(),
                    correlation_id="corr_mt",
                    causation_id="corr_mt",
                    aggregate_id="core",
                    aggregate_type="CoreEngine",
                    event_type="MissionCompleted",
                    payload={},
                    metadata={},
                    workspace_id=ws_id,
                )
            )

        # En Windows no debe quedar ningún handle abierto en el hilo worker que impida borrar la DB
        os.remove(db_path)
        assert not os.path.exists(db_path)
    finally:
        store.close()
        _cleanup_workspace(ws_id)



