"""
Pruebas de Migración SQLite v1 -> v2 para Memory Engine 2.0 (ADR-023 / MIGRATION-012).
"""

import os
import sqlite3
import pytest

from jarvis.events.workspace_registry import WorkspaceRegistry
from jarvis.memory.contracts import MemoryItem, MemoryType
from jarvis.memory.embedding import DeterministicEmbeddingProvider
from jarvis.memory.migrations import MemorySchemaMigrator, MigrationError
from jarvis.memory.persistent_vector_provider import PersistentVectorProvider


def _seed_v1_database(db_path: str, workspace_id: str = "ws_mig_test") -> None:
    WorkspaceRegistry.register(workspace_id)
    provider = PersistentVectorProvider(
        embedding_provider=DeterministicEmbeddingProvider(),
        db_path=db_path,
    )
    try:
        provider.save(
            MemoryItem(
                memory_id="mem_v1_001",
                workspace_id=workspace_id,
                memory_type=MemoryType.SEMANTIC,
                content="Arquitectura local-first de JARVIS IA con SQLite WAL",
                tags=("arquitectura", "sqlite"),
                timestamp=1700000000.0,
            )
        )
    finally:
        provider.close()


def _list_tables(db_path: str) -> set:
    conn = sqlite3.connect(db_path)
    try:
        return {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    finally:
        conn.close()


def test_01_migrate_v1_to_v2_creates_tables_backup_and_preserves_v1_data(tmp_path):
    db_path = str(tmp_path / "vector_memory.db")
    backup_dir = str(tmp_path / "backups")
    _seed_v1_database(db_path)

    migrator = MemorySchemaMigrator(db_path=db_path, backup_dir=backup_dir)
    assert migrator.get_current_version() == 1

    report = migrator.migrate()

    assert report.from_version == 1
    assert report.to_version == 2
    assert report.already_applied is False
    assert report.integrity_ok is True
    assert report.backup_path is not None and os.path.exists(report.backup_path)
    assert MemorySchemaMigrator.verify_integrity(report.backup_path) is True
    assert migrator.get_current_version() == 2

    tables = _list_tables(db_path)
    for expected in MemorySchemaMigrator.PHASE12_TABLES:
        assert expected in tables

    # Verificar que memory_tombstones no tenga columnas de contenido/PII (ADR-016)
    conn = sqlite3.connect(db_path)
    try:
        tomb_cols = {
            row[1].lower()
            for row in conn.execute("PRAGMA table_info(memory_tombstones)").fetchall()
        }
        assert tomb_cols == {"tombstone_id", "memory_id", "workspace_id", "deleted_at", "epoch"}
        assert not (tomb_cols & {"content", "payload", "text", "embedding", "metadata", "tags"})

        # Datos v1 preservados intactos
        row = conn.execute(
            "SELECT content FROM vector_memory WHERE memory_id = ?", ("mem_v1_001",)
        ).fetchone()
        assert row is not None and "SQLite WAL" in row[0]
    finally:
        conn.close()


def test_02_migration_is_idempotent(tmp_path):
    db_path = str(tmp_path / "vector_memory.db")
    _seed_v1_database(db_path)

    migrator = MemorySchemaMigrator(db_path=db_path)
    first = migrator.migrate()
    second = migrator.migrate()

    assert first.already_applied is False
    assert second.already_applied is True
    assert second.from_version == 2
    assert second.to_version == 2
    assert second.applied_tables == ()
    assert second.backup_path is None
    assert second.integrity_ok is True


def test_03_injected_failure_triggers_deterministic_rollback_to_v1_backup(tmp_path):
    db_path = str(tmp_path / "vector_memory.db")
    backup_dir = str(tmp_path / "backups")
    _seed_v1_database(db_path)

    migrator = MemorySchemaMigrator(db_path=db_path, backup_dir=backup_dir)

    def _boom(conn: sqlite3.Connection) -> None:
        conn.execute("DELETE FROM vector_memory WHERE memory_id = 'mem_v1_001'")
        raise RuntimeError("Injected DDL/migration failure")

    with pytest.raises(MigrationError) as exc_info:
        migrator.migrate(inject_failure_hook=_boom)

    assert exc_info.value.rolled_back is True
    assert exc_info.value.backup_path is not None
    assert os.path.exists(exc_info.value.backup_path)

    # Tras el rollback, la base vuelve exactamente a v1 con los datos intactos y sin tablas v2
    assert migrator.get_current_version() == 1
    assert MemorySchemaMigrator.verify_integrity(db_path) is True
    tables = _list_tables(db_path)
    for v2_table in MemorySchemaMigrator.PHASE12_TABLES:
        assert v2_table not in tables

    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT content FROM vector_memory WHERE memory_id = ?", ("mem_v1_001",)
        ).fetchone()
        assert row is not None and "SQLite WAL" in row[0]
    finally:
        conn.close()
