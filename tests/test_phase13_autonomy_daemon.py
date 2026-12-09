"""
Pruebas de Ciclo de Vida, Lease de Instancia Única, Recuperación Post-Reinicio y ADR-002
para AutonomyDaemonRunner (ADR-027 / Micro-paso 13.4-A).

Cubre:
1. Ciclo de vida completo (`INIT -> BOOTSTRAP_RECOVERY -> RUNNING -> PAUSED -> DRAINING -> STOPPED`).
2. Lock exclusivo de instancia única (`DaemonLeaseConflictError`) y recuperación de lease huérfano expirado.
3. Persistencia del circuit-breaker `OPEN` tras reinicio (jamás se resetea a `CLOSED`) y recuperación `HALF_OPEN -> CLOSED`.
4. Cola durable `autonomy_pending_approvals`: 0 auto-aprobaciones tras reinicio o expiración (`EXPIRED`),
   ejecución única solo tras `HumanApprovalReceipt` explícito vigente.
5. Tareas interrumpidas tras caída abrupta: `is_mutating=True` -> `INTERRUPTED_NEEDS_REVIEW` (sin re-ejecutar),
   `is_mutating=False` -> `REQUEUED` bajo su misma `step_idempotency_key`.
6. Verificación AST de inmutabilidad (`@dataclass(frozen=True)`) en `codigo/jarvis/runtime/autonomy_daemon.py`.
"""

import ast
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import List

import pytest

from jarvis.runtime.autonomy_daemon import (
    AutonomyDaemonRunner,
    AutonomyDaemonStore,
    DaemonBootstrapReport,
    DaemonLeaseConflictError,
    DaemonLifecycleState,
    DaemonMetricsSnapshot,
    InflightTaskRecord,
    PendingApprovalRecord,
)
from jarvis.runtime.autonomy_engine import AutonomyCandidateAction, CircuitState
from jarvis.runtime.autonomy_store import AutonomyLevel, AutonomyPolicy


def _make_action(
    *,
    action_id: str,
    workspace_id: str = "ws_daemon",
    window_bucket: str = "2026-12-09T14:00",
    is_mutating: bool = False,
    requires_human_approval: bool = False,
) -> AutonomyCandidateAction:
    return AutonomyCandidateAction(
        action_id=action_id,
        action_name=f"op_{action_id}",
        workspace_id=workspace_id,
        window_bucket=window_bucket,
        payload_fingerprint=f"fp_{action_id}",
        is_mutating=is_mutating,
        requires_human_approval=requires_human_approval,
        description=f"Descripción segura de {action_id}",
    )


