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
from .database_registry import (
    CANONICAL_DB_ENV_VARS,
    CANONICAL_DB_FILENAMES,
    CANONICAL_DB_NAMES,
    DatabaseRegistry,
)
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
    "DatabaseRegistry",
    "CANONICAL_DB_FILENAMES",
    "CANONICAL_DB_ENV_VARS",
    "CANONICAL_DB_NAMES",
    "open_sqlite",
    "try_vacuum_and_checkpoint",
]
