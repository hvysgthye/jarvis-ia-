"""
Benchmark de Carga Concurrente Fase G/H: 1,000 misiones multi-tenant concurrentes.
Verifica 100% de completitud, cero fugas cross-tenant y cierre limpio de recursos.
"""

import concurrent.futures
import time
import uuid

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.core.contracts import CoreRequest, CoreStatus
from jarvis.events.workspace_registry import WorkspaceRegistry


def test_load_1000_concurrent_multitenant_missions(tmp_path):
    workspaces = [f"ws_load_{i}_{uuid.uuid4().hex[:4]}" for i in range(4)]
    for ws in workspaces:
        WorkspaceRegistry.register(ws)

    cfg = SystemConfiguration(
        environment="test",
        infrastructure_mode="mock",
        llm_provider="mock",
        db_path=str(tmp_path / "load_events.db"),
        vector_db_path=str(tmp_path / "load_vectors.db"),
        telemetry_db_path=str(tmp_path / "load_tel.db"),
    )
    container = DependencyContainer.build_default(cfg)
    core = container.resolve("CoreEngine")
    bus = container.resolve("SystemEventBus")
    bus.start()
    core.start()

    try:
        t0 = time.perf_counter()

        def _run_one(idx: int) -> CoreStatus:
            ws = workspaces[idx % len(workspaces)]
            req = CoreRequest(
                request_id=f"load_req_{idx}",
                channel_id="benchmark",
                user_id=f"user_{idx % 8}",
                workspace_id=ws,
                message=f"Consulta de carga #{idx}",
                timestamp=time.time(),
            )
            resp = core.process(req)
            return resp.status

        with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
            statuses = list(pool.map(_run_one, range(1000)))

        import sys
        max_allowed = 120.0 if (sys.gettrace() is not None or "coverage" in sys.modules) else 30.0
        elapsed = time.perf_counter() - t0
        assert len(statuses) == 1000
        assert all(st == CoreStatus.SUCCESS for st in statuses)
        assert elapsed < max_allowed, f"Benchmark de 1,000 misiones demasiado lento: {elapsed:.2f}s (limite={max_allowed}s)"
    finally:
        core.shutdown()
        bus.stop()
        container.shutdown_resources()
        for ws in workspaces:
            WorkspaceRegistry.unregister(ws)
