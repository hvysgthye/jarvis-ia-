"""
Pruebas de HLC, Reconciliación Determinista y Migración SQLite v2 -> v3 (ADR-025 / Etapa 13.2).

Cubre:
1. Avance y fusión de Reloj Lógico Híbrido (`HLCClockManager.tick` y `receive`).
2. Rechazo por deriva física excesiva (`ClockDriftViolationError` / `max_clock_drift_ms`).
3. Convergencia determinista idéntica entre nodos con relojes desfasados sin importar el orden de llegada.
4. Marcación `CONTESTED` con `ConflictRecord` ante ediciones concurrentes sin autoridad explícita.
5. Prioridad absoluta de `TombstoneRecord` ejecutando `hard_delete` físico y bloqueando resurrección.
6. Migración SQLite `v2 -> v3` (columnas HLC + `sync_outbox_queue`), idempotencia y rollback tras fallo inyectado.
7. Inmutabilidad AST (`@dataclass(frozen=True)`) en `codigo/jarvis/memory/hlc.py`.
"""

import ast
from dataclasses import FrozenInstanceError
from pathlib import Path
import sqlite3

import pytest

from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.memory.contracts import (
    MemoryItem,
    MemoryProvenance,
    MemoryType,
    PrivacyClassification,
    ValidationStatus,
)
from jarvis.memory.embedding import DeterministicEmbeddingProvider
from jarvis.memory.governance import MemoryGovernanceController, TombstoneRecord
from jarvis.memory.hlc import (
    ClockDriftViolationError,
    ConflictRecord,
    ConflictResolutionOutcome,
    DeterministicConflictResolver,
    HLCClockManager,
    HybridLogicalClock,
    ReconciliationResult,
    ReplicatedClaimState,
)
from jarvis.memory.migrations import MemorySchemaMigrator, MigrationError
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider


def _seed_v2_database(db_path: str, workspace_id: str = "ws_v3_test") -> PersistentVectorProvider:
    WorkspaceRegistry.register(workspace_id)
    provider = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(),
        db_path=db_path,
    )
    provider.save(
        MemoryItem(
            memory_id="mem_sync_001",
            workspace_id=workspace_id,
            memory_type=MemoryType.SEMANTIC,
            content="Dato testigo secreto para borrado por tombstone HLC",
            tags=("hlc", "sync"),
            timestamp=1700000100.0,
        )
    )
    migrator = MemorySchemaMigrator(db_path=db_path)
    migrator.migrate()
    return provider


def test_01_hlc_tick_receive_and_drift_rejection() -> None:
    mgr_a = HLCClockManager("dev_alpha", initial_physical_ms=10_000, max_clock_drift_ms=5_000)
    mgr_b = HLCClockManager("dev_beta", initial_physical_ms=10_000, max_clock_drift_ms=5_000)

    t1 = mgr_a.tick(now_ms=10_000)
    t2 = mgr_a.tick(now_ms=9_500)  # reloj físico retrocede -> avanza contador lógico
    assert t1 == HybridLogicalClock(10_000, 1, "dev_alpha")
    assert t2 == HybridLogicalClock(10_000, 2, "dev_alpha")
    assert t1 < t2

    # Fusión remota dentro de deriva permitida (+2,000 ms <= 5,000 ms)
    remote_ahead = HybridLogicalClock(12_000, 4, "dev_alpha")
    merged = mgr_b.receive(remote_ahead, now_ms=10_000)
    assert merged == HybridLogicalClock(12_000, 5, "dev_beta")
    assert merged > remote_ahead

    # Deriva física excesiva (+10,000 ms > 5,000 ms) -> ClockDriftViolationError fail-closed
    too_far_future = HybridLogicalClock(20_001, 0, "dev_rogue")
    with pytest.raises(ClockDriftViolationError) as exc_info:
        mgr_b.receive(too_far_future, now_ms=10_000)
    assert exc_info.value.max_clock_drift_ms == 5_000
    assert exc_info.value.remote_physical_ms == 20_001


