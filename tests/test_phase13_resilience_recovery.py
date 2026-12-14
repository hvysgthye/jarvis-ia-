import time
import uuid
from fastapi.testclient import TestClient

from jarvis.gateway.api import app
from jarvis.bootstrap.container import DependencyContainer
from jarvis.runtime.engine import RuntimeEngine
from jarvis.agents.contracts import AgentTaskRequest, ExecutionContext
from jarvis.agents.capabilities.llm import LLMCapability, DummyLLMClient
from jarvis.resilience.circuit_breaker import CircuitBreaker
from jarvis.resilience.contracts import CircuitState
from jarvis.resilience.rate_limiter import RateLimiter
from jarvis.observability.metrics import MetricsEngine

from jarvis.events.contracts import SystemEvent
from jarvis.events.workspace_registry import WorkspaceRegistry
try:
    from jarvis.events.workspace_registry import WorkspaceRegistry as CodigoWorkspaceRegistry
except ImportError:
    CodigoWorkspaceRegistry = WorkspaceRegistry


# =====================================================================
# Tests: CircuitBreaker en Frontera LLM (Fase E)
# =====================================================================

def test_circuit_breaker_closed_happy_path():
    """Verifica que el CircuitBreaker en estado CLOSED permite ejecución normal."""
    cb = CircuitBreaker(failure_threshold=3, reset_timeout_seconds=2.0)
    cap = LLMCapability(circuit_breaker=cb)
    
    req = AgentTaskRequest(
        task_id="t1", mission_id="m1", agent_type="LLM_CAPABILITY",
        objective="test", execution_context=ExecutionContext(workspace_id="ws_res", user_id="u1"),
        parameters={"prompt": "Hola mundo"}
    )
    res = cap.execute(req)
    assert res.success is True
    assert "Hola mundo" in res.output_text
    assert cb.state == CircuitState.CLOSED


def test_circuit_breaker_open_fail_closed():
    """Verifica la transición CLOSED -> OPEN y el rechazo fail-closed sin llamar al cliente."""
    calls = []
    class FailingClient(DummyLLMClient):
        def generate(self, prompt: str) -> str:
            calls.append(prompt)
            raise RuntimeError("Fallo de red al LLM")

    cb = CircuitBreaker(failure_threshold=3, reset_timeout_seconds=1.0)
    cap = LLMCapability(client=FailingClient(), circuit_breaker=cb)
    
    req = AgentTaskRequest(
        task_id="t1", mission_id="m1", agent_type="LLM_CAPABILITY",
        objective="test", execution_context=ExecutionContext(workspace_id="ws_res", user_id="u1"),
        parameters={"prompt": "test call"}
    )
    
    # 3 fallos consecutivos
    for _ in range(3):
        res = cap.execute(req)
        assert res.success is False

    assert cb.state == CircuitState.OPEN
    assert len(calls) == 3

    # Cuarta llamada: debe ser rechazada inmediatamente SIN invocar a FailingClient.generate
    res_open = cap.execute(req)
    assert res_open.success is False
    assert "CircuitBreaker en estado OPEN" in res_open.error_message
    assert len(calls) == 3  # No aumentó, cliente remoto no fue tocado


def test_circuit_breaker_recovery_half_open_to_closed():
    """Verifica que tras timeout el CircuitBreaker pasa a HALF_OPEN y con éxito se recupera a CLOSED."""
    calls_count = 0
    class FlakyClient(DummyLLMClient):
        def generate(self, prompt: str) -> str:
            nonlocal calls_count
            calls_count += 1
            if calls_count <= 2:
                raise RuntimeError("Fallo temporal")
            return "Recuperado exitosamente"

    cb = CircuitBreaker(failure_threshold=2, reset_timeout_seconds=0.3)
    cap = LLMCapability(client=FlakyClient(), circuit_breaker=cb)
    req = AgentTaskRequest(
        task_id="t1", mission_id="m1", agent_type="LLM_CAPABILITY",
        objective="test", execution_context=ExecutionContext(workspace_id="ws_res", user_id="u1"),
        parameters={"prompt": "ping"}
    )
    
    # Provocar 2 fallos para abrir circuito
    cap.execute(req)
    cap.execute(req)
    assert cb.state == CircuitState.OPEN
    
    # Esperar a que expire el timeout
    time.sleep(0.35)
    assert cb.state == CircuitState.HALF_OPEN
    
    # Siguiente llamada exitosa debe cerrar el circuito
    res_rec = cap.execute(req)
    assert res_rec.success is True
    assert "Recuperado exitosamente" in res_rec.output_text
    assert cb.state == CircuitState.CLOSED


