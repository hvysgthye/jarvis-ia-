"""
Subpaquete de Persistencia Enterprise (codigo/persistence/).
Fase III — Programa D.
"""

from .contracts import SchemaVersion, SnapshotData, BackupMetadata
from .snapshot import SnapshotEngine
from .mission_persistence import MissionPersistenceManager
from .recovery import RecoveryEngine
from .backup import BackupManager

__all__ = [
    "SchemaVersion",
    "SnapshotData",
    "BackupMetadata",
    "SnapshotEngine",
    "MissionPersistenceManager",
    "RecoveryEngine",
    "BackupManager",
]
