"""
Pruebas de Certificación de Compuerta G05 — Swarm 2.0 y SwarmDirector (ADR-020, CONST-002).

Verifica:
1. Arbitraje exclusivo de SwarmAgentRole.DIRECTOR (aprobación de sub-planes y consolidación).
2. Bloqueo estricto de comunicación lateral directa entre trabajadores (PrivilegeEscalationError).
3. Bloqueo estricto de escalado de roles y capacidades fuera de matriz o permitted_tools.
4. Validación epistémica en consolidación (rechazo de FACT sin source_id y separación FACT/INFERENCE/PROPOSAL).
5. Corte controlado ante agotamiento de presupuesto o fallos repetidos en rama.
6. Integración opcional en SwarmOrchestrator conservando 100% retrocompatibilidad.
"""

import pytest

from jarvis.agents.budget import BudgetExhaustedError, SharedMissionBudget
from jarvis.agents.contracts import MissionBudgetSpec, SwarmAgentRole
from jarvis.agents.director import (
    PrivilegeEscalationError,
    SwarmDirector,
    WorkerFinding,
    WorkerSubPlan,
)
from jarvis.agents.orchestration import SwarmOrchestrator
from jarvis.cognition.engine import CognitiveEngine
from jarvis.core.contracts import EnrichedContext, ExecutionPlan, IntentType, ParsedIntent
from jarvis.events.event_bus import SystemEventBus
from jarvis.events.workspace_registry import WorkspaceRegistry


def _make_director(
    *,
    max_tokens: int = 1000,
    max_cost_usd: float = 1.0,
    max_steps: int = 5,
    permitted_tools=None,
    max_consecutive_failures: int = 2,
) -> SwarmDirector:
    budget = SharedMissionBudget(
        mission_id="mis_g05",
        spec=MissionBudgetSpec(
            max_tokens=max_tokens,
            max_cost_usd=max_cost_usd,
            max_steps=max_steps,
            max_wall_time_s=60.0,
        ),
    )
    return SwarmDirector(
        mission_id="mis_g05",
        budget=budget,
        permitted_tools=permitted_tools,
        max_consecutive_failures=max_consecutive_failures,
    )


def test_01_exclusive_director_authority_and_lateral_communication_block():
    director = _make_director()

    subplan = WorkerSubPlan(
        branch_id="b_research_1",
        agent_role=SwarmAgentRole.RESEARCHER,
        objective="Investigar invariantes ADR-020",
        requested_capabilities=("WORKSPACE_FILE_READ",),
        estimated_tokens=150,
        estimated_cost_usd=0.02,
        estimated_steps=1,
    )

    # Un trabajador NO puede aprobar sub-planes ni consolidar
    for non_director in (
        SwarmAgentRole.RESEARCHER,
        SwarmAgentRole.CODER,
        SwarmAgentRole.CRITIC,
        SwarmAgentRole.EXECUTOR,
    ):
        with pytest.raises(PrivilegeEscalationError):
            director.approve_and_reserve_subplan(subplan, caller_role=non_director)
        with pytest.raises(PrivilegeEscalationError):
            director.consolidate_findings((), caller_role=non_director)

    # Comunicación lateral directa entre trabajadores -> bloqueada
    with pytest.raises(PrivilegeEscalationError, match="lateral"):
        director.dispatch_message(
            sender_role=SwarmAgentRole.RESEARCHER,
            recipient_role=SwarmAgentRole.CODER,
            payload="edita este archivo directo",
        )
    with pytest.raises(PrivilegeEscalationError, match="lateral"):
        director.dispatch_message(
            sender_role=SwarmAgentRole.CODER,
            recipient_role=SwarmAgentRole.EXECUTOR,
            payload="ejecuta deploy sin director",
        )

    # Sub-plan que intenta target_peer_role lateral -> bloqueado
    lateral_plan = WorkerSubPlan(
        branch_id="b_lateral",
        agent_role=SwarmAgentRole.RESEARCHER,
        objective="Pasar directo a CODER",
        target_peer_role=SwarmAgentRole.CODER,
    )
    with pytest.raises(PrivilegeEscalationError, match="lateral"):
        director.approve_and_reserve_subplan(lateral_plan, caller_role=SwarmAgentRole.DIRECTOR)

    # Tráfico válido DIRECTOR <-> WORKER funciona
    routed_down = director.dispatch_message(
        sender_role=SwarmAgentRole.DIRECTOR,
        recipient_role=SwarmAgentRole.RESEARCHER,
        payload="audita docs",
    )
    routed_up = director.dispatch_message(
        sender_role=SwarmAgentRole.RESEARCHER,
        recipient_role=SwarmAgentRole.DIRECTOR,
        payload="hallazgo listo",
    )
    assert routed_down["recipient_role"] == "RESEARCHER"
    assert routed_up["recipient_role"] == "DIRECTOR"


