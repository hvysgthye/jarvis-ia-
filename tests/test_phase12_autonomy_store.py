"""
Pruebas de AutonomyCadenceAndIdempotencyStore en SQLite WAL (ADR-021 / Etapa 12.4-A).
"""

from dataclasses import FrozenInstanceError
import pytest

from jarvis.runtime.autonomy_store import (
    DEFAULT_DEDUP_WINDOW_SECONDS,
    AutonomyCadenceAndIdempotencyStore,
    AutonomyLevel,
    AutonomyPolicy,
    compute_step_idempotency_key,
)


def test_01_autonomy_policy_enforces_adr021_minimum_cadences_and_immutability():
    policy = AutonomyPolicy()
    assert policy.n2_min_cadence_s == 300.0
    assert policy.n3_min_cadence_s == 900.0
    assert policy.max_consecutive_failures == 2
    assert policy.dedup_window_s == DEFAULT_DEDUP_WINDOW_SECONDS == 86400.0

    with pytest.raises((FrozenInstanceError, AttributeError)):
        policy.n2_min_cadence_s = 10.0  # type: ignore[misc]

    # Prohibido configurar cadencias agresivas por debajo de ADR-021
    with pytest.raises(ValueError, match="300"):
        AutonomyPolicy(n2_min_cadence_s=299.0)
    with pytest.raises(ValueError, match="900"):
        AutonomyPolicy(n3_min_cadence_s=600.0)
    with pytest.raises(ValueError):
        AutonomyPolicy(max_consecutive_failures=0)


def test_02_enforces_n0_n2_300s_n3_900s_cadences_and_blocks_premature_ticks(tmp_path):
    db_path = str(tmp_path / "autonomy.db")
    store = AutonomyCadenceAndIdempotencyStore(db_path=db_path)
    ws = "ws_auto_cadence"

    # N0_OFF siempre bloqueado
    d_off = store.evaluate_and_record_tick(ws, AutonomyLevel.N0_OFF, now=1000.0)
    assert d_off.allowed is False
    assert d_off.reason == "autonomy_disabled_n0_off"

    # N2_CONSERVATIVE: primer tick admitido en t=1000
    d_n2_1 = store.evaluate_and_record_tick(ws, AutonomyLevel.N2_CONSERVATIVE, now=1000.0)
    assert d_n2_1.allowed is True
    assert d_n2_1.next_allowed_at == 1300.0

    # Tick prematuro en t=1299 (299s < 300s) -> rechazado
    d_n2_early = store.evaluate_and_record_tick(ws, AutonomyLevel.N2_CONSERVATIVE, now=1299.0)
    assert d_n2_early.allowed is False
    assert d_n2_early.reason == "premature_tick_below_min_cadence"
    assert d_n2_early.remaining_wait_s == pytest.approx(1.0)

    # Tick en t=1300 (exactamente 300s) -> admitido
    d_n2_2 = store.evaluate_and_record_tick(ws, AutonomyLevel.N2_CONSERVATIVE, now=1300.0)
    assert d_n2_2.allowed is True

    # N3_GUARDED: primer tick en t=2000, prematuro en t=2899 (899s < 900s) rechazado, t=2900 admitido
    d_n3_1 = store.evaluate_and_record_tick(ws, AutonomyLevel.N3_GUARDED, now=2000.0)
    assert d_n3_1.allowed is True

    d_n3_early = store.evaluate_and_record_tick(ws, AutonomyLevel.N3_GUARDED, now=2899.0)
    assert d_n3_early.allowed is False
    assert d_n3_early.reason == "premature_tick_below_min_cadence"
    assert d_n3_early.remaining_wait_s == pytest.approx(1.0)

    d_n3_2 = store.evaluate_and_record_tick(ws, AutonomyLevel.N3_GUARDED, now=2900.0)
    assert d_n3_2.allowed is True

    # Circuito de fallos consecutivos (max_consecutive_failures=2) pausa el nivel
    assert store.record_tick_outcome(ws, AutonomyLevel.N2_CONSERVATIVE, success=False) == 1
    assert store.record_tick_outcome(ws, AutonomyLevel.N2_CONSERVATIVE, success=False) == 2
    d_paused = store.evaluate_and_record_tick(ws, AutonomyLevel.N2_CONSERVATIVE, now=5000.0)
    assert d_paused.allowed is False
    assert d_paused.reason == "paused_max_consecutive_failures"

    store.reset_failures(ws, AutonomyLevel.N2_CONSERVATIVE)
    d_resumed = store.evaluate_and_record_tick(ws, AutonomyLevel.N2_CONSERVATIVE, now=5000.0)
    assert d_resumed.allowed is True


def test_03_step_idempotency_key_deduplication_24h_persists_in_sqlite(tmp_path):
    db_path = str(tmp_path / "autonomy_idem.db")
    store = AutonomyCadenceAndIdempotencyStore(db_path=db_path)
    ws = "ws_auto_idem"

    idem_key = compute_step_idempotency_key(ws, "check_gmail_urgent", "2026-12-09T10:00", "hash_abc")
    assert idem_key.startswith("idem_")

    # 1. Primer reclamo en t=10_000 -> aceptado con expiración +86_400s (24h)
    r1 = store.claim_idempotency_key(
        ws, idem_key, "check_gmail_urgent", AutonomyLevel.N2_CONSERVATIVE, now=10_000.0
    )
    assert r1.accepted is True
    assert r1.duplicate is False
    assert r1.expires_at == 96_400.0
    store.mark_idempotency_status(idem_key, "COMPLETED")

    # 2. Reapertura del almacén (simula reinicio de proceso) -> duplicado dentro de 24h rechazado
    store_reopened = AutonomyCadenceAndIdempotencyStore(db_path=db_path)
    r_dup = store_reopened.claim_idempotency_key(
        ws, idem_key, "check_gmail_urgent", AutonomyLevel.N2_CONSERVATIVE, now=50_000.0
    )
    assert r_dup.accepted is False
    assert r_dup.duplicate is True
    assert r_dup.status == "DUPLICATE_OF_COMPLETED"

    # 3. Una vez vencida la ventana de 24h (t >= 96_400) -> vuelve a aceptarse limpiamente
    r_after = store_reopened.claim_idempotency_key(
        ws, idem_key, "check_gmail_urgent", AutonomyLevel.N2_CONSERVATIVE, now=96_400.0
    )
    assert r_after.accepted is True
    assert r_after.duplicate is False
    assert r_after.expires_at == 96_400.0 + 86_400.0

    # 4. Purga de claves expiradas
    purged = store_reopened.purge_expired_idempotency(now=200_000.0)
    assert purged == 1
