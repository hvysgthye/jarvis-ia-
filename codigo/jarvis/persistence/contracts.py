"""
Contratos Inmutables de Persistencia Enterprise (codigo/persistence/).
Fase III — Programa D.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class SchemaVersion:
    """Versionado de esquema de persistencia."""
    schema_version: str = "1.0.0"
    migration_version: str = "001"
    compatibility_version: str = "1.0.0"


@dataclass(frozen=True)
class SnapshotData:
    """Snapshot inmutable del estado del Runtime."""
    snapshot_id: str
    runtime_id: str
    state_name: str
    active_workspaces: List[str] = field(default_factory=list)
    schema: SchemaVersion = field(default_factory=SchemaVersion)
    payload: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = 0.0


@dataclass(frozen=True)
class BackupMetadata:
    """Metadatos de backup Enterprise."""
    backup_id: str
    backup_type: str  # e.g. "FULL", "INCREMENTAL"
    snapshots_included: List[str] = field(default_factory=list)
    timestamp: float = 0.0