def test_02_privilege_and_capability_escalation_is_strictly_blocked():
    director = _make_director(
        permitted_tools=("WORKSPACE_FILE_READ", "LLM_CAPABILITY", "code_edit"),
    )

    # RESEARCHER intentando pedir OS_TOOL_CAPABILITY -> bloqueado por matriz de rol
    bad_role_cap = WorkerSubPlan(
        branch_id="b_esc_1",
        agent_role=SwarmAgentRole.RESEARCHER,
        objective="Ejecutar shell",
        requested_capabilities=("OS_TOOL_CAPABILITY",),
    )
    with pytest.raises(PrivilegeEscalationError):
        director.approve_and_reserve_subplan(bad_role_cap)

    # CODER intentando pedir sandbox_exec fuera de permitted_tools de la misión -> bloqueado
    outside_mission = WorkerSubPlan(
        branch_id="b_esc_2",
        agent_role=SwarmAgentRole.CODER,
        objective="Correr sandbox no autorizado en esta misión",
        requested_capabilities=("sandbox_exec",),
    )
    with pytest.raises(PrivilegeEscalationError):
        director.approve_and_reserve_subplan(outside_mission)

    # Sub-plan intentando asumir rol DIRECTOR -> bloqueado
    impersonate_director = WorkerSubPlan(
        branch_id="b_esc_3",
        agent_role=SwarmAgentRole.DIRECTOR,
        objective="Auto-elevar privilegio",
    )
    with pytest.raises(PrivilegeEscalationError):
        director.approve_and_reserve_subplan(impersonate_director)

    # Sub-plan válido de CODER dentro de matriz + permitted_tools -> aprobado y reservado
    valid_coder = WorkerSubPlan(
        branch_id="b_coder_ok",
        agent_role=SwarmAgentRole.CODER,
        objective="Implementar patch",
        requested_capabilities=("WORKSPACE_FILE_READ", "code_edit"),
        estimated_tokens=200,
        estimated_cost_usd=0.05,
        estimated_steps=1,
    )
    res = director.approve_and_reserve_subplan(valid_coder)
    assert res.reserved_tokens == 200
    director.complete_branch("b_coder_ok", actual_tokens=180, actual_cost_usd=0.04)
    assert director.budget.snapshot().committed_tokens == 180


def test_03_epistemic_consolidation_rejects_ungrounded_facts_and_emits_decision():
    director = _make_director()

    # FACT sin source_id -> rechazado estrictamente (CONST-002)
    ungrounded = (
        WorkerFinding(
            branch_id="b_bad",
            agent_role=SwarmAgentRole.RESEARCHER,
            claim_type="FACT",
            statement="La base ya está migrada",
            source_id=None,
        ),
    )
    with pytest.raises(ValueError, match="source_id"):
        director.consolidate_findings(ungrounded)

    # Hallazgos válidos: FACT con source_id + INFERENCE + PROPOSAL con mutación -> decisión consolidada
    valid_findings = (
        WorkerFinding(
            branch_id="b_res",
            agent_role=SwarmAgentRole.RESEARCHER,
            claim_type="FACT",
            statement="ADR-020 impone SharedMissionBudget atómico.",
            source_id="adr_020",
            confidence=1.0,
        ),
        WorkerFinding(
            branch_id="b_cri",
            agent_role=SwarmAgentRole.CRITIC,
            claim_type="INFERENCE",
            statement="El presupuesto acotado impide bucles LLM.",
            confidence=0.92,
        ),
        WorkerFinding(
            branch_id="b_exe",
            agent_role=SwarmAgentRole.EXECUTOR,
            claim_type="PROPOSAL",
            statement="Aplicar rotación de claves tras confirmación del usuario.",
            confidence=0.85,
            requires_mutation=True,
        ),
    )
    decision = director.consolidate_findings(valid_findings)
    assert decision.approved is True
    assert decision.selected_agent_role == SwarmAgentRole.RESEARCHER
    assert decision.requires_user_confirmation is True
    assert "[FACT | source=adr_020]" in decision.consolidated_summary
    assert "[INFERENCE | conf=0.92]" in decision.consolidated_summary
    assert "[PROPOSAL]" in decision.consolidated_summary