def test_02_deterministic_convergence_with_skewed_clocks() -> None:
    # Dos nodos con relojes desfasados reciben los mismos deltas en orden inverso.
    resolver_node1 = DeterministicConflictResolver()
    resolver_node2 = DeterministicConflictResolver()

    claim_early = ReplicatedClaimState(
        memory_id="mem_a",
        workspace_id="ws_sync",
        user_id="hector",
        claim_key="ciudad_residencia",
        claim_value="Madrid",
        provenance=MemoryProvenance.USER_EXPLICIT,
        hlc=HybridLogicalClock(50_000, 0, "dev_laptop"),
    )
    claim_later = ReplicatedClaimState(
        memory_id="mem_b",
        workspace_id="ws_sync",
        user_id="hector",
        claim_key="ciudad_residencia",
        claim_value="Ciudad de México",
        provenance=MemoryProvenance.USER_EXPLICIT,
        hlc=HybridLogicalClock(50_000, 1, "dev_phone"),
    )

    # Nodo 1 recibe early -> later
    res1_a = resolver_node1.reconcile_claim(claim_early)
    res1_b = resolver_node1.reconcile_claim(claim_later)
    assert res1_a.outcome == ConflictResolutionOutcome.APPLIED
    assert res1_b.outcome == ConflictResolutionOutcome.APPLIED

    # Nodo 2 recibe later -> early (orden inverso)
    res2_a = resolver_node2.reconcile_claim(claim_later)
    res2_b = resolver_node2.reconcile_claim(claim_early)
    assert res2_a.outcome == ConflictResolutionOutcome.APPLIED
    assert res2_b.outcome == ConflictResolutionOutcome.IGNORED_STALE

    # Ambos nodos convergen exactamente al mismo estado ganador.
    winner1 = resolver_node1.get_canonical_winner("ws_sync", "hector", "ciudad_residencia")
    winner2 = resolver_node2.get_canonical_winner("ws_sync", "hector", "ciudad_residencia")
    assert winner1 is not None and winner2 is not None
    assert winner1.memory_id == winner2.memory_id == "mem_b"
    assert winner1.claim_value == winner2.claim_value == "Ciudad de México"
    assert winner1.validation_status == winner2.validation_status == ValidationStatus.VERIFIED


def test_03_concurrent_edits_without_authority_marked_contested_deterministically() -> None:
    resolver_1 = DeterministicConflictResolver()
    resolver_2 = DeterministicConflictResolver()

    claim_x = ReplicatedClaimState(
        memory_id="mem_inf_1",
        workspace_id="ws_cfl",
        user_id="hector",
        claim_key="motor_preferido",
        claim_value="Ollama",
        provenance=MemoryProvenance.CONVERSATION_INFERRED,
        hlc=HybridLogicalClock(60_000, 0, "dev_a"),
    )
    claim_y = ReplicatedClaimState(
        memory_id="mem_inf_2",
        workspace_id="ws_cfl",
        user_id="hector",
        claim_key="motor_preferido",
        claim_value="llama.cpp",
        provenance=MemoryProvenance.CONVERSATION_INFERRED,
        hlc=HybridLogicalClock(60_000, 0, "dev_b"),  # desempate por device_id ('dev_b' > 'dev_a')
    )

    resolver_1.reconcile_claim(claim_x, detected_at_utc=1700000001.0)
    out_1 = resolver_1.reconcile_claim(claim_y, detected_at_utc=1700000001.0)

    resolver_2.reconcile_claim(claim_y, detected_at_utc=1700000001.0)
    out_2 = resolver_2.reconcile_claim(claim_x, detected_at_utc=1700000001.0)

    assert out_1.outcome == ConflictResolutionOutcome.CONTESTED
    assert out_2.outcome == ConflictResolutionOutcome.CONTESTED
    assert out_1.conflict_record is not None and out_2.conflict_record is not None
    assert out_1.conflict_record.conflict_id == out_2.conflict_record.conflict_id
    assert out_1.winning_memory_id == out_2.winning_memory_id == "mem_inf_2"

    active_1 = resolver_1.get_active_claims("ws_cfl", "hector", "motor_preferido")
    active_2 = resolver_2.get_active_claims("ws_cfl", "hector", "motor_preferido")
    assert [c.memory_id for c in active_1] == [c.memory_id for c in active_2] == ["mem_inf_1", "mem_inf_2"]
    assert all(c.validation_status == ValidationStatus.CONTESTED for c in active_1)


def test_04_tombstone_priority_purges_physically_and_blocks_resurrection(tmp_path: Path) -> None:
    db_path = str(tmp_path / "vector_tomb.db")
    provider = _seed_v2_database(db_path, workspace_id="ws_tomb_hlc")
    provider.close()

    migrator = MemorySchemaMigrator(db_path=db_path)
    migrator.migrate_v2_to_v3()

    gov = MemoryGovernanceController(db_path=db_path)
    resolver = DeterministicConflictResolver(governance_controller=gov)

    tombstone = TombstoneRecord(
        tombstone_id="tmb_hlc_001",
        memory_id="mem_sync_001",
        workspace_id="ws_tomb_hlc",
        deleted_at=1700000200.0,
        epoch=2,
    )
    purge_res = resolver.apply_tombstone(
        tombstone,
        witness_strings=("Dato testigo secreto para borrado por tombstone HLC",),
    )
    assert purge_res.outcome == ConflictResolutionOutcome.TOMBSTONE_PURGED
    assert resolver.is_tombstoned("ws_tomb_hlc", "mem_sync_001") is True

    # Verificar que el borrado físico ocurrió en SQLite sin residuos
    report = gov.verify_deletion_proof(
        "ws_tomb_hlc",
        "mem_sync_001",
        witness_strings=("Dato testigo secreto para borrado por tombstone HLC",),
    )
    assert report.verified_clean is True

    # Intentar resucitar el recuerdo con un HLC posterior -> rechazado (TOMBSTONE_PURGED)
    resurrection_attempt = ReplicatedClaimState(
        memory_id="mem_sync_001",
        workspace_id="ws_tomb_hlc",
        user_id="hector",
        claim_key="dato_secreto",
        claim_value="Valor resucitado",
        provenance=MemoryProvenance.USER_EXPLICIT,
        hlc=HybridLogicalClock(9_999_999, 0, "dev_zombie"),
        privacy_classification=PrivacyClassification.PRIVATE,
    )
    res_after = resolver.reconcile_claim(resurrection_attempt)
    assert res_after.outcome == ConflictResolutionOutcome.TOMBSTONE_PURGED
    assert resolver.get_active_claims("ws_tomb_hlc", "hector", "dato_secreto") == ()


