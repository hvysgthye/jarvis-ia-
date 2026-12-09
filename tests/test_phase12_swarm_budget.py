"""
Pruebas de SharedMissionBudget Atómico y Contratos Swarm 2.0 (ADR-020 / Etapa 12.3-A).
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
import pytest

from jarvis.agents.budget import BudgetExhaustedError, SharedMissionBudget
from jarvis.agents.contracts import (
    DirectorArbitrationDecision,
    MissionBudgetSpec,
    SwarmAgentRole,
)


def test_01_swarm_contracts_are_deeply_immutable_and_validate_bounds():
    spec = MissionBudgetSpec(max_tokens=1000, max_cost_usd=0.50, max_steps=5, max_wall_time_s=30.0)
    decision = DirectorArbitrationDecision(
        decision_id="arb_001",
        mission_id="mis_001",
        approved=True,
        selected_agent_role=SwarmAgentRole.RESEARCHER,
        rationale="Mejor evidencia verificada.",
        aborted_branches=("branch_timeout",),
    )
    with pytest.raises((FrozenInstanceError, AttributeError)):
        spec.max_tokens = 2000  # type: ignore[misc]
    with pytest.raises((FrozenInstanceError, AttributeError)):
        decision.approved = False  # type: ignore[misc]

    with pytest.raises(ValueError):
        MissionBudgetSpec(max_tokens=0, max_cost_usd=1.0, max_steps=5, max_wall_time_s=10.0)
    with pytest.raises(ValueError):
        MissionBudgetSpec(max_tokens=100, max_cost_usd=-0.01, max_steps=5, max_wall_time_s=10.0)
    with pytest.raises(ValueError):
        MissionBudgetSpec(max_tokens=100, max_cost_usd=1.0, max_steps=0, max_wall_time_s=10.0)
    with pytest.raises(ValueError):
        MissionBudgetSpec(max_tokens=100, max_cost_usd=1.0, max_steps=5, max_wall_time_s=0.0)


def test_02_enforces_all_four_budget_dimensions_atomically():
    now = [100.0]

    def fake_clock() -> float:
        return now[0]

    # 1. Límite de tokens
    b_tok = SharedMissionBudget(
        "mis_tok",
        MissionBudgetSpec(max_tokens=500, max_cost_usd=10.0, max_steps=10, max_wall_time_s=60.0),
        clock=fake_clock,
    )
    r1 = b_tok.reserve(agent_role=SwarmAgentRole.RESEARCHER, tokens=400, cost_usd=0.10, steps=1)
    with pytest.raises(BudgetExhaustedError) as exc_tok:
        b_tok.reserve(agent_role=SwarmAgentRole.CODER, tokens=150, cost_usd=0.05, steps=1)
    assert exc_tok.value.dimension == "tokens"
    # La reserva fallida no alteró ningún contador
    snap = b_tok.snapshot()
    assert snap.reserved_tokens == 400 and snap.reserved_steps == 1
    b_tok.commit(r1.reservation_id, actual_tokens=300, actual_cost_usd=0.08)

    # 2. Límite de coste USD
    b_cost = SharedMissionBudget(
        "mis_cost",
        MissionBudgetSpec(max_tokens=10000, max_cost_usd=0.25, max_steps=10, max_wall_time_s=60.0),
        clock=fake_clock,
    )
    b_cost.reserve(agent_role=SwarmAgentRole.CODER, tokens=100, cost_usd=0.20, steps=1)
    with pytest.raises(BudgetExhaustedError) as exc_cost:
        b_cost.reserve(agent_role=SwarmAgentRole.CRITIC, tokens=100, cost_usd=0.10, steps=1)
    assert exc_cost.value.dimension == "cost_usd"

    # 3. Límite de pasos
    b_steps = SharedMissionBudget(
        "mis_steps",
        MissionBudgetSpec(max_tokens=10000, max_cost_usd=10.0, max_steps=2, max_wall_time_s=60.0),
        clock=fake_clock,
    )
    b_steps.reserve(agent_role=SwarmAgentRole.RESEARCHER, tokens=50, cost_usd=0.01, steps=1)
    b_steps.reserve(agent_role=SwarmAgentRole.EXECUTOR, tokens=50, cost_usd=0.01, steps=1)
    with pytest.raises(BudgetExhaustedError) as exc_steps:
        b_steps.reserve(agent_role=SwarmAgentRole.CRITIC, tokens=10, cost_usd=0.001, steps=1)
    assert exc_steps.value.dimension == "steps"

    # 4. Límite de wall time
    b_time = SharedMissionBudget(
        "mis_time",
        MissionBudgetSpec(max_tokens=10000, max_cost_usd=10.0, max_steps=10, max_wall_time_s=15.0),
        clock=fake_clock,
    )
    now[0] = 115.0
    with pytest.raises(BudgetExhaustedError) as exc_time:
        b_time.reserve(agent_role=SwarmAgentRole.DIRECTOR, tokens=10, cost_usd=0.001, steps=1)
    assert exc_time.value.dimension == "wall_time_s"
    assert b_time.snapshot().exhausted is True


def test_03_release_on_failure_and_partial_commit_restore_unused_quota():
    budget = SharedMissionBudget(
        "mis_release",
        MissionBudgetSpec(max_tokens=1000, max_cost_usd=1.00, max_steps=2, max_wall_time_s=60.0),
    )

    # Reservar y liberar por fallo -> todo vuelve al 100% disponible
    res_fail = budget.reserve(agent_role=SwarmAgentRole.CODER, tokens=800, cost_usd=0.80, steps=1)
    assert budget.snapshot().remaining_tokens == 200
    snap_after_release = budget.release(res_fail.reservation_id)
    assert snap_after_release.remaining_tokens == 1000
    assert snap_after_release.remaining_cost_usd == 1.00
    assert snap_after_release.remaining_steps == 2
    assert snap_after_release.active_reservations == 0
    # Release repetido es idempotente
    assert budget.release(res_fail.reservation_id).remaining_tokens == 1000

    # Commit con consumo real menor devuelve la diferencia al pool
    res_ok = budget.reserve(agent_role=SwarmAgentRole.RESEARCHER, tokens=700, cost_usd=0.70, steps=1)
    snap_after_commit = budget.commit(res_ok.reservation_id, actual_tokens=250, actual_cost_usd=0.20)
    assert snap_after_commit.committed_tokens == 250
    assert snap_after_commit.remaining_tokens == 750
    assert snap_after_commit.committed_cost_usd == pytest.approx(0.20)
    assert snap_after_commit.remaining_cost_usd == pytest.approx(0.80)
    assert snap_after_commit.remaining_steps == 1

    # Doble commit debe fallar explícitamente
    with pytest.raises(ValueError):
        budget.commit(res_ok.reservation_id, actual_tokens=10, actual_cost_usd=0.01)


def test_04_concurrent_threadpool_stress_never_exceeds_budget():
    spec = MissionBudgetSpec(
        max_tokens=1000,
        max_cost_usd=1.00,
        max_steps=10,
        max_wall_time_s=30.0,
    )
    budget = SharedMissionBudget("mis_stress", spec)

    roles = (
        SwarmAgentRole.RESEARCHER,
        SwarmAgentRole.CODER,
        SwarmAgentRole.CRITIC,
        SwarmAgentRole.EXECUTOR,
    )

    def _worker(worker_idx: int) -> str:
        role = roles[worker_idx % len(roles)]
        try:
            res = budget.reserve(agent_role=role, tokens=100, cost_usd=0.10, steps=1)
        except BudgetExhaustedError:
            return "rejected"

        # 1 de cada 4 trabajadores falla y libera su reserva; el resto liquida consumo real <= reservado
        if worker_idx % 4 == 0:
            budget.release(res.reservation_id)
            return "released"

        budget.commit(res.reservation_id, actual_tokens=90, actual_cost_usd=0.09)
        return "committed"

    with ThreadPoolExecutor(max_workers=16) as pool:
        outcomes = list(pool.map(_worker, range(64)))

    snap = budget.snapshot()
    committed_count = outcomes.count("committed")
    assert committed_count > 0
    assert committed_count <= spec.max_steps
    assert snap.active_reservations == 0
    assert snap.committed_tokens <= spec.max_tokens
    assert snap.committed_cost_usd <= spec.max_cost_usd + 1e-9
    assert snap.committed_steps <= spec.max_steps
    assert snap.committed_tokens == committed_count * 90
    assert snap.committed_cost_usd == pytest.approx(committed_count * 0.09)
    assert snap.committed_steps == committed_count
