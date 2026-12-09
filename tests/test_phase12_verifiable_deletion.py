"""
Pruebas de Borrado Físico Verificable (ADR-016) y Anti-Resurrección Post-Restore (ADR-023).
"""

import os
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
from jarvis.memory.governance import MemoryGovernanceController
from jarvis.memory.migrations import MemorySchemaMigrator
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider
from jarvis.persistence.backup import BackupManager


def _binary_count(path: str, needle: bytes) -> int:
    if not os.path.exists(path):
        return 0
    with open(path, "rb") as fh:
        return fh.read().count(needle)


def _setup_v2_memory_db(db_path: str, workspace_id: str) -> None:
    WorkspaceRegistry.register(workspace_id)
    provider = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(),
        db_path=db_path,
    )
    try:
        provider.save(
            MemoryItem(
                memory_id="mem_keep_001",
                workspace_id=workspace_id,
                memory_type=MemoryType.SEMANTIC,
                content="Recuerdo público permanente de arquitectura JARVIS",
                tags=("keep",),
                timestamp=1700000001.0,
            )
        )
    finally:
        provider.close()
    migrator = MemorySchemaMigrator(db_path=db_path)
    report = migrator.migrate()
    assert report.integrity_ok is True


def test_01_hard_delete_purges_dek_rows_fts5_wal_and_binary_witness_strings(tmp_path):
    db_path = str(tmp_path / "vector.db")
    ws_id = "ws_del_forensic"
    witness = "SECRET_WITNESS_TOKEN_X9K2M7Q4Z1"
    _setup_v2_memory_db(db_path, ws_id)

    provider = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(),
        db_path=db_path,
    )
    try:
        provider.save(
            MemoryItem(
                memory_id="mem_secret_001",
                workspace_id=ws_id,
                memory_type=MemoryType.CONTEXTUAL,
                content=f"Dato confidencial con testigo {witness} para prueba forense",
                tags=("secret", witness),
                timestamp=1700000010.0,
            )
        )
    finally:
        provider.close()

    # Insertar relación asociada en memory_relations
    conn = sqlite3.connect(db_path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO memory_relations
                    (relation_id, workspace_id, source_memory_id, target_memory_id, relation_type, weight, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                ("rel_001", ws_id, "mem_secret_001", "mem_keep_001", "related_to", 0.9, 1700000011.0),
            )
    finally:
        conn.close()

    gov = MemoryGovernanceController(db_path=db_path)
    dek = gov.provision_record_dek(
        workspace_id=ws_id,
        memory_id="mem_secret_001",
        dek_epoch=3,
        privacy_classification=PrivacyClassification.LOCAL_ONLY,
        provenance=MemoryProvenance.USER_EXPLICIT,
        validation_status=ValidationStatus.VERIFIED,
    )
    assert len(dek) == 32
    encrypted = gov.encrypt_record_payload(ws_id, "mem_secret_001", witness.encode("utf-8"))
    assert gov.decrypt_record_payload(ws_id, "mem_secret_001", encrypted) == witness.encode("utf-8")

    # Confirmar presencia previa de la cadena testigo en disco (.db o .db-wal)
    pre_hits = _binary_count(db_path, witness.encode("utf-8")) + _binary_count(
        f"{db_path}-wal", witness.encode("utf-8")
    )
    assert pre_hits > 0

    # Ejecutar borrado físico verificable
    proof = gov.hard_delete(
        workspace_id=ws_id,
        memory_id="mem_secret_001",
        witness_strings=(witness,),
    )

    assert proof.verified_clean is True
    assert proof.dek_rotated_or_destroyed is True
    assert proof.secure_delete_enabled is True
    assert proof.fts5_purged is True
    assert proof.wal_checkpoint_truncated is True
    assert proof.tombstone_emitted is True
    assert proof.tombstone_epoch == 3

    # La DEK destruida impide descifrar payloads anteriores
    assert gov.get_record_dek(ws_id, "mem_secret_001") is None
    with pytest.raises(KeyError):
        gov.decrypt_record_payload(ws_id, "mem_secret_001", encrypted)

    # Escaneo binario estricto: 0 ocurrencias en .db, .db-wal y journal de tombstones
    assert _binary_count(db_path, witness.encode("utf-8")) == 0
    assert _binary_count(f"{db_path}-wal", witness.encode("utf-8")) == 0
    assert os.path.exists(gov.tombstone_journal_path)
    assert _binary_count(gov.tombstone_journal_path, witness.encode("utf-8")) == 0

    # Recuerdo no relacionado permanece intacto y consultable en FTS5
    provider2 = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(),
        db_path=db_path,
    )
    try:
        assert provider2.get_by_id(ws_id, "mem_secret_001") is None
        kept = provider2.get_by_id(ws_id, "mem_keep_001")
        assert kept is not None and "arquitectura JARVIS" in kept.content
        assert provider2.search_bm25(ws_id, witness) == []
        assert len(provider2.search_bm25(ws_id, "arquitectura JARVIS")) == 1
    finally:
        provider2.close()