def test_01_lifecycle_single_instance_lock_and_orphan_lease_recovery(tmp_path: Path) -> None:
    db_path = str(tmp_path / "daemon_lease.db")
    clock = [10_000.0]

    runner_a = AutonomyDaemonRunner(
        workspace_id="ws_lease",
        db_path=db_path,
        owner_id="owner_A",
        lease_ttl_s=30.0,
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    assert runner_a.state == DaemonLifecycleState.INIT

    # No admite ticks antes de bootstrap()
    with pytest.raises(RuntimeError):
        runner_a.run_once([], lambda _: None)

    boot_a = runner_a.bootstrap()
    assert runner_a.state == DaemonLifecycleState.RUNNING
    assert boot_a.integrity_ok is True
    assert boot_a.recovered_orphaned_lease is False

    # Segunda instancia en el mismo workspace mientras lease sigue vigente -> DaemonLeaseConflictError
    runner_b = AutonomyDaemonRunner(
        workspace_id="ws_lease",
        db_path=db_path,
        owner_id="owner_B",
        lease_ttl_s=30.0,
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    with pytest.raises(DaemonLeaseConflictError) as exc_info:
        runner_b.bootstrap()
    assert exc_info.value.holder_owner_id == "owner_A"
    assert runner_b.state == DaemonLifecycleState.STOPPED

    # Pause / resume
    runner_a.pause()
    assert runner_a.state == DaemonLifecycleState.PAUSED
    with pytest.raises(RuntimeError):
        runner_a.run_once([], lambda _: None)
    runner_a.resume()
    assert runner_a.state == DaemonLifecycleState.RUNNING

    # Simular caída abrupta de owner_A (no llama shutdown) y expiración del lease (+35s)
    clock[0] += 35.0
    runner_c = AutonomyDaemonRunner(
        workspace_id="ws_lease",
        db_path=db_path,
        owner_id="owner_C",
        lease_ttl_s=30.0,
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    boot_c = runner_c.bootstrap()
    assert boot_c.recovered_orphaned_lease is True
    assert runner_c.state == DaemonLifecycleState.RUNNING

    # Apagado ordenado DRAINING -> STOPPED libera el lease y verifica integridad
    metrics = runner_c.shutdown(drain_timeout_s=1.0)
    assert runner_c.state == DaemonLifecycleState.STOPPED
    assert metrics.state == DaemonLifecycleState.STOPPED
    assert metrics.drain_duration_ms >= 0.0
    assert runner_c.daemon_store.verify_integrity() is True

    # Tras apagado ordenado, nueva instancia adquiere inmediatamente sin conflicto ni lease huérfano
    runner_d = AutonomyDaemonRunner(
        workspace_id="ws_lease",
        db_path=db_path,
        owner_id="owner_D",
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    boot_d = runner_d.bootstrap()
    assert boot_d.recovered_orphaned_lease is False
    runner_d.shutdown()


def test_02_circuit_breaker_open_persists_across_restart_and_heals_after_cooldown(tmp_path: Path) -> None:
    db_path = str(tmp_path / "daemon_circuit.db")
    clock = [20_000.0]
    policy = AutonomyPolicy(level=AutonomyLevel.N2_CONSERVATIVE, n2_min_cadence_s=300.0, max_consecutive_failures=2)

    runner1 = AutonomyDaemonRunner(
        workspace_id="ws_cb",
        db_path=db_path,
        policy=policy,
        circuit_cooldown_s=600.0,
        owner_id="cb_owner_1",
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    runner1.bootstrap()

    def _always_fail(_cand: AutonomyCandidateAction) -> None:
        raise RuntimeError("Simulated network failure")

    # Fallo 1 -> permanece CLOSED (consecutive_failures=1)
    r1 = runner1.run_once([_make_action(action_id="a1", workspace_id="ws_cb", window_bucket="w1")], _always_fail)
    assert r1.circuit_state.state == CircuitState.CLOSED
    assert r1.circuit_state.consecutive_failures == 1

    # Fallo 2 tras cadencia N2 (+305s) -> pasa exactamente a OPEN
    clock[0] += 305.0
    r2 = runner1.run_once([_make_action(action_id="a2", workspace_id="ws_cb", window_bucket="w2")], _always_fail)
    assert r2.circuit_state.state == CircuitState.OPEN
    assert r2.circuit_state.consecutive_failures == 2
    runner1.shutdown()

    # Reinicio completo con nueva instancia antes del cooldown (+100s < 600s): DEBE seguir OPEN
    clock[0] += 100.0
    runner2 = AutonomyDaemonRunner(
        workspace_id="ws_cb",
        db_path=db_path,
        policy=policy,
        circuit_cooldown_s=600.0,
        owner_id="cb_owner_2",
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    boot2 = runner2.bootstrap()
    assert len(boot2.restored_circuit_states) == 1
    assert boot2.restored_circuit_states[0].state == CircuitState.OPEN

    blocked = runner2.run_once([_make_action(action_id="a3", workspace_id="ws_cb", window_bucket="w3")], lambda _: None)
    assert blocked.admitted is False
    assert blocked.reason == "circuit_breaker_open"

    # Tras vencer el cooldown (+550s adicionales -> total 650s >= 600s): HALF_OPEN -> éxito -> CLOSED
    clock[0] += 550.0
    executed: List[str] = []
    healed = runner2.run_once(
        [_make_action(action_id="a4", workspace_id="ws_cb", window_bucket="w4")],
        lambda c: executed.append(c.action_id),
    )
    assert healed.admitted is True
    assert healed.circuit_state.state == CircuitState.CLOSED
    assert executed == ["a4"]
    runner2.shutdown()


def test_03_pending_approvals_never_auto_approve_across_restart_or_expiration(tmp_path: Path) -> None:
    db_path = str(tmp_path / "daemon_adr002.db")
    clock = [30_000.0]
    executed: List[str] = []

    runner1 = AutonomyDaemonRunner(
        workspace_id="ws_adr002",
        db_path=db_path,
        user_id="hector",
        approval_ttl_s=600.0,
        owner_id="adr_owner_1",
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    runner1.bootstrap()

    mutating_action = _make_action(
        action_id="mut_delete_cache",
        workspace_id="ws_adr002",
        window_bucket="win_1",
        is_mutating=True,
    )

    # Tick 1 sin aprobación -> BLOCKED_ADR002 y encolado durable en autonomy_pending_approvals
    rep1 = runner1.run_once([mutating_action], lambda c: executed.append(c.action_id))
    assert rep1.blocked_adr002_count == 1
    assert executed == []
    pending = runner1.daemon_store.list_approvals("ws_adr002", status="PENDING", now=clock[0])
    assert len(pending) == 1
    first_req_id = pending[0].approval_request_id
    runner1.shutdown()

    # Reinicio 1 (+310s, aún dentro de TTL): PENDING sigue bloqueado, 0 auto-aprobaciones
    clock[0] += 310.0
    runner2 = AutonomyDaemonRunner(
        workspace_id="ws_adr002",
        db_path=db_path,
        user_id="hector",
        approval_ttl_s=600.0,
        owner_id="adr_owner_2",
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    boot2 = runner2.bootstrap()
    assert boot2.still_pending_approvals == 1
    rep2 = runner2.run_once([mutating_action], lambda c: executed.append(c.action_id))
    assert rep2.blocked_adr002_count == 1
    assert executed == []
    runner2.shutdown()

    # Reinicio 2 (+350s, supera TTL 600s): pasa a EXPIRED (jamás APPROVED) y sigue 0 ejecuciones
    clock[0] += 350.0
    runner3 = AutonomyDaemonRunner(
        workspace_id="ws_adr002",
        db_path=db_path,
        user_id="hector",
        approval_ttl_s=1200.0,
        owner_id="adr_owner_3",
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    boot3 = runner3.bootstrap()
    assert boot3.expired_pending_approvals == 1
    assert boot3.still_pending_approvals == 0
    with pytest.raises(RuntimeError):
        runner3.daemon_store.record_approval_decision(
            first_req_id,
            workspace_id="ws_adr002",
            approved=True,
            decided_by="hector",
            now=clock[0],
        )

    # Nueva acción mutante + decisión explícita humana -> se ejecuta exactamente 1 vez
    fresh_mut = _make_action(
        action_id="mut_deploy_ok",
        workspace_id="ws_adr002",
        window_bucket="win_2",
        is_mutating=True,
    )
    rep_block = runner3.run_once([fresh_mut], lambda c: executed.append(c.action_id))
    assert rep_block.blocked_adr002_count == 1
    assert executed == []

    fresh_pending = runner3.daemon_store.list_approvals("ws_adr002", status="PENDING", now=clock[0])
    assert len(fresh_pending) == 1
    runner3.daemon_store.record_approval_decision(
        fresh_pending[0].approval_request_id,
        workspace_id="ws_adr002",
        approved=True,
        decided_by="hector",
        now=clock[0],
    )

    clock[0] += 305.0
    rep_exec = runner3.run_once([fresh_mut], lambda c: executed.append(c.action_id))
    assert rep_exec.executed_count == 1
    assert executed == ["mut_deploy_ok"]

    # Reenvío tras cadencia -> deduplicado por ventana 24h (0 duplicados)
    clock[0] += 305.0
    rep_dup = runner3.run_once([fresh_mut], lambda c: executed.append(c.action_id))
    assert rep_dup.duplicate_skipped_count == 1
    assert executed == ["mut_deploy_ok"]
    runner3.shutdown()


def test_04_interrupted_tasks_recovery_mutating_vs_non_mutating(tmp_path: Path) -> None:
    db_path = str(tmp_path / "daemon_interrupted.db")
    clock = [40_000.0]

    # Inicializar stores y sembrar dos tareas huérfanas dejadas por un crash abrupto de 'dead_owner'
    runner = AutonomyDaemonRunner(
        workspace_id="ws_crash",
        db_path=db_path,
        owner_id="live_owner",
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    mut_cand = _make_action(action_id="mut_interrupted", workspace_id="ws_crash", is_mutating=True)
    safe_cand = _make_action(action_id="safe_interrupted", workspace_id="ws_crash", is_mutating=False)

    # Simular que el proceso caído reclamó idempotencia (CLAIMED) y dejó ambas RUNNING
    runner.cadence_store.claim_idempotency_key(
        "ws_crash", mut_cand.resolve_idempotency_key(), mut_cand.action_name, AutonomyLevel.N2_CONSERVATIVE, now=clock[0] - 60.0
    )
    runner.cadence_store.claim_idempotency_key(
        "ws_crash", safe_cand.resolve_idempotency_key(), safe_cand.action_name, AutonomyLevel.N2_CONSERVATIVE, now=clock[0] - 60.0
    )
    runner.daemon_store.start_inflight_task(
        workspace_id="ws_crash",
        action_id=mut_cand.action_id,
        action_name=mut_cand.action_name,
        step_idempotency_key=mut_cand.resolve_idempotency_key(),
        is_mutating=True,
        owner_id="dead_owner",
        lease_ttl_s=10.0,
        now=clock[0] - 60.0,
    )
    runner.daemon_store.start_inflight_task(
        workspace_id="ws_crash",
        action_id=safe_cand.action_id,
        action_name=safe_cand.action_name,
        step_idempotency_key=safe_cand.resolve_idempotency_key(),
        is_mutating=False,
        owner_id="dead_owner",
        lease_ttl_s=10.0,
        now=clock[0] - 60.0,
    )

    boot = runner.bootstrap()
    assert len(boot.interrupted_mutating_tasks) == 1
    assert boot.interrupted_mutating_tasks[0].action_id == "mut_interrupted"
    assert boot.interrupted_mutating_tasks[0].status == "INTERRUPTED_NEEDS_REVIEW"
    assert safe_cand.resolve_idempotency_key() in boot.requeued_non_mutating_keys

    # La no mutante puede re-ejecutarse limpiamente bajo su misma step_idempotency_key; la mutante JAMÁS se re-ejecuta
    executed: List[str] = []
    rep = runner.run_once([safe_cand, mut_cand], lambda c: executed.append(c.action_id))
    assert executed == ["safe_interrupted"]
    assert rep.blocked_adr002_count == 1
    assert runner.metrics_snapshot().interrupted_tasks == 1
    runner.shutdown()


def test_05_ast_immutability_autonomy_daemon() -> None:
    source_path = (
        Path(__file__).resolve().parents[1] / "codigo" / "jarvis" / "runtime" / "autonomy_daemon.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    dataclass_count = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Name) and dec.func.id == "dataclass":
                    dataclass_count += 1
                    frozen_kw = [kw for kw in dec.keywords if kw.arg == "frozen"]
                    assert frozen_kw and isinstance(frozen_kw[0].value, ast.Constant) and frozen_kw[0].value.value is True, (
                        f"{node.name} debe ser @dataclass(frozen=True)"
                    )
                elif isinstance(dec, ast.Name) and dec.id == "dataclass":
                    raise AssertionError(f"{node.name} carece de frozen=True")
    assert dataclass_count == 4

    snap = DaemonMetricsSnapshot(
        workspace_id="ws",
        state=DaemonLifecycleState.RUNNING,
        tick_duration_p50_ms=1.0,
        tick_duration_p95_ms=2.0,
        tick_duration_p99_ms=3.0,
        recovery_duration_ms=4.0,
        drain_duration_ms=5.0,
        ticks_admitted=1,
        ticks_rejected_cadence=0,
        blocked_adr002=0,
        duplicate_skipped=0,
        circuit_open_events=0,
        interrupted_tasks=0,
        pending_approvals_count=0,
    )
    assert isinstance(AutonomyDaemonStore, type)
    assert isinstance(PendingApprovalRecord, type)
    assert isinstance(InflightTaskRecord, type)
    assert isinstance(DaemonBootstrapReport, type)
    with pytest.raises(FrozenInstanceError):
        snap.ticks_admitted = 99  # type: ignore[misc]
