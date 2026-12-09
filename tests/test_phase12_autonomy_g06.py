"""
Pruebas de Certificación de Compuerta G06 — AutonomyEngine Conservador (ADR-021, ADR-002).

Certifica:
1. Cumplimiento de cadencias mínimas (300s N2, 900s N3), deduplicación 24h y límites de pasos/tiempo por tick.
2. Circuit-breaker determinista: CLOSED -> OPEN exactamente tras 2 fallos consecutivos -> HALF_OPEN tras
   enfriamiento -> CLOSED al sanar (y re-apertura a OPEN si falla la sonda).
3. Subordinación estricta a ADR-002: bloqueo fail-closed de acciones mutantes (`is_mutating=True`) sin
   `HumanApprovalReceipt` válido, vigente y coincidente.
"""

from dataclasses import FrozenInstanceError
import pytest

from jarvis.runtime.autonomy_engine import (
    AutonomyCandidateAction,
    AutonomyEngine,
    CircuitState,
    HumanApprovalReceipt,
)
from jarvis.runtime.autonomy_store import (
    AutonomyCadenceAndIdempotencyStore,
    AutonomyLevel,
    AutonomyPolicy,
)


def test_01_adr002_fail_closed_blocks_mutating_actions_without_valid_receipt(tmp_path):
    store = AutonomyCadenceAndIdempotencyStore(db_path=str(tmp_path / "auto_adr002.db"))
    now = [10_000.0]
    engine = AutonomyEngine(store, clock=lambda: now[0])
    ws = "ws_g06_adr002"

    executed_ids = []
    mutating_action = AutonomyCandidateAction(
        action_id="act_rotate_key",
        action_name="rotate_workspace_dek",
        workspace_id=ws,
        window_bucket="2026-12-09",
        is_mutating=True,
        description="Rotación criptográfica de DEK",
    )
    idem_key = mutating_action.resolve_idempotency_key()

    # 1. Sin recibo -> bloqueada fail-closed
    r1 = engine.run_tick(ws, (mutating_action,), lambda a: executed_ids.append(a.action_id), now=now[0])
    assert r1.admitted is True
    assert r1.executed_count == 0
    assert r1.blocked_adr002_count == 1
    assert r1.outcomes[0].status == "BLOCKED_ADR002"
    assert executed_ids == []

    # 2. Recibo rechazado (approved=False), expirado o de otro workspace -> bloqueada
    now[0] += 300.0
    bad_receipts = (
        HumanApprovalReceipt("ap_1", ws, "act_rotate_key", idem_key, "hector", False, now[0], now[0] + 60),
        HumanApprovalReceipt("ap_2", ws, "act_rotate_key", idem_key, "hector", True, now[0] - 100, now[0] - 1),
        HumanApprovalReceipt("ap_3", "ws_other", "act_rotate_key", idem_key, "hector", True, now[0], now[0] + 60),
        HumanApprovalReceipt("ap_4", ws, "act_rotate_key", "idem_wrong", "hector", True, now[0], now[0] + 60),
    )
    r2 = engine.run_tick(
        ws, (mutating_action,), lambda a: executed_ids.append(a.action_id), approvals=bad_receipts, now=now[0]
    )
    assert r2.executed_count == 0
    assert r2.blocked_adr002_count == 1
    assert executed_ids == []

    # 3. Recibo válido y vigente -> ejecutada una sola vez; reintento inmediato en ventana 24h -> DUPLICATE_SKIPPED
    now[0] += 300.0
    valid_receipt = HumanApprovalReceipt(
        approval_id="ap_ok",
        workspace_id=ws,
        action_id="act_rotate_key",
        step_idempotency_key=idem_key,
        approved_by="hector",
        approved=True,
        approved_at=now[0],
        expires_at=now[0] + 600.0,
    )
    r3 = engine.run_tick(
        ws, (mutating_action,), lambda a: executed_ids.append(a.action_id), approvals=(valid_receipt,), now=now[0]
    )
    assert r3.executed_count == 1
    assert r3.outcomes[0].status == "EXECUTED"
    assert executed_ids == ["act_rotate_key"]

    # 4. Siguiente tick (300s después) con la misma acción y mismo recibo -> deduplicada (no re-ejecuta)
    now[0] += 300.0
    r4 = engine.run_tick(
        ws, (mutating_action,), lambda a: executed_ids.append(a.action_id), approvals=(valid_receipt,), now=now[0]
    )
    assert r4.executed_count == 0
    assert r4.duplicate_skipped_count == 1
    assert r4.outcomes[0].status == "DUPLICATE_SKIPPED"
    assert executed_ids == ["act_rotate_key"]

    with pytest.raises((FrozenInstanceError, AttributeError)):
        r4.admitted = False  # type: ignore[misc]