def test_04_controlled_cutoff_on_budget_exhaustion_and_repeated_failures():
    director = _make_director(max_tokens=300, max_cost_usd=0.50, max_steps=3, max_consecutive_failures=2)

    # 1. Fallos repetidos (>= 2) en una rama -> liberación de cuota y aborto controlado
    flaky_plan = WorkerSubPlan(
        branch_id="b_flaky",
        agent_role=SwarmAgentRole.CODER,
        objective="Intento inestable",
        estimated_tokens=100,
        estimated_cost_usd=0.05,
        estimated_steps=1,
    )
    r1 = director.approve_and_reserve_subplan(flaky_plan)
    assert director.record_branch_failure("b_flaky", reservation_id=r1.reservation_id) is False
    assert director.budget.snapshot().remaining_tokens == 300  # liberado

    r2 = director.approve_and_reserve_subplan(flaky_plan)
    assert director.record_branch_failure("b_flaky", reservation_id=r2.reservation_id) is True
    assert director.is_branch_aborted("b_flaky") is True
    assert director.budget.snapshot().remaining_tokens == 300  # liberado tras aborto

    # Reintentar la rama ya abortada debe cortar inmediatamente
    with pytest.raises(BudgetExhaustedError) as exc_rep:
        director.approve_and_reserve_subplan(flaky_plan)
    assert exc_rep.value.dimension == "repeated_failures"

    # 2. Agotamiento de presupuesto -> corta y registra rama abortada
    heavy_plan = WorkerSubPlan(
        branch_id="b_heavy",
        agent_role=SwarmAgentRole.RESEARCHER,
        objective="Consulta gigante",
        estimated_tokens=500,
        estimated_cost_usd=0.10,
        estimated_steps=1,
    )
    with pytest.raises(BudgetExhaustedError) as exc_tok:
        director.approve_and_reserve_subplan(heavy_plan)
    assert exc_tok.value.dimension == "tokens"
    assert "b_heavy" in director.aborted_branches

    # Consolidación sin hallazgos exitosos -> corte controlado limpio (approved=False)
    cutoff_decision = director.consolidate_findings(())
    assert cutoff_decision.approved is False
    assert set(cutoff_decision.aborted_branches) == {"b_flaky", "b_heavy"}


def test_05_swarm_orchestrator_integration_and_backward_compatibility():
    ws_id = "ws_swarm_g05"
    WorkspaceRegistry.register(ws_id)
    bus = SystemEventBus()
    cog = CognitiveEngine()

    # 1. Retrocompatibilidad 100% sin director ni budget
    legacy_orch = SwarmOrchestrator(event_bus=bus, cognitive_engine=cog)
    plan = ExecutionPlan(
        plan_id="plan_legacy",
        intent=ParsedIntent(intent_type=IntentType.QUERY, confidence=0.9),
        assigned_target="LLM_CAPABILITY",
    )
    ctx = EnrichedContext(workspace_id=ws_id, user_id="hector", session_metadata={"correlation_id": "mis_leg_1"})
    legacy_res = legacy_orch.execute_swarm(plan, ctx)
    assert legacy_res.success is True
    assert legacy_res.status_name == "DISPATCHED"

    # 2. Con SwarmDirector + SharedMissionBudget insuficiente -> corte controlado BUDGET_EXHAUSTED
    tight_director = _make_director(max_tokens=50, max_cost_usd=0.05, max_steps=1)
    governed_orch = SwarmOrchestrator(event_bus=bus, cognitive_engine=cog, director=tight_director)
    ctx_tight = EnrichedContext(
        workspace_id=ws_id,
        user_id="hector",
        session_metadata={"correlation_id": "mis_tight_1", "branch_estimated_tokens": 200},
    )
    cutoff_res = governed_orch.execute_swarm(plan, ctx_tight)
    assert cutoff_res.success is False
    assert cutoff_res.status_name == "BUDGET_EXHAUSTED"

    # 3. Con SwarmDirector con presupuesto suficiente -> despacha y consolida vía Director
    ok_director = _make_director(max_tokens=1000, max_cost_usd=1.0, max_steps=4)
    ok_orch = SwarmOrchestrator(event_bus=bus, cognitive_engine=cog, director=ok_director)
    ctx_ok = EnrichedContext(
        workspace_id=ws_id,
        user_id="hector",
        session_metadata={"correlation_id": "mis_ok_1", "branch_estimated_tokens": 120},
    )
    ok_res = ok_orch.execute_swarm(plan, ctx_ok)
    assert ok_res.success is True
    assert ok_director.budget.snapshot().reserved_tokens == 240  # 2 branches * 120

    arb = ok_orch.consolidate_with_director(
        (
            WorkerFinding(
                branch_id="b1",
                agent_role=SwarmAgentRole.RESEARCHER,
                claim_type="FACT",
                statement="Swarm 2.0 operativo con arbitraje exclusivo.",
                source_id="src_swarm_1",
            ),
        )
    )
    assert arb.approved is True
    assert "[FACT | source=src_swarm_1]" in arb.consolidated_summary
