"""
Suite de Caos, Resiliencia y Benchmark de Compuerta G15 — Daemon Persistente de Autonomía (ADR-027).

Implementa los 5 escenarios obligatorios de caos + benchmark `bench_autonomy_daemon_v1`:
1. Subproceso real terminado abruptamente (`proc.kill()`) a mitad de un tick mutante en SQLite WAL,
   seguido de reinicio verificando recuperación de lease, `INTERRUPTED_NEEDS_REVIEW` (0 re-ejecuciones
   mutantes) y `PRAGMA integrity_check == ok`.
2. Contención concurrente SQLite WAL con lectores/escritores paralelos (0 corrupción).
3. Partición de red (`CLOSED -> OPEN` persistido tras reinicio `-> HALF_OPEN -> CLOSED`).
4. Tormenta de ticks prematuros y candidatos duplicados en ventana 24h (0 ejecuciones duplicadas).
5. Reinicios y expiración con aprobaciones `PENDING` en cola (0 auto-aprobaciones ADR-002).
6. Benchmark `bench_autonomy_daemon_v1`: `tick_duration_ms` (P50/P95/P99), `recovery_duration_ms`
   y `drain_duration_ms` reales sobre SQLite WAL en disco.
"""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
from typing import List

from jarvis.runtime.autonomy_daemon import (
    AutonomyDaemonRunner,
    DaemonLifecycleState,
)
from jarvis.runtime.autonomy_engine import AutonomyCandidateAction, CircuitState
from jarvis.runtime.autonomy_store import AutonomyLevel, AutonomyPolicy


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


def _cand(
    action_id: str,
    *,
    workspace_id: str,
    window_bucket: str = "win_0",
    is_mutating: bool = False,
) -> AutonomyCandidateAction:
    return AutonomyCandidateAction(
        action_id=action_id,
        action_name=f"op_{action_id}",
        workspace_id=workspace_id,
        window_bucket=window_bucket,
        payload_fingerprint=f"fp_{action_id}",
        is_mutating=is_mutating,
        description=f"Acción {action_id}",
    )