def test_02_deterministic_circuit_breaker_closed_open_half_open_closed(tmp_path):
    store = AutonomyCadenceAndIdempotencyStore(
        db_path=str(tmp_path / "auto_cb.db"),
        policy=AutonomyPolicy(level=AutonomyLevel.N2_CONSERVATIVE, max_consecutive_failures=2),
    )
    now = [20_000.0]
    engine = AutonomyEngine(store, circuit_cooldown_s=600.0, clock=lambda: now[0])
    ws = "ws_g06_cb"

    def _failing_executor(_act):
        raise RuntimeError("transient backend failure")

    # Fallo #1 -> sigue CLOSED (consecutive_failures == 1)
    a1 = AutonomyCandidateAction("a1", "poll_health", ws, "bucket_1")
    r1 = engine.run_tick(ws, (a1,), _failing_executor, now=now[0])
    assert r1.failed_count == 1
    assert r1.circuit_state.state == CircuitState.CLOSED
    assert r1.circuit_state.consecutive_failures == 1

    # Fallo #2 (tras cadencia 300s) -> exactamente aquí abre el circuito: CLOSED -> OPEN
    now[0] += 300.0
    a2 = AutonomyCandidateAction("a2", "poll_health", ws, "bucket_2")
    r2 = engine.run_tick(ws, (a2,), _failing_executor, now=now[0])
    assert r2.failed_count == 1
    assert r2.circuit_state.state == CircuitState.OPEN
    assert r2.circuit_state.consecutive_failures == 2
    assert r2.circuit_state.next_probe_at == now[0] + 600.0

    # Durante el enfriamiento (< 600s) -> tick rechazado por circuit_breaker_open
    now[0] += 400.0
    a3 = AutonomyCandidateAction("a3", "poll_health", ws, "bucket_3")
    r_blocked = engine.run_tick(ws, (a3,), lambda _a: "ok", now=now[0])
    assert r_blocked.admitted is False
    assert r_blocked.reason == "circuit_breaker_open"
    assert r_blocked.circuit_state.state == CircuitState.OPEN

    # Al vencer el enfriamiento (+200s -> total 600s desde OPEN) -> OPEN -> HALF_OPEN
    now[0] += 200.0
    assert engine.get_circuit_state(ws, AutonomyLevel.N2_CONSERVATIVE, now=now[0]).state == CircuitState.HALF_OPEN

    # Sonda fallida en HALF_OPEN -> re-abre inmediatamente a OPEN
    a4 = AutonomyCandidateAction("a4", "poll_health", ws, "bucket_4")
    r_probe_fail = engine.run_tick(ws, (a4,), _failing_executor, now=now[0])
    assert r_probe_fail.admitted is True
    assert r_probe_fail.failed_count == 1
    assert r_probe_fail.circuit_state.state == CircuitState.OPEN

    # Segundo enfriamiento (+600s) -> HALF_OPEN -> sonda exitosa sana el circuito -> CLOSED
    now[0] += 600.0
    assert engine.get_circuit_state(ws, AutonomyLevel.N2_CONSERVATIVE, now=now[0]).state == CircuitState.HALF_OPEN
    a5 = AutonomyCandidateAction("a5", "poll_health", ws, "bucket_5")
    r_healed = engine.run_tick(ws, (a5,), lambda _a: "healthy", now=now[0])
    assert r_healed.admitted is True
    assert r_healed.executed_count == 1
    assert r_healed.circuit_state.state == CircuitState.CLOSED
    assert r_healed.circuit_state.consecutive_failures == 0


def test_03_cadence_n3_900s_and_per_tick_step_and_wall_time_limits(tmp_path):
    store = AutonomyCadenceAndIdempotencyStore(db_path=str(tmp_path / "auto_limits.db"))
    now = [30_000.0]
    engine = AutonomyEngine(
        store,
        max_steps_per_tick=2,
        max_tick_wall_time_s=5.0,
        clock=lambda: now[0],
    )
    ws = "ws_g06_limits"

    # 1. Límite de pasos por tick (max_steps_per_tick=2 sobre 3 candidatos) en N3 (900s)
    cands = (
        AutonomyCandidateAction("s1", "sync_check", ws, "w1"),
        AutonomyCandidateAction("s2", "sync_check", ws, "w2"),
        AutonomyCandidateAction("s3", "sync_check", ws, "w3"),
    )
    r_n3 = engine.run_tick(ws, cands, lambda _a: "ok", level=AutonomyLevel.N3_GUARDED, now=now[0])
    assert r_n3.admitted is True
    assert r_n3.executed_count == 2
    assert r_n3.outcomes[2].status == "SKIPPED_STEP_LIMIT"

    # Tick prematuro en N3 (< 900s) -> rechazado
    now[0] += 899.0
    r_premature = engine.run_tick(ws, (cands[2],), lambda _a: "ok", level=AutonomyLevel.N3_GUARDED, now=now[0])
    assert r_premature.admitted is False
    assert r_premature.reason == "premature_tick_below_min_cadence"

    # 2. Límite de tiempo de pared por tick (max_tick_wall_time_s=5.0)
    now[0] += 1.0  # exactamente 900s desde el tick anterior

    def _slow_executor(_act):
        now[0] += 6.0  # simula acción que consume 6s > 5s límite

    cands_time = (
        AutonomyCandidateAction("t1", "slow_job", ws, "wt1"),
        AutonomyCandidateAction("t2", "slow_job", ws, "wt2"),
    )
    r_time = engine.run_tick(ws, cands_time, _slow_executor, level=AutonomyLevel.N3_GUARDED, now=now[0])
    assert r_time.admitted is True
    assert r_time.executed_count == 1
    assert r_time.outcomes[0].status == "EXECUTED"
    assert r_time.outcomes[1].status == "SKIPPED_TIME_LIMIT"