# =====================================================================
# Tests: RateLimiter en Gateway (Fase E)
# =====================================================================

def test_gateway_rate_limiter_http_429():
    """Verifica que el Gateway aplique RateLimiting por workspace devolviendo HTTP 429 al saturarse."""
    from jarvis.gateway.api import get_container
    from jarvis.security.contracts import Role, UserIdentity

    WorkspaceRegistry.register("ws_rate_limit")
    CodigoWorkspaceRegistry.register("ws_rate_limit")

    container = get_container()
    session_mgr = container.resolve("SessionManager")
    tok = session_mgr.create_session(
        UserIdentity(
            user_id="p13_rl_user",
            username="p13_rl_user",
            role=Role.ADMIN,
            permissions=["*"],
            metadata={"workspaces": ["ws_rate_limit"]},
        )
    )

    # Configurar RateLimiter acotado: 2 llamadas por segundo
    app.state.rate_limiter = RateLimiter(max_calls_per_window=2, window_seconds=1.0)
    client = TestClient(app)

    payload = {"intent": "mision 1"}
    headers = {"X-Workspace-ID": "ws_rate_limit", "Authorization": f"Bearer {tok}"}
    
    # Llamadas 1 y 2 deben ser aceptadas (202)
    r1 = client.post("/api/v1/missions", json=payload, headers=headers)
    assert r1.status_code == 202
    
    r2 = client.post("/api/v1/missions", json=payload, headers=headers)
    assert r2.status_code == 202
    
    # Llamada 3 excede el límite -> 429 Too Many Requests
    r3 = client.post("/api/v1/missions", json=payload, headers=headers)
    assert r3.status_code == 429
    assert "Rate limit exceeded" in r3.json()["detail"]


# =====================================================================
# Tests: Bounded MetricsEngine (Fase E)
# =====================================================================

def test_metrics_engine_bounded_ring_buffer():
    """Verifica que MetricsEngine descarte entradas antiguas y no crezca sin límite."""
    metrics = MetricsEngine(max_entries=5)
    
    # Grabar 10 métricas
    for i in range(10):
        metrics.record_metric(f"m_{i}", float(i))
        
    all_metrics = metrics.get_all_metrics()
    assert len(all_metrics) == 5
    
    # Verificar que sólo se retuvieron las últimas 5 (m_5 a m_9)
    metric_names = [m.metric_name for m in all_metrics]
    assert metric_names == ["m_5", "m_6", "m_7", "m_8", "m_9"]
    
    # get_metrics_by_name de una métrica descartada debe retornar lista vacía
    assert metrics.get_metrics_by_name("m_0") == []
    # get_metrics_by_name de una métrica presente debe retornar su valor
    assert len(metrics.get_metrics_by_name("m_9")) == 1
    assert metrics.get_metrics_by_name("m_9")[0].value == 9.0


# =====================================================================
# Tests: Deterministic Crash Recovery (Fase F)
# =====================================================================

