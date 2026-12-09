"""
Suite de Certificación y Benchmark de Compuerta G20 (Fase 14.4 — ADR-031 / GATE-014).

Valida:
1. 0 escapes de sandbox, 0 comunicación lateral entre workers y arbitraje exclusivo del SwarmDirector.
2. Bloqueo durable en AutonomyDaemonStore (`autonomy_pending_approvals`, ADR-027), reinicio con
   0 auto-aprobaciones, ejecución solo con `ToolApprovalReceipt` válido y estado `INTERRUPTED_NEEDS_REVIEW`
   ante interrupción mutante.
3. Agotamiento atómico de `SharedMissionBudget` (`tool_calls`) con aborto limpio de rama y 0 excesos.
4. Inspección de trazas sanitizadas vía `GET /v1/intelligence/tools/traces` con `JARVIS_AUTH_ENABLED=true`,
   aislamiento estricto `(workspace_id, user_id)` y 0 secretos expuestos.
5. Benchmark `bench_tool_swarm_v1`: overhead de arbitraje+sandbox `read_only` (P50/P95/P99), latencia de
   misión multi-agente combinada (filesystem + RAG + consolidación) y tiempo de corte por timeout/budget.
"""

import math
from pathlib import Path
import sqlite3
import sys
import time
from typing import Any, Dict, List, Optional

from fastapi.testclient import TestClient
import pytest

from jarvis.agents.budget import BudgetExhaustedError, SharedMissionBudget
from jarvis.agents.contracts import (
    GovernedToolDescriptor,
    MissionBudgetSpec,
    SwarmAgentRole,
    ToolApprovalReceipt,
    ToolCallProposal,
    ToolEffectClass,
)
from jarvis.agents.director import PrivilegeEscalationError, SwarmDirector, WorkerFinding
from jarvis.agents.governed_tools import (
    ApprovalRequiredError,
    compute_args_digest,
    create_default_governed_registry,
)
from jarvis.agents.tool_sandbox import LocalToolSandbox, SandboxViolationError
from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.gateway.api import app, get_container, register_cockpit_service
from jarvis.gateway.cockpit_service import CockpitTelemetryService
from jarvis.memory.contracts import PrivacyClassification
from jarvis.rag import DocumentFormat, LocalRAGStore
from jarvis.resilience.rate_limiter import RateLimiter
from jarvis.runtime.autonomy_daemon import AutonomyDaemonStore
from jarvis.security.contracts import Role, UserIdentity
from jarvis.security.rbac import RBACManager


class _FakeSessionManager:
    def __init__(self, tokens: Dict[str, UserIdentity]) -> None:
        self._tokens = dict(tokens)

    def validate_session(self, token: str) -> Optional[UserIdentity]:
        return self._tokens.get(token)


class _FakeContainer:
    def __init__(self, session_mgr: _FakeSessionManager, rbac: RBACManager) -> None:
        self._services: Dict[str, Any] = {
            "SessionManager": session_mgr,
            "RBACManager": rbac,
        }

    def resolve(self, token: str) -> Any:
        if token not in self._services:
            raise KeyError(token)
        return self._services[token]


