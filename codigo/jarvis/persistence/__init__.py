"""
Subpaquete de Persistencia Enterprise (codigo/persistence/).
Fase III — Programa D.
"""

from .contracts import SchemaVersion, SnapshotData, BackupMetadata
from .snapshot import SnapshotEngine
from .sqlite_snapshot_engine import SQLiteSnapshotEngine
from .mission_persistence import MissionPersistenceManager
from .recovery import RecoveryEngine
from .backup import BackupManager
from .sqlite_utils import open_sqlite, try_vacuum_and_checkpoint

__all__ = [
    "SchemaVersion",
    "SnapshotData",
    "BackupMetadata",
    "SnapshotEngine",
    "SQLiteSnapshotEngine",
    "MissionPersistenceManager",
    "RecoveryEngine",
    "BackupManager",
    "open_sqlite",
    "try_vacuum_and_checkpoint",
]
