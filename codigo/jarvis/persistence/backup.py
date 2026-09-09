"""
Gestor de Copias de Seguridad (BackupManager).
Fase III — Programa D.
"""

import time
import uuid
from typing import Dict, List, Optional
from .contracts import BackupMetadata, SnapshotData
from .snapshot import SnapshotEngine


class BackupManager:
    """Administrador de backups Full e Incrementales."""

    def __init__(self, snapshot_engine: SnapshotEngine):
        self._snapshot_engine = snapshot_engine
        self._backups: Dict[str, BackupMetadata] = {}

    def create_backup(self, backup_type: str = "FULL", snapshot_ids: List[str] = None) -> BackupMetadata:
        b_id = f"bak_{uuid.uuid4().hex[:8]}"
        meta = BackupMetadata(
            backup_id=b_id,
            backup_type=backup_type,
            snapshots_included=snapshot_ids or [],
            timestamp=time.time()
        )
        self._backups[b_id] = meta
        return meta

    def get_backup(self, backup_id: str) -> Optional[BackupMetadata]:
        return self._backups.get(backup_id)