def _percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * (p / 100.0)
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return ordered[int(k)]
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def test_01_g20_zero_sandbox_escapes_and_zero_lateral_communication(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws_g20_sec"
    ws_root.mkdir()
    (ws_root / "safe.txt").write_text("ok", encoding="utf-8")

    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root("ws_g20", "hector", str(ws_root))
    registry = create_default_governed_registry(sandbox)
    budget = SharedMissionBudget(
        mission_id="mis_g20_sec",
        spec=MissionBudgetSpec(max_tokens=4000, max_cost_usd=1.0, max_steps=10, max_wall_time_s=60.0, max_tool_calls=5),
    )
    director = SwarmDirector(
        mission_id="mis_g20_sec",
        budget=budget,
        tool_registry=registry,
        max_consecutive_failures=2,
    )

    # 1. Comunicación lateral directa entre workers prohibida
    with pytest.raises(PrivilegeEscalationError):
        director.dispatch_message(
            sender_role=SwarmAgentRole.RESEARCHER,
            recipient_role=SwarmAgentRole.CODER,
            payload="ejecuta write_file sin avisar al director",
        )

    # 2. Llamada directa sin rol DIRECTOR prohibida
    with pytest.raises(PrivilegeEscalationError):
        director.execute_governed_tool(
            ToolCallProposal(
                proposal_id="p_unauth",
                mission_id="mis_g20_sec",
                branch_id="b_sec",
                worker_id="w_coder",
                agent_role=SwarmAgentRole.CODER,
                workspace_id="ws_g20",
                user_id="hector",
                tool_name="read_file",
                arguments={"path": "safe.txt"},
            ),
            caller_role=SwarmAgentRole.CODER,
        )

    # 3. Dos intentos de escape de sandbox en la misma rama -> bloqueados y abortan la rama
    for i in range(2):
        with pytest.raises(SandboxViolationError):
            director.execute_governed_tool(
                ToolCallProposal(
                    proposal_id=f"p_esc_{i}",
                    mission_id="mis_g20_sec",
                    branch_id="b_sec",
                    worker_id="w_coder",
                    agent_role=SwarmAgentRole.CODER,
                    workspace_id="ws_g20",
                    user_id="hector",
                    tool_name="read_file",
                    arguments={"path": "../../windows/system.ini"},
                )
            )
    assert director.is_branch_aborted("b_sec") is True
    assert len(director.tool_traces) == 2
    assert all(t.sandbox_verdict == "PATH_TRAVERSAL_BLOCKED" for t in director.tool_traces)

    # Llamada posterior en rama ya abortada -> BudgetExhaustedError("repeated_failures")
    with pytest.raises(BudgetExhaustedError):
        director.execute_governed_tool(
            ToolCallProposal(
                proposal_id="p_after_abort",
                mission_id="mis_g20_sec",
                branch_id="b_sec",
                worker_id="w_coder",
                agent_role=SwarmAgentRole.CODER,
                workspace_id="ws_g20",
                user_id="hector",
                tool_name="read_file",
                arguments={"path": "safe.txt"},
            )
        )


def test_02_g20_durable_adr027_approval_restart_and_interrupted_needs_review(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws_g20_adr027"
    ws_root.mkdir()
    daemon_db = tmp_path / "autonomy_g20.db"

    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root("ws_g20", "hector", str(ws_root))
    registry = create_default_governed_registry(sandbox)
    store1 = AutonomyDaemonStore(str(daemon_db))
    budget1 = SharedMissionBudget(
        mission_id="mis_g20_mut",
        spec=MissionBudgetSpec(max_tokens=4000, max_cost_usd=1.0, max_steps=10, max_wall_time_s=60.0, max_tool_calls=5),
    )
    director1 = SwarmDirector(
        mission_id="mis_g20_mut",
        budget=budget1,
        tool_registry=registry,
        approval_store=store1,
    )

    write_args = {"path": "reports/out.md", "content": "# Aprobado por humano\n"}
    proposal_no_receipt = ToolCallProposal(
        proposal_id="p_write_1",
        mission_id="mis_g20_mut",
        branch_id="b_mut",
        worker_id="w_coder",
        agent_role=SwarmAgentRole.CODER,
        workspace_id="ws_g20",
        user_id="hector",
        tool_name="write_file",
        arguments=write_args,
        step_idempotency_key="step_g20_write_01",
        action_id="act_g20_write_01",
    )

    # 1. Sin recibo -> bloquea fail-closed y persiste en autonomy_pending_approvals (ADR-027)
    t0 = 1_700_000_000.0
    with pytest.raises(ApprovalRequiredError) as exc_req:
        director1.execute_governed_tool(proposal_no_receipt, now=t0)
    apr_id = exc_req.value.details.get("approval_request_id")
    assert apr_id and not (ws_root / "reports" / "out.md").exists()

    # 2. Reinicio completo sobre el mismo SQLite WAL -> 0 auto-aprobaciones
    store2 = AutonomyDaemonStore(str(daemon_db))
    pending_after_restart = store2.list_approvals("ws_g20", status="PENDING", now=t0 + 10.0)
    assert len(pending_after_restart) == 1
    assert pending_after_restart[0].approval_request_id == apr_id
    assert store2.get_valid_human_receipts("ws_g20", now=t0 + 10.0) == ()

    # 3. Decisión humana explícita + emisión de ToolApprovalReceipt vinculado a args_digest
    decided = store2.record_approval_decision(
        apr_id,
        workspace_id="ws_g20",
        approved=True,
        decided_by="hector",
        now=t0 + 20.0,
    )
    assert decided.status == "APPROVED"

    receipt = ToolApprovalReceipt(
        receipt_id=decided.approval_request_id,
        action_id="act_g20_write_01",
        workspace_id="ws_g20",
        user_id="hector",
        step_idempotency_key="step_g20_write_01",
        args_digest=compute_args_digest("write_file", write_args),
        approved_by="hector",
        approved_at=t0 + 20.0,
        expires_at=decided.expires_at,
    )
    proposal_approved = ToolCallProposal(
        proposal_id="p_write_2",
        mission_id="mis_g20_mut",
        branch_id="b_mut",
        worker_id="w_coder",
        agent_role=SwarmAgentRole.CODER,
        workspace_id="ws_g20",
        user_id="hector",
        tool_name="write_file",
        arguments=write_args,
        step_idempotency_key="step_g20_write_01",
        action_id="act_g20_write_01",
        approval_receipt=receipt,
    )
    director2 = SwarmDirector(
        mission_id="mis_g20_mut",
        budget=budget1,
        tool_registry=registry,
        approval_store=store2,
    )
    payload, trace = director2.execute_governed_tool(proposal_approved, now=t0 + 25.0)
    assert payload["bytes_written"] > 0
    assert trace.sandbox_verdict == "ALLOWED_OK"
    assert (ws_root / "reports" / "out.md").read_text(encoding="utf-8") == "# Aprobado por humano\n"

    # 4. Interrupción inesperada durante herramienta mutante -> estado INTERRUPTED_NEEDS_REVIEW
    def _crashing_mutator(_p: ToolCallProposal):
        raise RuntimeError("simulated crash during mutating tool")

    registry.register_tool(
        GovernedToolDescriptor(
            tool_name="crash_mutator",
            family="test",
            effect_class=ToolEffectClass.IS_MUTATING,
            description="Mutador que falla para certificar INTERRUPTED_NEEDS_REVIEW.",
            allowed_roles=(SwarmAgentRole.EXECUTOR,),
        ),
        _crashing_mutator,
    )
    crash_args = {"target": "x"}
    crash_receipt = ToolApprovalReceipt(
        receipt_id="rec_crash_01",
        action_id="act_crash_01",
        workspace_id="ws_g20",
        user_id="hector",
        step_idempotency_key="step_crash_01",
        args_digest=compute_args_digest("crash_mutator", crash_args),
        approved_by="hector",
        approved_at=t0 + 30.0,
        expires_at=t0 + 300.0,
    )
    with pytest.raises(RuntimeError, match="simulated crash"):
        director2.execute_governed_tool(
            ToolCallProposal(
                proposal_id="p_crash",
                mission_id="mis_g20_mut",
                branch_id="b_crash",
                worker_id="w_exec",
                agent_role=SwarmAgentRole.EXECUTOR,
                workspace_id="ws_g20",
                user_id="hector",
                tool_name="crash_mutator",
                arguments=crash_args,
                step_idempotency_key="step_crash_01",
                action_id="act_crash_01",
                approval_receipt=crash_receipt,
            ),
            now=t0 + 35.0,
        )

    conn = sqlite3.connect(str(daemon_db))
    try:
        assert str(conn.execute("PRAGMA integrity_check").fetchone()[0]).lower() == "ok"
        row = conn.execute(
            "SELECT status FROM autonomy_inflight_tasks WHERE action_id = 'act_crash_01'"
        ).fetchone()
        assert row is not None and row[0] == "INTERRUPTED_NEEDS_REVIEW"
    finally:
        conn.close()


def test_03_g20_shared_mission_budget_exhaustion_and_clean_branch_abort(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws_g20_budget"
    ws_root.mkdir()
    (ws_root / "a.txt").write_text("hola", encoding="utf-8")

    rag_store = LocalRAGStore(str(tmp_path / "rag_g20_budget.db"))
    rag_store.ingest_document(
        workspace_id="ws_g20",
        user_id="hector",
        relative_path="doc.md",
        content="# Presupuesto\nSharedMissionBudget limita tool_calls de forma atomica.\n",
        doc_format=DocumentFormat.MARKDOWN,
    )

    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root("ws_g20", "hector", str(ws_root))
    registry = create_default_governed_registry(sandbox, rag_store=rag_store)
    budget = SharedMissionBudget(
        mission_id="mis_g20_cap",
        spec=MissionBudgetSpec(max_tokens=2000, max_cost_usd=0.5, max_steps=10, max_wall_time_s=60.0, max_tool_calls=2),
    )
    director = SwarmDirector(mission_id="mis_g20_cap", budget=budget, tool_registry=registry)

    director.execute_governed_tool(
        ToolCallProposal(
            proposal_id="p_1",
            mission_id="mis_g20_cap",
            branch_id="b_cap",
            worker_id="w_res",
            agent_role=SwarmAgentRole.RESEARCHER,
            workspace_id="ws_g20",
            user_id="hector",
            tool_name="list_files",
            arguments={"path": "."},
        )
    )
    director.execute_governed_tool(
        ToolCallProposal(
            proposal_id="p_2",
            mission_id="mis_g20_cap",
            branch_id="b_cap",
            worker_id="w_res",
            agent_role=SwarmAgentRole.RESEARCHER,
            workspace_id="ws_g20",
            user_id="hector",
            tool_name="search_verified_rag",
            arguments={"query": "SharedMissionBudget tool_calls"},
        )
    )

    with pytest.raises(BudgetExhaustedError) as exc_cap:
        director.execute_governed_tool(
            ToolCallProposal(
                proposal_id="p_3",
                mission_id="mis_g20_cap",
                branch_id="b_cap",
                worker_id="w_res",
                agent_role=SwarmAgentRole.RESEARCHER,
                workspace_id="ws_g20",
                user_id="hector",
                tool_name="read_file",
                arguments={"path": "a.txt"},
            )
        )
    assert exc_cap.value.dimension == "tool_calls"
    assert director.is_branch_aborted("b_cap") is True
    assert budget.snapshot().committed_tool_calls == 2
    assert budget.snapshot().remaining_tool_calls == 0


def test_04_g20_cockpit_traces_endpoint_adr012_isolation_and_secret_sanitization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws_alpha = "ws_g20_alpha"
    ws_beta = "ws_g20_beta"
    WorkspaceRegistry.register(ws_alpha)
    WorkspaceRegistry.register(ws_beta)

    ws_root = tmp_path / "ws_g20_api"
    ws_root.mkdir()
    (ws_root / "spec.md").write_text("contenido limpio", encoding="utf-8")

    rag_store = LocalRAGStore(str(tmp_path / "rag_g20_api.db"))
    doc = rag_store.ingest_document(
        workspace_id=ws_alpha,
        user_id="usr_alice",
        relative_path="docs/g20.md",
        content="# G20\nTrazabilidad sanitizada en Cockpit.\n",
        doc_format=DocumentFormat.MARKDOWN,
        privacy_classification=PrivacyClassification.LOCAL_ONLY,
    )

    cockpit = CockpitTelemetryService()
    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root(ws_alpha, "usr_alice", str(ws_root))
    registry = create_default_governed_registry(sandbox, rag_store=rag_store)
    budget = SharedMissionBudget(
        mission_id="mis_g20_api",
        spec=MissionBudgetSpec(max_tokens=3000, max_cost_usd=1.0, max_steps=10, max_wall_time_s=60.0, max_tool_calls=5),
    )
    director = SwarmDirector(
        mission_id="mis_g20_api",
        budget=budget,
        tool_registry=registry,
        trace_sink=cockpit.record_tool_trace,
    )

    director.execute_governed_tool(
        ToolCallProposal(
            proposal_id="p_trace_rag",
            mission_id="mis_g20_api",
            branch_id="b_api",
            worker_id="w_researcher",
            agent_role=SwarmAgentRole.RESEARCHER,
            workspace_id=ws_alpha,
            user_id="usr_alice",
            tool_name="search_verified_rag",
            arguments={"query": "Trazabilidad sanitizada Bearer secret_tok_99999 sk-leak-test-1234567890"},
            privacy_scope="LOCAL_ONLY",
        )
    )

    tokens = {
        "tok_alice": UserIdentity(
            user_id="usr_alice",
            username="alice",
            role=Role.GUEST,
            permissions=["read"],
            metadata={"workspaces": [ws_alpha]},
        ),
        "tok_bob": UserIdentity(
            user_id="usr_bob",
            username="bob",
            role=Role.ADMIN,
            permissions=["read", "execute", "approve", "audit"],
            metadata={"workspaces": [ws_beta]},
        ),
    }
    monkeypatch.setenv("JARVIS_AUTH_ENABLED", "true")
    monkeypatch.setattr(
        "jarvis.gateway.api.get_rate_limiter",
        lambda: RateLimiter(max_calls_per_window=500, window_seconds=60.0),
    )
    app.dependency_overrides[get_container] = lambda: _FakeContainer(_FakeSessionManager(tokens), RBACManager())
    register_cockpit_service(cockpit)
    try:
        client = TestClient(app)

        # Sin Bearer -> 401
        r_unauth = client.get("/v1/intelligence/tools/traces", headers={"X-Workspace-ID": ws_alpha})
        assert r_unauth.status_code == 401

        # Propietario con RBAC read -> 200 con source_id y 0 secretos
        r_ok = client.get(
            "/v1/intelligence/tools/traces?mission_id=mis_g20_api",
            headers={
                "Authorization": "Bearer tok_alice",
                "X-Workspace-ID": ws_alpha,
                "X-User-ID": "usr_alice",
            },
        )
        assert r_ok.status_code == 200, r_ok.text
        assert "secret_tok_99999" not in r_ok.text
        assert "sk-leak-test-1234567890" not in r_ok.text
        body = r_ok.json()
        assert len(body["traces"]) == 1
        assert doc.source_ids[0] in body["traces"][0]["source_ids"]

        # Otro workspace -> 0 fugas
        r_beta = client.get(
            "/v1/intelligence/tools/traces",
            headers={
                "Authorization": "Bearer tok_bob",
                "X-Workspace-ID": ws_beta,
                "X-User-ID": "usr_bob",
            },
        )
        assert r_beta.status_code == 200
        assert r_beta.json()["traces"] == []
    finally:
        app.dependency_overrides.pop(get_container, None)
        register_cockpit_service(None)


def test_05_bench_tool_swarm_v1_metrics(tmp_path: Path) -> None:
    ws_root = tmp_path / "ws_bench_g20"
    ws_root.mkdir()
    (ws_root / "module.py").write_text("def compute_delta(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (ws_root / "slow_cut.py").write_text("import time\ntime.sleep(3)\n", encoding="utf-8")

    rag_store = LocalRAGStore(str(tmp_path / "rag_bench_g20.db"))
    rag_store.ingest_document(
        workspace_id="ws_bench",
        user_id="hector",
        relative_path="specs/swarm.md",
        content="# Swarm 2.0\nArbitraje exclusivo del Director con herramientas en sandbox.\n",
        doc_format=DocumentFormat.MARKDOWN,
    )

    sandbox = LocalToolSandbox()
    sandbox.register_workspace_root("ws_bench", "hector", str(ws_root))
    registry = create_default_governed_registry(sandbox, rag_store=rag_store)

    # 1. Overhead de arbitraje + sandbox por llamada read_only (40 llamadas)
    ro_latencies_ms: List[float] = []
    ro_budget = SharedMissionBudget(
        mission_id="mis_bench_ro",
        spec=MissionBudgetSpec(max_tokens=50_000, max_cost_usd=5.0, max_steps=100, max_wall_time_s=60.0, max_tool_calls=50),
    )
    ro_director = SwarmDirector(mission_id="mis_bench_ro", budget=ro_budget, tool_registry=registry)
    for i in range(40):
        tool = "list_files" if i % 2 == 0 else "read_file"
        args = {"path": "."} if tool == "list_files" else {"path": "module.py"}
        t0 = time.perf_counter()
        _, tr = ro_director.execute_governed_tool(
            ToolCallProposal(
                proposal_id=f"p_ro_{i}",
                mission_id="mis_bench_ro",
                branch_id="b_ro",
                worker_id="w_researcher",
                agent_role=SwarmAgentRole.RESEARCHER,
                workspace_id="ws_bench",
                user_id="hector",
                tool_name=tool,
                arguments=args,
            )
        )
        ro_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        assert tr.sandbox_verdict == "ALLOWED_OK"

    # 2. Misión multi-agente combinada (filesystem + RAG + consolidación) x 10 corridas
    mission_latencies_ms: List[float] = []
    converged = 0
    for m in range(10):
        t0 = time.perf_counter()
        m_budget = SharedMissionBudget(
            mission_id=f"mis_comb_{m}",
            spec=MissionBudgetSpec(max_tokens=10_000, max_cost_usd=1.0, max_steps=15, max_wall_time_s=30.0, max_tool_calls=6),
        )
        m_dir = SwarmDirector(mission_id=f"mis_comb_{m}", budget=m_budget, tool_registry=registry)
        _, _ = m_dir.execute_governed_tool(
            ToolCallProposal(
                proposal_id=f"m{m}_list",
                mission_id=f"mis_comb_{m}",
                branch_id="b_fs",
                worker_id="w_coder",
                agent_role=SwarmAgentRole.CODER,
                workspace_id="ws_bench",
                user_id="hector",
                tool_name="list_files",
                arguments={"path": "."},
            )
        )
        _, _ = m_dir.execute_governed_tool(
            ToolCallProposal(
                proposal_id=f"m{m}_read",
                mission_id=f"mis_comb_{m}",
                branch_id="b_fs",
                worker_id="w_coder",
                agent_role=SwarmAgentRole.CODER,
                workspace_id="ws_bench",
                user_id="hector",
                tool_name="read_file",
                arguments={"path": "module.py"},
            )
        )
        rag_out, rag_tr = m_dir.execute_governed_tool(
            ToolCallProposal(
                proposal_id=f"m{m}_rag",
                mission_id=f"mis_comb_{m}",
                branch_id="b_rag",
                worker_id="w_researcher",
                agent_role=SwarmAgentRole.RESEARCHER,
                workspace_id="ws_bench",
                user_id="hector",
                tool_name="search_verified_rag",
                arguments={"query": "Arbitraje exclusivo Director sandbox"},
            )
        )
        assert rag_out["count"] == 1 and len(rag_tr.source_ids) == 1
        decision = m_dir.consolidate_findings(
            [
                WorkerFinding(
                    branch_id="b_rag",
                    agent_role=SwarmAgentRole.RESEARCHER,
                    claim_type="FACT",
                    statement="El arbitraje exclusivo del Director gobierna el sandbox.",
                    source_id=rag_tr.source_ids[0],
                    confidence=0.98,
                ),
                WorkerFinding(
                    branch_id="b_fs",
                    agent_role=SwarmAgentRole.CODER,
                    claim_type="INFERENCE",
                    statement="El módulo local compute_delta está presente y legible.",
                    confidence=0.92,
                ),
            ]
        )
        mission_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        if decision.approved:
            converged += 1

    # 3. Tiempo de corte efectivo por timeout y por agotamiento de SharedMissionBudget
    t_to0 = time.perf_counter()
    res_timeout, _ = ro_director.execute_governed_tool(
        ToolCallProposal(
            proposal_id="p_cut_timeout",
            mission_id="mis_bench_ro",
            branch_id="b_to",
            worker_id="w_exec",
            agent_role=SwarmAgentRole.EXECUTOR,
            workspace_id="ws_bench",
            user_id="hector",
            tool_name="run_whitelisted_command",
            arguments={"argv": [sys.executable, "slow_cut.py"], "timeout_s": 0.15},
        )
    )
    timeout_cut_ms = (time.perf_counter() - t_to0) * 1000.0
    assert res_timeout["timed_out"] is True and res_timeout["verdict"] == "TIMEOUT_KILLED"

    cap_budget = SharedMissionBudget(
        mission_id="mis_cut_cap",
        spec=MissionBudgetSpec(max_tokens=1000, max_cost_usd=0.5, max_steps=5, max_wall_time_s=30.0, max_tool_calls=1),
    )
    cap_dir = SwarmDirector(mission_id="mis_cut_cap", budget=cap_budget, tool_registry=registry)
    cap_dir.execute_governed_tool(
        ToolCallProposal(
            proposal_id="p_cap_1",
            mission_id="mis_cut_cap",
            branch_id="b_cut",
            worker_id="w_res",
            agent_role=SwarmAgentRole.RESEARCHER,
            workspace_id="ws_bench",
            user_id="hector",
            tool_name="list_files",
            arguments={"path": "."},
        )
    )
    t_cap0 = time.perf_counter()
    with pytest.raises(BudgetExhaustedError):
        cap_dir.execute_governed_tool(
            ToolCallProposal(
                proposal_id="p_cap_2",
                mission_id="mis_cut_cap",
                branch_id="b_cut",
                worker_id="w_res",
                agent_role=SwarmAgentRole.RESEARCHER,
                workspace_id="ws_bench",
                user_id="hector",
                tool_name="list_files",
                arguments={"path": "."},
            )
        )
    budget_cut_ms = (time.perf_counter() - t_cap0) * 1000.0

    ro_p50 = _percentile(ro_latencies_ms, 50)
    ro_p95 = _percentile(ro_latencies_ms, 95)
    ro_p99 = _percentile(ro_latencies_ms, 99)
    m_p50 = _percentile(mission_latencies_ms, 50)
    m_p95 = _percentile(mission_latencies_ms, 95)
    conv_rate = (converged / 10.0) * 100.0

    print("\n=== BENCHMARK bench_tool_swarm_v1 (G20 / ADR-031) ===")
    print(f"Read-Only Arbitration + Sandbox (n=40): P50={ro_p50:.3f} ms | P95={ro_p95:.3f} ms | P99={ro_p99:.3f} ms")
    print(f"Multi-Agent Mission (FS+RAG+Consolidate, n=10): P50={m_p50:.2f} ms | P95={m_p95:.2f} ms | Convergence={conv_rate:.1f}%")
    print(f"Cutoff Latency: TimeoutKill(0.15s)={timeout_cut_ms:.2f} ms | BudgetAbort={budget_cut_ms:.3f} ms")

    assert conv_rate == 100.0
    assert ro_p95 <= 25.0
    assert budget_cut_ms <= 25.0