def test_deterministic_recovery_after_restart():
    """Verifica la recuperación determinista de una misión incompleta tras reinicio."""
    ws = "ws_rec_1"
    WorkspaceRegistry.register(ws)
    CodigoWorkspaceRegistry.register(ws)
    
    container = DependencyContainer.build_default()
    store = container.resolve("EventStore")
    container.resolve("SystemEventBus")
    core = container.resolve("CoreEngine")
    
    mission_id = f"m_crash_{uuid.uuid4().hex[:6]}"
    
    # Simular que antes del crash se aceptó la misión pero nunca se completó
    evt_acc = SystemEvent(
        event_id=f"MA_{mission_id}",
        timestamp=time.time(),
        correlation_id=mission_id,
        causation_id=mission_id,
        aggregate_id="core",
        aggregate_type="CoreEngine",
        event_type="MissionAccepted",
        payload={"intent": "mision que sobrevivio al crash"},
        metadata={},
        workspace_id=ws
    )
    store.append(evt_acc)
    
    # Ejecutar recovery
    rec_report = core.recover_state(workspace_id=ws)
    
    assert rec_report["workspace_id"] == ws
    assert len(rec_report["recovered"]) == 1
    assert rec_report["recovered"][0]["mission_id"] == mission_id
    assert rec_report["recovered"][0]["status"] == "COMPLETED"
    
    # Verificar que en el EventStore ahora existe MissionRecoveryTriggered y MissionCompleted
    events = store.list(ws)
    event_types = [e.event_type for e in events if e.correlation_id == mission_id]
    assert "MissionAccepted" in event_types
    assert "MissionRecoveryTriggered" in event_types
    assert "MissionCompleted" in event_types


def test_recovery_idempotence():
    """Verifica que llamadas consecutivas a recover_state sean estrictamente idempotentes."""
    ws = "ws_rec_idemp"
    WorkspaceRegistry.register(ws)
    CodigoWorkspaceRegistry.register(ws)
    
    container = DependencyContainer.build_default()
    store = container.resolve("EventStore")
    core = container.resolve("CoreEngine")
    
    m_id = f"m_idemp_{uuid.uuid4().hex[:6]}"
    evt = SystemEvent(
        event_id=f"MA_{m_id}",
        timestamp=time.time(),
        correlation_id=m_id,
        causation_id=m_id,
        aggregate_id="core",
        aggregate_type="CoreEngine",
        event_type="MissionAccepted",
        payload={"intent": "mision idempotente"},
        metadata={},
        workspace_id=ws
    )
    store.append(evt)
    
    # Pasada 1: se recupera
    report1 = core.recover_state(workspace_id=ws)
    assert len(report1["recovered"]) == 1
    
    # Pasada 2: ya completada, no debe reejecutar nada
    report2 = core.recover_state(workspace_id=ws)
    assert len(report2["recovered"]) == 0
    assert m_id in report2["skipped"]
    
    # No se duplicaron eventos
    completed_events = [e for e in store.list(ws) if e.correlation_id == m_id and e.event_type == "MissionCompleted"]
    assert len(completed_events) == 1


def test_recovery_skips_completed_and_failed_missions():
    """Verifica que misiones ya finalizadas (Completed o Failed) NO se recuperen."""
    ws = "ws_rec_terminal"
    WorkspaceRegistry.register(ws)
    CodigoWorkspaceRegistry.register(ws)
    
    container = DependencyContainer.build_default()
    store = container.resolve("EventStore")
    core = container.resolve("CoreEngine")
    
    # Misión 1: ya completada
    m_comp = f"m_comp_{uuid.uuid4().hex[:6]}"
    store.append(SystemEvent(
        event_id=f"MA_{m_comp}", timestamp=time.time(), correlation_id=m_comp, causation_id=m_comp,
        aggregate_id="core", aggregate_type="CoreEngine", event_type="MissionAccepted",
        payload={"intent": "ya completada"}, metadata={}, workspace_id=ws
    ))
    store.append(SystemEvent(
        event_id=f"MC_{m_comp}", timestamp=time.time(), correlation_id=m_comp, causation_id=f"MA_{m_comp}",
        aggregate_id="core", aggregate_type="CoreEngine", event_type="MissionCompleted",
        payload={"execution_id": "exec_old"}, metadata={}, workspace_id=ws
    ))
    
    # Misión 2: ya fallida
    m_fail = f"m_fail_{uuid.uuid4().hex[:6]}"
    store.append(SystemEvent(
        event_id=f"MA_{m_fail}", timestamp=time.time(), correlation_id=m_fail, causation_id=m_fail,
        aggregate_id="core", aggregate_type="CoreEngine", event_type="MissionAccepted",
        payload={"intent": "ya fallida"}, metadata={}, workspace_id=ws
    ))
    store.append(SystemEvent(
        event_id=f"MF_{m_fail}", timestamp=time.time(), correlation_id=m_fail, causation_id=f"MA_{m_fail}",
        aggregate_id="core", aggregate_type="CoreEngine", event_type="MissionFailed",
        payload={"code": "ERR"}, metadata={}, workspace_id=ws
    ))
    
    # Ejecutar recovery
    report = core.recover_state(workspace_id=ws)
    assert len(report["recovered"]) == 0
    assert m_comp in report["skipped"]
    assert m_fail in report["skipped"]


