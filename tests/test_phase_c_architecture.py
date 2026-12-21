import ast
from collections import defaultdict
import concurrent.futures
import os
from pathlib import Path
import threading
import time
from types import MappingProxyType
import uuid

from fastapi.testclient import TestClient
import pytest

from jarvis.bootstrap import DependencyContainer, SystemConfiguration, create_api_app
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app


# ==============================================================================
# TASK-C1: DAG estricto de subpaquetes y eliminación de sys.path.insert
# ==============================================================================


_JARVIS_PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "codigo" / "jarvis"


def _find_subpackage_cycles(root_dir: str | Path):
    root_path = Path(root_dir)
    edges = defaultdict(set)
    files_scanned = 0
    for dirpath, _, files in os.walk(root_path):
        for fname in files:
            if not fname.endswith(".py"):
                continue
            files_scanned += 1
            full_path = os.path.join(dirpath, fname)
            rel = os.path.relpath(full_path, root_path)
            parts = rel.split(os.sep)
            pkg = parts[0] if len(parts) > 1 else "__root__"
            with open(full_path, "r", encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=full_path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("jarvis."):
                            tgt = alias.name.split(".")[1]
                            if tgt != pkg:
                                edges[pkg].add(tgt)
                elif isinstance(node, ast.ImportFrom):
                    if node.module and node.module.startswith("jarvis."):
                        tgt = node.module.split(".")[1]
                        if tgt != pkg:
                            edges[pkg].add(tgt)

    assert files_scanned > 0, f"No se inspeccionaron archivos .py en {root_path}"

    index = [0]
    indices = {}
    lowlink = {}
    stack = []
    on_stack = set()
    sccs = []
    nodes = sorted(set(edges.keys()) | {t for ts in edges.values() for t in ts})

    def _strongconnect(v: str) -> None:
        indices[v] = lowlink[v] = index[0]
        index[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(edges.get(v, ())):
            if w not in indices:
                _strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], indices[w])
        if lowlink[v] == indices[v]:
            scc = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                scc.append(w)
                if w == v:
                    break
            if len(scc) > 1:
                sccs.append(scc)

    for node in nodes:
        if node not in indices:
            _strongconnect(node)
    return sccs


def test_task_c1_subpackage_import_graph_is_strict_dag(tmp_path, monkeypatch):
    """Verifica por AST (Tarjan SCC) que existen 0 ciclos entre subpaquetes de codigo/jarvis desde cualquier cwd."""
    monkeypatch.chdir(tmp_path)
    cycles = _find_subpackage_cycles(_JARVIS_PACKAGE_ROOT)
    assert cycles == [], f"Ciclos detectados entre subpaquetes: {cycles}"

    empty_dir = tmp_path / "empty_pkg"
    empty_dir.mkdir()
    with pytest.raises(AssertionError, match="No se inspeccionaron archivos"):
        _find_subpackage_cycles(empty_dir)