def test_05_migration_v2_to_v3_idempotency_and_rollback(tmp_path: Path) -> None:
    db_path = str(tmp_path / "vector_v3.db")
    backup_dir = str(tmp_path / "backups")
    provider = _seed_v2_database(db_path, workspace_id="ws_mig_v3")
    provider.close()

    migrator = MemorySchemaMigrator(db_path=db_path, backup_dir=backup_dir)
    assert migrator.get_current_version() == 2

    # 1) Fallo inyectado durante v2 -> v3 dispara rollback determinista a v2
    def _fail_v3(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT INTO sync_outbox_queue VALUES ('bad', 'ws', '*', 'delta', '{}', 1, 0, 'd', 'PENDING', 0, 1.0, 1.0)"
        )
        raise RuntimeError("Simulated v3 migration crash")

    with pytest.raises(MigrationError) as exc_info:
        migrator.migrate_v2_to_v3(inject_failure_hook=_fail_v3)
    assert exc_info.value.rolled_back is True
    assert migrator.get_current_version() == 2
    assert MemorySchemaMigrator.verify_integrity(db_path) is True

    conn = sqlite3.connect(db_path)
    try:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "sync_outbox_queue" not in tables
    finally:
        conn.close()

    # 2) Migración v2 -> v3 limpia + idempotencia
    v3_report = migrator.migrate_v2_to_v3()
    assert v3_report.from_version == 2
    assert v3_report.to_version == 3
    assert v3_report.integrity_ok is True
    assert v3_report.already_applied is False
    assert migrator.get_current_version() == 3

    v3_again = migrator.migrate_v2_to_v3()
    assert v3_again.already_applied is True
    assert v3_again.to_version == 3

    conn = sqlite3.connect(db_path)
    try:
        keys_cols = {row[1].lower() for row in conn.execute("PRAGMA table_info(memory_record_keys)").fetchall()}
        tomb_cols = {row[1].lower() for row in conn.execute("PRAGMA table_info(memory_tombstones)").fetchall()}
        outbox_cols = {row[1].lower() for row in conn.execute("PRAGMA table_info(sync_outbox_queue)").fetchall()}

        assert {"hlc_physical_ms", "hlc_logical", "hlc_device_id"} <= keys_cols
        assert {"hlc_physical_ms", "hlc_logical", "hlc_device_id"} <= tomb_cols
        # memory_tombstones sigue sin columnas de contenido/PII (ADR-016)
        assert not (tomb_cols & {"content", "payload", "text", "embedding", "metadata", "tags"})
        assert {"outbox_id", "workspace_id", "envelope_json", "status", "hlc_physical_ms"} <= outbox_cols
    finally:
        conn.close()


def test_06_ast_immutability_in_hlc_module() -> None:
    source_path = Path(__file__).resolve().parents[1] / "codigo" / "jarvis" / "memory" / "hlc.py"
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

    hlc = HybridLogicalClock(1000, 0, "dev1")
    rec = ConflictRecord(
        conflict_id="c1",
        workspace_id="ws",
        claim_key="k",
        local_memory_id="m1",
        remote_memory_id="m2",
        local_hlc=hlc,
        remote_hlc=hlc,
        status=ConflictResolutionOutcome.CONTESTED,
        detected_at_utc=1.0,
    )
    res = ReconciliationResult(
        outcome=ConflictResolutionOutcome.APPLIED,
        workspace_id="ws",
        claim_key="k",
        winning_memory_id="m1",
    )
    with pytest.raises(FrozenInstanceError):
        hlc.physical_ms = 2000  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        rec.status = ConflictResolutionOutcome.APPLIED  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        res.winning_memory_id = "m2"  # type: ignore[misc]