def test_recovery_workspace_isolation():
    """Verifica que recover_state de workspace_A no toque misiones de workspace_B."""
    ws_a = "ws_rec_iso_a"
    ws_b = "ws_rec_iso_b"
    WorkspaceRegistry.register(ws_a)
    WorkspaceRegistry.register(ws_b)
    CodigoWorkspaceRegistry.register(ws_a)
    CodigoWorkspaceRegistry.register(ws_b)
    
    container = DependencyContainer.build_default()
    store = container.resolve("EventStore")
    core = container.resolve("CoreEngine")
    
    m_b = f"m_b_{uuid.uuid4().hex[:6]}"
    store.append(SystemEvent(
        event_id=f"MA_{m_b}", timestamp=time.time(), correlation_id=m_b, causation_id=m_b,
        aggregate_id="core", aggregate_type="CoreEngine", event_type="MissionAccepted",
        payload={"intent": "mision en workspace B"}, metadata={}, workspace_id=ws_b
    ))
    
    # Recuperar solo workspace_A
    report_a = core.recover_state(workspace_id=ws_a)
    assert len(report_a["recovered"]) == 0
    
    # La misión en workspace_B debe seguir incompleta
    evts_b = [e.event_type for e in store.list(ws_b) if e.correlation_id == m_b]
    assert "MissionCompleted" not in evts_b


def test_recovery_lineage_and_causation_chain():
    """Verifica que el linaje de causación y correlación se preserve intacto en la recuperación."""
    ws = "ws_rec_lineage"
    WorkspaceRegistry.register(ws)
    CodigoWorkspaceRegistry.register(ws)
    
    container = DependencyContainer.build_default()
    store = container.resolve("EventStore")
    core = container.resolve("CoreEngine")
    
    m_id = f"m_lin_{uuid.uuid4().hex[:6]}"
    evt_acc = SystemEvent(
        event_id=f"MA_{m_id}",
        timestamp=time.time(),
        correlation_id=m_id,
        causation_id=m_id,
        aggregate_id="core",
        aggregate_type="CoreEngine",
        event_type="MissionAccepted",
        payload={"intent": "verificar linaje"},
        metadata={},
        workspace_id=ws
    )
    store.append(evt_acc)
    
    core.recover_state(workspace_id=ws)
    
    events = store.list(ws)
    rec_trig = next(e for e in events if e.correlation_id == m_id and e.event_type == "MissionRecoveryTriggered")
    comp_evt = next(e for e in events if e.correlation_id == m_id and e.event_type == "MissionCompleted")
    
    # Correlation preservada
    assert rec_trig.correlation_id == m_id
    assert comp_evt.correlation_id == m_id
    
    # Causation lineage encadenado
    assert rec_trig.causation_id == evt_acc.event_id
    assert comp_evt.causation_id == rec_trig.event_id


def test_runtime_engine_exposes_recover_state():
    """Verifica que RuntimeEngine exponga recover_state hacia CoreEngine."""
    ws = "ws_rt_rec"
    WorkspaceRegistry.register(ws)
    CodigoWorkspaceRegistry.register(ws)
    
    runtime = RuntimeEngine()
    runtime.bootstrap_and_start()
    
    store = runtime.container.resolve("EventStore")
    m_id = f"m_rt_{uuid.uuid4().hex[:6]}"
    store.append(SystemEvent(
        event_id=f"MA_{m_id}", timestamp=time.time(), correlation_id=m_id, causation_id=m_id,
        aggregate_id="core", aggregate_type="CoreEngine", event_type="MissionAccepted",
        payload={"intent": "recuperacion via runtime"}, metadata={}, workspace_id=ws
    ))
    
    res = runtime.recover_state(workspace_id=ws)
    assert len(res["recovered"]) == 1
    assert res["recovered"][0]["mission_id"] == m_id
    
    runtime.shutdown()
