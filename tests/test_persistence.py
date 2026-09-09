"""
Pruebas Unitarias de Persistencia Enterprise (codigo/persistence/).
Fase III — Programa D.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.persistence import (
    BackupManager,
    MissionPersistenceManager,
    RecoveryEngine,
    SchemaVersion,
    SnapshotEngine,
)


class TestEnterprisePersistence(unittest.TestCase):

    def test_01_snapshot_engine_creation_and_recovery(self):
        snap_engine = SnapshotEngine()
        recovery_engine = RecoveryEngine(snap_engine)

        snap = snap_engine.create_snapshot("rt_001", "RUNNING", {"active_tasks": 2})
        self.assertTrue(snap.snapshot_id.startswith("snap_"))

        recovered = recovery_engine.recover_latest_snapshot(snap.snapshot_id)
        self.assertEqual(recovered.state_name, "RUNNING")
        self.assertEqual(recovered.payload["active_tasks"], 2)

    def test_02_mission_persistence_manager(self):
        mission_mgr = MissionPersistenceManager()
        mission_mgr.save_mission_report("m_001", {"status": "COMPLETED", "tasks": 3})

        report = mission_mgr.get_mission_report("m_001")
        self.assertEqual(report["status"], "COMPLETED")

    def test_03_backup_manager(self):
        snap_engine = SnapshotEngine()
        backup_mgr = BackupManager(snap_engine)

        snap1 = snap_engine.create_snapshot("rt_001", "RUNNING", {})
        backup = backup_mgr.create_backup("FULL", [snap1.snapshot_id])

        self.assertTrue(backup.backup_id.startswith("bak_"))
        self.assertEqual(len(backup.snapshots_included), 1)

    def test_04_schema_versioning(self):
        schema = SchemaVersion()
        self.assertEqual(schema.schema_version, "1.0.0")
        self.assertEqual(schema.migration_version, "001")

    def test_05_backup_retrieval(self):
        snap_engine = SnapshotEngine()
        backup_mgr = BackupManager(snap_engine)
        b = backup_mgr.create_backup("INCREMENTAL", [])
        retrieved = backup_mgr.get_backup(b.backup_id)
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.backup_type, "INCREMENTAL")


if __name__ == "__main__":
    unittest.main()