def test_02_backup_restore_replays_tombstones_preventing_resurrection(tmp_path):
    db_path = str(tmp_path / "vector.db")
    backup_dir = str(tmp_path / "backups")
    ws_id = "ws_anti_resurrection"
    witness = "ANTI_RESURRECTION_WITNESS_88421"
    _setup_v2_memory_db(db_path, ws_id)

    provider = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(),
        db_path=db_path,
    )
    try:
        provider.save(
            MemoryItem(
                memory_id="mem_ephemeral_001",
                workspace_id=ws_id,
                memory_type=MemoryType.EPISODIC,
                content=f"Secreto antes del backup con testigo {witness}",
                tags=("ephemeral",),
                timestamp=1700000100.0,
            )
        )
    finally:
        provider.close()

    gov = MemoryGovernanceController(db_path=db_path)
    gov.provision_record_dek(workspace_id=ws_id, memory_id="mem_ephemeral_001", dek_epoch=2)

    # 1. Tomar respaldo ANTES del borrado (el backup contiene mem_ephemeral_001 y witness)
    backup_mgr = BackupManager(db_path=db_path, backup_dir=backup_dir)
    backup_file = backup_mgr.backup_sqlite()
    assert _binary_count(backup_file, witness.encode("utf-8")) > 0

    # 2. Ejecutar borrado físico verificable (genera tombstone en BD y en journal externo)
    proof_before = gov.hard_delete(ws_id, "mem_ephemeral_001", witness_strings=(witness,))
    assert proof_before.verified_clean is True

    # 3. Restaurar el respaldo antiguo mediante BackupManager.restore_sqlite()
    backup_mgr.restore_sqlite(backup_file, db_path)

    # 4. Verificar anti-resurrección: 0 filas, 0 DEK, 0 FTS5, 0 ocurrencias binarias en .db y .db-wal
    proof_after = gov.verify_deletion_proof(ws_id, "mem_ephemeral_001", witness_strings=(witness,))
    assert proof_after.verified_clean is True
    assert proof_after.dek_rotated_or_destroyed is True
    assert proof_after.fts5_purged is True
    assert proof_after.wal_checkpoint_truncated is True
    assert proof_after.tombstone_emitted is True
    assert _binary_count(db_path, witness.encode("utf-8")) == 0
    assert _binary_count(f"{db_path}-wal", witness.encode("utf-8")) == 0

    # 5. El recuerdo vivo previo al backup sí fue restaurado correctamente
    provider2 = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(),
        db_path=db_path,
    )
    try:
        assert provider2.get_by_id(ws_id, "mem_ephemeral_001") is None
        kept = provider2.get_by_id(ws_id, "mem_keep_001")
        assert kept is not None and "arquitectura JARVIS" in kept.content
    finally:
        provider2.close()
