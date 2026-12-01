import time

from jarvis.bootstrap.configuration import SystemConfiguration
from jarvis.bootstrap.container import DependencyContainer
from jarvis.core.contracts import CoreRequest
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.observability.contracts import TraceContext


def test_gate_2_mock_and_real_di(tmp_path):
    cfg_mock = SystemConfiguration(infrastructure_mode="mock")
    c_mock = DependencyContainer.build_default(config=cfg_mock)
    c_real = None
    try:
        assert type(c_mock.resolve("Logger")).__name__ == "EnterpriseLogger"
        assert type(c_mock.resolve("MetricsEngine")).__name__ == "MetricsEngine"

        cfg_real = SystemConfiguration(
            infrastructure_mode="real",
            db_path=str(tmp_path / "events.db"),
            vector_db_path=str(tmp_path / "vectors.db"),
            telemetry_db_path=str(tmp_path / "telemetry.db"),
        )
        c_real = DependencyContainer.build_default(config=cfg_real)
        assert type(c_real.resolve("Logger")).__name__ == "SQLiteLogger"
        assert type(c_real.resolve("MetricsEngine")).__name__ == "SQLiteMetricsEngine"
    finally:
        if c_real is not None:
            c_real.shutdown_resources()
        c_mock.shutdown_resources()


def test_gate_3_trace_context_and_lineage(tmp_path):
    ws = "w_gate3_arb16"
    WorkspaceRegistry.register(ws)
    cfg = SystemConfiguration(
        infrastructure_mode="real",
        db_path=str(tmp_path / "events.db"),
        vector_db_path=str(tmp_path / "vectors.db"),
        telemetry_db_path=str(tmp_path / "telemetry.db"),
    )
    c = DependencyContainer.build_default(config=cfg)
    try:
        core = c.resolve("CoreEngine")
        req_id = "T1"
        req = CoreRequest(
            request_id=req_id,
            channel_id="api",
            user_id="u",
            workspace_id=ws,
            message="haz algo",
            metadata={},
            timestamp=time.time(),
        )
        core.start()
        res = core.process(req)
        assert res.status.name == "SUCCESS", res.error

        logger = c.resolve("Logger")
        logger._queue.join()

        all_logs = [
            log for log in logger.get_logs()
            if log.trace_context and log.trace_context.correlation_id == req_id
        ]
        assert all_logs, "Expected logs for correlation_id=T1"

        trace_id = all_logs[0].trace_context.trace_id
        logs = logger.get_logs_by_trace(trace_id)
        assert logs
        assert all(log.trace_context.trace_id == trace_id for log in logs)
        assert all(log.trace_context.correlation_id == req_id for log in logs)

        spans = {log.trace_context.span_id for log in logs if log.trace_context.span_id}
        assert len(spans) > 1
    finally:
        c.shutdown_resources()
        WorkspaceRegistry.unregister(ws)


def test_gate_4_non_blocking_telemetry(tmp_path):
    cfg = SystemConfiguration(
        infrastructure_mode="real",
        db_path=str(tmp_path / "events.db"),
        vector_db_path=str(tmp_path / "vectors.db"),
        telemetry_db_path=str(tmp_path / "telemetry.db"),
    )
    c = DependencyContainer.build_default(config=cfg)
    try:
        logger = c.resolve("Logger")
        t0 = time.time()
        for i in range(50):
            logger.info(
                f"Test log {i}",
                trace_ctx=TraceContext(trace_id="1", span_id="1", correlation_id="1"),
            )
        t1 = time.time()

        assert (t1 - t0) < 0.5
        assert len(logger.get_logs()) == 50
    finally:
        c.shutdown_resources()