def test_task_c1_gateway_has_zero_imports_from_bootstrap_or_runtime():
    """Ningún archivo de codigo/jarvis/gateway puede importar jarvis.bootstrap ni jarvis.runtime."""
    gateway_dir = _JARVIS_PACKAGE_ROOT / "gateway"
    forbidden_hits = []
    files_scanned = 0
    for py_file in sorted(gateway_dir.rglob("*.py")):
        files_scanned += 1
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith(("jarvis.bootstrap", "jarvis.runtime")):
                        forbidden_hits.append(f"{py_file.name}:{node.lineno} -> {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if node.module and node.module.startswith(("jarvis.bootstrap", "jarvis.runtime")):
                    forbidden_hits.append(f"{py_file.name}:{node.lineno} -> {node.module}")
    assert files_scanned > 0
    assert forbidden_hits == [], f"Imports prohibidos en gateway: {forbidden_hits}"


def test_task_c1_no_sys_path_hacks_in_jarvis_package():
    """Ningún módulo productivo bajo codigo/jarvis/ debe mutar sys.path."""
    hits = []
    files_scanned = 0
    for dirpath, _, files in os.walk(_JARVIS_PACKAGE_ROOT):
        for fname in files:
            if not fname.endswith(".py"):
                continue
            files_scanned += 1
            full_path = os.path.join(dirpath, fname)
            with open(full_path, "r", encoding="utf-8") as fh:
                src = fh.read()
            tree = ast.parse(src, filename=full_path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr == "path":
                    if isinstance(node.value, ast.Name) and node.value.id == "sys":
                        hits.append(full_path)
                        break
    assert files_scanned > 0, f"No se inspeccionaron archivos .py en {_JARVIS_PACKAGE_ROOT}"
    assert hits == [], f"Se encontraron mutaciones/accesos a sys.path en: {hits}"


def test_task_c1_bootstrap_app_factory_builds_api_without_gateway_bootstrap_cycle(monkeypatch):
    """create_api_app() en bootstrap construye la app FastAPI sin import inverso gateway -> bootstrap."""
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = f"ws_c1_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    app.dependency_overrides.clear()
    try:
        api_app = create_api_app(SystemConfiguration(infrastructure_mode="mock"))
        with TestClient(api_app) as client:
            res = client.post("/api/v1/missions", json={"intent": "Validar DAG"}, headers={"X-Workspace-ID": ws_id})
            assert res.status_code == 202
            mid = res.json()["correlation_id"]
            deadline = time.time() + 3.0
            st = None
            while time.time() < deadline:
                g = client.get(f"/api/v1/missions/{mid}", headers={"X-Workspace-ID": ws_id})
                st = g.json()["status"]
                if st == "COMPLETED":
                    break
                time.sleep(0.05)
            assert st == "COMPLETED"
    finally:
        app.dependency_overrides.clear()
        if hasattr(app.state, "container"):
            delattr(app.state, "container")
        WorkspaceRegistry.unregister(ws_id)


# ==============================================================================
# TASK-C2: Concurrencia real en CoreEngine, EnrichedContext inmutable y RuntimeEngine API
# ==============================================================================


def test_task_c2_core_engine_handles_24_concurrent_missions_without_core_not_ready():
    """24 hilos concurrentes ejecutan misiones en CoreEngine simultáneamente sin errores CORE_NOT_READY."""
    from jarvis.agents.capabilities.base import BaseCapability
    from jarvis.agents.capabilities.contracts import CapabilityResult
    from jarvis.core import CoreEngine, CoreRequest, CoreStatus

    peak_active = 0
    current_active = 0
    lock = threading.Lock()
    barrier = threading.Barrier(6, timeout=5.0)

    class ConcurrentDelayCapability(BaseCapability):
        @property
        def capability_name(self) -> str:
            return "LLM_CAPABILITY"

        def execute(self, request) -> CapabilityResult:
            nonlocal peak_active, current_active
            with lock:
                current_active += 1
                if current_active > peak_active:
                    peak_active = current_active
            try:
                try:
                    barrier.wait()
                except threading.BrokenBarrierError:
                    pass
                time.sleep(0.02)
                return CapabilityResult(success=True, output_text=f"ok:{request.mission_id}")
            finally:
                with lock:
                    current_active -= 1

    container = DependencyContainer.build_default(SystemConfiguration(infrastructure_mode="mock"))
    core: CoreEngine = container.resolve("CoreEngine")
    core._orchestrator.agent_engine.capability_registry._capabilities["LLM_CAPABILITY"] = ConcurrentDelayCapability()
    ws_id = f"ws_conc_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    core.start()

    try:
        def _run(i: int):
            req = CoreRequest(
                request_id=f"req_conc_{i}_{uuid.uuid4().hex[:6]}",
                channel_id="api",
                user_id=f"user_{i}",
                workspace_id=ws_id,
                message=f"Consulta concurrente #{i}",
                timestamp=time.time(),
            )
            return core.process(req)

        with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
            futures = [pool.submit(_run, i) for i in range(24)]
            results = [f.result(timeout=10.0) for f in futures]

        assert len(results) == 24
        for resp in results:
            assert resp.status == CoreStatus.SUCCESS, f"Error inesperado: {resp.error}"
            assert resp.error is None
        assert peak_active >= 6, f"Se esperaba solapamiento real >= 6, observado: {peak_active}"
        assert core.active_mission_count == 0
    finally:
        core.shutdown()
        WorkspaceRegistry.unregister(ws_id)


def test_task_c2_enriched_context_is_deeply_immutable():
    """EnrichedContext protege session_metadata con MappingProxyType y snippets con tuple."""
    from jarvis.core.contracts import EnrichedContext

    ctx = EnrichedContext(
        workspace_id="ws_imm",
        user_id="u_imm",
        active_memory_snippets=["s1"],
        session_metadata={"k1": "v1"},
    )
    assert isinstance(ctx.session_metadata, MappingProxyType)
    assert isinstance(ctx.active_memory_snippets, tuple)

    with pytest.raises(TypeError):
        ctx.session_metadata["injected"] = "mutated"  # type: ignore[index]

    ctx2 = ctx.with_metadata(correlation_id="c_123")
    assert "correlation_id" not in ctx.session_metadata
    assert ctx2.session_metadata["correlation_id"] == "c_123"
    assert ctx2.session_metadata["k1"] == "v1"


def test_task_c2_api_lifespan_governed_by_runtime_engine(monkeypatch):
    """El ciclo de vida de la API FastAPI arranca y detiene RuntimeEngine con reporte saludable."""
    from jarvis.runtime import RuntimeState, create_runtime_api_app

    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "false")
    ws_id = f"ws_rt_api_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    app.dependency_overrides.clear()
    captured_runtime = None
    try:
        api_app = create_runtime_api_app(SystemConfiguration(infrastructure_mode="mock"))
        with TestClient(api_app) as client:
            captured_runtime = getattr(api_app.state, "runtime", None)
            assert captured_runtime is not None
            assert captured_runtime.state == RuntimeState.RUNNING
            report = captured_runtime.generate_report()
            assert report.global_status == "RUNNING"
            assert report.active_components_count >= 4

            r = client.post("/api/v1/missions", json={"intent": "Probar Runtime API"}, headers={"X-Workspace-ID": ws_id})
            assert r.status_code == 202
            mid = r.json()["correlation_id"]
            deadline = time.time() + 3.0
            final_st = None
            while time.time() < deadline:
                final_st = client.get(f"/api/v1/missions/{mid}", headers={"X-Workspace-ID": ws_id}).json()["status"]
                if final_st == "COMPLETED":
                    break
                time.sleep(0.05)
            assert final_st == "COMPLETED"

        assert captured_runtime is not None
        assert captured_runtime.state == RuntimeState.STOPPED
    finally:
        app.dependency_overrides.clear()
        if hasattr(app.state, "container"):
            delattr(app.state, "container")
        WorkspaceRegistry.unregister(ws_id)


# ==============================================================================
# TASK-C3: Unificación BaseTool/BaseCapability, deduplicación Dispatch y DI Snapshot/ToolCache
# ==============================================================================


def test_task_c3_tool_capability_adapter_unifies_execution_sandbox_and_adr002(tmp_path):
    """BaseTool registrada en AgentEngine se ejecuta bajo CapabilitySandbox y exige ADR-002."""
    from jarvis.agents import AgentEngine, AgentState, AgentTaskRequest, ExecutionContext
    from jarvis.agents.tools import ExecutePythonTool, ReadFileTool

    ws_dir = tmp_path / "ws_c3"
    ws_dir.mkdir()
    (ws_dir / "hello.txt").write_text("UNIFIED_OK", encoding="utf-8")

    engine = AgentEngine()
    read_tool = ReadFileTool(workspace_root=str(tmp_path))
    py_tool = ExecutePythonTool(workspace_root=str(tmp_path))
    engine.register_tool(read_tool)
    engine.register_tool(py_tool)

    assert engine.capability_registry.has_capability(read_tool.tool_id)
    assert engine.capability_registry.has_capability(py_tool.tool_id)

    req_read = AgentTaskRequest(
        task_id="t_c3_read",
        mission_id="m_c3_read",
        agent_type=read_tool.tool_id,
        objective="leer archivo unificado",
        execution_context=ExecutionContext(workspace_id="ws_c3", user_id="u1"),
        parameters={"file_path": "hello.txt"},
    )
    res_read = engine.execute_task(req_read)
    assert res_read.success is True
    assert "UNIFIED_OK" in res_read.summary

    req_py = AgentTaskRequest(
        task_id="t_c3_py",
        mission_id="m_c3_py",
        agent_type=py_tool.tool_id,
        objective="ejecutar python",
        execution_context=ExecutionContext(workspace_id="ws_c3", user_id="u1"),
        parameters={"code": "print('should_not_run')"},
    )
    res_py = engine.execute_task(req_py)
    assert res_py.success is False
    assert res_py.status_name == AgentState.REQUIRES_CONFIRMATION.name


def test_task_c3_dispatcher_and_agent_runtime_share_single_base_without_duplication():
    """AgentDispatcherSubscriber y AgentRuntime comparten _BaseTaskDispatchSubscriber."""
    from jarvis.agents.orchestration import (
        AgentDispatcherSubscriber,
        AgentRegistry,
        AgentRuntime,
        _BaseTaskDispatchSubscriber,
    )
    from jarvis.events import InMemoryEventStore, SystemEvent, SystemEventBus

    assert issubclass(AgentDispatcherSubscriber, _BaseTaskDispatchSubscriber)
    assert issubclass(AgentRuntime, _BaseTaskDispatchSubscriber)

    store = InMemoryEventStore()
    bus = SystemEventBus(store=store)
    reg = AgentRegistry()
    AgentRuntime(reg, bus)

    ws_id = f"ws_rt_{uuid.uuid4().hex[:6]}"
    WorkspaceRegistry.register(ws_id)
    bus.start()
    try:
        bus.publish(
            SystemEvent(
                event_id=f"evt_{uuid.uuid4().hex[:8]}",
                timestamp=time.time(),
                correlation_id="m_unreg",
                causation_id="c_unreg",
                aggregate_id="agg",
                aggregate_type="Swarm",
                event_type="AgentTaskDispatched",
                payload={"task_id": "t_1", "mission_id": "m_unreg", "agent_type": "missing_agent"},
                metadata={},
                workspace_id=ws_id,
            )
        )
        deadline = time.time() + 2.0
        types = []
        while time.time() < deadline:
            types = [e.event_type for e in store.get_events_by_correlation("m_unreg", ws_id)]
            if "AgentTaskFailed" in types:
                break
            time.sleep(0.05)
        assert "AgentTaskFailed" in types
    finally:
        bus.stop()
        WorkspaceRegistry.unregister(ws_id)


def test_task_c3_di_wires_sqlite_snapshot_engine_and_workspace_isolated_tool_cache(tmp_path):
    """DependencyContainer resuelve SnapshotEngine (SQLite en modo real) y ToolCache aislado por workspace."""
    from jarvis.performance.cache import ToolCache
    from jarvis.persistence.sqlite_snapshot_engine import SQLiteSnapshotEngine

    c_mock = DependencyContainer.build_default(SystemConfiguration(infrastructure_mode="mock"))
    cache: ToolCache = c_mock.resolve("ToolCache")
    cache.put_scoped("ws_alpha", "shared_key", "SECRET_ALPHA")
    cache.put_scoped("ws_beta", "shared_key", "SECRET_BETA")
    assert cache.get_scoped("ws_alpha", "shared_key") == "SECRET_ALPHA"
    assert cache.get_scoped("ws_beta", "shared_key") == "SECRET_BETA"
    assert cache.get_scoped("ws_gamma", "shared_key") is None
    with pytest.raises(ValueError):
        cache.get_scoped("", "shared_key")
    assert cache.invalidate_workspace("ws_alpha") == 1
    assert cache.get_scoped("ws_alpha", "shared_key") is None
    assert cache.get_scoped("ws_beta", "shared_key") == "SECRET_BETA"

    db_path = str(tmp_path / "c3_real.db")
    tel_path = str(tmp_path / "c3_tel.db")
    cfg_real = SystemConfiguration(
        infrastructure_mode="real",
        db_path=db_path,
        telemetry_db_path=tel_path,
        vector_db_path=str(tmp_path / "c3_vec.db"),
    )
    c_real = DependencyContainer.build_default(cfg_real)
    snap_engine = c_real.resolve("SnapshotEngine")
    assert isinstance(snap_engine, SQLiteSnapshotEngine)
    try:
        snap = snap_engine.create_snapshot("rt_c3", "RUNNING", {"step": 1})
        loaded = snap_engine.get_snapshot(snap.snapshot_id)
        assert loaded is not None
        assert loaded.payload == {"step": 1}
    finally:
        snap_engine.close()
        c_real.resolve("EventStore").close()
        c_real.resolve("Logger")._shutdown()
        c_real.resolve("MetricsEngine")._shutdown()
        WorkspaceRegistry.configure_persistence(None)