def test_01_chaos_real_subprocess_sigkill_mid_mutating_tick(tmp_path: Path) -> None:
    """Caos 1: `proc.kill()` real durante tick mutante -> recuperación de lease + INTERRUPTED_NEEDS_REVIEW."""
    db_path = str(tmp_path / "chaos_sigkill.db")
    ws_id = "ws_chaos_kill"
    repo_root = Path(__file__).resolve().parents[2]
    codigo_path = str(repo_root / "codigo")

    # Preparar base con aprobación explícita humana para que el subproceso entre al ejecutor mutante
    prep = AutonomyDaemonRunner(
        workspace_id=ws_id,
        db_path=db_path,
        user_id="hector",
        owner_id="prep_owner",
        clock_fn=lambda: 1000.0,
        sleep_fn=lambda _: None,
    )
    prep.bootstrap(now=1000.0)
    mut = _cand("mut_kill_target", workspace_id=ws_id, window_bucket="wb_kill", is_mutating=True)
    req_rec = prep.daemon_store.enqueue_pending_approval(
        workspace_id=ws_id,
        user_id="hector",
        action_id=mut.action_id,
        action_name=mut.action_name,
        step_idempotency_key=mut.resolve_idempotency_key(),
        payload_summary="Mutación crítica interrumpida por SIGKILL",
        ttl_seconds=3600.0,
        now=1000.0,
    )
    prep.daemon_store.record_approval_decision(
        req_rec.approval_request_id,
        workspace_id=ws_id,
        approved=True,
        decided_by="hector",
        now=1000.0,
    )
    prep.shutdown()

    # Subproceso real que entra en el ejecutor de la acción mutante y se queda bloqueado hasta proc.kill()
    child_code = f"""
import sys, time
from jarvis.runtime.autonomy_daemon import AutonomyDaemonRunner
from jarvis.runtime.autonomy_engine import AutonomyCandidateAction

runner = AutonomyDaemonRunner(
    workspace_id={ws_id!r},
    db_path={db_path!r},
    user_id="hector",
    owner_id="doomed_subprocess",
    lease_ttl_s=2.0,
    clock_fn=lambda: 1500.0,
    sleep_fn=lambda _: None,
)
runner.bootstrap(now=1500.0)
cand = AutonomyCandidateAction(
    action_id="mut_kill_target",
    action_name="op_mut_kill_target",
    workspace_id={ws_id!r},
    window_bucket="wb_kill",
    payload_fingerprint="fp_mut_kill_target",
    is_mutating=True,
    description="Mutación crítica interrumpida por SIGKILL",
)
def _hang_executor(_c):
    print("MID_TICK_READY", flush=True)
    time.sleep(30.0)

runner.run_once([cand], _hang_executor, now=1500.0)
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = codigo_path
    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", child_code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        assert proc.stdout is not None
        ready_line = proc.stdout.readline().strip()
        assert ready_line == "MID_TICK_READY", f"Subproceso no alcanzó punto medio: {ready_line!r}"
        # Terminación abrupta real (SIGKILL / TerminateProcess)
        proc.kill()
        proc.wait(timeout=10.0)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)

    # Reinicio de nueva instancia tras vencimiento del lease del proceso muerto (now=1510.0 > 1502.0)
    survivor = AutonomyDaemonRunner(
        workspace_id=ws_id,
        db_path=db_path,
        user_id="hector",
        owner_id="survivor_owner",
        lease_ttl_s=30.0,
        clock_fn=lambda: 1510.0,
        sleep_fn=lambda _: None,
    )
    boot = survivor.bootstrap(now=1510.0)
    assert boot.integrity_ok is True
    assert boot.recovered_orphaned_lease is True
    assert len(boot.interrupted_mutating_tasks) == 1
    assert boot.interrupted_mutating_tasks[0].action_id == "mut_kill_target"
    assert boot.interrupted_mutating_tasks[0].status == "INTERRUPTED_NEEDS_REVIEW"

    # Verificar 0 re-ejecuciones automáticas de la tarea mutante interrumpida
    reexecuted: List[str] = []
    rep = survivor.run_once([mut], lambda c: reexecuted.append(c.action_id), now=1900.0)
    assert reexecuted == []
    assert rep.executed_count == 0
    assert survivor.daemon_store.verify_integrity() is True
    survivor.shutdown()


def test_02_chaos_sqlite_wal_concurrent_readers_writers(tmp_path: Path) -> None:
    """Caos 2: Contención concurrente SQLite WAL con 8 hilos lectores/escritores paralelos."""
    db_path = str(tmp_path / "chaos_wal.db")
    ws_id = "ws_chaos_wal"

    runner = AutonomyDaemonRunner(
        workspace_id=ws_id,
        db_path=db_path,
        owner_id="wal_owner",
        clock_fn=lambda: 5000.0,
        sleep_fn=lambda _: None,
    )
    runner.bootstrap(now=5000.0)

    def _writer(worker_id: int) -> int:
        written = 0
        for i in range(15):
            runner.daemon_store.enqueue_pending_approval(
                workspace_id=ws_id,
                user_id="hector",
                action_id=f"act_w{worker_id}_{i}",
                action_name="wal_write",
                step_idempotency_key=f"idem_wal_{worker_id}_{i}",
                payload_summary=f"Concurrent item {worker_id}:{i}",
                ttl_seconds=3600.0,
                now=5000.0 + i,
            )
            written += 1
        return written

    def _reader(_worker_id: int) -> int:
        reads = 0
        for _ in range(15):
            _ = runner.daemon_store.list_approvals(ws_id, now=5010.0)
            assert runner.daemon_store.verify_integrity() is True
            reads += 1
        return reads

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_writer, w) for w in range(4)] + [pool.submit(_reader, r) for r in range(4)]
        totals = [f.result() for f in futures]

    assert sum(totals[:4]) == 60
    assert sum(totals[4:]) == 60
    assert len(runner.daemon_store.list_approvals(ws_id, status="PENDING", now=5010.0)) == 60
    assert runner.daemon_store.verify_integrity() is True
    runner.shutdown()


def test_03_chaos_network_partition_and_circuit_recovery(tmp_path: Path) -> None:
    """Caos 3: Partición de red (CLOSED -> OPEN persistido tras reinicio -> HALF_OPEN -> CLOSED)."""
    db_path = str(tmp_path / "chaos_net.db")
    ws_id = "ws_chaos_net"
    clock = [10_000.0]

    r1 = AutonomyDaemonRunner(
        workspace_id=ws_id,
        db_path=db_path,
        circuit_cooldown_s=600.0,
        owner_id="net_1",
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    r1.bootstrap()

    def _net_down(_c: AutonomyCandidateAction) -> None:
        raise ConnectionError("Network unreachable (simulated partition)")

    rep1 = r1.run_once([_cand("net_1", workspace_id=ws_id, window_bucket="b1")], _net_down)
    assert rep1.circuit_state.state == CircuitState.CLOSED
    clock[0] += 310.0
    rep2 = r1.run_once([_cand("net_2", workspace_id=ws_id, window_bucket="b2")], _net_down)
    assert rep2.circuit_state.state == CircuitState.OPEN
    r1.shutdown()

    # Reinicio durante partición (< cooldown): OPEN persiste intacto
    clock[0] += 120.0
    r2 = AutonomyDaemonRunner(
        workspace_id=ws_id,
        db_path=db_path,
        circuit_cooldown_s=600.0,
        owner_id="net_2",
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    boot2 = r2.bootstrap()
    assert boot2.restored_circuit_states[0].state == CircuitState.OPEN
    blocked = r2.run_once([_cand("net_3", workspace_id=ws_id, window_bucket="b3")], _net_down)
    assert blocked.admitted is False and blocked.reason == "circuit_breaker_open"

    # Recuperación tras enfriamiento: HALF_OPEN -> CLOSED
    clock[0] += 500.0
    ok_runs: List[str] = []
    healed = r2.run_once([_cand("net_4", workspace_id=ws_id, window_bucket="b4")], lambda c: ok_runs.append(c.action_id))
    assert healed.admitted is True
    assert healed.circuit_state.state == CircuitState.CLOSED
    assert ok_runs == ["net_4"]
    assert r2.daemon_store.verify_integrity() is True
    r2.shutdown()


def test_04_chaos_premature_tick_storm_and_duplicate_candidates_24h(tmp_path: Path) -> None:
    """Caos 4: Tormenta de ticks prematuros N2/N3 y duplicados en 24h -> 0 ejecuciones duplicadas."""
    db_path = str(tmp_path / "chaos_storm.db")
    ws_id = "ws_chaos_storm"
    clock = [50_000.0]

    runner = AutonomyDaemonRunner(
        workspace_id=ws_id,
        db_path=db_path,
        policy=AutonomyPolicy(level=AutonomyLevel.N2_CONSERVATIVE, n2_min_cadence_s=300.0, n3_min_cadence_s=900.0),
        owner_id="storm_owner",
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    runner.bootstrap()

    executed: List[str] = []
    dup_action = _cand("daily_digest", workspace_id=ws_id, window_bucket="2026-12-09", is_mutating=False)

    # Tick inicial admitido -> ejecuta exactamente 1 vez
    first = runner.run_once([dup_action], lambda c: executed.append(c.action_id))
    assert first.admitted is True and first.executed_count == 1

    # Tormenta de 30 ticks prematuros en N2 (< 300s)
    for _ in range(30):
        clock[0] += 5.0
        r = runner.run_once([dup_action], lambda c: executed.append(c.action_id))
        assert r.admitted is False and r.reason == "premature_tick_below_min_cadence"

    # 5 ventanas válidas dentro de 24h intentando re-ejecutar el mismo candidato -> 0 duplicados
    for _ in range(5):
        clock[0] += 305.0
        r = runner.run_once([dup_action], lambda c: executed.append(c.action_id))
        assert r.admitted is True and r.executed_count == 0 and r.duplicate_skipped_count == 1

    # Verificación adicional en N3 (>= 900s)
    n3_cand = _cand("n3_audit", workspace_id=ws_id, window_bucket="2026-12-09", is_mutating=False)
    n3_ok = runner.run_once([n3_cand], lambda c: executed.append(c.action_id), level=AutonomyLevel.N3_GUARDED)
    assert n3_ok.admitted is True
    clock[0] += 600.0  # < 900s -> rechazado
    n3_early = runner.run_once([n3_cand], lambda c: executed.append(c.action_id), level=AutonomyLevel.N3_GUARDED)
    assert n3_early.admitted is False and n3_early.reason == "premature_tick_below_min_cadence"

    assert executed == ["daily_digest", "n3_audit"]
    snap = runner.metrics_snapshot()
    assert snap.ticks_rejected_cadence == 31
    assert snap.duplicate_skipped == 5
    assert runner.daemon_store.verify_integrity() is True
    runner.shutdown()


def test_05_chaos_restarts_and_expiration_zero_auto_approvals(tmp_path: Path) -> None:
    """Caos 5: Múltiples reinicios y expiración con aprobaciones PENDING -> 0 auto-aprobaciones."""
    db_path = str(tmp_path / "chaos_pending.db")
    ws_id = "ws_chaos_pending"
    clock = [70_000.0]
    executed: List[str] = []

    actions = [_cand(f"mut_{i}", workspace_id=ws_id, window_bucket="w0", is_mutating=True) for i in range(5)]

    r0 = AutonomyDaemonRunner(
        workspace_id=ws_id,
        db_path=db_path,
        approval_ttl_s=600.0,
        max_steps_per_tick=10,
        owner_id="p_owner_0",
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    r0.bootstrap()
    rep0 = r0.run_once(actions, lambda c: executed.append(c.action_id))
    assert rep0.blocked_adr002_count == 5
    assert executed == []
    r0.shutdown()

    # 3 reinicios consecutivos (dentro y fuera del TTL)
    for idx, dt in enumerate((120.0, 200.0, 400.0), start=1):
        clock[0] += dt
        ri = AutonomyDaemonRunner(
            workspace_id=ws_id,
            db_path=db_path,
            approval_ttl_s=600.0,
            max_steps_per_tick=10,
            owner_id=f"p_owner_{idx}",
            clock_fn=lambda: clock[0],
            sleep_fn=lambda _: None,
        )
        ri.bootstrap()
        ri.run_once(actions, lambda c: executed.append(c.action_id))
        ri.shutdown()

    assert executed == []
    expired = r0.daemon_store.list_approvals(ws_id, status="EXPIRED", now=clock[0])
    approved = r0.daemon_store.list_approvals(ws_id, status="APPROVED", now=clock[0])
    assert len(expired) == 5
    assert len(approved) == 0
    assert r0.daemon_store.verify_integrity() is True


def test_06_bench_autonomy_daemon_v1_real_sqlite_wal(tmp_path: Path) -> None:
    """
    Benchmark real `bench_autonomy_daemon_v1` sobre SQLite WAL en disco:
    Mide `tick_duration_ms` (P50/P95/P99), `recovery_duration_ms` (P50/P95) y `drain_duration_ms` (P50/P95).
    """
    db_path = str(tmp_path / "bench_daemon_wal.db")
    ws_id = "ws_bench_g15"
    clock = [100_000.0]

    recovery_ms_samples: List[float] = []
    drain_ms_samples: List[float] = []
    tick_runs = 30
    cycle_runs = 10

    # 1) Ciclo sostenido de 30 ticks reales sobre SQLite WAL
    runner = AutonomyDaemonRunner(
        workspace_id=ws_id,
        db_path=db_path,
        owner_id="bench_main",
        clock_fn=lambda: clock[0],
        sleep_fn=lambda _: None,
    )
    boot0 = runner.bootstrap()
    recovery_ms_samples.append(boot0.recovery_duration_ms)

    exec_count = 0

    def _noop_exec(_c: AutonomyCandidateAction) -> None:
        nonlocal exec_count
        exec_count += 1

    for i in range(tick_runs):
        clock[0] += 305.0
        cand = _cand(f"bench_act_{i}", workspace_id=ws_id, window_bucket=f"wb_{i}", is_mutating=False)
        rep = runner.run_once([cand], _noop_exec)
        assert rep.admitted is True and rep.executed_count == 1

    snap = runner.shutdown(drain_timeout_s=5.0)
    drain_ms_samples.append(snap.drain_duration_ms)
    assert snap.state == DaemonLifecycleState.STOPPED
    assert exec_count == tick_runs

    # 2) Medir 9 ciclos adicionales de BOOTSTRAP_RECOVERY y DRAINING -> STOPPED
    for j in range(1, cycle_runs):
        clock[0] += 5.0
        r = AutonomyDaemonRunner(
            workspace_id=ws_id,
            db_path=db_path,
            owner_id=f"bench_cycle_{j}",
            clock_fn=lambda: clock[0],
            sleep_fn=lambda _: None,
        )
        b = r.bootstrap()
        assert b.integrity_ok is True
        recovery_ms_samples.append(b.recovery_duration_ms)
        s = r.shutdown(drain_timeout_s=5.0)
        drain_ms_samples.append(s.drain_duration_ms)

    rec_p50 = _percentile(recovery_ms_samples, 50)
    rec_p95 = _percentile(recovery_ms_samples, 95)
    drain_p50 = _percentile(drain_ms_samples, 50)
    drain_p95 = _percentile(drain_ms_samples, 95)

    assert runner.daemon_store.verify_integrity() is True
    assert snap.tick_duration_p99_ms < 200.0
    assert rec_p95 < 200.0
    assert drain_p95 < 200.0

    print("\n=== BENCHMARK REAL bench_autonomy_daemon_v1 (SQLite WAL en disco) ===")
    print(
        f"  [tick_duration_ms    ] runs={tick_runs} | "
        f"P50={snap.tick_duration_p50_ms:.3f}ms | P95={snap.tick_duration_p95_ms:.3f}ms | P99={snap.tick_duration_p99_ms:.3f}ms"
    )
    print(f"  [recovery_duration_ms] runs={cycle_runs} | P50={rec_p50:.3f}ms | P95={rec_p95:.3f}ms")
    print(f"  [drain_duration_ms   ] runs={cycle_runs} | P50={drain_p50:.3f}ms | P95={drain_p95:.3f}ms")
    print("  [integrity_check     ] 100% ok | auto_approvals=0 | duplicates=0 | mutating_reexec=0")
    print("=== STATUS=PASS ===")
